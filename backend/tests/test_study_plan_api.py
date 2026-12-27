from datetime import UTC, datetime, timedelta

import pytest

from tests.conftest import login
from tests.planner_seed import (
    seed_attempt,
    seed_concept,
    seed_question,
    seed_state,
    set_limits,
)


async def _login(client, make_user, username="alice"):
    user = await make_user(username, "correct-horse")
    await login(client, username, "correct-horse")
    return user


async def _due(app, user, topic, count, *, format="flashcard", mastery=1, age_hours=0):
    """`count` published questions, one concept each, due oldest first.

    `age_hours` shifts the whole group into the past, so one group can be
    strictly older than another.
    """
    now = datetime.now(UTC)
    made = []
    for index in range(count):
        concept = await seed_concept(app, topic.id)
        question = await seed_question(
            app,
            topic_id=topic.id,
            concept_id=concept.id,
            format=format,
            mastery_level=mastery,
        )
        await seed_state(
            app,
            user_id=user.id,
            question_id=question.id,
            due_at=now - timedelta(hours=age_hours + count - index),
        )
        made.append(question)
    return made


async def _plan(client, **params) -> dict:
    resp = await client.get("/api/study/queue", params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _ids(plan: dict) -> list[int]:
    return [item["question_id"] for item in plan["items"]]


async def test_the_daily_budget_cuts_the_plan(client, make_user, make_topic, app):
    user = await _login(client, make_user)
    topic = await make_topic("Toán")
    await set_limits(app, user.id, daily_minutes=1)
    questions = await _due(app, user, topic, 4)

    plan = await _plan(client)

    # 4 flashcards x 20s = 80s; 60s of budget keeps the three oldest.
    assert (plan["budget_minutes"], plan["estimated_minutes"]) == (1, 1)
    assert plan["count"] == 3 == len(plan["items"])
    assert _ids(plan) == [q.id for q in questions[:3]]


async def test_busy_mode_uses_the_busy_budget(client, make_user, make_topic, app):
    user = await _login(client, make_user)
    topic = await make_topic("Toán")
    await set_limits(app, user.id, daily_minutes=15, busy_minutes=1)
    await _due(app, user, topic, 4, format="mcq", mastery=2)

    normal = await _plan(client)
    busy = await _plan(client, mode="busy")

    assert (normal["budget_minutes"], normal["count"]) == (15, 4)
    assert normal["estimated_minutes"] == 2
    assert (busy["budget_minutes"], busy["estimated_minutes"]) == (1, 1)
    assert busy["count"] == 2


async def test_a_backlog_over_the_budget_pauses_new_concepts(
    client, make_user, make_topic, app
):
    user = await _login(client, make_user)
    topic = await make_topic("Toán")
    await set_limits(app, user.id, daily_minutes=1)
    await _due(app, user, topic, 4)
    fresh = await seed_concept(app, topic.id)
    await seed_question(app, topic_id=topic.id, concept_id=fresh.id)

    plan = await _plan(client)

    assert plan["paused_new"] is True
    assert {item["reason"] for item in plan["items"]} == {"due"}


async def test_a_backlog_that_fits_lets_new_concepts_in(
    client, make_user, make_topic, app
):
    user = await _login(client, make_user)
    topic = await make_topic("Toán")
    await set_limits(app, user.id, daily_minutes=2)
    await _due(app, user, topic, 4)
    fresh = await seed_concept(app, topic.id)
    question = await seed_question(app, topic_id=topic.id, concept_id=fresh.id)

    plan = await _plan(client)

    assert plan["paused_new"] is False
    assert question.id in _ids(plan)
    [new] = [i for i in plan["items"] if i["reason"] == "new_concept"]
    assert (new["is_new"], new["due_at"]) == (True, None)


async def test_an_exam_attempt_today_uses_up_the_new_concept_quota(
    client, make_user, make_topic, app
):
    user = await _login(client, make_user)
    topic = await make_topic("Toán")
    await set_limits(app, user.id, daily_new_concepts=2)
    concepts = [await seed_concept(app, topic.id) for _ in range(3)]
    questions = [
        await seed_question(app, topic_id=topic.id, concept_id=c.id) for c in concepts
    ]
    now = datetime.now(UTC)
    # The first concept was met in an exam today: it is no longer new, and it
    # consumes one of the two slots. Submitting an exam also leaves a state.
    await seed_attempt(
        app,
        user_id=user.id,
        question_id=questions[0].id,
        correct=True,
        at=now,
        context="exam",
        confidence=None,
    )
    await seed_state(
        app,
        user_id=user.id,
        question_id=questions[0].id,
        due_at=now + timedelta(days=2),
    )

    plan = await _plan(client)

    assert [(i["concept_id"], i["reason"]) for i in plan["items"]] == [
        (concepts[1].id, "new_concept")
    ]
    stats = (await client.get("/api/stats")).json()
    assert stats["new_remaining"] == 1


async def test_a_concept_met_on_an_earlier_day_does_not_use_todays_quota(
    client, make_user, make_topic, app
):
    user = await _login(client, make_user)
    topic = await make_topic("Toán")
    await set_limits(app, user.id, daily_new_concepts=1)
    old = await seed_concept(app, topic.id)
    old_question = await seed_question(app, topic_id=topic.id, concept_id=old.id)
    fresh = await seed_concept(app, topic.id)
    fresh_question = await seed_question(app, topic_id=topic.id, concept_id=fresh.id)
    now = datetime.now(UTC)
    await seed_attempt(
        app,
        user_id=user.id,
        question_id=old_question.id,
        correct=True,
        at=now - timedelta(days=2),
    )
    await seed_state(
        app,
        user_id=user.id,
        question_id=old_question.id,
        due_at=now + timedelta(days=3),
    )

    plan = await _plan(client)

    assert _ids(plan) == [fresh_question.id]
    assert (await client.get("/api/stats")).json()["new_remaining"] == 1


async def test_cross_check_needs_two_correct_in_a_row(
    client, make_user, make_topic, app
):
    user = await _login(client, make_user)
    topic = await make_topic("Toán")
    concept = await seed_concept(app, topic.id)
    low = await seed_question(app, topic_id=topic.id, concept_id=concept.id)
    high = await seed_question(
        app, topic_id=topic.id, concept_id=concept.id, format="mcq", mastery_level=2
    )
    now = datetime.now(UTC)
    await seed_state(
        app, user_id=user.id, question_id=low.id, due_at=now + timedelta(days=1)
    )

    async def reason_of_high() -> str:
        plan = await _plan(client)
        [item] = plan["items"]
        assert item["question_id"] == high.id and item["is_new"] is True
        return item["reason"]

    await seed_attempt(
        app,
        user_id=user.id,
        question_id=low.id,
        correct=True,
        at=now - timedelta(days=3),
    )
    assert await reason_of_high() == "next_level"

    await seed_attempt(
        app,
        user_id=user.id,
        question_id=low.id,
        correct=True,
        at=now - timedelta(days=2),
    )
    assert await reason_of_high() == "cross_check"

    # A later miss breaks the run: the higher level goes back to being a
    # plain "next level" card.
    await seed_attempt(
        app,
        user_id=user.id,
        question_id=low.id,
        correct=False,
        at=now - timedelta(days=1),
    )
    assert await reason_of_high() == "next_level"


async def test_a_card_overdue_for_weeks_is_planned_once_and_costs_one_slot(
    client, make_user, make_topic, app
):
    user = await _login(client, make_user)
    topic = await make_topic("Toán")
    await set_limits(app, user.id, daily_minutes=1)
    now = datetime.now(UTC)
    made = []
    for days in (40, 20, 1):
        concept = await seed_concept(app, topic.id)
        question = await seed_question(app, topic_id=topic.id, concept_id=concept.id)
        await seed_state(
            app,
            user_id=user.id,
            question_id=question.id,
            due_at=now - timedelta(days=days),
        )
        made.append(question)

    plan = await _plan(client)

    # No catch-up: three cards cost 60s whatever their age, and each appears once.
    assert _ids(plan) == [q.id for q in made]
    assert (plan["estimated_minutes"], plan["paused_new"]) == (1, False)


async def test_due_cards_of_a_blind_spot_concept_come_first(
    client, make_user, make_topic, app
):
    user = await _login(client, make_user)
    topic = await make_topic("Toán")
    older, newer = await _due(app, user, topic, 2)
    await seed_attempt(
        app,
        user_id=user.id,
        question_id=newer.id,
        correct=False,
        confidence=4,
        at=datetime.now(UTC) - timedelta(days=1),
    )

    plan = await _plan(client)

    assert _ids(plan) == [newer.id, older.id]


async def test_the_plan_alternates_topics_when_it_can(
    client, make_user, make_topic, app
):
    user = await _login(client, make_user)
    math = await make_topic("Toán")
    english = await make_topic("Anh")
    # Both math cards are older than both english cards, so priority order alone
    # would give math, math, english, english.
    await _due(app, user, math, 2, age_hours=10)
    await _due(app, user, english, 2)

    plan = await _plan(client)

    topics = [item["topic_id"] for item in plan["items"]]
    assert topics == [math.id, english.id, math.id, english.id]


async def test_queue_items_never_carry_answers(client, make_user, make_topic, app):
    user = await _login(client, make_user)
    topic = await make_topic("Toán")
    await _due(app, user, topic, 1, format="mcq", mastery=2)
    await _due(app, user, topic, 1, format="short_answer", mastery=3)
    await _due(app, user, topic, 1, format="scenario", mastery=4)

    plan = await _plan(client)

    assert plan["count"] == 3
    for item in plan["items"]:
        assert set(item["content"]) <= {"prompt", "options", "situation"}
    assert "Đáp án mẫu" not in str(plan) and "Bốn" not in str(plan)


async def test_filters_and_limit_still_apply(client, make_user, make_topic, app):
    user = await _login(client, make_user)
    math = await make_topic("Toán")
    english = await make_topic("Anh")
    await _due(app, user, math, 3)
    [only] = await _due(app, user, english, 1)

    by_topic = await _plan(client, topic_id=english.id)
    limited = await _plan(client, limit=2)

    assert _ids(by_topic) == [only.id]
    assert limited["count"] == 2


@pytest.mark.parametrize("params", [{"mode": "weekend"}, {"limit": 0}])
async def test_invalid_parameters_are_rejected(client, make_user, params):
    await _login(client, make_user)

    assert (await client.get("/api/study/queue", params=params)).status_code == 422


async def test_the_queue_requires_login(client):
    assert (await client.get("/api/study/queue")).status_code == 401
