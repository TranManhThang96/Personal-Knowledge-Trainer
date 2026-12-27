from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.clock import day_start
from app.mastery import MASTERY_STREAK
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
_FORMAT_RANK = case(
    {format: index for index, format in enumerate(FORMAT_ORDER)},
    value=Question.format,
    else_=99,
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


async def introduced_concepts_today(
    db: AsyncSession, user_id: int, now: datetime, tz: ZoneInfo
) -> int:
    """Concepts whose very first attempt happened today (local day, any context)."""
    start = day_start(now, tz)
    first = (
        select(func.min(Attempt.at).label("first_at"))
        .join(Question, Question.id == Attempt.question_id)
        .where(Attempt.user_id == user_id)
        .group_by(Question.concept_id)
        .subquery()
    )
    stmt = select(func.count()).select_from(first).where(first.c.first_at >= start)
    return (await db.execute(stmt)).scalar_one()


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


async def _new_concept_cards(
    db: AsyncSession,
    *,
    user_id: int,
    limit: int,
    topic_id: int | None,
    level: str | None,
) -> list[QueueCard]:
    if limit <= 0:
        return []
    attempted_q = aliased(Question)
    attempted = (
        select(attempted_q.concept_id)
        .join(Attempt, Attempt.question_id == attempted_q.id)
        .where(Attempt.user_id == user_id)
        .subquery()
    )
    reviewed_q = aliased(Question)
    reviewed = (
        select(reviewed_q.concept_id)
        .join(ReviewState, ReviewState.question_id == reviewed_q.id)
        .where(ReviewState.user_id == user_id)
        .subquery()
    )
    stmt = (
        select(Question, Concept.title, Topic.name)
        .join(Concept, Concept.id == Question.concept_id)
        .join(Topic, Topic.id == Question.topic_id)
        .where(
            Question.status == "published",
            Question.concept_id.not_in(select(attempted.c.concept_id)),
            Question.concept_id.not_in(select(reviewed.c.concept_id)),
        )
        .order_by(
            Question.concept_id, Question.mastery_level, _FORMAT_RANK, Question.id
        )
    )
    if topic_id is not None:
        stmt = stmt.where(Question.topic_id == topic_id)
    if level is not None:
        stmt = stmt.where(Question.level == level)
    picked: list[QueueCard] = []
    seen: set[int] = set()
    for question, concept_title, topic_name in (await db.execute(stmt)).all():
        if question.concept_id in seen:
            continue
        seen.add(question.concept_id)
        picked.append(
            QueueCard(question, concept_title, topic_name, None, True, "new_concept")
        )
        if len(picked) >= limit:
            break
    return picked


async def _next_level_cards(
    db: AsyncSession,
    *,
    user_id: int,
    limit: int,
    topic_id: int | None,
    level: str | None,
) -> list[QueueCard]:
    if limit <= 0:
        return []
    attempted_q = aliased(Question)
    attempted = (
        select(attempted_q.concept_id)
        .join(Attempt, Attempt.question_id == attempted_q.id)
        .where(Attempt.user_id == user_id)
        .subquery()
    )
    touched = select(Attempt.question_id).where(Attempt.user_id == user_id)
    reviewed = select(ReviewState.question_id).where(ReviewState.user_id == user_id)
    stmt = (
        select(Question, Concept.title, Topic.name)
        .join(Concept, Concept.id == Question.concept_id)
        .join(Topic, Topic.id == Question.topic_id)
        .where(
            Question.status == "published",
            Question.concept_id.in_(select(attempted.c.concept_id)),
            Question.id.not_in(touched),
            Question.id.not_in(reviewed),
        )
        .order_by(Question.mastery_level, _FORMAT_RANK, Question.id)
        .limit(limit)
    )
    if topic_id is not None:
        stmt = stmt.where(Question.topic_id == topic_id)
    if level is not None:
        stmt = stmt.where(Question.level == level)
    return [
        QueueCard(question, concept_title, topic_name, None, True, "next_level")
        for question, concept_title, topic_name in (await db.execute(stmt)).all()
    ]


async def build_queue(
    db: AsyncSession,
    *,
    user: User,
    now: datetime,
    tz: ZoneInfo,
    limit: int,
    topic_id: int | None = None,
    level: str | None = None,
) -> list[QueueCard]:
    due = await _due_cards(
        db,
        user_id=user.id,
        now=now,
        limit=limit,
        topic_id=topic_id,
        level=level,
        lapses_only=False,
    )
    remaining = max(0, limit - len(due))
    introduced = await introduced_concepts_today(db, user.id, now, tz)
    quota = max(0, min(remaining, user.daily_new_concepts - introduced))
    new = await _new_concept_cards(
        db, user_id=user.id, limit=quota, topic_id=topic_id, level=level
    )
    next_level = await _next_level_cards(
        db,
        user_id=user.id,
        limit=max(0, remaining - len(new)),
        topic_id=topic_id,
        level=level,
    )
    return due + new + next_level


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
