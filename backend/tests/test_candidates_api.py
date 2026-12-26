from sqlalchemy import func, select

from app.clock import utcnow
from app.models import Concept, GenerationCandidate, GenerationJob, Question
from tests.seed_pipeline import add_candidate, seed_question
from tests.test_migrations import load_migration

FLASHCARD = {"front": "Lãi kép là gì?", "back": "Lãi tính trên cả lãi cộng dồn."}
MCQ = {
    "prompt": "Lãi kép tính trên gì?",
    "options": ["gốc", "gốc và lãi"],
    "answer": "gốc và lãi",
    "explanation": "Cộng dồn.",
}
DEFAULT = [
    {"format": "flashcard", "content": FLASHCARD, "concept_summary": "Lãi trên lãi."},
    {"format": "mcq", "mastery_level": 2, "level": "medium", "content": MCQ},
]


async def _seed_job(
    app, make_topic, make_source, make_job, *, status="succeeded", candidates=None
):
    topic = await make_topic("Tài chính")
    job = await make_job(source_id=(await make_source()).id, topic_id=topic.id)
    async with app.state.sessionmaker() as session:
        stored = await session.get(GenerationJob, job.id)
        stored.status = status
        stored.finished_at = utcnow() if status == "succeeded" else None
        await session.commit()
    rows = [
        await add_candidate(app, job.id, **fields)
        for fields in (DEFAULT if candidates is None else candidates)
    ]
    return job, topic, rows


def _body(rows, *, concept=None, publish=False, **entry):
    if concept is None:
        concept = {"title": "Lãi kép", "summary": "Lãi trên lãi."}
    return {
        "publish": publish,
        "concepts": [
            {
                "concept": concept,
                "questions": [
                    {"candidate_id": row.id, "include": True, **entry} for row in rows
                ],
            }
        ],
    }


async def _count(app, model):
    async with app.state.sessionmaker() as session:
        return await session.scalar(select(func.count()).select_from(model))


async def _first(admin_client, job_id):
    response = await admin_client.get(f"/api/admin/jobs/{job_id}/candidates")
    assert response.status_code == 200
    return response.json()[0]


async def test_list_candidates_exposes_the_concept_draft(
    admin_client, app, make_topic, make_source, make_job
):
    job, _, _ = await _seed_job(app, make_topic, make_source, make_job)

    candidates = (await admin_client.get(f"/api/admin/jobs/{job.id}/candidates")).json()

    first = candidates[0]
    assert (first["format"], first["mastery_level"], first["level"]) == (
        "flashcard",
        1,
        "easy",
    )
    assert first["concept_title"] == "Lãi kép"
    assert first["concept_summary"] == "Lãi trên lãi."
    assert len(first["concept_key"]) == 64 and first["question_id"] is None
    assert candidates[0]["concept_key"] == candidates[1]["concept_key"]
    detail = (await admin_client.get(f"/api/admin/jobs/{job.id}")).json()
    assert detail["candidate_count"] == 2


async def test_listing_a_migrated_candidate_with_legacy_similar_rows(
    admin_client, app, make_topic, make_source, make_job
):
    migration = load_migration("0012_candidate_concepts")
    legacy = [
        {
            "item_id": 7,
            "topic_id": 1,
            "topic_name": "T",
            "level": "easy",
            "kind": "question",
            "title": "2 + 2 bằng mấy?",
            "status": "published",
            "similarity": 0.95,
            "source": "embedding",
            "same_topic": True,
            "blocking": False,
        }
    ]
    job, _, _ = await _seed_job(
        app,
        make_topic,
        make_source,
        make_job,
        candidates=[
            {
                "format": "mcq",
                "mastery_level": 2,
                "content": MCQ,
                "similar": migration._similar(legacy),
                "similarity": 0.95,
            }
        ],
    )

    response = await admin_client.get(f"/api/admin/jobs/{job.id}/candidates")

    assert response.status_code == 200
    similar = response.json()[0]["similar"][0]
    assert (similar["question_id"], similar["format"]) == (7, "mcq")


