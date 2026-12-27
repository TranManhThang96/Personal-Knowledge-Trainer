from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import User
from tests.planner_seed import seed_attempt, seed_concept, seed_question


async def _user_id(app) -> int:
    async with app.state.sessionmaker() as s:
        return (
            await s.execute(select(User.id).where(User.username == "reader"))
        ).scalar_one()


async def _concepts(client, topic_id: int) -> list[dict]:
    body = (await client.get("/api/insights/knowledge")).json()
    [topic] = [t for t in body["topics"] if t["topic_id"] == topic_id]
    return topic["concepts"]


async def test_concepts_carry_mastery_and_blind_spot_flags_weakest_first(
    user_client, app, make_topic
):
    user_id = await _user_id(app)
    topic = await make_topic("Toán")
    now = datetime.now(UTC)
    solid = await seed_concept(app, topic.id, "Lãi kép")
    shaky = await seed_concept(app, topic.id, "Lạm phát")
    untouched = await seed_concept(app, topic.id, "Alpha")
    q_solid = await seed_question(app, topic_id=topic.id, concept_id=solid.id)
    q_shaky = await seed_question(
        app, topic_id=topic.id, concept_id=shaky.id, format="mcq", mastery_level=2
    )
    await seed_question(app, topic_id=topic.id, concept_id=untouched.id)
    for days in (2, 1):
        await seed_attempt(
            app,
            user_id=user_id,
            question_id=q_solid.id,
            correct=True,
            at=now - timedelta(days=days),
        )
    await seed_attempt(
        app,
        user_id=user_id,
        question_id=q_shaky.id,
        correct=False,
        confidence=4,
        at=now - timedelta(days=1),
    )

    concepts = await _concepts(user_client, topic.id)

    # Blind spot first, then weakest mastery, then title.
    assert [(c["title"], c["mastery"], c["has_blind_spot"]) for c in concepts] == [
        ("Lạm phát", 0, True),
        ("Alpha", 0, False),
        ("Lãi kép", 1, False),
    ]
    assert concepts[0]["concept_id"] == shaky.id


async def test_a_concept_with_only_unpublished_questions_is_not_listed(
    user_client, app, make_topic
):
    topic = await make_topic("Toán")
    live = await seed_concept(app, topic.id, "Có câu đã xuất bản")
    draft_only = await seed_concept(app, topic.id, "Chỉ có nháp")
    archived_only = await seed_concept(app, topic.id, "Chỉ còn câu lưu trữ")
    await seed_question(app, topic_id=topic.id, concept_id=live.id)
    await seed_question(
        app, topic_id=topic.id, concept_id=draft_only.id, status="draft"
    )
    await seed_question(
        app, topic_id=topic.id, concept_id=archived_only.id, status="archived"
    )

    concepts = await _concepts(user_client, topic.id)

    assert [c["title"] for c in concepts] == ["Có câu đã xuất bản"]


async def test_another_users_progress_does_not_leak_into_the_list(
    user_client, app, make_user, make_topic
):
    other = await make_user("bob", "correct-horse")
    topic = await make_topic("Toán")
    concept = await seed_concept(app, topic.id, "Chung")
    question = await seed_question(app, topic_id=topic.id, concept_id=concept.id)
    now = datetime.now(UTC)
    for days in (2, 1):
        await seed_attempt(
            app,
            user_id=other.id,
            question_id=question.id,
            correct=True,
            at=now - timedelta(days=days),
        )
    await seed_attempt(
        app,
        user_id=other.id,
        question_id=question.id,
        correct=False,
        confidence=4,
        at=now,
    )

    [row] = await _concepts(user_client, topic.id)

    assert (row["mastery"], row["has_blind_spot"]) == (0, False)


async def test_a_blind_spot_older_than_the_window_is_not_flagged(
    user_client, app, make_topic
):
    user_id = await _user_id(app)
    topic = await make_topic("Toán")
    concept = await seed_concept(app, topic.id, "Cũ")
    question = await seed_question(app, topic_id=topic.id, concept_id=concept.id)
    await seed_attempt(
        app,
        user_id=user_id,
        question_id=question.id,
        correct=False,
        confidence=4,
        at=datetime.now(UTC) - timedelta(days=31),
    )

    [row] = await _concepts(user_client, topic.id)

    assert row["has_blind_spot"] is False
