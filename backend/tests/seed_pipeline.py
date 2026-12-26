"""Dữ liệu mẫu cho test pipeline: candidate hợp lệ và câu hỏi có sẵn trong kho."""

import hashlib
from typing import Any
from uuid import uuid4

from fastapi import FastAPI

from app.content import content_hash, content_key, parse_content
from app.models import Concept, GenerationCandidate, Question
from app.text import fold


def _default_content(fmt: str, token: str) -> dict[str, Any]:
    if fmt == "flashcard":
        return {"front": f"Front {token}", "back": "Back"}
    if fmt == "mcq":
        return {
            "prompt": f"2 + 2? ({token})",
            "options": ["3", "4"],
            "answer": "4",
            "explanation": "Bốn",
        }
    if fmt == "short_answer":
        return {
            "prompt": f"Giải thích {token}",
            "reference_answer": "Đáp án mẫu",
            "key_points": ["ý một"],
            "explanation": "",
        }
    raise ValueError(f"no default content for {fmt}")


def candidate_fields(**overrides: Any) -> dict[str, Any]:
    """Kwargs hợp lệ cho `GenerationCandidate`; key/hash khớp `content`."""
    fmt = overrides.get("format", "flashcard")
    content = overrides.pop("content", None) or _default_content(fmt, uuid4().hex[:8])
    parsed = parse_content(fmt, content)
    title = overrides.get("concept_title", "Lãi kép")
    fields: dict[str, Any] = {
        "format": fmt,
        "mastery_level": 1,
        "level": "easy",
        "concept_title": title,
        "concept_summary": "",
        "concept_key": hashlib.sha256(fold(title).encode()).hexdigest(),
        "content": parsed.model_dump(),
        "content_key": content_key(fmt, parsed),
        "content_hash": content_hash(fmt, parsed),
    }
    fields.update(overrides)
    return fields


async def add_candidate(
    app: FastAPI, job_id: int, **overrides: Any
) -> GenerationCandidate:
    async with app.state.sessionmaker() as session:
        candidate = GenerationCandidate(job_id=job_id, **candidate_fields(**overrides))
        session.add(candidate)
        await session.commit()
        return candidate


async def seed_question(
    app: FastAPI,
    *,
    topic_id: int,
    format: str,
    content: dict[str, Any],
    concept_title: str = "Concept có sẵn",
    status: str = "published",
    mastery_level: int = 1,
    level: str = "easy",
) -> Question:
    """Một concept + một câu trong kho, để test dedupe/commit có thứ để trùng."""
    parsed = parse_content(format, content)
    async with app.state.sessionmaker() as session:
        concept = Concept(topic_id=topic_id, title=concept_title)
        session.add(concept)
        await session.flush()
        question = Question(
            topic_id=topic_id,
            concept_id=concept.id,
            mastery_level=mastery_level,
            format=format,
            level=level,
            content=parsed.model_dump(),
            status=status,
            content_hash=content_hash(format, parsed),
            content_key=content_key(format, parsed),
        )
        session.add(question)
        await session.commit()
        return question