async def test_patch_rejects_invalid_content_and_mastery(
    admin_client, app, make_topic, make_source, make_job
):
    job, _, _ = await _seed_job(app, make_topic, make_source, make_job)
    first = await _first(admin_client, job.id)
    url = f"/api/admin/jobs/{job.id}/candidates/{first['id']}"

    assert (
        await admin_client.patch(url, json={"content": {"front": "", "back": "x"}})
    ).status_code == 422
    assert (await admin_client.patch(url, json={"mastery_level": 5})).status_code == 422


async def test_patch_recomputes_hash_and_keeps_the_format(
    admin_client, app, make_topic, make_source, make_job
):
    job, _, rows = await _seed_job(app, make_topic, make_source, make_job)
    before = await _first(admin_client, job.id)

    response = await admin_client.patch(
        f"/api/admin/jobs/{job.id}/candidates/{rows[0].id}",
        json={
            "content": {**FLASHCARD, "front": "Lãi kép nghĩa là gì?"},
            "level": "hard",
            "mastery_level": 2,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["content_hash"] != before["content_hash"]
    assert (body["format"], body["level"], body["mastery_level"]) == (
        "flashcard",
        "hard",
        2,
    )


async def test_delete_hides_the_candidate_from_the_default_list(
    admin_client, app, make_topic, make_source, make_job
):
    job, _, rows = await _seed_job(app, make_topic, make_source, make_job)

    response = await admin_client.delete(
        f"/api/admin/jobs/{job.id}/candidates/{rows[0].id}"
    )

    assert response.status_code == 204
    remaining = (await admin_client.get(f"/api/admin/jobs/{job.id}/candidates")).json()
    assert [c["id"] for c in remaining] == [rows[1].id]


async def test_commit_creates_one_concept_with_draft_questions(
    admin_client, app, make_topic, make_source, make_job
):
    job, topic, rows = await _seed_job(app, make_topic, make_source, make_job)

    response = await admin_client.post(
        f"/api/admin/jobs/{job.id}/commit", json=_body(rows)
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["saved"], body["concepts_created"], body["skipped"]) == (2, 1, [])
    async with app.state.sessionmaker() as session:
        concept = (await session.execute(select(Concept))).scalar_one()
        questions = list(
            (await session.execute(select(Question).order_by(Question.id))).scalars()
        )
        candidates = list(
            (
                await session.execute(
                    select(GenerationCandidate).order_by(GenerationCandidate.id)
                )
            ).scalars()
        )
    assert (concept.topic_id, concept.title, concept.summary) == (
        topic.id,
        "Lãi kép",
        "Lãi trên lãi.",
    )
    assert [(q.concept_id, q.format, q.mastery_level, q.status) for q in questions] == [
        (concept.id, "flashcard", 1, "draft"),
        (concept.id, "mcq", 2, "draft"),
    ]
    assert {q.source_id for q in questions} == {job.source_id}
    assert [(c.status, c.question_id) for c in candidates] == [
        ("saved", questions[0].id),
        ("saved", questions[1].id),
    ]
    assert [q["id"] for q in body["questions"]] == [q.id for q in questions]


async def test_commit_into_an_existing_concept_creates_no_new_one(
    admin_client, app, make_topic, make_source, make_job
):
    job, topic, rows = await _seed_job(app, make_topic, make_source, make_job)
    other = await seed_question(
        app,
        topic_id=topic.id,
        format="flashcard",
        content={"front": "Khác", "back": "x"},
    )

    response = await admin_client.post(
        f"/api/admin/jobs/{job.id}/commit",
        json=_body(rows, concept={"id": other.concept_id}),
    )

    assert response.status_code == 200
    assert response.json()["concepts_created"] == 0
    assert await _count(app, Concept) == 1
    async with app.state.sessionmaker() as session:
        in_concept = await session.scalar(
            select(func.count())
            .select_from(Question)
            .where(Question.concept_id == other.concept_id)
        )
    assert in_concept == 3


async def test_commit_rejects_a_concept_of_another_topic_and_saves_nothing(
    admin_client, app, make_topic, make_source, make_job
):
    job, _, rows = await _seed_job(app, make_topic, make_source, make_job)
    elsewhere = await make_topic("Đầu tư")
    foreign = await seed_question(
        app,
        topic_id=elsewhere.id,
        format="flashcard",
        content={"front": "Khác", "back": "x"},
    )

    response = await admin_client.post(
        f"/api/admin/jobs/{job.id}/commit",
        json=_body(rows, concept={"id": foreign.concept_id}),
    )
    missing = await admin_client.post(
        f"/api/admin/jobs/{job.id}/commit",
        json=_body(rows, concept={"id": 99999}),
    )

    assert response.status_code == 422 and missing.status_code == 422
    assert await _count(app, Question) == 1
    async with app.state.sessionmaker() as session:
        statuses = {
            c.status
            for c in (await session.execute(select(GenerationCandidate))).scalars()
        }
    assert statuses == {"pending"}


async def test_a_concept_needs_exactly_one_of_id_or_title(
    admin_client, app, make_topic, make_source, make_job
):
    job, _, rows = await _seed_job(app, make_topic, make_source, make_job)

    for concept in ({}, {"id": 1, "title": "x"}, {"title": "   "}):
        response = await admin_client.post(
            f"/api/admin/jobs/{job.id}/commit", json=_body(rows, concept=concept)
        )
        assert response.status_code == 422, concept


async def test_a_second_commit_is_idempotent_and_creates_no_empty_concept(
    admin_client, app, make_topic, make_source, make_job
):
    job, _, rows = await _seed_job(app, make_topic, make_source, make_job)
    payload = _body(rows)
    first = await admin_client.post(f"/api/admin/jobs/{job.id}/commit", json=payload)

    second = await admin_client.post(f"/api/admin/jobs/{job.id}/commit", json=payload)

    assert first.json()["saved"] == 2
    assert second.status_code == 200
    assert (
        second.json()["saved"],
        second.json()["concepts_created"],
        second.json()["skipped"],
    ) == (0, 0, [])
    assert await _count(app, Concept) == 1
    assert await _count(app, Question) == 2


async def test_a_new_concept_is_not_created_when_every_question_is_a_duplicate(
    admin_client, app, make_topic, make_source, make_job
):
    job, topic, rows = await _seed_job(
        app,
        make_topic,
        make_source,
        make_job,
        candidates=[{"format": "flashcard", "content": FLASHCARD}],
    )
    existing = await seed_question(
        app, topic_id=topic.id, format="flashcard", content=FLASHCARD
    )

    response = await admin_client.post(
        f"/api/admin/jobs/{job.id}/commit", json=_body(rows)
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["saved"], body["concepts_created"]) == (0, 0)
    assert body["skipped"] == [
        {"candidate_id": rows[0].id, "reason": "duplicate", "question_id": existing.id}
    ]
    assert await _count(app, Concept) == 1
    assert await _count(app, Question) == 1


async def test_publish_applies_only_to_the_questions_just_committed(
    admin_client, app, make_topic, make_source, make_job
):
    job, topic, rows = await _seed_job(app, make_topic, make_source, make_job)
    draft = await seed_question(
        app,
        topic_id=topic.id,
        format="flashcard",
        content={"front": "Nháp", "back": "x"},
        status="draft",
    )

    response = await admin_client.post(
        f"/api/admin/jobs/{job.id}/commit", json=_body(rows, publish=True)
    )

    assert {q["status"] for q in response.json()["questions"]} == {"published"}
    async with app.state.sessionmaker() as session:
        assert (await session.get(Question, draft.id)).status == "draft"


async def test_cross_topic_duplicate_needs_force(
    admin_client, app, make_topic, make_source, make_job
):
    job, _, rows = await _seed_job(
        app,
        make_topic,
        make_source,
        make_job,
        candidates=[{"format": "flashcard", "content": FLASHCARD}],
    )
    elsewhere = await make_topic("Đầu tư")
    await seed_question(
        app, topic_id=elsewhere.id, format="flashcard", content=FLASHCARD
    )

    blocked = await admin_client.post(
        f"/api/admin/jobs/{job.id}/commit", json=_body(rows)
    )
    forced = await admin_client.post(
        f"/api/admin/jobs/{job.id}/commit", json=_body(rows, force=True)
    )

    assert blocked.status_code == 422
    assert blocked.json()["detail"]["candidate_id"] == rows[0].id
    assert blocked.json()["detail"]["matches"][0]["same_topic"] is False
    assert (forced.status_code, forced.json()["saved"]) == (200, 1)


async def test_edits_in_the_commit_body_override_the_candidate(
    admin_client, app, make_topic, make_source, make_job
):
    job, _, rows = await _seed_job(
        app,
        make_topic,
        make_source,
        make_job,
        candidates=[{"format": "flashcard", "content": FLASHCARD}],
    )
    edited = {
        "prompt": "Giải thích lãi kép.",
        "reference_answer": "Lãi sinh lãi.",
        "key_points": ["gốc", "lãi"],
        "explanation": "",
    }

    response = await admin_client.post(
        f"/api/admin/jobs/{job.id}/commit",
        json=_body(
            rows, format="short_answer", mastery_level=3, level="hard", content=edited
        ),
    )

    assert response.status_code == 200
    question = response.json()["questions"][0]
    assert (question["format"], question["mastery_level"], question["level"]) == (
        "short_answer",
        3,
        "hard",
    )
    assert question["content"]["key_points"] == ["gốc", "lãi"]


async def test_one_invalid_question_rolls_back_the_whole_commit(
    admin_client, app, make_topic, make_source, make_job
):
    job, _, rows = await _seed_job(app, make_topic, make_source, make_job)
    payload = _body(rows)
    payload["concepts"][0]["questions"][1]["content"] = {**MCQ, "answer": "9"}

    response = await admin_client.post(f"/api/admin/jobs/{job.id}/commit", json=payload)

    assert response.status_code == 422
    assert await _count(app, Concept) == 0
    assert await _count(app, Question) == 0


async def test_excluded_candidates_are_discarded_and_unknown_ids_reported(
    admin_client, app, make_topic, make_source, make_job
):
    job, _, rows = await _seed_job(app, make_topic, make_source, make_job)
    payload = _body(rows[:1])
    payload["concepts"][0]["questions"] += [
        {"candidate_id": rows[1].id, "include": False},
        {"candidate_id": 99999, "include": True},
    ]

    response = await admin_client.post(f"/api/admin/jobs/{job.id}/commit", json=payload)

    body = response.json()
    assert body["saved"] == 1
    assert body["skipped"] == [
        {"candidate_id": 99999, "reason": "missing", "question_id": None}
    ]
    async with app.state.sessionmaker() as session:
        assert (
            await session.get(GenerationCandidate, rows[1].id)
        ).status == "discarded"


async def test_similar_questions_in_one_commit_do_not_require_force(
    admin_client, app, make_topic, make_source, make_job
):
    job, _, rows = await _seed_job(
        app,
        make_topic,
        make_source,
        make_job,
        candidates=[
            {
                "format": "flashcard",
                "content": {"front": "Thẻ E2E-my4m9q36-flashcard-0?", "back": "A"},
            },
            {
                "format": "flashcard",
                "content": {"front": "Thẻ E2E-my4m9q36-flashcard-2?", "back": "B"},
            },
        ],
    )

    response = await admin_client.post(
        f"/api/admin/jobs/{job.id}/commit", json=_body(rows)
    )

    assert response.status_code == 200
    assert response.json()["saved"] == 2
    assert response.json()["skipped"] == []


async def test_commit_requires_a_finished_job(
    admin_client, app, make_topic, make_source, make_job
):
    job, _, rows = await _seed_job(
        app, make_topic, make_source, make_job, status="running"
    )

    response = await admin_client.post(
        f"/api/admin/jobs/{job.id}/commit", json=_body(rows)
    )

    assert response.status_code == 409
    assert await _count(app, Question) == 0
