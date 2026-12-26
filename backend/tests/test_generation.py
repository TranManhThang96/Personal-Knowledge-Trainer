import pytest
from sqlalchemy import select

from app.clock import utcnow
from app.generation import GenerationError, run_job
from app.models import GenerationCandidate, GenerationJob, Question
from tests.fake_embeddings import FakeEmbeddings
from tests.fake_llm import FakeLlm, concept, concepts, flashcard_q, mcq_q
from tests.seed_pipeline import seed_question

FLASHCARDS = {
    "groups": [{"format": "flashcard", "mastery_level": 1, "level": "easy", "count": 2}]
}
MIXED = {
    "groups": [
        {"format": "flashcard", "mastery_level": 1, "level": "easy", "count": 2},
        {"format": "mcq", "mastery_level": 2, "level": "medium", "count": 1},
    ]
}


async def _run(app, job_id, llm, *, embedder=None, chunk_chars: int = 8000):
    async with app.state.sessionmaker() as session:
        job = await session.get(GenerationJob, job_id)
        return await run_job(
            session,
            job,
            llm=llm,
            embedder=embedder,
            settings=app.state.settings,
            now=utcnow,
            chunk_chars=chunk_chars,
        )


async def _candidates(app):
    async with app.state.sessionmaker() as session:
        return list(
            (
                await session.execute(
                    select(GenerationCandidate).order_by(GenerationCandidate.id)
                )
            ).scalars()
        )


async def _questions(app):
    async with app.state.sessionmaker() as session:
        return list((await session.execute(select(Question))).scalars())


async def _job(make_topic, make_source, make_job, params, *, text=None):
    topic = await make_topic("Tài chính")
    source = await (make_source(text=text) if text else make_source())
    return await make_job(source_id=source.id, topic_id=topic.id, params=params), topic


async def test_mixed_job_writes_one_candidate_per_question_not_questions(
    app, make_topic, make_source, make_job
):
    job, _ = await _job(make_topic, make_source, make_job, MIXED)
    llm = FakeLlm(
        [
            concepts(
                concept(
                    "Lãi kép",
                    flashcard_q("Lãi kép là gì?"),
                    mcq_q("Lãi kép tính trên gì?"),
                    summary="Lãi trên lãi.",
                ),
                concept("Lạm phát", flashcard_q("Lạm phát là gì?")),
            )
        ]
    )

    result = await _run(app, job.id, llm)

    assert result == {"generated": 3, "duplicate_in_job": 0, "chunks_failed": 0}
    rows = await _candidates(app)
    assert [(c.format, c.mastery_level, c.level) for c in rows] == [
        ("flashcard", 1, "easy"),
        ("mcq", 2, "medium"),
        ("flashcard", 1, "easy"),
    ]
    assert [c.concept_title for c in rows] == ["Lãi kép", "Lãi kép", "Lạm phát"]
    assert rows[0].concept_key == rows[1].concept_key != rows[2].concept_key
    assert rows[0].concept_summary == "Lãi trên lãi."
    assert {c.status for c in rows} == {"pending"}
    assert await _questions(app) == []


async def test_rerunning_the_same_job_does_not_duplicate_candidates(
    app, make_topic, make_source, make_job
):
    job, _ = await _job(make_topic, make_source, make_job, FLASHCARDS)
    answer = concepts(
        concept(
            "Lãi kép", flashcard_q("Lãi kép là gì?"), flashcard_q("Cổ phiếu là gì?")
        )
    )

    first = await _run(app, job.id, FakeLlm([answer]))
    second = await _run(app, job.id, FakeLlm([answer]))

    assert first["generated"] == 2
    assert second == {"generated": 0, "duplicate_in_job": 2, "chunks_failed": 0}
    assert len(await _candidates(app)) == 2


async def test_existing_questions_make_blocking_candidates_per_format(
    app, make_topic, make_source, make_job
):
    job, topic = await _job(make_topic, make_source, make_job, MIXED)
    await seed_question(
        app,
        topic_id=topic.id,
        format="flashcard",
        content={"front": "Lãi kép là gì?", "back": "cũ"},
    )
    await seed_question(
        app,
        topic_id=topic.id,
        format="flashcard",
        content={"front": "Lạm phát là gì?", "back": "cũ"},
        status="archived",
    )
    # Same wording as the mcq candidate below, but a different format: no match.
    await seed_question(
        app,
        topic_id=topic.id,
        format="short_answer",
        content={
            "prompt": "Lãi kép tính trên gì?",
            "reference_answer": "x",
            "key_points": ["y"],
            "explanation": "",
        },
    )
    llm = FakeLlm(
        [
            concepts(
                concept(
                    "Tài chính",
                    flashcard_q("Lãi kép là gì?"),
                    flashcard_q("LẠM PHÁT  là gì?"),
                    mcq_q("Lãi kép tính trên gì?"),
                )
            )
        ]
    )

    await _run(app, job.id, llm)

    rows = await _candidates(app)
    assert [(c.format, c.blocking) for c in rows] == [
        ("flashcard", True),
        ("flashcard", True),
        ("mcq", False),
    ]
    assert len(await _questions(app)) == 3


