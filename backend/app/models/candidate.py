from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class GenerationCandidate(Base):
    """Một câu hỏi AI sinh ra kèm concept nháp, chờ admin duyệt."""

    __tablename__ = "generation_candidates"
    __table_args__ = (
        CheckConstraint("level in ('easy', 'medium', 'hard', 'expert')", name="level"),
        CheckConstraint(
            "format in ('flashcard', 'vocab', 'mcq', 'true_false', "
            "'short_answer', 'scenario')",
            name="format",
        ),
        CheckConstraint("mastery_level between 1 and 4", name="mastery_level"),
        CheckConstraint("status in ('pending', 'saved', 'discarded')", name="status"),
        # A job never needs the same content twice; the DB is the arbiter when
        # a resumed run regenerates a chunk it already wrote.
        UniqueConstraint("job_id", "content_hash"),
        Index("ix_generation_candidates_job_status", "job_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(
        ForeignKey("generation_jobs.id", ondelete="CASCADE")
    )
    format: Mapped[str] = mapped_column(String(16))
    mastery_level: Mapped[int] = mapped_column(SmallInteger)
    level: Mapped[str] = mapped_column(String(16))
    # Concept nháp: các candidate cùng `concept_key` trong một job thuộc một concept.
    concept_title: Mapped[str] = mapped_column(String(200))
    concept_summary: Mapped[str] = mapped_column(Text, default="", server_default="")
    concept_key: Mapped[str] = mapped_column(String(64))
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    content_key: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1536))
    similar: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    similarity: Mapped[float | None] = mapped_column(Float)
    similarity_source: Mapped[str | None] = mapped_column(String(16))
    blocking: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    status: Mapped[str] = mapped_column(
        String(16), default="pending", server_default="pending"
    )
    # Câu hỏi được tạo khi commit; SET NULL để xoá câu không làm hỏng lịch sử job.
    question_id: Mapped[int | None] = mapped_column(
        ForeignKey("questions.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
