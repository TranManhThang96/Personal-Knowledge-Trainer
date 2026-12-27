import json

import httpx
import pytest
from openai import AsyncOpenAI

from app.config import Settings
from app.generation import GenerationGroup
from app.llm import (
    LlmOutputError,
    OpenAiJsonLlm,
    build_messages,
    generate_chunk,
    validate_response,
)
from tests.fake_llm import (
    FakeLlm,
    concept,
    concepts,
    flashcard_q,
    mcq_q,
    short_answer_q,
)


def group(fmt: str, mastery: int, level: str, count: int) -> GenerationGroup:
    return GenerationGroup(format=fmt, mastery_level=mastery, level=level, count=count)


GROUPS = [group("flashcard", 1, "easy", 2), group("mcq", 2, "medium", 1)]
MESSAGES = [{"role": "user", "content": "x"}]


def test_a_concept_with_questions_in_several_formats_is_kept():
    data = concepts(
        concept(
            "Lãi kép",
            flashcard_q("Lãi kép là gì?"),
            mcq_q("Lãi kép tính trên gì?", answer="4"),
            summary="Lãi tính trên cả gốc và lãi cộng dồn.",
        )
    )

    result = validate_response(data, GROUPS)

    assert [c.title for c in result] == ["Lãi kép"]
    assert result[0].summary == "Lãi tính trên cả gốc và lãi cộng dồn."
    assert [q.format for q in result[0].questions] == ["flashcard", "mcq"]
    assert result[0].questions[0].content == {
        "front": "Lãi kép là gì?",
        "back": "nghĩa",
    }


def test_questions_beyond_the_group_count_are_dropped():
    data = concepts(concept("Lãi kép", *(flashcard_q(f"câu {i}") for i in range(5))))

    result = validate_response(data, GROUPS)

    assert [q.content["front"] for q in result[0].questions] == ["câu 0", "câu 1"]


def test_a_concept_left_without_questions_after_dropping_is_omitted():
    data = concepts(
        concept("A", flashcard_q("a1"), flashcard_q("a2")),
        concept("B", flashcard_q("b1")),
    )

    assert [c.title for c in validate_response(data, GROUPS)] == ["A"]


@pytest.mark.parametrize(
    "question",
    [
        flashcard_q("a", mastery=3),
        flashcard_q("a", level="hard"),
        short_answer_q("Vì sao?"),
    ],
    ids=["wrong mastery", "wrong level", "format not requested"],
)
def test_a_triple_that_was_not_requested_is_an_error(question):
    with pytest.raises(LlmOutputError) as excinfo:
        validate_response(concepts(concept("A", question)), GROUPS)

    assert "concepts[0].questions[0]" in str(excinfo.value)


def test_content_failing_the_schema_is_an_error():
    bad = flashcard_q("a")
    bad["content"]["front"] = ""

    with pytest.raises(LlmOutputError) as excinfo:
        validate_response(concepts(concept("A", bad)), GROUPS)

    assert "concepts[0].questions[0].content" in str(excinfo.value)


@pytest.mark.parametrize(
    "bad",
    [
        {"items": []},
        {"concepts": []},
        {"concepts": [{"title": "", "summary": "", "questions": [flashcard_q("a")]}]},
        {"concepts": [{"title": "A", "summary": "", "questions": []}]},
        {"concepts": ["không phải object"]},
        {"concepts": [{"title": "A", "summary": 3, "questions": [flashcard_q("a")]}]},
    ],
    ids=[
        "old items key",
        "empty list",
        "blank title",
        "no questions",
        "not an object",
        "summary not text",
    ],
)
def test_malformed_concept_payloads_are_errors(bad):
    with pytest.raises(LlmOutputError):
        validate_response(bad, GROUPS)


@pytest.mark.parametrize("mastery", ["1", True, [1]])
def test_a_non_integer_mastery_level_is_an_output_error_not_a_type_error(mastery):
    question = flashcard_q("a")
    question["mastery_level"] = mastery

    with pytest.raises(LlmOutputError):
        validate_response(concepts(concept("A", question)), GROUPS)


