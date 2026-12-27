import asyncio
import time

import pytest
from sqlalchemy import func, select

from app.content import parse_content
from app.llm import LlmError, LlmOutputError
from app.models import AiEvaluation, Attempt, ReviewState
from tests.fake_llm import FakeLlm, GateLlm, SlowLlm, rubric

SHORT_CONTENT = {
    "prompt": "Vì sao trời có mây?",
    "reference_answer": "Hơi nước ngưng tụ trên hạt nhân mây.",
    "key_points": ["Hơi nước bốc lên", "Gặp lạnh ngưng tụ"],
    "explanation": "",
}
SCENARIO_CONTENT = {
    "situation": "Bạn có 2 giờ để học 5 chương.",
    "prompt": "Bạn lập lịch thế nào?",
    "reference_answer": "Chia khối theo mức độ ưu tiên.",
    "key_points": ["Ưu tiên chương thi trước"],
    "tradeoffs": ["Bỏ bớt phần nâng cao nếu hết giờ"],
    "explanation": "",
}
ANSWER = "Hơi nước bốc lên, gặp lạnh thì ngưng tụ thành mây."
# (8 + 7 + 6 + 5) / 4 = 6.5 -> "good"
GOOD = rubric(accuracy=8, understanding=7, explanation=6, completeness=5)


async def _open_question(
    make_topic, make_concept, make_question, *, format="short_answer", content=None
):
    topic = await make_topic("Khí tượng")
    concept = await make_concept(topic.id, title="Mây")
    raw = content or (SHORT_CONTENT if format == "short_answer" else SCENARIO_CONTENT)
    return await make_question(
        topic.id,
        concept_id=concept.id,
        format=format,
        level="hard",
        content=parse_content(format, raw).model_dump(),
        status="published",
    )


async def _attempt(client, question_id: int, text: str = ANSWER):
    return await client.post(
        "/api/study/attempts",
        json={
            "question_id": question_id,
            "context": "study",
            "confidence": 3,
            "text": text,
        },
    )


async def _count(app, model):
    async with app.state.sessionmaker() as session:
        return (
            await session.execute(select(func.count()).select_from(model))
        ).scalar_one()


async def test_ai_suggestion_is_stored_and_waits_for_the_learner(
    app, user_client, make_topic, make_concept, make_question
):
    app.state.grader = FakeLlm([GOOD])
    question = await _open_question(make_topic, make_concept, make_question)

    resp = await _attempt(user_client, question.id)

    assert resp.status_code == 200
    body = resp.json()
    assert body["grade"] is None and body["correct"] is None
    assert body["needs_self_grade"] is True
    assert body["reference_answer"] == SHORT_CONTENT["reference_answer"]
    assert body["key_points"] == SHORT_CONTENT["key_points"]
    assert body["evaluation"]["source"] == "ai"
    assert body["evaluation"]["suggested_grade"] == "good"
    assert body["evaluation"]["total_score"] == 6.5
    assert body["evaluation"]["feedback"] == "Thiếu ý chính."
    assert [c["name"] for c in body["evaluation"]["criteria"]] == [
        "accuracy",
        "understanding",
        "explanation",
        "completeness",
    ]
    assert all(c["max"] == 10 for c in body["evaluation"]["criteria"])
    # FSRS chỉ đổi khi người học gọi /grade.
    assert await _count(app, ReviewState) == 0
    assert await _count(app, AiEvaluation) == 1
    async with app.state.sessionmaker() as session:
        row = (await session.execute(select(AiEvaluation))).scalar_one()
        assert row.attempt_id == body["id"]
        assert row.source == "ai" and row.model == app.state.settings.llm_model
        assert row.total_score == pytest.approx(6.5)
        assert row.suggested_grade == "good"
        assert row.criteria[0] == {
            "name": "accuracy",
            "score": 8.0,
            "max": 10.0,
            "rationale": "Lý do cho accuracy",
        }
        assert await session.get(Attempt, body["id"]) is not None


