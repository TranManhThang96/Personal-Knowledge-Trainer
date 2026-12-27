"""Seed helpers for the planner tests: concepts, questions, states, attempts.

They write straight through the ORM so a test controls every timestamp; the
HTTP layer is not involved.
"""

from datetime import datetime
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from sqlalchemy import update

from app.content import content_hash, content_key, parse_content
from app.models import Attempt, Concept, Question, ReviewState, User


def _content(format: str, token: str) -> dict[str, Any]:
    return {
        "flashcard": {"front": f"Front {token}", "back": "Back"},
        "vocab": {
            "word": f"word-{token}",
            "part_of_speech": "noun",
            "meaning": "nghĩa",
            "ipa": "",
            "examples": [],
        },
        "mcq": {
            "prompt": f"2 + 2? ({token})",
            "options": ["3", "4"],
            "answer": "4",
            "explanation": "Bốn",
        },
        "true_false": {
            "prompt": f"Đúng hay sai? ({token})",
            "options": ["Đúng", "Sai"],
            "answer": "Đúng",
            "explanation": "",
        },
        "short_answer": {
            "prompt": f"Giải thích ({token})",
            "reference_answer": "Đáp án mẫu",
            "key_points": ["ý chính"],
            "explanation": "",
        },
        "scenario": {
            "situation": f"Tình huống {token}",
            "prompt": "Bạn xử lý thế nào?",
            "reference_answer": "Đáp án mẫu",
            "key_points": ["ý chính"],
            "tradeoffs": [],
            "explanation": "",
        },
    }[format]


async def seed_concept(
    app: FastAPI, topic_id: int, title: str | None = None
) -> Concept:
    async with app.state.sessionmaker() as session:
        concept = Concept(
            topic_id=topic_id, title=title or f"Concept {uuid4().hex[:8]}"
        )
        session.add(concept)
        await session.commit()
        return concept


async def seed_question(
    app: FastAPI,
    *,
    topic_id: int,
    concept_id: int,
    format: str = "flashcard",
    mastery_level: int = 1,
    level: str = "easy",
    status: str = "published",
) -> Question:
    parsed = parse_content(format, _content(format, uuid4().hex[:8]))
    async with app.state.sessionmaker() as session:
        question = Question(
            topic_id=topic_id,
            concept_id=concept_id,
            format=format,
            mastery_level=mastery_level,
            level=level,
            content=parsed.model_dump(),
            content_key=content_key(format, parsed),
            content_hash=content_hash(format, parsed),
            status=status,
        )
        session.add(question)
        await session.commit()
        return question


async def seed_state(
    app: FastAPI,
    *,
    user_id: int,
    question_id: int,
    due_at: datetime,
    lapses: int = 0,
) -> None:
    async with app.state.sessionmaker() as session:
        session.add(
            ReviewState(
                user_id=user_id,
                question_id=question_id,
                due_at=due_at,
                lapses=lapses,
            )
        )
        await session.commit()


async def seed_attempt(
    app: FastAPI,
    *,
    user_id: int,
    question_id: int,
    correct: bool | None,
    at: datetime,
    confidence: int | None = 3,
    context: str = "study",
    graded: bool = True,
) -> None:
    """`graded=False` is an open answer still waiting for the learner's grade."""
    async with app.state.sessionmaker() as session:
        session.add(
            Attempt(
                user_id=user_id,
                question_id=question_id,
                context=context,
                confidence=confidence,
                correct=correct if graded else None,
                grade=("good" if correct else "again") if graded else None,
                at=at,
            )
        )
        await session.commit()


async def set_limits(app: FastAPI, user_id: int, **limits: int) -> None:
    async with app.state.sessionmaker() as session:
        await session.execute(update(User).where(User.id == user_id).values(**limits))
        await session.commit()
