from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import Select, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.clock import day_start
from app.insights import blind_spot_concept_ids
from app.mastery import MASTERY_STREAK, concept_mastery
from app.models import Attempt, Concept, Question, ReviewState, Topic, User

# Seconds a learner is expected to spend on one card. The budget is spent in
# these units, so it measures planned effort, not a wall clock.
ESTIMATE_SECONDS: dict[str, int] = {
    "flashcard": 20,
    "vocab": 20,
    "mcq": 30,
    "true_false": 30,
    "short_answer": 90,
    "scenario": 180,
}
# Consecutive correct answers on one question that open the next mastery level.
CROSS_CHECK_STREAK = MASTERY_STREAK
# Cheapest, most basic format first; used to break ties at the same mastery.
FORMAT_ORDER: tuple[str, ...] = (
    "flashcard",
    "vocab",
    "mcq",
    "true_false",
    "short_answer",
    "scenario",
)

Reason = Literal["due", "cross_check", "next_level", "new_concept"]


@dataclass(frozen=True)
class PlanCandidate:
    """A question the planner may hand out today; no content, only what ranks it."""

    question_id: int
    concept_id: int
    topic_id: int
    format: str
    mastery_level: int
    reason: Reason
    due_at: datetime | None = None
    lapses: int = 0
    blind_spot: bool = False

    @property
    def estimate_seconds(self) -> int:
        return ESTIMATE_SECONDS[self.format]


@dataclass(frozen=True)
class Selection:
    cards: list[PlanCandidate]
    estimated_seconds: int
    paused_new: bool


def _by_priority_tier(card: PlanCandidate) -> tuple[int, int, int]:
    return (
        card.mastery_level,
        FORMAT_ORDER.index(card.format),
        card.question_id,
    )


def _due_order(card: PlanCandidate) -> tuple[bool, int, datetime, int]:
    assert card.due_at is not None
    # A recent blind spot first, then the most lapsed, then the longest overdue.
    return (not card.blind_spot, -card.lapses, card.due_at, card.question_id)


def select_plan(
    *,
    due: Sequence[PlanCandidate],
    cross_check: Sequence[PlanCandidate],
    next_level: Sequence[PlanCandidate],
    new_concepts: Sequence[PlanCandidate],
    budget_seconds: int,
    new_quota: int,
) -> Selection:
    """Order the candidates and keep as many as the budget allows.

    Every due card counts towards the backlog test, not only the ones that fit:
    a backlog bigger than the budget pauses new concepts. At least one card is
    always kept when any exists, even if it alone costs more than the budget.
    """
    backlog_seconds = sum(card.estimate_seconds for card in due)
    paused_new = backlog_seconds > budget_seconds

    ordered = sorted(due, key=_due_order)
    ordered += sorted(cross_check, key=_by_priority_tier)
    seen_concepts = {card.concept_id for card in cross_check}
    for card in sorted(next_level, key=_by_priority_tier):
        # One unseen card per concept per day; cross-check already took it.
        if card.concept_id not in seen_concepts:
            seen_concepts.add(card.concept_id)
            ordered.append(card)
    if not paused_new and new_quota > 0:
        ordered += sorted(new_concepts, key=lambda c: (c.concept_id, c.question_id))[
            :new_quota
        ]

    chosen: list[PlanCandidate] = []
    total = 0
    for card in ordered:
        # Stop at the first card that does not fit instead of skipping it, so
        # a cheap low-priority card never jumps ahead of an expensive one.
        if chosen and total + card.estimate_seconds > budget_seconds:
            break
        chosen.append(card)
        total += card.estimate_seconds
    return Selection(cards=chosen, estimated_seconds=total, paused_new=paused_new)


def interleave(cards: Sequence[PlanCandidate]) -> list[PlanCandidate]:
    """Greedy reorder: avoid neighbours from one topic, then from one concept.

    Each step takes the earliest remaining card whose topic differs from the
    previous card; failing that, whose concept differs; failing that, simply
    the earliest. With nothing to separate, the input order is kept.
    """
    remaining = list(cards)
    result: list[PlanCandidate] = []
    while remaining:
        pick = 0
        if result:
            previous = result[-1]
            by_topic = next(
                (i for i, c in enumerate(remaining) if c.topic_id != previous.topic_id),
                None,
            )
            by_concept = next(
                (
                    i
                    for i, c in enumerate(remaining)
                    if c.concept_id != previous.concept_id
                ),
                None,
            )
            if by_topic is not None:
                pick = by_topic
            elif by_concept is not None:
                pick = by_concept
        result.append(remaining.pop(pick))
    return result


@dataclass(frozen=True)
class QueueCard:
    question: Question
    concept_title: str
    topic_name: str
    due_at: datetime | None
    is_new: bool
    reason: str


PlanMode = Literal["normal", "busy"]

