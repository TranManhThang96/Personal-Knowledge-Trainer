"""Sinh candidate từ một nguồn: gọi LLM theo chunk, chưa ghi vào `questions`."""

import hashlib
import logging
from collections.abc import Callable, Sequence
from datetime import datetime

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.chunking import chunk_text, distribute
from app.config import Settings
from app.content import Format, Level, MasteryLevel, content_hash, parse_content
from app.content import content_key as build_content_key
from app.dedupe import find_matches
from app.embeddings import EmbeddingError, Embeddings
from app.llm import GeneratedQuestion, JsonLlm, LlmError, generate_chunk
from app.models import GenerationCandidate, GenerationJob, Source, Topic
from app.text import fold

Clock = Callable[[], datetime]
log = logging.getLogger(__name__)

MAX_JOB_QUESTIONS = 50


class GenerationError(RuntimeError):
    """Job không chạy được: tham số sai, nguồn/chủ đề biến mất hoặc LLM lỗi."""


class GenerationGroup(BaseModel):
    """Một dòng của bảng nhóm: sinh `count` câu `format` ở mức `mastery_level`."""

    format: Format
    mastery_level: MasteryLevel
    level: Level
    count: int = Field(ge=1, le=MAX_JOB_QUESTIONS)

    @property
    def triple(self) -> tuple[str, int, str]:
        return (self.format, self.mastery_level, self.level)


class JobParams(BaseModel):
    """Tham số job, dùng chung cho API và dịch vụ sinh nội dung."""

    groups: list[GenerationGroup] = Field(min_length=1)

    @model_validator(mode="after")
    def _groups_are_consistent(self) -> "JobParams":
        triples = [group.triple for group in self.groups]
        if len(set(triples)) != len(triples):
            raise ValueError("groups must not repeat (format, mastery_level, level)")
        if self.total > MAX_JOB_QUESTIONS:
            raise ValueError(f"total count must be at most {MAX_JOB_QUESTIONS}")
        return self

    @property
    def total(self) -> int:
        return sum(group.count for group in self.groups)


# Preset "bộ đầy đủ" của nút Paste & Generate (spec mục 9.1).
FULL_SET_PRESET: list[GenerationGroup] = [
    GenerationGroup(format="flashcard", mastery_level=1, level="easy", count=5),
    GenerationGroup(format="mcq", mastery_level=2, level="medium", count=5),
    GenerationGroup(format="short_answer", mastery_level=3, level="medium", count=3),
    GenerationGroup(format="scenario", mastery_level=4, level="hard", count=2),
]


def concept_key(title: str) -> str:
    """Khoá gom concept trùng giữa các chunk: sha256 của title đã `fold`."""
    return hashlib.sha256(fold(title).encode()).hexdigest()


def split_groups(
    groups: Sequence[GenerationGroup], chunks: int
) -> list[list[GenerationGroup]]:
    """Chia số câu của từng nhóm cho `chunks` chunk (floor + dư dồn cho chunk đầu).

    Nhóm có phần chia 0 ở một chunk thì bị bỏ khỏi chunk đó; thứ tự nhóm giữ nguyên.
    """
    plan: list[list[GenerationGroup]] = [[] for _ in range(chunks)]
    for group in groups:
        for index, share in enumerate(distribute(group.count, chunks)):
            if share:
                plan[index].append(group.model_copy(update={"count": share}))
    return plan


async def _stored_concepts(
    session: AsyncSession, job_id: int
) -> dict[str, tuple[str, str]]:
    """Title/summary đã lưu theo `concept_key`; job bị reclaim giữ nguyên bản đã có."""
    rows = await session.execute(
        select(
            GenerationCandidate.concept_key,
            GenerationCandidate.concept_title,
            GenerationCandidate.concept_summary,
        )
        .where(GenerationCandidate.job_id == job_id)
        .order_by(GenerationCandidate.id)
    )
    drafts: dict[str, tuple[str, str]] = {}
    for key, title, summary in rows:
        drafts.setdefault(key, (title, summary))
    return drafts


async def _insert_candidate(
    session: AsyncSession,
    *,
    job_id: int,
    draft: tuple[str, str],
    key: str,
    question: GeneratedQuestion,
) -> bool:
    """Chèn một candidate, bỏ qua nếu job đã có đúng nội dung đó.

    Trùng được xử lý ở tầng DB nên một job bị reclaim giữa đường chạy lại chunk
    đầu vẫn không nhân đôi candidate.
    """
    parsed = parse_content(question.format, question.content)
    statement = (
        pg_insert(GenerationCandidate)
        .values(
            job_id=job_id,
            format=question.format,
            mastery_level=question.mastery_level,
            level=question.level,
            concept_title=draft[0][:200],
            concept_summary=draft[1],
            concept_key=key,
            content=parsed.model_dump(),
            content_key=build_content_key(question.format, parsed),
            content_hash=content_hash(question.format, parsed),
        )
        .on_conflict_do_nothing(index_elements=["job_id", "content_hash"])
        .returning(GenerationCandidate.id)
    )
    return (await session.execute(statement)).scalar_one_or_none() is not None


