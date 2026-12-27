"""LLM giả: trả lần lượt các response đã chuẩn bị, ghi lại messages."""

import asyncio
from collections.abc import Sequence
from typing import Any

from openai.types.chat import ChatCompletionMessageParam

from app.llm import LlmError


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


class SlowLlm:
    """Mỗi lời gọi ngủ `delay` giây rồi trả lần lượt các response đã chuẩn bị."""

    def __init__(
        self, responses: Sequence[dict[str, Any] | Exception], delay: float
    ) -> None:
        self._responses = list(responses)
        self._delay = delay
        self.calls = 0

    async def __call__(
        self, messages: list[ChatCompletionMessageParam]
    ) -> dict[str, Any]:
        self.calls += 1
        await asyncio.sleep(self._delay)
        if not self._responses:
            raise AssertionError("SlowLlm đã hết response")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class GateLlm:
    """Giữ lời gọi cho tới khi test thả `release`; dùng để soi DB giữa chừng."""

    def __init__(
        self,
        entered: asyncio.Event,
        release: asyncio.Event,
        response: dict[str, Any] | Exception,
    ) -> None:
        self._entered = entered
        self._release = release
        self._response = response

    async def __call__(
        self, messages: list[ChatCompletionMessageParam]
    ) -> dict[str, Any]:
        self._entered.set()
        await self._release.wait()
        if isinstance(self._response, Exception):
            raise self._response
        return self._response


class UnavailableLlm:
    """Gateway không có; mọi lời gọi lỗi mạng như khi chưa cấu hình LLM."""

    async def __call__(
        self, messages: list[ChatCompletionMessageParam]
    ) -> dict[str, Any]:
        raise LlmError("Gọi LLM thất bại: connection refused")


def rubric(
    *,
    accuracy: float,
    understanding: float,
    completeness: float,
    explanation: float | None = None,
    tradeoffs: float | None = None,
    feedback: str = "Thiếu ý chính.",
) -> dict[str, Any]:
    """Đầu ra hợp lệ của LLM chấm bài; chỉ gồm các tiêu chí được truyền."""
    scores: dict[str, float] = {
        "accuracy": accuracy,
        "understanding": understanding,
        "explanation": explanation if explanation is not None else 0.0,
        "tradeoffs": tradeoffs if tradeoffs is not None else 0.0,
        "completeness": completeness,
    }
    names = [
        name
        for name in (
            "accuracy",
            "understanding",
            "explanation",
            "tradeoffs",
            "completeness",
        )
        if (name != "explanation" or explanation is not None)
        and (name != "tradeoffs" or tradeoffs is not None)
    ]
    return {
        "criteria": [
            {"name": name, "score": scores[name], "rationale": f"Lý do cho {name}"}
            for name in names
        ],
        "feedback": feedback,
    }
