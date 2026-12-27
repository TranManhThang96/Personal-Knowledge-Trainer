from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.mastery import concept_mastery
from app.models import Attempt, Concept, Question, Topic

# Every figure below only looks at the last 30 days, so a topic that has
# improved is not labelled by old mistakes forever.
INSIGHTS_WINDOW_DAYS = 30
BLIND_SPOT_MIN_CONFIDENCE = 3
CONFIDENCE_INDEX = {1: 0, 2: 35, 3: 70, 4: 95}
ACCURACY_SOLID = 0.75
CONFIDENCE_SOLID = 70

Assessment = Literal[
    "Tương đối vững",
    "Thiếu tự tin",
    "Có dấu hiệu hiểu sai",
    "Cần củng cố",
    "Đang học",
]


@dataclass(frozen=True)
class ConceptInsight:
    concept_id: int
    title: str
    mastery: int
    has_blind_spot: bool


@dataclass(frozen=True)
class TopicInsight:
    topic_id: int
    topic_name: str
    attempts: int
    accuracy: float | None
    confidence_index: float | None
    assessment: Assessment
    concepts: list[ConceptInsight] = field(default_factory=list)


@dataclass(frozen=True)
class BlindSpot:
    concept_id: int
    concept_title: str
    topic_id: int
    topic_name: str
    count: int
    last_at: datetime
    avg_confidence: float
    question_ids: list[int]


@dataclass(frozen=True)
class KnowledgeReport:
    window_days: int
    topics: list[TopicInsight]
    blind_spots: list[BlindSpot]


def assess(accuracy: float | None, confidence_index: float | None) -> Assessment:
    if accuracy is None or confidence_index is None:
        return "Đang học"
    accurate = accuracy >= ACCURACY_SOLID
    confident = confidence_index >= CONFIDENCE_SOLID
    if accurate and confident:
        return "Tương đối vững"
    if accurate:
        return "Thiếu tự tin"
    if confident:
        return "Có dấu hiệu hiểu sai"
    return "Cần củng cố"


async def _topic_insights(
    db: AsyncSession, user_id: int, since: datetime
) -> list[TopicInsight]:
    topics = (
        await db.execute(
            select(Topic.id, Topic.name)
            .where(
                Topic.id.in_(
                    select(Question.topic_id).where(Question.status == "published")
                )
            )
            .order_by(Topic.name, Topic.id)
        )
    ).all()
    # One grouped query; attempts without a confidence reading or a result are
    # not part of either figure (old logs, pending open answers, exams).
    grouped = await db.execute(
        select(
            Question.topic_id,
            Attempt.confidence,
            Attempt.correct,
            func.count(),
        )
        .select_from(Attempt)
        .join(Question, Question.id == Attempt.question_id)
        .where(
            Attempt.user_id == user_id,
            Attempt.at >= since,
            Attempt.confidence.is_not(None),
            Attempt.correct.is_not(None),
        )
        .group_by(Question.topic_id, Attempt.confidence, Attempt.correct)
    )
    counts: dict[int, dict[tuple[int, bool], int]] = defaultdict(dict)
    for topic_id, confidence, correct, total in grouped:
        if confidence is None or correct is None:
            continue
        counts[topic_id][(confidence, correct)] = total

    insights: list[TopicInsight] = []
    for topic_id, topic_name in topics:
        cells = counts.get(topic_id, {})
        attempts = sum(cells.values())
        accuracy: float | None = None
        index: float | None = None
        if attempts:
            accuracy = sum(n for (_, ok), n in cells.items() if ok) / attempts
            index = (
                sum(CONFIDENCE_INDEX[c] * n for (c, _), n in cells.items()) / attempts
            )
        insights.append(
            TopicInsight(
                topic_id=topic_id,
                topic_name=topic_name,
                attempts=attempts,
                accuracy=accuracy,
                confidence_index=index,
                assessment=assess(accuracy, index),
            )
        )
    return insights


