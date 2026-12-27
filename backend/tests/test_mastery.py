from datetime import UTC, datetime, timedelta

import pytest

from app.insights import (
    BLIND_SPOT_MIN_CONFIDENCE,
    INSIGHTS_WINDOW_DAYS,
    blind_spot_concept_ids,
)
from app.mastery import MASTERY_STREAK, concept_mastery, question_streaks
from tests.planner_seed import seed_attempt, seed_concept, seed_question

T0 = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def day(n: int) -> datetime:
    return T0 + timedelta(days=n)


async def _setup(app, make_user, make_topic, *, format="flashcard", mastery=1):
    user = await make_user("alice")
    topic = await make_topic("Toán")
    concept = await seed_concept(app, topic.id)
    question = await seed_question(
        app,
        topic_id=topic.id,
        concept_id=concept.id,
        format=format,
        mastery_level=mastery,
    )
    return user, topic, concept, question


async def _streak(app, user_id: int, question_id: int) -> int:
    async with app.state.sessionmaker() as s:
        result = await question_streaks(s, user_id=user_id, question_ids=[question_id])
    return result[question_id]


def test_the_streak_threshold_matches_the_spec():
    assert MASTERY_STREAK == 2


@pytest.mark.parametrize(
    ("outcomes", "expected"),
    [
        ([], 0),
        ([True], 1),
        ([True, True, True], 3),
        ([True, True, False], 0),
        ([False, True], 1),
        ([True, True, False, True, True], 2),
    ],
)
async def test_the_streak_is_the_latest_run_of_correct_attempts(
    app, make_user, make_topic, outcomes, expected
):
    user, _, _, question = await _setup(app, make_user, make_topic)
    for index, correct in enumerate(outcomes):
        await seed_attempt(
            app,
            user_id=user.id,
            question_id=question.id,
            correct=correct,
            at=day(index),
        )

    assert await _streak(app, user.id, question.id) == expected


@pytest.mark.parametrize(
    ("outcomes", "expected"),
    [
        ([True, True, None], 2),
        ([True, False, None, True, True], 2),
        ([None, None], 0),
    ],
)
async def test_pending_open_answers_do_not_break_a_streak(
    app, make_user, make_topic, outcomes, expected
):
    # None = an open answer whose grade the learner has not confirmed yet.
    user, _, _, question = await _setup(
        app, make_user, make_topic, format="short_answer", mastery=3
    )
    for index, correct in enumerate(outcomes):
        await seed_attempt(
            app,
            user_id=user.id,
            question_id=question.id,
            correct=bool(correct),
            graded=correct is not None,
            at=day(index),
        )

    assert await _streak(app, user.id, question.id) == expected


async def test_one_users_attempts_do_not_count_for_another(app, make_user, make_topic):
    alice, _, _, question = await _setup(app, make_user, make_topic)
    bob = await make_user("bob")
    for index in range(3):
        await seed_attempt(
            app, user_id=bob.id, question_id=question.id, correct=True, at=day(index)
        )

    assert await _streak(app, alice.id, question.id) == 0


async def test_concept_mastery_is_the_highest_level_with_a_streak_of_two(
    app, make_user, make_topic
):
    user = await make_user("alice")
    topic = await make_topic("Toán")
    concept = await seed_concept(app, topic.id)
    other = await seed_concept(app, topic.id)
    untouched = await seed_concept(app, topic.id)
    levels = {}
    for level, format in ((1, "flashcard"), (2, "mcq"), (3, "short_answer")):
        levels[level] = await seed_question(
            app,
            topic_id=topic.id,
            concept_id=concept.id,
            format=format,
            mastery_level=level,
        )
    lone = await seed_question(
        app, topic_id=topic.id, concept_id=other.id, mastery_level=2, format="mcq"
    )
    # Level 1: two right in a row. Level 2: right, right, then a miss.
    # Level 3: a single right answer. Mastery of the concept is therefore 1.
    for index, correct in enumerate((True, True)):
        await seed_attempt(
            app,
            user_id=user.id,
            question_id=levels[1].id,
            correct=correct,
            at=day(index),
        )
    for index, correct in enumerate((True, True, False)):
        await seed_attempt(
            app,
            user_id=user.id,
            question_id=levels[2].id,
            correct=correct,
            at=day(index),
        )
    await seed_attempt(
        app, user_id=user.id, question_id=levels[3].id, correct=True, at=day(0)
    )
    await seed_attempt(
        app, user_id=user.id, question_id=lone.id, correct=True, at=day(0)
    )

    async with app.state.sessionmaker() as s:
        result = await concept_mastery(
            s, user_id=user.id, concept_ids=[concept.id, other.id, untouched.id]
        )

    assert result == {concept.id: 1, other.id: 0, untouched.id: 0}


async def test_an_archived_question_still_counts_towards_mastery(
    app, make_user, make_topic
):
    user = await make_user("alice")
    topic = await make_topic("Toán")
    concept = await seed_concept(app, topic.id)
    archived = await seed_question(
        app,
        topic_id=topic.id,
        concept_id=concept.id,
        format="mcq",
        mastery_level=2,
        status="archived",
    )
    for index in range(2):
        await seed_attempt(
            app, user_id=user.id, question_id=archived.id, correct=True, at=day(index)
        )

    async with app.state.sessionmaker() as s:
        result = await concept_mastery(s, user_id=user.id, concept_ids=[concept.id])

    assert result == {concept.id: 2}


async def test_concept_mastery_of_no_concepts_is_empty(app, make_user):
    user = await make_user("alice")

    async with app.state.sessionmaker() as s:
        assert await concept_mastery(s, user_id=user.id, concept_ids=[]) == {}


async def _blind(app, user_id: int) -> set[int]:
    async with app.state.sessionmaker() as s:
        return await blind_spot_concept_ids(s, user_id=user_id, now=NOW)


def test_the_blind_spot_constants_are_the_ones_the_planner_relies_on():
    assert (INSIGHTS_WINDOW_DAYS, BLIND_SPOT_MIN_CONFIDENCE) == (30, 3)


async def test_a_blind_spot_concept_needs_a_confident_miss_inside_the_window(
    app, make_user, make_topic
):
    user = await make_user("alice")
    topic = await make_topic("Toán")
    confident_miss = await seed_concept(app, topic.id)
    guessed_miss = await seed_concept(app, topic.id)
    confident_hit = await seed_concept(app, topic.id)
    stale = await seed_concept(app, topic.id)
    for concept, confidence, correct, at in (
        (confident_miss, 3, False, NOW - timedelta(days=2)),
        (guessed_miss, 2, False, NOW - timedelta(days=2)),
        (confident_hit, 4, True, NOW - timedelta(days=2)),
        (stale, 4, False, NOW - timedelta(days=30, minutes=1)),
    ):
        question = await seed_question(app, topic_id=topic.id, concept_id=concept.id)
        await seed_attempt(
            app,
            user_id=user.id,
            question_id=question.id,
            correct=correct,
            confidence=confidence,
            at=at,
        )

    assert await _blind(app, user.id) == {confident_miss.id}


async def test_a_blind_spot_on_an_archived_question_is_not_actionable(
    app, make_user, make_topic
):
    user = await make_user("alice")
    topic = await make_topic("Toán")
    concept = await seed_concept(app, topic.id)
    archived = await seed_question(
        app, topic_id=topic.id, concept_id=concept.id, status="archived"
    )
    await seed_attempt(
        app,
        user_id=user.id,
        question_id=archived.id,
        correct=False,
        confidence=4,
        at=NOW - timedelta(days=1),
    )

    assert await _blind(app, user.id) == set()
