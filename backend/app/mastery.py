from collections.abc import Sequence
from typing import Any

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Attempt, Question

# Consecutive correct answers on one question before it counts as mastered.
MASTERY_STREAK = 2


def _streaks(user_id: int, scope: ColumnElement[bool] | None = None) -> Select[Any]:
    """(question_id, streak): the length of the newest run of correct attempts.

    Attempts without a grade (an open answer the learner has not confirmed)
    are skipped, so they neither extend nor break a run. Number the graded
    attempts newest first; the run ends just before the first miss, or covers
    every attempt when there is no miss.
    """
    conditions = [Attempt.user_id == user_id, Attempt.grade.is_not(None)]
    if scope is not None:
        conditions.append(scope)
    graded = (
        select(
            Attempt.question_id,
            Attempt.correct,
            func.row_number()
            .over(
                partition_by=Attempt.question_id,
                order_by=(Attempt.at.desc(), Attempt.id.desc()),
            )
            .label("rn"),
        )
        .where(*conditions)
        .cte("graded")
    )
    first_miss = func.min(graded.c.rn).filter(graded.c.correct.is_(False))
    return select(
        graded.c.question_id,
        func.coalesce(first_miss - 1, func.count()).label("streak"),
    ).group_by(graded.c.question_id)


async def question_streaks(
    db: AsyncSession, *, user_id: int, question_ids: Sequence[int]
) -> dict[int, int]:
    result = dict.fromkeys(question_ids, 0)
    if not question_ids:
        return result
    rows = await db.execute(_streaks(user_id, Attempt.question_id.in_(question_ids)))
    result.update({question_id: streak for question_id, streak in rows})
    return result


async def concept_mastery(
    db: AsyncSession, *, user_id: int, concept_ids: Sequence[int]
) -> dict[int, int]:
    """Highest mastery_level with a streak of MASTERY_STREAK; 0 when none.

    Archived questions count: a concept does not forget what was answered on
    a question the admin later retired.
    """
    result = dict.fromkeys(concept_ids, 0)
    if not concept_ids:
        return result
    in_scope = Attempt.question_id.in_(
        select(Question.id).where(Question.concept_id.in_(concept_ids))
    )
    streaks = _streaks(user_id, in_scope).subquery("streaks")
    rows = await db.execute(
        select(Question.concept_id, func.max(Question.mastery_level))
        .join(streaks, streaks.c.question_id == Question.id)
        .where(streaks.c.streak >= MASTERY_STREAK)
        .group_by(Question.concept_id)
    )
    result.update({concept_id: level for concept_id, level in rows})
    return result
