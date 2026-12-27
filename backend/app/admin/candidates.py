"""Duyệt candidate: sửa, bỏ và commit thành concept + question."""

from datetime import datetime
from typing import Any, Literal, Self

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import require_admin
from app.clock import utcnow
from app.config import Settings
from app.content import (
    Format,
    Level,
    MasteryLevel,
    content_hash,
    parse_content,
)
from app.content import content_key as build_content_key
from app.db import get_db
from app.dedupe import find_matches
from app.embeddings import EmbeddingError
from app.models import Concept, GenerationCandidate, GenerationJob, Question

router = APIRouter(
    prefix="/api/admin/jobs", tags=["admin"], dependencies=[Depends(require_admin)]
)

CandidateStatus = Literal["pending", "saved", "discarded"]


class SimilarOut(BaseModel):
    question_id: int
    topic_id: int
    topic_name: str
    level: str
    format: str
    title: str
    status: str
    similarity: float
    source: str
    same_topic: bool
    blocking: bool


class CandidateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    job_id: int
    format: str
    mastery_level: int
    level: str
    concept_title: str
    concept_summary: str
    concept_key: str
    content: dict[str, Any]
    content_hash: str
    status: str
    similar: list[SimilarOut]
    similarity: float | None
    blocking: bool
    question_id: int | None


class CandidatePatch(BaseModel):
    level: Level | None = None
    mastery_level: MasteryLevel | None = None
    content: dict[str, Any] | None = None


class ConceptRef(BaseModel):
    """Concept có sẵn (`id`) hoặc concept mới (`title` + `summary`)."""

    id: int | None = None
    title: str | None = Field(default=None, max_length=200)
    summary: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def _exactly_one_of_id_or_title(self) -> Self:
        if self.title is not None:
            self.title = self.title.strip()
        if (self.id is None) == (not self.title):
            raise ValueError("concept needs exactly one of id or a non-empty title")
        return self


class CommitQuestion(BaseModel):
    candidate_id: int
    include: bool = True
    format: Format | None = None
    mastery_level: MasteryLevel | None = None
    level: Level | None = None
    content: dict[str, Any] | None = None
    force: bool = False


class CommitConcept(BaseModel):
    concept: ConceptRef
    questions: list[CommitQuestion]


class CommitIn(BaseModel):
    publish: bool = False
    concepts: list[CommitConcept] = Field(min_length=1)


class SkippedOut(BaseModel):
    candidate_id: int
    reason: str
    question_id: int | None = None


class CommittedQuestionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    topic_id: int
    concept_id: int
    format: str
    mastery_level: int
    level: str
    content: dict[str, Any]
    status: str
    content_hash: str
    source_id: int | None
    created_at: datetime
    updated_at: datetime


class CommitOut(BaseModel):
    saved: int
    skipped: list[SkippedOut]
    questions: list[CommittedQuestionOut]
    concepts_created: int


def _validated(fmt: str, raw: dict[str, Any]) -> Any:
    try:
        return parse_content(fmt, raw)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Invalid content",
                "errors": [
                    {"loc": list(error["loc"]), "msg": error["msg"]}
                    for error in exc.errors()
                ],
            },
        ) from exc


