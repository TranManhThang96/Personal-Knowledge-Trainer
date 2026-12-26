import hashlib

import pytest
from pydantic import ValidationError

from app.generation import (
    FULL_SET_PRESET,
    GenerationGroup,
    JobParams,
    concept_key,
    split_groups,
)


def group(fmt="flashcard", mastery=1, level="easy", count=1) -> dict:
    return {"format": fmt, "mastery_level": mastery, "level": level, "count": count}


def test_full_set_preset_is_exactly_the_spec_table():
    assert [g.model_dump() for g in FULL_SET_PRESET] == [
        group("flashcard", 1, "easy", 5),
        group("mcq", 2, "medium", 5),
        group("short_answer", 3, "medium", 3),
        group("scenario", 4, "hard", 2),
    ]
    assert JobParams(groups=FULL_SET_PRESET).total == 15


@pytest.mark.parametrize(
    "bad",
    [
        [],
        [group(fmt="question")],
        [group(mastery=0)],
        [group(mastery=5)],
        [group(level="nope")],
        [group(count=0)],
        [group(count=51)],
        [group(count=30), group(fmt="mcq", mastery=2, count=21)],
        [group(count=1), group(count=2)],
    ],
)
def test_invalid_groups_are_rejected(bad):
    with pytest.raises(ValidationError):
        JobParams.model_validate({"groups": bad})


def test_same_format_with_a_different_level_is_allowed():
    params = JobParams.model_validate(
        {"groups": [group(level="easy", count=2), group(level="hard", count=3)]}
    )
    assert params.total == 5


def test_translated_legacy_params_are_valid():
    # The shape migration 0012 writes for a legacy `question` job.
    legacy = {
        "groups": [
            {"format": "mcq", "mastery_level": 2, "level": "easy", "count": 3},
            {"format": "mcq", "mastery_level": 2, "level": "hard", "count": 4},
        ]
    }
    assert JobParams.model_validate(legacy).total == 7


def test_concept_key_ignores_case_and_whitespace():
    assert concept_key("Lãi  KÉP ") == concept_key("lãi kép")
    assert concept_key("lãi kép") == hashlib.sha256("lãi kép".encode()).hexdigest()
    assert concept_key("lãi kép") != concept_key("lạm phát")


def _groups(*counts: int) -> list[GenerationGroup]:
    fmts = ["flashcard", "mcq", "short_answer", "scenario"]
    return [
        GenerationGroup(format=fmts[i], mastery_level=i + 1, level="easy", count=count)
        for i, count in enumerate(counts)
    ]


def test_five_over_three_chunks_is_two_two_one():
    plan = split_groups(_groups(5), 3)

    assert [[g.count for g in chunk] for chunk in plan] == [[2], [2], [1]]


def test_a_group_with_no_share_is_omitted_from_that_chunk():
    plan = split_groups(_groups(5, 2), 3)

    assert [[(g.format, g.count) for g in chunk] for chunk in plan] == [
        [("flashcard", 2), ("mcq", 1)],
        [("flashcard", 2), ("mcq", 1)],
        [("flashcard", 1)],
    ]


def test_splitting_never_loses_or_adds_questions():
    groups = _groups(5, 5, 3, 2)
    for chunks in range(1, 9):
        plan = split_groups(groups, chunks)
        assert len(plan) == chunks
        for index, original in enumerate(groups):
            total = sum(
                g.count for chunk in plan for g in chunk if g.triple == original.triple
            )
            assert total == original.count, (chunks, index)


def test_split_keeps_the_group_order_inside_every_chunk():
    plan = split_groups(_groups(4, 4, 4, 4), 2)

    for chunk in plan:
        assert [g.format for g in chunk] == [
            "flashcard",
            "mcq",
            "short_answer",
            "scenario",
        ]