async def test_group_counts_are_split_across_chunks(
    app, make_topic, make_source, make_job
):
    text = "\n\n".join(f"Đoạn {index} " + "x" * 40 for index in range(3))
    params = {
        "groups": [
            {"format": "flashcard", "mastery_level": 1, "level": "easy", "count": 5}
        ]
    }
    job, _ = await _job(make_topic, make_source, make_job, params, text=text)
    llm = FakeLlm(
        [
            concepts(
                concept(
                    f"Khái niệm {chunk}",
                    *(flashcard_q(f"câu {chunk}-{n}") for n in range(size)),
                )
            )
            for chunk, size in enumerate((2, 2, 1))
        ]
    )

    result = await _run(app, job.id, llm, chunk_chars=60)

    assert result["generated"] == 5
    asked = [call[1]["content"] for call in llm.calls]
    assert [("tối đa 2 câu" in text, "tối đa 1 câu" in text) for text in asked] == [
        (True, False),
        (True, False),
        (False, True),
    ]


async def test_a_concept_repeated_across_chunks_keeps_one_title_and_summary(
    app, make_topic, make_source, make_job
):
    text = "\n\n".join(f"Đoạn {index} " + "x" * 40 for index in range(2))
    params = {
        "groups": [
            {"format": "flashcard", "mastery_level": 1, "level": "easy", "count": 2}
        ]
    }
    job, _ = await _job(make_topic, make_source, make_job, params, text=text)
    llm = FakeLlm(
        [
            concepts(concept("Lãi kép", flashcard_q("a?"), summary="Tóm tắt A")),
            concepts(concept(" lãi  KÉP", flashcard_q("b?"), summary="Tóm tắt B")),
        ]
    )

    await _run(app, job.id, llm, chunk_chars=60)

    rows = await _candidates(app)
    assert len(rows) == 2
    assert {(c.concept_title, c.concept_summary) for c in rows} == {
        ("Lãi kép", "Tóm tắt A")
    }
    assert len({c.concept_key for c in rows}) == 1


async def test_a_rerun_keeps_the_title_already_stored_for_a_concept(
    app, make_topic, make_source, make_job
):
    job, _ = await _job(make_topic, make_source, make_job, FLASHCARDS)
    await _run(
        app,
        job.id,
        FakeLlm([concepts(concept("Lãi kép", flashcard_q("a?"), summary="Gốc"))]),
    )

    await _run(
        app,
        job.id,
        FakeLlm([concepts(concept("LÃI KÉP", flashcard_q("b?"), summary="Khác"))]),
    )

    rows = await _candidates(app)
    assert {(c.concept_title, c.concept_summary) for c in rows} == {("Lãi kép", "Gốc")}


async def test_candidates_get_embeddings_when_available(
    app, make_topic, make_source, make_job
):
    job, _ = await _job(make_topic, make_source, make_job, FLASHCARDS)
    embedder = FakeEmbeddings()

    await _run(
        app,
        job.id,
        FakeLlm([concepts(concept("Lãi kép", flashcard_q("Lãi kép là gì?")))]),
        embedder=embedder,
    )

    candidates = await _candidates(app)
    assert len(candidates[0].embedding) == 1536
    assert embedder.calls == [["lãi kép là gì?"]]


async def test_embedding_failure_keeps_the_job_usable(
    app, make_topic, make_source, make_job
):
    job, _ = await _job(make_topic, make_source, make_job, FLASHCARDS)

    result = await _run(
        app,
        job.id,
        FakeLlm([concepts(concept("Lãi kép", flashcard_q("Lãi kép là gì?")))]),
        embedder=FakeEmbeddings(fail=True),
    )

    assert result["generated"] == 1
    assert (await _candidates(app))[0].embedding is None


async def test_a_chunk_that_fails_twice_fails_the_job_and_keeps_earlier_candidates(
    app, make_topic, make_source, make_job
):
    text = "\n\n".join(f"Đoạn {index} " + "x" * 40 for index in range(2))
    job, topic = await _job(make_topic, make_source, make_job, FLASHCARDS, text=text)
    await seed_question(
        app,
        topic_id=topic.id,
        format="flashcard",
        content={"front": "a?", "back": "cũ"},
    )
    bad = {"concepts": []}
    llm = FakeLlm([concepts(concept("Lãi kép", flashcard_q("a?"))), bad, bad])

    with pytest.raises(GenerationError) as excinfo:
        await _run(app, job.id, llm, chunk_chars=60)

    assert "không trả về câu hỏi" in str(excinfo.value)
    assert len(llm.calls) == 3
    rows = await _candidates(app)
    assert len(rows) == 1
    # Dedupe was still annotated for the work that survived.
    assert rows[0].blocking is True


async def test_params_in_the_old_shape_fail_the_job_before_calling_the_llm(
    app, make_topic, make_source, make_job
):
    old = {"kind": "flashcard", "levels": [{"level": "easy", "count": 1}]}
    job, _ = await _job(make_topic, make_source, make_job, old)
    llm = FakeLlm([])

    with pytest.raises(GenerationError):
        await _run(app, job.id, llm)

    assert llm.calls == []