async def _get_job(db: AsyncSession, job_id: int) -> GenerationJob:
    job = await db.get(GenerationJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


async def _embedding_or_none(request: Request, texts: list[str]) -> list[float] | None:
    embedder = getattr(request.app.state, "embedder", None)
    if embedder is None or not texts:
        return None
    try:
        return (await embedder.embed(texts))[0]
    except EmbeddingError:
        return None


async def _annotate(
    db: AsyncSession,
    candidate: GenerationCandidate,
    *,
    job: GenerationJob,
    settings: Settings,
) -> None:
    matches = await find_matches(
        db,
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


@router.get("/{job_id}/candidates", response_model=list[CandidateOut])
async def list_candidates(
    job_id: int,
    status: CandidateStatus | None = None,
    db: AsyncSession = Depends(get_db),
) -> list[GenerationCandidate]:
    await _get_job(db, job_id)
    statement = (
        select(GenerationCandidate)
        .where(GenerationCandidate.job_id == job_id)
        .order_by(GenerationCandidate.id)
    )
    if status is None:
        statement = statement.where(GenerationCandidate.status != "discarded")
    else:
        statement = statement.where(GenerationCandidate.status == status)
    return list((await db.execute(statement)).scalars())


@router.patch("/{job_id}/candidates/{candidate_id}", response_model=CandidateOut)
async def patch_candidate(
    job_id: int,
    candidate_id: int,
    body: CandidatePatch,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> GenerationCandidate:
    job = await _get_job(db, job_id)
    candidate = await db.get(GenerationCandidate, candidate_id)
    if candidate is None or candidate.job_id != job_id:
        raise HTTPException(status_code=404, detail="Candidate not found")
    if candidate.status != "pending":
        raise HTTPException(status_code=409, detail="Candidate already reviewed")

    if body.level is not None:
        candidate.level = body.level
    if body.mastery_level is not None:
        candidate.mastery_level = body.mastery_level
    if body.content is not None:
        parsed = _validated(candidate.format, body.content)
        candidate.content = parsed.model_dump()
        candidate.content_key = build_content_key(candidate.format, parsed)
        candidate.content_hash = content_hash(candidate.format, parsed)
        candidate.embedding = await _embedding_or_none(request, [candidate.content_key])
    await _annotate(db, candidate, job=job, settings=request.app.state.settings)
    await db.commit()
    await db.refresh(candidate)
    return candidate


@router.delete("/{job_id}/candidates/{candidate_id}", status_code=204)
async def discard_candidate(
    job_id: int, candidate_id: int, db: AsyncSession = Depends(get_db)
) -> Response:
    await _get_job(db, job_id)
    candidate = await db.get(GenerationCandidate, candidate_id)
    if candidate is None or candidate.job_id != job_id:
        raise HTTPException(status_code=404, detail="Candidate not found")
    if candidate.status == "saved":
        raise HTTPException(status_code=409, detail="Candidate already saved")
    candidate.status = "discarded"
    await db.commit()
    return Response(status_code=204)


async def _existing_concepts(
    db: AsyncSession, body: CommitIn, job: GenerationJob
) -> dict[int, Concept]:
    """Mọi concept có sẵn được nhắc tới phải tồn tại và thuộc topic của job."""
    found: dict[int, Concept] = {}
    for group in body.concepts:
        concept_id = group.concept.id
        if concept_id is None or concept_id in found:
            continue
        concept = await db.get(Concept, concept_id)
        if concept is None or concept.topic_id != job.topic_id:
            raise HTTPException(
                status_code=422,
                detail=f"Concept {concept_id} không thuộc chủ đề của job",
            )
        found[concept_id] = concept
    return found


@router.post("/{job_id}/commit", response_model=CommitOut)
async def commit(
    job_id: int,
    body: CommitIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> CommitOut:
    job = await _get_job(db, job_id)
    if job.status != "succeeded":
        raise HTTPException(status_code=409, detail="Job has not finished generating")
    settings: Settings = request.app.state.settings

    candidates = {
        candidate.id: candidate
        for candidate in (
            await db.execute(
                select(GenerationCandidate).where(GenerationCandidate.job_id == job_id)
            )
        ).scalars()
    }
    existing = await _existing_concepts(db, body, job)
    saved = 0
    concepts_created = 0
    skipped: list[SkippedOut] = []
    created: list[Question] = []

    for group in body.concepts:
        concept = existing.get(group.concept.id) if group.concept.id else None
        new_concept = False
        saved_here = 0

        for entry in group.questions:
            candidate = candidates.get(entry.candidate_id)
            if candidate is None:
                skipped.append(
                    SkippedOut(candidate_id=entry.candidate_id, reason="missing")
                )
                continue
            if not entry.include:
                if candidate.status == "pending":
                    candidate.status = "discarded"
                continue
            if candidate.status == "saved":
                continue

            fmt = entry.format or candidate.format
            parsed = _validated(fmt, entry.content or candidate.content)
            key = build_content_key(fmt, parsed)
            digest = content_hash(fmt, parsed)
            vector = candidate.embedding
            if entry.content is not None or fmt != candidate.format:
                vector = await _embedding_or_none(request, [key])

            matches = await find_matches(
                db,
                format=fmt,
                topic_id=job.topic_id,
                key=key,
                content_hash_value=digest,
                embedding=vector,
                settings=settings,
            )
            blocking = [match for match in matches if match.blocking]
            if blocking:
                candidate.status = "discarded"
                skipped.append(
                    SkippedOut(
                        candidate_id=candidate.id,
                        reason="duplicate",
                        question_id=blocking[0].question_id,
                    )
                )
                continue
            batch_ids = {question.id for question in created}
            warnings = [
                match
                for match in matches
                if not match.blocking and match.question_id not in batch_ids
            ]
            if warnings and not entry.force:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "message": "Similar questions found",
                        "candidate_id": candidate.id,
                        "matches": [match.as_dict() for match in warnings],
                    },
                )

            if concept is None:
                # Created on the first question that is really inserted, so a
                # group whose questions are all duplicates leaves no empty concept.
                concept = Concept(
                    topic_id=job.topic_id,
                    title=group.concept.title or "",
                    summary=group.concept.summary,
                )
                db.add(concept)
                await db.flush()
                new_concept = True

            statement = (
                pg_insert(Question)
                .values(
                    topic_id=job.topic_id,
                    concept_id=concept.id,
                    mastery_level=entry.mastery_level or candidate.mastery_level,
                    format=fmt,
                    level=entry.level or candidate.level,
                    content=parsed.model_dump(),
                    status="published" if body.publish else "draft",
                    source_id=job.source_id,
                    content_hash=digest,
                    content_key=key,
                    embedding=vector,
                )
                .on_conflict_do_nothing(index_elements=["topic_id", "content_hash"])
                .returning(Question)
            )
            question = (await db.execute(statement)).scalar_one_or_none()
            if question is None:
                candidate.status = "discarded"
                skipped.append(
                    SkippedOut(candidate_id=candidate.id, reason="duplicate")
                )
                continue
            candidate.status = "saved"
            candidate.question_id = question.id
            saved += 1
            saved_here += 1
            created.append(question)

        if new_concept and concept is not None:
            if saved_here == 0:
                # Lost every insert to a concurrent commit: no empty concept.
                await db.delete(concept)
            else:
                concepts_created += 1

    job.reviewed_at = job.reviewed_at or utcnow()
    await db.commit()
    for question in created:
        await db.refresh(question)
    return CommitOut(
        saved=saved,
        skipped=skipped,
        questions=[CommittedQuestionOut.model_validate(q) for q in created],
        concepts_created=concepts_created,
    )