# A question with the concept and topic names the queue card shows.
_Row = tuple[Question, str, str]


@dataclass(frozen=True)
class DayPlan:
    budget_minutes: int
    estimated_minutes: int
    paused_new: bool
    cards: list[QueueCard]


def to_minutes(seconds: int) -> int:
    """Whole minutes, rounded up: 20 seconds of work still reads as 1 minute."""
    return -(-seconds // 60)


def pick_cross_check(
    unseen: Sequence[PlanCandidate], mastery: Mapping[int, int]
) -> list[PlanCandidate]:
    """Per concept, the nearest unseen level above the mastered one.

    `mastery` comes from `concept_mastery`, which already demands a streak of
    CROSS_CHECK_STREAK, so a concept with mastery >= 1 qualifies.
    """
    best: dict[int, PlanCandidate] = {}
    for card in unseen:
        mastered = mastery.get(card.concept_id, 0)
        if mastered < 1 or card.mastery_level <= mastered:
            continue
        current = best.get(card.concept_id)
        if current is None or _by_priority_tier(card) < _by_priority_tier(current):
            best[card.concept_id] = card
    return [replace(card, reason="cross_check") for card in best.values()]


def _introduced_ids(user_id: int) -> Select[Any]:
    # Aliased: this select is nested in queries that already read `questions`,
    # and an un-aliased table would be auto-correlated away and break the join.
    asked = aliased(Question)
    return (
        select(asked.concept_id)
        .join(Attempt, Attempt.question_id == asked.id)
        .where(Attempt.user_id == user_id)
    )


def _seen(user_id: int, question: Any = Question) -> Any:
    """EXISTS (a review state of this user for `question`); correlated on purpose."""
    return exists().where(
        ReviewState.user_id == user_id, ReviewState.question_id == question.id
    )


def _attempted_ids(user_id: int) -> Select[Any]:
    return select(Attempt.question_id).where(Attempt.user_id == user_id)


def _questions() -> Any:
    return (
        select(Question, Concept.title, Topic.name)
        .join(Concept, Concept.id == Question.concept_id)
        .join(Topic, Topic.id == Question.topic_id)
        .where(Question.status == "published")
    )


def _scoped(
    stmt: Any,
    topic_id: int | None,
    level: str | None,
    question: Any = Question,
) -> Any:
    if topic_id is not None:
        stmt = stmt.where(question.topic_id == topic_id)
    if level is not None:
        stmt = stmt.where(question.level == level)
    return stmt


def _candidate(
    question: Question,
    reason: Reason,
    *,
    due_at: datetime | None = None,
    lapses: int = 0,
    blind_spot: bool = False,
) -> PlanCandidate:
    return PlanCandidate(
        question_id=question.id,
        concept_id=question.concept_id,
        topic_id=question.topic_id,
        format=question.format,
        mastery_level=question.mastery_level,
        reason=reason,
        due_at=due_at,
        lapses=lapses,
        blind_spot=blind_spot,
    )


async def introduced_concepts_today(
    db: AsyncSession, user_id: int, now: datetime, tz: ZoneInfo
) -> int:
    """Concepts whose first attempt, in any context (exams included), is today."""
    first_attempts = (
        select(Question.concept_id)
        .join(Attempt, Attempt.question_id == Question.id)
        .where(Attempt.user_id == user_id)
        .group_by(Question.concept_id)
        .having(func.min(Attempt.at) >= day_start(now, tz))
        .subquery()
    )
    return (
        await db.execute(select(func.count()).select_from(first_attempts))
    ).scalar_one()


async def _due_cards(
    db: AsyncSession,
    *,
    user_id: int,
    now: datetime,
    limit: int,
    topic_id: int | None,
    level: str | None,
    lapses_only: bool,
) -> list[QueueCard]:
    if limit <= 0:
        return []
    stmt = (
        select(Question, Concept.title, Topic.name, ReviewState.due_at)
        .join(Concept, Concept.id == Question.concept_id)
        .join(Topic, Topic.id == Question.topic_id)
        .join(
            ReviewState,
            (ReviewState.question_id == Question.id) & (ReviewState.user_id == user_id),
        )
        .where(ReviewState.due_at <= now, Question.status == "published")
        .order_by(ReviewState.due_at, Question.id)
        .limit(limit)
    )
    if topic_id is not None:
        stmt = stmt.where(Question.topic_id == topic_id)
    if level is not None:
        stmt = stmt.where(Question.level == level)
    if lapses_only:
        stmt = stmt.where(ReviewState.lapses > 0)
    return [
        QueueCard(question, concept_title, topic_name, due_at, False, "due")
        for question, concept_title, topic_name, due_at in (
            await db.execute(stmt)
        ).all()
    ]


async def _new_concept_rows(
    db: AsyncSession,
    *,
    user_id: int,
    quota: int,
    topic_id: int | None,
    level: str | None,
) -> list[_Row]:
    """The lowest tier question of each of the first `quota` untouched concepts."""
    candidate = aliased(Question)
    fresh = _scoped(
        select(candidate.concept_id).where(
            candidate.status == "published",
            ~_seen(user_id, candidate),
            candidate.concept_id.not_in(_introduced_ids(user_id)),
        ),
        topic_id,
        level,
        candidate,
    )
    fresh = fresh.distinct().order_by(candidate.concept_id).limit(quota)
    stmt = _scoped(
        _questions().where(~_seen(user_id), Question.concept_id.in_(fresh)),
        topic_id,
        level,
    )
    best: dict[int, _Row] = {}
    for row in (await db.execute(stmt)).all():
        question = row[0]
        current = best.get(question.concept_id)
        if current is None or (
            (question.mastery_level, FORMAT_ORDER.index(question.format), question.id)
            < (
                current[0].mastery_level,
                FORMAT_ORDER.index(current[0].format),
                current[0].id,
            )
        ):
            best[question.concept_id] = (row[0], row[1], row[2])
    return list(best.values())


async def plan_day(
    db: AsyncSession,
    *,
    user: User,
    now: datetime,
    tz: ZoneInfo,
    mode: PlanMode,
    limit: int,
    topic_id: int | None = None,
    level: str | None = None,
) -> DayPlan:
    budget = user.busy_minutes if mode == "busy" else user.daily_minutes
    rows: dict[int, _Row] = {}

    # Every due card is read, not only the first `limit`: the backlog size is
    # what decides whether new concepts pause.
    due_stmt = _scoped(
        _questions()
        .add_columns(ReviewState.due_at, ReviewState.lapses)
        .join(ReviewState, ReviewState.question_id == Question.id)
        .where(ReviewState.user_id == user.id, ReviewState.due_at <= now),
        topic_id,
        level,
    )
    due_rows = (await db.execute(due_stmt)).all()
    blind = (
        await blind_spot_concept_ids(db, user_id=user.id, now=now)
        if due_rows
        else set()
    )
    due: list[PlanCandidate] = []
    for question, concept_title, topic_name, due_at, lapses in due_rows:
        rows[question.id] = (question, concept_title, topic_name)
        due.append(
            _candidate(
                question,
                "due",
                due_at=due_at,
                lapses=lapses,
                blind_spot=question.concept_id in blind,
            )
        )
    backlog_over = sum(c.estimate_seconds for c in due) > budget * 60

    unseen_stmt = _scoped(
        _questions().where(
            Question.concept_id.in_(_introduced_ids(user.id)),
            ~_seen(user.id),
            Question.id.not_in(_attempted_ids(user.id)),
        ),
        topic_id,
        level,
    )
    unseen: list[PlanCandidate] = []
    for question, concept_title, topic_name in (await db.execute(unseen_stmt)).all():
        rows[question.id] = (question, concept_title, topic_name)
        unseen.append(_candidate(question, "next_level"))
    mastery = await concept_mastery(
        db,
        user_id=user.id,
        concept_ids=sorted({card.concept_id for card in unseen}),
    )
    cross_check = pick_cross_check(unseen, mastery)

    quota = 0
    if not backlog_over:
        quota = max(
            0,
            user.daily_new_concepts
            - await introduced_concepts_today(db, user.id, now, tz),
        )
    new_concepts: list[PlanCandidate] = []
    if quota > 0:
        for question, concept_title, topic_name in await _new_concept_rows(
            db, user_id=user.id, quota=quota, topic_id=topic_id, level=level
        ):
            rows[question.id] = (question, concept_title, topic_name)
            new_concepts.append(_candidate(question, "new_concept"))

    selection = select_plan(
        due=due,
        cross_check=cross_check,
        next_level=unseen,
        new_concepts=new_concepts,
        budget_seconds=budget * 60,
        new_quota=quota,
    )
    # `limit` trims the tail of the priority order before it is interleaved,
    # and the estimate describes what is actually returned.
    chosen = interleave(selection.cards[:limit])
    cards = []
    for card in chosen:
        question, concept_title, topic_name = rows[card.question_id]
        cards.append(
            QueueCard(
                question=question,
                concept_title=concept_title,
                topic_name=topic_name,
                due_at=card.due_at,
                is_new=card.reason != "due",
                reason=card.reason,
            )
        )
    return DayPlan(
        budget_minutes=budget,
        estimated_minutes=to_minutes(sum(c.estimate_seconds for c in chosen)),
        paused_new=selection.paused_new,
        cards=cards,
    )


async def wrong_cards(
    db: AsyncSession, *, user_id: int, now: datetime, limit: int
) -> list[QueueCard]:
    return await _due_cards(
        db,
        user_id=user_id,
        now=now,
        limit=limit,
        topic_id=None,
        level=None,
        lapses_only=True,
    )
