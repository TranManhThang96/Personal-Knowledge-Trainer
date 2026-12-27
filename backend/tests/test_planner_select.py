from datetime import UTC, datetime, timedelta

import pytest

from app.planner import (
    CROSS_CHECK_STREAK,
    ESTIMATE_SECONDS,
    FORMAT_ORDER,
    PlanCandidate,
    interleave,
    select_plan,
)

T0 = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)


def cand(
    qid: int,
    *,
    reason: str = "due",
    format: str = "flashcard",
    concept: int | None = None,
    topic: int = 1,
    mastery: int = 1,
    due_hours: int | None = 0,
    lapses: int = 0,
    blind: bool = False,
) -> PlanCandidate:
    return PlanCandidate(
        question_id=qid,
        concept_id=concept if concept is not None else qid,
        topic_id=topic,
        format=format,
        mastery_level=mastery,
        reason=reason,  # type: ignore[arg-type]
        due_at=None if due_hours is None else T0 + timedelta(hours=due_hours),
        lapses=lapses,
        blind_spot=blind,
    )


def plan(**kwargs):
    base = {
        "due": [],
        "cross_check": [],
        "next_level": [],
        "new_concepts": [],
        "budget_seconds": 900,
        "new_quota": 5,
    }
    base.update(kwargs)
    return select_plan(**base)


def ids(selection) -> list[int]:
    return [c.question_id for c in selection.cards]


def test_the_constants_match_the_spec():
    assert ESTIMATE_SECONDS == {
        "flashcard": 20,
        "vocab": 20,
        "mcq": 30,
        "true_false": 30,
        "short_answer": 90,
        "scenario": 180,
    }
    assert CROSS_CHECK_STREAK == 2
    assert FORMAT_ORDER == (
        "flashcard",
        "vocab",
        "mcq",
        "true_false",
        "short_answer",
        "scenario",
    )


def test_the_budget_cuts_the_list_when_the_next_card_would_not_fit():
    due = [cand(1), cand(2), cand(3)]

    selection = plan(due=due, budget_seconds=50)

    assert ids(selection) == [1, 2]
    assert selection.estimated_seconds == 40


def test_the_first_card_is_kept_when_it_alone_exceeds_the_budget():
    # A 3-minute scenario on a 1-minute busy day: an empty plan would tell the
    # learner there is nothing to do while a card is due.
    selection = plan(due=[cand(1, format="scenario")], budget_seconds=60)

    assert ids(selection) == [1]
    assert selection.estimated_seconds == 180


def test_the_second_card_is_not_forced_in_over_the_budget():
    due = [cand(1, format="scenario"), cand(2)]

    selection = plan(due=due, budget_seconds=60)

    assert ids(selection) == [1]


def test_selection_stops_at_the_first_card_that_does_not_fit_instead_of_skipping():
    # 90 fits in 115; the scenario (180) does not; the cheap flashcard behind it
    # would fit but must not jump the queue ahead of higher priority cards.
    due = [cand(1, format="short_answer"), cand(2, format="scenario"), cand(3)]

    selection = plan(due=due, budget_seconds=115)

    assert ids(selection) == [1]
    assert selection.estimated_seconds == 90


def test_a_card_that_exactly_fills_the_budget_fits():
    selection = plan(due=[cand(1), cand(2), cand(3)], budget_seconds=60)

    assert ids(selection) == [1, 2, 3]
    assert selection.estimated_seconds == 60


def test_nothing_to_study_gives_an_empty_unpaused_plan():
    selection = plan()

    assert (selection.cards, selection.estimated_seconds) == ([], 0)
    assert selection.paused_new is False


def test_a_backlog_over_the_budget_pauses_new_concepts():
    # 5 due x 20s = 100s > 60s. The whole backlog counts, not only what fits.
    due = [cand(i) for i in range(1, 6)]
    new = [cand(10, reason="new_concept", due_hours=None)]

    selection = plan(due=due, new_concepts=new, budget_seconds=60)

    assert selection.paused_new is True
    assert ids(selection) == [1, 2, 3]


def test_a_backlog_exactly_equal_to_the_budget_does_not_pause():
    due = [cand(1), cand(2), cand(3)]
    new = [cand(10, reason="new_concept", due_hours=None)]

    selection = plan(due=due, new_concepts=new, budget_seconds=60)

    assert selection.paused_new is False
    assert ids(selection) == [1, 2, 3]


def test_a_paused_plan_also_drops_new_concepts_when_budget_is_left():
    # The backlog is large but the plan has no due card that fits first: new
    # concepts must still be left out.
    due = [cand(1, format="scenario"), cand(2, format="scenario")]
    new = [cand(10, reason="new_concept", due_hours=None)]

    selection = plan(due=due, new_concepts=new, budget_seconds=200)

    assert selection.paused_new is True
    assert 10 not in ids(selection)