async def test_ai_rubric_for_a_scenario_uses_tradeoffs(
    app, user_client, make_topic, make_concept, make_question
):
    reply = rubric(
        accuracy=8, understanding=8, tradeoffs=8, completeness=8, feedback="Tốt."
    )
    app.state.grader = FakeLlm([reply])
    question = await _open_question(
        make_topic, make_concept, make_question, format="scenario"
    )

    body = (await _attempt(user_client, question.id)).json()

    assert [c["name"] for c in body["evaluation"]["criteria"]] == [
        "accuracy",
        "understanding",
        "tradeoffs",
        "completeness",
    ]
    assert body["tradeoffs"] == SCENARIO_CONTENT["tradeoffs"]
    assert body["evaluation"]["suggested_grade"] == "good"


async def test_malformed_answers_twice_fall_back_to_self_grading(
    app, user_client, make_topic, make_concept, make_question
):
    app.state.grader = FakeLlm([{"criteria": [], "feedback": "x"}, {"criteria": []}])
    question = await _open_question(make_topic, make_concept, make_question)

    body = (await _attempt(user_client, question.id)).json()

    assert body["evaluation"] is None
    assert body["needs_self_grade"] is True and body["grade"] is None
    assert body["reference_answer"] == SHORT_CONTENT["reference_answer"]
    assert body["key_points"] == SHORT_CONTENT["key_points"]
    assert len(app.state.grader.calls) == 2
    assert await _count(app, AiEvaluation) == 0
    assert await _count(app, ReviewState) == 0
    assert await _count(app, Attempt) == 1


async def test_a_non_json_first_reply_is_retried_and_succeeds(
    app, user_client, make_topic, make_concept, make_question
):
    app.state.grader = FakeLlm([LlmOutputError("không phải JSON"), GOOD])
    question = await _open_question(make_topic, make_concept, make_question)

    body = (await _attempt(user_client, question.id)).json()

    assert body["evaluation"]["suggested_grade"] == "good"
    assert len(app.state.grader.calls) == 2


async def test_a_gateway_error_falls_back_without_a_retry(
    app, user_client, make_topic, make_concept, make_question
):
    app.state.grader = FakeLlm([LlmError("Gọi LLM thất bại: connection refused")])
    question = await _open_question(make_topic, make_concept, make_question)

    body = (await _attempt(user_client, question.id)).json()

    assert body["evaluation"] is None and body["needs_self_grade"] is True
    assert body["reference_answer"] == SHORT_CONTENT["reference_answer"]
    assert body["key_points"] == SHORT_CONTENT["key_points"]
    assert len(app.state.grader.calls) == 1
    assert await _count(app, AiEvaluation) == 0
    assert await _count(app, Attempt) == 1


async def test_a_slow_gateway_hits_the_total_timeout_and_returns_the_pending_attempt(
    app, user_client, make_topic, make_concept, make_question, monkeypatch
):
    monkeypatch.setattr(app.state.settings, "grading_timeout_seconds", 0.05)
    app.state.grader = SlowLlm([GOOD], delay=5)
    question = await _open_question(make_topic, make_concept, make_question)
    started = time.monotonic()

    resp = await _attempt(user_client, question.id)

    assert time.monotonic() - started < 2.0
    assert resp.status_code == 200
    body = resp.json()
    assert body["evaluation"] is None and body["needs_self_grade"] is True
    assert body["reference_answer"] == SHORT_CONTENT["reference_answer"]
    assert await _count(app, Attempt) == 1
    assert await _count(app, AiEvaluation) == 0


async def test_a_slow_gateway_leaves_a_usable_attempt_pending(
    app, user_client, make_topic, make_concept, make_question, monkeypatch
):
    monkeypatch.setattr(app.state.settings, "grading_timeout_seconds", 0.05)
    app.state.grader = SlowLlm([GOOD], delay=5)
    question = await _open_question(make_topic, make_concept, make_question)
    attempt_id = (await _attempt(user_client, question.id)).json()["id"]

    resp = await user_client.post(
        f"/api/study/attempts/{attempt_id}/grade", json={"grade": "hard"}
    )

    assert resp.status_code == 200
    assert resp.json()["grade"] == "hard"
    assert await _count(app, ReviewState) == 1


