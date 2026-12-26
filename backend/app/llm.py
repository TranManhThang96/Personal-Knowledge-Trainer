"""Gọi gateway LLM tương thích OpenAI, ép JSON và validate bằng pydantic."""

import json
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from openai import AsyncOpenAI, BadRequestError
from openai.types.chat import ChatCompletionMessageParam
from pydantic import ValidationError

from app.config import Settings
from app.content import parse_content

if TYPE_CHECKING:
    # generation.py imports this module; the groups are only used for typing.
    from app.generation import GenerationGroup

# Một hàm nhận messages kiểu OpenAI và trả về dict đã parse. Test dùng hàm giả.
JsonLlm = Callable[[list[ChatCompletionMessageParam]], Awaitable[dict[str, Any]]]

_SYSTEM_PROMPT = """Bạn soạn nội dung học tập từ văn bản nguồn của người dùng.

Chỉ trả về MỘT object JSON, không kèm chữ nào khác, dạng:
{"concepts": [{"title": "tên khái niệm", "summary": "1-2 câu tóm tắt", "questions": [{"format": "<format>", "mastery_level": <1-4>, "level": "<level>", "content": {...}}]}]}

Quy tắc:
- Một concept là MỘT khái niệm/kiến thức; đặt nhiều câu hỏi ở các format và mức khác nhau dưới cùng concept.
- Mỗi question có bộ ba (format, mastery_level, level) đúng bằng một nhóm được yêu cầu.
- Số question mỗi nhóm không vượt quá số lượng được yêu cầu.
- Nội dung viết bằng cùng ngôn ngữ với văn bản nguồn.
- Chỉ dùng thông tin có trong nguồn; không bịa thêm dữ kiện.
- Với "vocab", "word" và "examples" là tiếng Anh, "meaning" là nghĩa tiếng Việt.
- Với "short_answer" và "scenario", "reference_answer" và "key_points" chỉ dựa trên nguồn.
"""

_SCHEMAS: dict[str, str] = {
    "flashcard": (
        'content = {"front": "câu hỏi ngắn", "back": "câu trả lời"}; '
        "front và back không rỗng."
    ),
    "vocab": (
        'content = {"word": "từ tiếng Anh", "part_of_speech": "noun|verb|adj|...", '
        '"meaning": "nghĩa tiếng Việt", "ipa": "/.../", '
        '"examples": ["câu ví dụ tiếng Anh"]}; examples có thể rỗng.'
    ),
    "mcq": (
        'content = {"prompt": "câu hỏi", "options": ["...", "..."], '
        '"answer": "một phần tử của options", "explanation": "giải thích ngắn"}; '
        "options có 2 đến 8 lựa chọn khác nhau."
    ),
    "true_false": (
        'content = {"prompt": "mệnh đề", "options": ["Đúng", "Sai"], '
        '"answer": "Đúng hoặc Sai", "explanation": "giải thích ngắn"}; '
        "options có đúng 2 phần tử."
    ),
    "short_answer": (
        'content = {"prompt": "câu hỏi mở", "reference_answer": "đáp án tham chiếu", '
        '"key_points": ["ý chính"], "explanation": ""}; '
        "key_points có 1 đến 10 ý, mỗi ý ngắn."
    ),
    "scenario": (
        'content = {"situation": "tình huống", "prompt": "yêu cầu", '
        '"reference_answer": "đáp án tham chiếu", "key_points": ["ý chính"], '
        '"tradeoffs": ["đánh đổi cần cân nhắc"], "explanation": ""}; '
        "key_points có 1 đến 10 ý, tradeoffs có 0 đến 10 ý."
    ),
}

_LEVEL_HINT = (
    "level: easy nhớ lại trực tiếp; medium hiểu và áp dụng một bước; "
    "hard nhiều bước hoặc so sánh; expert tổng hợp, biên. "
    "mastery_level: 1 nhận diện, 2 nhớ lại, 3 hiểu bản chất, 4 vận dụng."
)


class LlmError(RuntimeError):
    """Lỗi gọi gateway hoặc JSON không dùng được, kể cả sau khi đã retry."""


class LlmOutputError(LlmError):
    """JSON đúng cú pháp nhưng sai schema."""


class OpenAiJsonLlm:
    """Bọc `openai.AsyncOpenAI`, ép `response_format=json_object` khi gateway hỗ trợ."""

    def __init__(
        self, settings: Settings, *, client: AsyncOpenAI | None = None
    ) -> None:
        self._model = settings.llm_model
        self._client = client or AsyncOpenAI(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key or "missing-key",
            timeout=settings.llm_timeout_seconds,
            max_retries=0,
        )

    async def _request(
        self, messages: list[ChatCompletionMessageParam], *, json_mode: bool
    ) -> Any:
        kwargs: dict[str, Any] = {}
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        return await self._client.chat.completions.create(
            model=self._model,
            messages=messages,
            temperature=0.2,
            **kwargs,
        )

    async def __call__(
        self, messages: list[ChatCompletionMessageParam]
    ) -> dict[str, Any]:
        try:
            completion = await self._request(messages, json_mode=True)
        except BadRequestError:
            # Some OpenAI-compatible gateways reject `response_format`. The
            # prompt already describes the JSON, so retry once without it.
            try:
                completion = await self._request(messages, json_mode=False)
            except Exception as exc:  # noqa: BLE001
                raise LlmError(f"Gọi LLM thất bại: {exc}") from exc
        except Exception as exc:  # noqa: BLE001 - SDK ném nhiều lớp lỗi mạng
            raise LlmError(f"Gọi LLM thất bại: {exc}") from exc
        raw = (completion.choices[0].message.content or "").strip()
        if raw.startswith("```"):
            # Một số gateway vẫn bọc JSON trong code fence dù đã yêu cầu JSON.
            raw = raw.strip("`")
            raw = raw[raw.find("{") :] if "{" in raw else raw
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LlmOutputError(f"LLM không trả JSON hợp lệ: {exc}") from exc
        if not isinstance(data, dict):
            raise LlmOutputError("LLM phải trả về một object JSON")
        return data