def test_new_concepts_follow_the_quota_in_concept_order():
    new = [
        cand(30, reason="new_concept", concept=3, due_hours=None),
        cand(10, reason="new_concept", concept=1, due_hours=None),
        cand(20, reason="new_concept", concept=2, due_hours=None),
    ]

    assert ids(plan(new_concepts=new, new_quota=2)) == [10, 20]
    assert ids(plan(new_concepts=new, new_quota=0)) == []


def test_a_negative_quota_adds_nothing():
    new = [cand(10, reason="new_concept", due_hours=None)]

    assert ids(plan(new_concepts=new, new_quota=-3)) == []


def test_due_cards_are_ordered_blind_spot_then_lapses_then_oldest_due():
    due = [
        cand(1, due_hours=1),
        cand(2, due_hours=5, lapses=3),
        cand(3, due_hours=9, blind=True),
        cand(4, due_hours=0, lapses=3),
        cand(5, due_hours=2, blind=True, lapses=1),
    ]

    # Blind spots first (more lapses first), then lapses, then oldest due.
    assert ids(plan(due=due)) == [5, 3, 4, 2, 1]


def test_groups_come_in_priority_order_due_cross_check_next_level_new():
    selection = plan(
        due=[cand(1)],
        cross_check=[cand(2, reason="cross_check", due_hours=None, mastery=3)],
        next_level=[cand(3, reason="next_level", due_hours=None, mastery=2)],
        new_concepts=[cand(4, reason="new_concept", due_hours=None)],
    )

    assert ids(selection) == [1, 2, 3, 4]


def test_next_level_cards_go_by_mastery_then_format_order():
    next_level = [
        cand(1, reason="next_level", due_hours=None, mastery=3, format="short_answer"),
        cand(2, reason="next_level", due_hours=None, mastery=2, format="true_false"),
        cand(3, reason="next_level", due_hours=None, mastery=2, format="mcq"),
        cand(4, reason="next_level", due_hours=None, mastery=1, format="vocab"),
        cand(5, reason="next_level", due_hours=None, mastery=1, format="flashcard"),
    ]

    assert ids(plan(next_level=next_level)) == [5, 4, 3, 2, 1]


def test_a_concept_gets_one_unseen_card_a_day_and_cross_check_wins():
    cross = [cand(1, reason="cross_check", due_hours=None, concept=7, mastery=3)]
    nxt = [
        cand(2, reason="next_level", due_hours=None, concept=7, mastery=2),
        cand(3, reason="next_level", due_hours=None, concept=8, mastery=2),
        cand(4, reason="next_level", due_hours=None, concept=8, mastery=3),
    ]

    selection = plan(cross_check=cross, next_level=nxt)

    assert ids(selection) == [1, 3]


def seq(*pairs: tuple[int, int, int]) -> list[PlanCandidate]:
    """(question_id, topic_id, concept_id)."""
    return [cand(q, topic=t, concept=c) for q, t, c in pairs]


def test_interleave_separates_cards_of_the_same_topic():
    cards = seq((1, 1, 1), (2, 1, 2), (3, 2, 3), (4, 2, 4))

    assert [c.question_id for c in interleave(cards)] == [1, 3, 2, 4]


def test_interleave_keeps_a_sequence_that_already_alternates():
    cards = seq((1, 1, 1), (2, 2, 2), (3, 1, 3), (4, 2, 4))

    assert [c.question_id for c in interleave(cards)] == [1, 2, 3, 4]


def test_interleave_keeps_priority_order_when_only_one_topic_exists():
    cards = seq((3, 1, 1), (1, 1, 2), (2, 1, 3))

    assert [c.question_id for c in interleave(cards)] == [3, 1, 2]


def test_interleave_never_places_two_cards_of_one_concept_side_by_side():
    # Same topic everywhere: only the concept can differ.
    cards = seq((1, 1, 1), (2, 1, 1), (3, 1, 2), (4, 1, 2))

    assert [c.question_id for c in interleave(cards)] == [1, 3, 2, 4]


def test_interleave_prefers_a_different_topic_over_a_different_concept():
    cards = seq((1, 1, 1), (2, 1, 2), (3, 2, 3))

    # After card 1 both 2 (other concept) and 3 (other topic) qualify; the
    # topic change wins, then 2 follows.
    assert [c.question_id for c in interleave(cards)] == [1, 3, 2]


def test_interleave_falls_back_to_priority_order_at_the_tail():
    cards = seq((1, 1, 1), (2, 1, 2), (3, 1, 3), (4, 2, 4))

    # 1, then 4 (only other topic), then the same-topic remainder in order.
    assert [c.question_id for c in interleave(cards)] == [1, 4, 2, 3]


def test_interleave_does_not_mutate_its_input_and_handles_empty():
    cards = seq((1, 1, 1), (2, 1, 2), (3, 2, 3))
    before = list(cards)

    interleave(cards)

    assert cards == before
    assert interleave([]) == []


@pytest.mark.parametrize("fmt", sorted(ESTIMATE_SECONDS))
def test_every_format_has_an_estimate(fmt):
    assert cand(1, format=fmt).estimate_seconds == ESTIMATE_SECONDS[fmt]