def test_the_prompt_lists_each_group_and_only_the_requested_schemas():
    messages = build_messages(
        topic_name="Tài chính", chunk="Nguồn của tôi", groups=GROUPS
    )
    text = messages[1]["content"]

    assert "Tài chính" in text and "Nguồn của tôi" in text
    assert "flashcard, mastery_level 1, level easy: tối đa 2" in text
    assert "mcq, mastery_level 2, level medium: tối đa 1" in text
    assert '"front"' in text and '"options"' in text
    # Schemas of formats nobody asked for would only invite unrequested output.
    assert "reference_answer" not in text and "situation" not in text
    assert '"concepts"' in messages[0]["content"]


async def test_invalid_output_is_retried_once_with_the_validation_error():
    bad = flashcard_q("a")
    bad["content"]["front"] = ""
    llm = FakeLlm(
        [
            concepts(concept("A", bad)),
            concepts(concept("A", flashcard_q("Lãi kép là gì?"))),
        ]
    )

    result = await generate_chunk(
        llm, topic_name="Tài chính", chunk="nguồn", groups=GROUPS
    )

    assert len(result) == 1
    assert len(llm.calls) == 2
    assert "sai" in llm.calls[1][-1]["content"]
    assert "concepts[0].questions[0].content" in llm.calls[1][-1]["content"]


async def test_two_invalid_answers_fail_the_chunk():
    llm = FakeLlm([{"items": []}, {"items": []}])

    with pytest.raises(LlmOutputError):
        await generate_chunk(llm, topic_name="Tài chính", chunk="nguồn", groups=GROUPS)

    assert len(llm.calls) == 2


async def test_a_non_json_first_reply_is_retried_once():
    llm = FakeLlm(
        [
            LlmOutputError("LLM không trả JSON hợp lệ"),
            concepts(concept("A", flashcard_q("Lãi kép là gì?"))),
        ]
    )

    result = await generate_chunk(
        llm, topic_name="Tài chính", chunk="nguồn", groups=GROUPS
    )

    assert len(result) == 1
    assert len(llm.calls) == 2
    assert "sai" in llm.calls[1][-1]["content"]


async def test_two_non_json_replies_fail_after_one_retry():
    llm = FakeLlm([LlmOutputError("lần một"), LlmOutputError("lần hai")])

    with pytest.raises(LlmOutputError):
        await generate_chunk(llm, topic_name="Tài chính", chunk="nguồn", groups=GROUPS)

    assert len(llm.calls) == 2


def _client_returning(payload: str) -> tuple[AsyncOpenAI, dict[str, object]]:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "object": "chat.completion",
                "created": 1,
                "model": "test-model",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": payload},
                    }
                ],
            },
        )

    client = AsyncOpenAI(
        base_url="https://gateway.test/v1",
        api_key="test-key",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    return client, seen


async def test_openai_client_forces_json_mode_and_parses_the_reply():
    client, seen = _client_returning('{"concepts": []}')

    llm = OpenAiJsonLlm(
        Settings(database_url="postgresql+psycopg://x/y"), client=client
    )
    data = await llm(MESSAGES)

    assert data == {"concepts": []}
    assert seen["url"] == "https://gateway.test/v1/chat/completions"
    assert seen["body"]["response_format"] == {"type": "json_object"}


async def test_openai_client_unwraps_a_fenced_json_reply():
    client, _ = _client_returning('```json\n{"concepts": []}\n```')

    llm = OpenAiJsonLlm(
        Settings(database_url="postgresql+psycopg://x/y"), client=client
    )

    assert await llm(MESSAGES) == {"concepts": []}


async def test_openai_client_rejects_a_non_json_reply():
    client, _ = _client_returning("xin chào")

    llm = OpenAiJsonLlm(
        Settings(database_url="postgresql+psycopg://x/y"), client=client
    )

    with pytest.raises(LlmOutputError):
        await llm(MESSAGES)


async def test_a_gateway_rejecting_response_format_is_retried_without_it():
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        if len(seen) == 1:
            return httpx.Response(400, json={"error": {"message": "unsupported"}})
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "object": "chat.completion",
                "created": 1,
                "model": "test-model",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": '{"concepts": []}'},
                    }
                ],
            },
        )

    client = AsyncOpenAI(
        base_url="https://gateway.test/v1",
        api_key="test-key",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    llm = OpenAiJsonLlm(
        Settings(database_url="postgresql+psycopg://x/y"), client=client
    )

    assert await llm(MESSAGES) == {"concepts": []}
    assert "response_format" in seen[0]
    assert "response_format" not in seen[1]