async def _blind_spots(
    db: AsyncSession, user_id: int, since: datetime
) -> list[BlindSpot]:
    count = func.count()
    last_at = func.max(Attempt.at)
    question_ids = func.array_agg(func.distinct(Attempt.question_id))
    rows = await db.execute(
        select(
            Concept.id,
            Concept.title,
            Concept.topic_id,
            Topic.name,
            count,
            last_at,
            func.avg(Attempt.confidence),
            question_ids,
        )
        .select_from(Attempt)
        .join(Question, Question.id == Attempt.question_id)
        .join(Concept, Concept.id == Question.concept_id)
        .join(Topic, Topic.id == Concept.topic_id)
        .where(
            Attempt.user_id == user_id,
            Attempt.at >= since,
            Attempt.confidence >= BLIND_SPOT_MIN_CONFIDENCE,
            Attempt.correct.is_(False),
            # An archived question can no longer be reviewed, so it is not actionable.
            Question.status == "published",
        )
        .group_by(Concept.id, Concept.title, Concept.topic_id, Topic.name)
        .order_by(count.desc(), last_at.desc(), Concept.id)
    )
    return [
        BlindSpot(
            concept_id=concept_id,
            concept_title=concept_title,
            topic_id=topic_id,
            topic_name=topic_name,
            count=total,
            last_at=last,
            avg_confidence=float(average),
            question_ids=sorted(ids),
        )
        for concept_id, concept_title, topic_id, topic_name, total, last, average, ids in rows
    ]


async def _concepts_by_topic(
    db: AsyncSession, *, user_id: int, now: datetime
) -> dict[int, list[ConceptInsight]]:
    rows = (
        await db.execute(
            select(Concept.id, Concept.topic_id, Concept.title).where(
                Concept.id.in_(
                    select(Question.concept_id).where(Question.status == "published")
                )
            )
        )
    ).all()
    concept_ids = [row[0] for row in rows]
    mastery = await concept_mastery(db, user_id=user_id, concept_ids=concept_ids)
    blind = await blind_spot_concept_ids(db, user_id=user_id, now=now)
    grouped: dict[int, list[ConceptInsight]] = defaultdict(list)
    for concept_id, topic_id, title in rows:
        grouped[topic_id].append(
            ConceptInsight(
                concept_id=concept_id,
                title=title,
                mastery=mastery[concept_id],
                has_blind_spot=concept_id in blind,
            )
        )
    for concepts in grouped.values():
        # Blind spots first, then the least mastered, so the top of the list is
        # what needs attention.
        concepts.sort(
            key=lambda c: (not c.has_blind_spot, c.mastery, c.title, c.concept_id)
        )
    return grouped


async def knowledge(
    db: AsyncSession, *, user_id: int, now: datetime
) -> KnowledgeReport:
    since = now - timedelta(days=INSIGHTS_WINDOW_DAYS)
    concepts = await _concepts_by_topic(db, user_id=user_id, now=now)
    topics = [
        replace(topic, concepts=concepts.get(topic.topic_id, []))
        for topic in await _topic_insights(db, user_id, since)
    ]
    return KnowledgeReport(
        window_days=INSIGHTS_WINDOW_DAYS,
        topics=topics,
        blind_spots=await _blind_spots(db, user_id, since),
    )


async def blind_spot_concept_ids(
    db: AsyncSession, *, user_id: int, now: datetime
) -> set[int]:
    """Concepts with a confident wrong answer in the last 30 days.

    Same rule as the blind-spot list (confidence >= 3, wrong, published
    question) so the planner and the Insights page agree.
    """
    since = now - timedelta(days=INSIGHTS_WINDOW_DAYS)
    rows = await db.execute(
        select(Question.concept_id)
        .join(Attempt, Attempt.question_id == Question.id)
        .where(
            Attempt.user_id == user_id,
            Attempt.at >= since,
            Attempt.confidence >= BLIND_SPOT_MIN_CONFIDENCE,
            Attempt.correct.is_(False),
            Question.status == "published",
        )
        .distinct()
    )
    return set(rows.scalars())