async def test_the_learners_grade_beats_the_ai_suggestion(
    app, user_client, make_topic, make_concept, make_question
):
    app.state.grader = FakeLlm(
        [rubric(accuracy=10, understanding=10, explanation=9, completeness=9)]
    )
    question = await _open_question(make_topic, make_concept, make_question)
    first = (await _attempt(user_client, question.id)).json()
    assert first["evaluation"]["suggested_grade"] == "easy"

    resp = await user_client.post(
        f"/api/study/attempts/{first['id']}/grade", json={"grade": "again"}
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["grade"] == "again" and body["correct"] is False
    async with app.state.sessionmaker() as session:
        state = (await session.execute(select(ReviewState))).scalar_one()
        assert state.lapses == 1 and state.reps == 1
        sources = (await session.execute(select(AiEvaluation.source))).scalars().all()
    assert sources == ["ai"]


async def test_grading_runs_outside_the_transaction(
    app, user_client, make_topic, make_concept, make_question
):
    entered, release = asyncio.Event(), asyncio.Event()
    # GateLlm trả kết quả hợp lệ nhưng chờ `release`, để test soi DB lúc đang chấm.
    app.state.grader = GateLlm(entered, release, GOOD)
    question = await _open_question(make_topic, make_concept, make_question)

    task = asyncio.create_task(_attempt(user_client, question.id))
    await asyncio.wait_for(entered.wait(), timeout=5)
    try:
        # Attempt đã commit với grade NULL, chưa có evaluation, chưa có review state,
        # và request không giữ kết nối DB nào trong lúc chờ LLM.
        async with app.state.sessionmaker() as session:
            pending = (
                await session.execute(
                    select(Attempt).where(Attempt.question_id == question.id)
                )
            ).scalar_one()
            assert pending.grade is None and pending.correct is None
            assert (
                await session.get(ReviewState, (pending.user_id, question.id)) is None
            )
        assert await _count(app, AiEvaluation) == 0
        assert app.state.engine.pool.checkedout() == 0
    finally:
        release.set()
    body = (await task).json()
    assert body["evaluation"]["suggested_grade"] == "good"


async def test_choice_and_flashcard_attempts_never_call_the_grader(
    app, user_client, make_topic, make_concept, make_question
):
    class Boom:
        calls: list[object] = []

        async def __call__(self, messages):
            self.calls.append(messages)
            raise AssertionError("grader không được gọi cho câu trắc nghiệm/thẻ")

    app.state.grader = Boom()
    topic = await make_topic("Trắc nghiệm")
    concept = await make_concept(topic.id, title="Số học")
    mcq = parse_content(
        "mcq",
        {"prompt": "2+2?", "options": ["3", "4"], "answer": "4", "explanation": "Bốn"},
    )
    question = await make_question(
        topic.id,
        concept_id=concept.id,
        format="mcq",
        level="easy",
        content=mcq.model_dump(),
        status="published",
    )

    resp = await user_client.post(
        "/api/study/attempts",
        json={
            "question_id": question.id,
            "context": "study",
            "confidence": 3,
            "answer": "4",
        },
    )

    assert resp.status_code == 200 and resp.json()["evaluation"] is None
    assert app.state.grader.calls == []
    assert await _count(app, AiEvaluation) == 0


async def test_a_blank_open_answer_is_rejected_before_grading(
    app, user_client, make_topic, make_concept, make_question
):
    app.state.grader = FakeLlm([GOOD])
    question = await _open_question(make_topic, make_concept, make_question)

    resp = await _attempt(user_client, question.id, text="   ")

    assert resp.status_code == 422
    assert app.state.grader.calls == []
    assert await _count(app, Attempt) == 0
