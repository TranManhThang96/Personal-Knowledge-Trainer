from app.content import content_hash, content_key, parse_content
from app.dedupe import find_matches
from tests.seed_pipeline import seed_question

PROMPT = "Lãi kép tính trên gì?"
MCQ = {
    "prompt": PROMPT,
    "options": ["gốc", "gốc và lãi"],
    "answer": "gốc và lãi",
    "explanation": "",
}
OPEN = {
    "prompt": PROMPT,
    "reference_answer": "x",
    "key_points": ["y"],
    "explanation": "",
}


async def _matches(app, settings, topic_id, fmt, content):
    parsed = parse_content(fmt, content)
    async with app.state.sessionmaker() as session:
        return await find_matches(
            session,
            format=fmt,
            topic_id=topic_id,
            key=content_key(fmt, parsed),
            content_hash_value=content_hash(fmt, parsed),
            embedding=None,
            settings=settings,
        )


async def test_the_same_wording_in_another_format_is_not_a_duplicate(
    app, settings, make_topic
):
    topic = await make_topic("Tài chính")
    await seed_question(app, topic_id=topic.id, format="short_answer", content=OPEN)

    assert await _matches(app, settings, topic.id, "mcq", MCQ) == []


async def test_the_same_format_blocks_and_reports_the_question(
    app, settings, make_topic
):
    topic = await make_topic("Tài chính")
    stored = await seed_question(app, topic_id=topic.id, format="mcq", content=MCQ)

    (match,) = await _matches(app, settings, topic.id, "mcq", MCQ)

    assert (match.question_id, match.format, match.blocking) == (
        stored.id,
        "mcq",
        True,
    )
    assert match.title == PROMPT
