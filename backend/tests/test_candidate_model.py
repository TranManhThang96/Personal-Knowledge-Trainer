import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import GenerationCandidate
from tests.seed_pipeline import candidate_fields


async def test_candidate_is_unique_per_job(app, make_topic, make_source, make_job):
    topic = await make_topic("Tài chính")
    job = await make_job(source_id=(await make_source()).id, topic_id=topic.id)
    async with app.state.sessionmaker() as session:
        for _ in range(2):
            session.add(
                GenerationCandidate(
                    job_id=job.id, **candidate_fields(content_hash="same-hash")
                )
            )
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()


async def test_candidate_defaults_are_pending_and_not_blocking(
    app, make_topic, make_source, make_job
):
    topic = await make_topic("Toán")
    job = await make_job(source_id=(await make_source()).id, topic_id=topic.id)
    async with app.state.sessionmaker() as session:
        session.add(GenerationCandidate(job_id=job.id, **candidate_fields()))
        await session.commit()
        candidate = (await session.execute(select(GenerationCandidate))).scalar_one()
    assert candidate.status == "pending"
    assert candidate.blocking is False
    assert candidate.similar == []
    assert candidate.question_id is None


@pytest.mark.parametrize("mastery", [0, 5])
async def test_mastery_level_outside_one_to_four_is_rejected(
    app, make_topic, make_source, make_job, mastery
):
    topic = await make_topic("Toán")
    job = await make_job(source_id=(await make_source()).id, topic_id=topic.id)
    async with app.state.sessionmaker() as session:
        session.add(
            GenerationCandidate(
                job_id=job.id, **candidate_fields(mastery_level=mastery)
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()
