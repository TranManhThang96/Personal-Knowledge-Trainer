from app.planner import CROSS_CHECK_STREAK, PlanCandidate, pick_cross_check


def unseen(
    qid: int, concept: int, mastery: int, format: str = "flashcard"
) -> PlanCandidate:
    return PlanCandidate(
        question_id=qid,
        concept_id=concept,
        topic_id=1,
        format=format,
        mastery_level=mastery,
        reason="next_level",
    )


def picked(cards, mastery):
    return {c.concept_id: c.question_id for c in pick_cross_check(cards, mastery)}


def test_the_streak_is_the_same_threshold_as_mastery():
    assert CROSS_CHECK_STREAK == 2


def test_a_concept_without_a_mastered_level_has_no_cross_check():
    cards = [unseen(1, 10, 2)]

    assert pick_cross_check(cards, {10: 0}) == []


def test_the_nearest_higher_unseen_level_is_chosen():
    cards = [unseen(1, 10, 4, "scenario"), unseen(2, 10, 2, "mcq"), unseen(3, 10, 3)]

    result = pick_cross_check(cards, {10: 1})

    assert [(c.question_id, c.reason) for c in result] == [(2, "cross_check")]


def test_unseen_cards_at_or_below_the_mastered_level_do_not_qualify():
    cards = [unseen(1, 10, 1), unseen(2, 10, 2, "mcq")]

    assert pick_cross_check(cards, {10: 2}) == []


def test_same_level_ties_follow_the_format_order_and_concepts_are_independent():
    cards = [
        unseen(1, 10, 2, "true_false"),
        unseen(2, 10, 2, "mcq"),
        unseen(3, 11, 3, "short_answer"),
    ]

    assert picked(cards, {10: 1, 11: 2}) == {10: 2, 11: 3}
