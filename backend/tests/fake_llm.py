"""LLM giả: trả lần lượt các response đã chuẩn bị, ghi lại messages."""

from typing import Any

from openai.types.chat import ChatCompletionMessageParam


class FakeLlm:
    def __init__(self, responses: list[dict[str, Any] | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[list[ChatCompletionMessageParam]] = []

    async def __call__(
        self, messages: list[ChatCompletionMessageParam]
    ) -> dict[str, Any]:
        self.calls.append(messages)
        if not self._responses:
            raise AssertionError("FakeLlm đã hết response")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def flashcard_q(
    front: str, back: str = "nghĩa", *, level: str = "easy", mastery: int = 1
) -> dict[str, Any]:
    return {
        "format": "flashcard",
        "mastery_level": mastery,
        "level": level,
        "content": {"front": front, "back": back},
    }


def mcq_q(
    prompt: str,
    *,
    answer: str = "4",
    options: list[str] | None = None,
    level: str = "medium",
    mastery: int = 2,
) -> dict[str, Any]:
    return {
        "format": "mcq",
        "mastery_level": mastery,
        "level": level,
        "content": {
            "prompt": prompt,
            "options": options or ["3", "4", "5"],
            "answer": answer,
            "explanation": "Vì sao",
        },
    }


def short_answer_q(
    prompt: str, *, level: str = "medium", mastery: int = 3
) -> dict[str, Any]:
    return {
        "format": "short_answer",
        "mastery_level": mastery,
        "level": level,
        "content": {
            "prompt": prompt,
            "reference_answer": "Đáp án mẫu",
            "key_points": ["ý một", "ý hai"],
            "explanation": "",
        },
    }


def concept(
    title: str, *questions: dict[str, Any], summary: str = ""
) -> dict[str, Any]:
    return {"title": title, "summary": summary, "questions": list(questions)}


def concepts(*items: dict[str, Any]) -> dict[str, Any]:
    return {"concepts": list(items)}