async def annotate_candidates(
    session: AsyncSession,
    job: GenerationJob,
    *,
    embedder: Embeddings | None,
    settings: Settings,
) -> None:
    """Gắn embedding và điểm trùng cho mọi candidate còn `pending` của job."""
    candidates = list(
        (
            await session.execute(
                select(GenerationCandidate)
                .where(GenerationCandidate.job_id == job.id)
                .where(GenerationCandidate.status == "pending")
                .order_by(GenerationCandidate.id)
            )
        ).scalars()
    )
    if not candidates:
        return

    if embedder is not None:
        try:
            vectors = await embedder.embed([c.content_key for c in candidates])
            for candidate, vector in zip(candidates, vectors, strict=True):
                candidate.embedding = vector
        except EmbeddingError as exc:
            # Dedupe is advisory: a gateway failure must not throw away work
            # the admin can still review and save.
            log.warning("Bỏ qua so khớp ngữ nghĩa: %s", exc)

    for candidate in candidates:
        matches = await find_matches(
            session,
            format=candidate.format,
            topic_id=job.topic_id,
            key=candidate.content_key,
            content_hash_value=candidate.content_hash,
            embedding=candidate.embedding,
            settings=settings,
        )
        candidate.similar = [match.as_dict() for match in matches]
        candidate.similarity = matches[0].similarity if matches else None
        candidate.similarity_source = matches[0].source if matches else None
        candidate.blocking = any(match.blocking for match in matches)
    await session.commit()


async def run_job(
    session: AsyncSession,
    job: GenerationJob,
    *,
    llm: JsonLlm,
    embedder: Embeddings | None = None,
    settings: Settings | None = None,
    now: Clock,
    chunk_chars: int = 8000,
) -> dict[str, int]:
    """Chạy một job đã claim; trả về tiến độ cuối cùng.

    Mỗi chunk commit riêng cùng `result`/`heartbeat_at`. Không có câu hỏi nào được
    tạo ở đây: admin phải commit candidate qua API duyệt. Một chunk sai schema hai
    lần làm job thất bại, nhưng candidate của các chunk trước được giữ và gắn điểm trùng.
    """
    try:
        params = JobParams.model_validate(job.params)
    except ValueError as exc:
        raise GenerationError(f"Tham số job không hợp lệ: {exc}") from exc

    source = await session.get(Source, job.source_id)
    topic = await session.get(Topic, job.topic_id)
    if source is None or topic is None:
        raise GenerationError("Nguồn hoặc chủ đề của job không còn tồn tại")
    if not source.text.strip():
        raise GenerationError("Nguồn không có văn bản để sinh nội dung")

    chunks = chunk_text(source.text, chunk_chars)
    plan = split_groups(params.groups, len(chunks))
    drafts = await _stored_concepts(session, job.id)
    generated = 0
    duplicate_in_job = 0
    try:
        for chunk, groups in zip(chunks, plan, strict=True):
            if not groups:
                continue
            produced = await generate_chunk(
                llm, topic_name=topic.name, chunk=chunk, groups=groups
            )
            for entry in produced:
                key = concept_key(entry.title)
                draft = drafts.setdefault(key, (entry.title, entry.summary))
                for question in entry.questions:
                    if await _insert_candidate(
                        session, job_id=job.id, draft=draft, key=key, question=question
                    ):
                        generated += 1
                    else:
                        duplicate_in_job += 1
            job.result = {
                "generated": generated,
                "duplicate_in_job": duplicate_in_job,
                "chunks_failed": 0,
            }
            job.heartbeat_at = now()
            await session.commit()
    except LlmError as exc:
        # The failing call happens before this chunk inserts anything and every
        # earlier chunk is already committed, so there is nothing to roll back
        # (a rollback would also expire `job` and break the lazy load below).
        if settings is not None:
            await annotate_candidates(
                session, job, embedder=embedder, settings=settings
            )
        raise GenerationError(str(exc)) from exc

    if settings is not None:
        await annotate_candidates(session, job, embedder=embedder, settings=settings)
    job.result = {
        "generated": generated,
        "duplicate_in_job": duplicate_in_job,
        "chunks_failed": 0,
    }
    await session.commit()
    return dict(job.result)
