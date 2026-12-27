from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.content import (
    CHOICE_FORMATS,
    OPEN_FORMATS,
    ChoiceContent,
    parse_content,
)
from app.grading import criteria_json, grade_answer
from app.llm import JsonLlm
from app.models import AiEvaluation, Attempt, Question
from app.reviews import update_review_state
from app.srs import Grade

MAX_OPEN_ANSWER = 5000


class InvalidAttempt(ValueError):
    """The payload does not fit the question's format (→ 422)."""


class AttemptNotFound(LookupError):
    """No such attempt for this user (→ 404)."""


class AttemptAlreadyGraded(Exception):
    """The attempt already has a grade; /grade is one-shot (→ 409)."""


@dataclass
class AttemptResult:
    attempt: Attempt
    question: Question
    evaluation: AiEvaluation | None = None


def grade_choice(content: ChoiceContent, answer: str) -> bool:
    return answer == content.answer


async def record_attempt(
    db: AsyncSession,
    *,
    user_id: int,
    question: Question,
    context: str,
    confidence: int,
    answer: str | None,
    now: datetime,
    grade: Grade | None = None,
) -> AttemptResult:
    """Store one attempt and advance FSRS exactly when a grade already exists."""
    content = parse_content(question.format, question.content)
    stored_answer: object | None
    correct: bool | None
    final_grade: Grade | None

    if question.format in CHOICE_FORMATS:
        assert isinstance(content, ChoiceContent)
        if answer is None or answer not in content.options:
            raise InvalidAttempt("Answer must be one of the options")
        stored_answer = answer
        correct = grade_choice(content, answer)
        final_grade = "good" if correct else "again"
    elif question.format in OPEN_FORMATS:
        text = (answer or "").strip()
        if not 1 <= len(text) <= MAX_OPEN_ANSWER:
            raise InvalidAttempt("Answer text must be 1..5000 characters")
        stored_answer = {"text": text}
        correct = None
        final_grade = None
    else:
        if grade is None:
            raise InvalidAttempt("Flashcards and vocabulary need a grade")
        stored_answer = None
        correct = grade != "again"
        final_grade = grade

    attempt = Attempt(
        user_id=user_id,
        question_id=question.id,
        context=context,
        answer=stored_answer,
        confidence=confidence,
        correct=correct,
        grade=final_grade,
        score=None,
        exam_attempt_id=None,
        at=now,
    )
    db.add(attempt)
    await db.flush()
    if final_grade is not None:
        await update_review_state(
            db, user_id=user_id, question_id=question.id, grade=final_grade, now=now
        )
    return AttemptResult(attempt=attempt, question=question, evaluation=None)


async def confirm_grade(
    db: AsyncSession,
    *,
    user_id: int,
    attempt_id: int,
    grade: Grade,
    score: float | None,
    now: datetime,
) -> AttemptResult:
    """Learner confirms (and optionally scores) an open answer; one-shot."""
    attempt = (
        await db.execute(
            select(Attempt).where(Attempt.id == attempt_id).with_for_update()
        )
    ).scalar_one_or_none()
    if attempt is None or attempt.user_id != user_id:
        raise AttemptNotFound(attempt_id)
    if attempt.grade is not None:
        raise AttemptAlreadyGraded(attempt_id)
    question = await db.get(Question, attempt.question_id)
    assert question is not None

    attempt.grade = grade
    attempt.correct = grade != "again"
    evaluation: AiEvaluation | None = None
    if score is not None:
        attempt.score = score
        evaluation = AiEvaluation(
            attempt_id=attempt.id,
            source="human",
            model=None,
            criteria=[],
            total_score=score,
            suggested_grade=None,
            feedback="",
        )
        db.add(evaluation)
        await db.flush()
    await update_review_state(
        db, user_id=user_id, question_id=attempt.question_id, grade=grade, now=now
    )
    return AttemptResult(attempt=attempt, question=question, evaluation=evaluation)


async def latest_evaluation(db: AsyncSession, attempt_id: int) -> AiEvaluation | None:
    stmt = (
        select(AiEvaluation)
        .where(AiEvaluation.attempt_id == attempt_id)
        .order_by(AiEvaluation.id.desc())
        .limit(1)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def grade_open_attempt(
    db: AsyncSession,
    *,
    result: AttemptResult,
    grader: JsonLlm,
    timeout: float,
    model: str,
) -> AttemptResult:
    """Chấm gợi ý cho câu mở đã commit; lỗi/hết giờ thì trả y nguyên result.

    Chỉ gọi sau khi attempt đã commit (không transaction, không advisory lock nào
    đang giữ), nên một lời gọi LLM chậm tới `timeout` giây không chặn người khác.
    """
    question = result.question
    if question.format not in OPEN_FORMATS or result.attempt.grade is not None:
        return result
    stored = cast(dict[str, Any], result.attempt.answer or {})
    suggestion = await grade_answer(
        grader,
        format=question.format,
        content=question.content,
        answer=str(stored.get("text", "")),
        timeout=timeout,
    )
    if suggestion is None:
        return result
    row = AiEvaluation(
        attempt_id=result.attempt.id,
        source="ai",
        model=model,
        criteria=criteria_json(suggestion),
        total_score=suggestion.total_score,
        suggested_grade=suggestion.suggested_grade,
        feedback=suggestion.feedback,
    )
    db.add(row)
    await db.commit()
    return replace(result, evaluation=row)