@dataclass(frozen=True)
class GeneratedQuestion:
    format: str
    mastery_level: int
    level: str
    content: dict[str, Any]


@dataclass(frozen=True)
class GeneratedConcept:
    title: str
    summary: str
    questions: list[GeneratedQuestion]


def build_messages(
    *,
    topic_name: str,
    chunk: str,
    groups: "Sequence[GenerationGroup]",
) -> list[ChatCompletionMessageParam]:
    wanted = "\n".join(
        f"- {group.format}, mastery_level {group.mastery_level}, "
        f"level {group.level}: tối đa {group.count} câu"
        for group in groups
    )
    formats = list(dict.fromkeys(group.format for group in groups))
    schemas = "\n".join(f"- {name}: {_SCHEMAS[name]}" for name in formats)
    instructions = "\n".join(
        [
            f"Chủ đề: {topic_name}",
            f"Các nhóm cần sinh:\n{wanted}",
            _LEVEL_HINT,
            f"Schema content theo format:\n{schemas}",
        ]
    )
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {
            "role": "user",
            "content": f"{instructions}\n\nVăn bản nguồn:\n<<<\n{chunk}\n>>>",
        },
    ]


def _parse_question(
    entry: Any, where: str, limits: dict[tuple[str, int, str], int]
) -> GeneratedQuestion:
    if not isinstance(entry, dict):
        raise ValueError(f"{where} phải là object")
    fmt = entry.get("format")
    mastery = entry.get("mastery_level")
    level = entry.get("level")
    typed = (
        isinstance(fmt, str)
        and isinstance(level, str)
        and isinstance(mastery, int)
        and not isinstance(mastery, bool)
    )
    if not typed or (fmt, mastery, level) not in limits:
        raise ValueError(
            f"{where} có (format, mastery_level, level) = "
            f"({fmt!r}, {mastery!r}, {level!r}) không có trong yêu cầu"
        )
    content = entry.get("content")
    if not isinstance(content, dict):
        raise ValueError(f"{where}.content phải là object")
    try:
        parsed = parse_content(fmt, content)
    except ValidationError as exc:
        raise ValueError(
            f"{where}.content sai schema: {exc.errors()[0]['msg']}"
        ) from exc
    return GeneratedQuestion(fmt, mastery, level, parsed.model_dump())


def validate_response(
    data: dict[str, Any], groups: "Sequence[GenerationGroup]"
) -> list[GeneratedConcept]:
    """Kiểm tra đầu ra LLM; bỏ câu vượt số lượng nhóm, lỗi schema thì raise."""
    raw_concepts = data.get("concepts")
    if not isinstance(raw_concepts, list):
        raise LlmOutputError('JSON phải có trường "concepts" là một mảng')
    limits = {group.triple: group.count for group in groups}
    seen = dict.fromkeys(limits, 0)
    accepted: list[GeneratedConcept] = []
    errors: list[str] = []
    for index, raw in enumerate(raw_concepts):
        where = f"concepts[{index}]"
        if not isinstance(raw, dict):
            errors.append(f"{where} phải là object")
            continue
        title = raw.get("title")
        summary = raw.get("summary", "")
        questions = raw.get("questions")
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 200:
            errors.append(f"{where}.title phải là chuỗi 1..200 ký tự")
            continue
        if not isinstance(summary, str):
            errors.append(f"{where}.summary phải là chuỗi")
            continue
        if not isinstance(questions, list) or not questions:
            errors.append(f"{where}.questions phải là mảng không rỗng")
            continue
        kept: list[GeneratedQuestion] = []
        for position, entry in enumerate(questions):
            try:
                question = _parse_question(
                    entry, f"{where}.questions[{position}]", limits
                )
            except ValueError as exc:
                errors.append(str(exc))
                continue
            triple = (question.format, question.mastery_level, question.level)
            if seen[triple] >= limits[triple]:
                # Vượt số lượng yêu cầu: bỏ qua, không phải lỗi.
                continue
            seen[triple] += 1
            kept.append(question)
        if kept:
            accepted.append(
                GeneratedConcept(title.strip(), summary.strip()[:2000], kept)
            )
    if errors:
        raise LlmOutputError("; ".join(errors[:5]))
    if not accepted:
        raise LlmOutputError("LLM không trả về câu hỏi nào dùng được")
    return accepted


async def generate_chunk(
    llm: JsonLlm,
    *,
    topic_name: str,
    chunk: str,
    groups: "Sequence[GenerationGroup]",
) -> list[GeneratedConcept]:
    """Sinh concept cho một chunk; đầu ra không dùng được thì retry một lần kèm lỗi."""
    messages = build_messages(topic_name=topic_name, chunk=chunk, groups=groups)
    first: dict[str, Any] | None = None
    try:
        first = await llm(messages)
        return validate_response(first, groups)
    except LlmOutputError as exc:
        retry_messages: list[ChatCompletionMessageParam] = list(messages)
        if first is not None:
            retry_messages.append(
                {"role": "assistant", "content": json.dumps(first, ensure_ascii=False)}
            )
        retry_messages.append(
            {
                "role": "user",
                "content": (
                    f"Đầu ra trên sai: {exc}. Trả lại đúng object JSON theo schema, "
                    "không thêm chữ nào khác."
                ),
            }
        )
        second = await llm(retry_messages)
        return validate_response(second, groups)
