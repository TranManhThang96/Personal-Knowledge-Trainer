import importlib.util
from types import ModuleType

from alembic import command
from alembic.config import Config

from tests.conftest import BACKEND_DIR


def test_migrations_match_the_models():
    # Fails with "New upgrade operations detected" when a model changed
    # without a new migration.
    command.check(Config(str(BACKEND_DIR / "alembic.ini")))


def test_vector_and_trigram_extensions_are_installed():
    import psycopg

    from tests.conftest import _libpq_url

    with psycopg.connect(_libpq_url()) as conn:
        names = {row[0] for row in conn.execute("select extname from pg_extension")}
    assert {"vector", "pg_trgm"} <= names


def test_questions_have_content_key_and_embedding_columns():
    import psycopg

    from tests.conftest import _libpq_url

    with psycopg.connect(_libpq_url()) as conn:
        columns = {
            row[0]
            for row in conn.execute(
                "select column_name from information_schema.columns "
                "where table_name = 'questions'"
            )
        }
    assert {
        "content_key",
        "embedding",
        "concept_id",
        "format",
        "mastery_level",
    } <= columns


def test_fsrs_migration_replays_review_logs():
    import json
    from datetime import UTC, datetime

    import psycopg
    import pytest

    from tests.conftest import _libpq_url

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    day0 = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)
    command.downgrade(config, "0008")
    try:
        with psycopg.connect(_libpq_url(), autocommit=True) as conn:
            user_id = conn.execute(
                "insert into users (username, password_hash) "
                "values ('alice', 'x') returning id"
            ).fetchone()[0]
            topic_id = conn.execute(
                "insert into topics (name, slug) values ('T', 't') returning id"
            ).fetchone()[0]
            item_ids = [
                conn.execute(
                    "insert into items (topic_id, level, kind, content, status, "
                    "content_hash) values (%s, 'easy', 'flashcard', %s::jsonb, "
                    "'published', %s) returning id",
                    (topic_id, json.dumps({"front": front, "back": "b"}), content_hash),
                ).fetchone()[0]
                for content_hash, front in (("h1", "a"), ("h2", "b"))
            ]
            for item_id, reps, lapses in ((item_ids[0], 1, 1), (item_ids[1], 4, 0)):
                conn.execute(
                    "insert into review_states (user_id, item_id, due_at, "
                    "interval_days, ease, reps, lapses) "
                    "values (%s, %s, %s, 3, 2.3, %s, %s)",
                    (user_id, item_id, datetime(2026, 12, 1, tzinfo=UTC), reps, lapses),
                )
            # Item 1 has a history; item 2 lost its logs and must keep due_at.
            for grade, day in (("good", 0), ("good", 2), ("again", 13)):
                conn.execute(
                    "insert into review_logs (user_id, item_id, grade, correct, "
                    "context, at) values (%s, %s, %s, %s, 'study', "
                    "%s::timestamptz + make_interval(days => %s))",
                    (user_id, item_ids[0], grade, grade != "again", day0, day),
                )

        command.upgrade(config, "head")

        with psycopg.connect(_libpq_url()) as conn:
            rows = {
                row[0]: row[1:]
                for row in conn.execute(
                    "select question_id, state, step, stability, difficulty, due_at, "
                    "last_review, reps, lapses from review_states"
                )
            }
            columns = {
                row[0]
                for row in conn.execute(
                    "select column_name from information_schema.columns "
                    "where table_name = 'review_states'"
                )
            }
    finally:
        command.upgrade(config, "head")

    state, step, stability, difficulty, due_at, last_review, reps, lapses = rows[
        item_ids[0]
    ]
    assert (state, step, reps, lapses) == (2, None, 3, 1)
    # Fuzzing is off in the migration, so the replay is exact and repeatable.
    assert stability == pytest.approx(1.5383, abs=1e-4)
    assert difficulty == pytest.approx(7.3922, abs=1e-4)
    assert due_at == datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
    assert last_review == datetime(2026, 11, 16, 12, 0, tzinfo=UTC)

    assert rows[item_ids[1]] == (
        1,
        0,
        None,
        None,
        datetime(2026, 12, 1, tzinfo=UTC),
        None,
        4,
        0,
    )
    assert not {"interval_days", "ease"} & columns


def test_confidence_migration_keeps_old_logs_with_null():
    from datetime import UTC, datetime

    import psycopg
    import pytest

    from tests.conftest import _libpq_url

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    command.downgrade(config, "0009")
    try:
        with psycopg.connect(_libpq_url(), autocommit=True) as conn:
            user_id = conn.execute(
                "insert into users (username, password_hash) "
                "values ('alice', 'x') returning id"
            ).fetchone()[0]
            topic_id = conn.execute(
                "insert into topics (name, slug) values ('T', 't') returning id"
            ).fetchone()[0]
            item_id = conn.execute(
                "insert into items (topic_id, level, kind, content, status, "
                "content_hash) values (%s, 'easy', 'flashcard', "
                '\'{"front": "a", "back": "b"}\', \'published\', \'h1\') '
                "returning id",
                (topic_id,),
            ).fetchone()[0]
            conn.execute(
                "insert into review_logs (user_id, item_id, grade, correct, "
                "context, at) values (%s, %s, 'good', true, 'study', %s)",
                (user_id, item_id, datetime(2026, 12, 1, tzinfo=UTC)),
            )

        command.upgrade(config, "head")

        with psycopg.connect(_libpq_url(), autocommit=True) as conn:
            old = conn.execute("select confidence from attempts").fetchall()
            insert = (
                "insert into attempts (user_id, question_id, grade, correct, "
                "context, at, confidence) values (%s, %s, 'good', true, 'study', "
                "now(), %s)"
            )
            conn.execute(insert, (user_id, item_id, 4))
            for bad in (0, 5):
                with pytest.raises(psycopg.errors.CheckViolation):
                    conn.execute(insert, (user_id, item_id, bad))
    finally:
        command.upgrade(config, "head")

    assert old == [(None,)]


def load_migration(name: str) -> ModuleType:
    """Import một file migration theo tên để đối chiếu hàm chép tay với code app."""
    path = BACKEND_DIR / "alembic" / "versions" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"migration_{name}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


LEGACY_SAMPLES = [
    ("flashcard", {"front": "Lãi KÉP là gì?", "back": "Lãi trên lãi"}),
    (
        "vocab",
        {
            "word": "Interest",
            "part_of_speech": "Noun",
            "meaning": "lãi",
            "ipa": "",
            "examples": [],
        },
    ),
    (
        "mcq",
        {
            "prompt": "2 + 2 bằng mấy?",
            "options": ["3", "4"],
            "answer": "4",
            "explanation": "",
        },
    ),
    (
        "true_false",
        {
            "prompt": "Trái đất phẳng?",
            "options": ["Đúng", "Sai"],
            "answer": "Sai",
            "explanation": "",
        },
    ),
]


def test_migration_helpers_match_the_content_module():
    from app.content import content_hash, content_key, parse_content, question_title

    migration = load_migration("0012_candidate_concepts")
    for fmt, content in LEGACY_SAMPLES:
        parsed = parse_content(fmt, content)
        key = content_key(fmt, parsed)
        assert migration._content_key(fmt, content) == key, fmt
        assert migration._content_hash(fmt, key) == content_hash(fmt, parsed), fmt
        assert migration._title(fmt, content) == question_title(fmt, content), fmt


def test_candidate_migration_translates_legacy_rows():
    import json

    import psycopg

    from tests.conftest import _libpq_url

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    command.downgrade(config, "0011")
    try:
        with psycopg.connect(_libpq_url(), autocommit=True) as conn:
            user_id = conn.execute(
                "insert into users (username, password_hash, role) "
                "values ('root', 'x', 'admin') returning id"
            ).fetchone()[0]
            topic_id = conn.execute(
                "insert into topics (name, slug) values ('T', 't') returning id"
            ).fetchone()[0]
            source_id = conn.execute(
                "insert into sources (kind, text, created_by) "
                "values ('text', 'nguồn', %s) returning id",
                (user_id,),
            ).fetchone()[0]
            job_ids = {}
            for kind, levels in (
                ("flashcard", [{"level": "easy", "count": 2}]),
                ("vocab", [{"level": "medium", "count": 1}]),
                (
                    "question",
                    [{"level": "easy", "count": 3}, {"level": "hard", "count": 4}],
                ),
            ):
                job_ids[kind] = conn.execute(
                    "insert into generation_jobs (source_id, topic_id, params, "
                    "status, created_by) values (%s, %s, %s::jsonb, 'queued', %s) "
                    "returning id",
                    (
                        source_id,
                        topic_id,
                        json.dumps({"kind": kind, "levels": levels}),
                        user_id,
                    ),
                ).fetchone()[0]

            old_similar = [
                {
                    "item_id": 7,
                    "topic_id": topic_id,
                    "topic_name": "T",
                    "level": "easy",
                    "kind": "question",
                    "title": "2 + 2 bằng mấy?",
                    "status": "published",
                    "similarity": 0.95,
                    "source": "embedding",
                    "same_topic": True,
                    "blocking": False,
                }
            ]
            legacy = [
                (
                    "flashcard",
                    "easy",
                    "flashcard",
                    LEGACY_SAMPLES[0][1],
                    "h-f",
                    [],
                    "pending",
                ),
                (
                    "vocab",
                    "medium",
                    "vocab",
                    LEGACY_SAMPLES[1][1],
                    "h-v",
                    [],
                    "discarded",
                ),
                (
                    "question",
                    "easy",
                    "mcq",
                    {"type": "mcq", **LEGACY_SAMPLES[2][1]},
                    "h-m",
                    old_similar,
                    "pending",
                ),
                (
                    "question",
                    "hard",
                    "true_false",
                    {"type": "true_false", **LEGACY_SAMPLES[3][1]},
                    "h-t",
                    [],
                    "saved",
                ),
            ]
            for kind, level, _fmt, content, digest, similar, status in legacy:
                conn.execute(
                    "insert into generation_candidates (job_id, level, kind, content, "
                    'content_key, content_hash, "similar", status) '
                    "values (%s, %s, %s, %s::jsonb, 'k', %s, %s::jsonb, %s)",
                    (
                        job_ids["question" if kind == "question" else kind],
                        level,
                        kind,
                        json.dumps(content),
                        digest,
                        json.dumps(similar),
                        status,
                    ),
                )
            # The saved candidate was committed as a question before this step;
            # the migration must link it back through the recomputed hash.
            from app.content import content_hash, content_key, parse_content

            parsed = parse_content("true_false", LEGACY_SAMPLES[3][1])
            concept_id = conn.execute(
                "insert into concepts (topic_id, title) values (%s, 'c') returning id",
                (topic_id,),
            ).fetchone()[0]
            question_id = conn.execute(
                "insert into questions (topic_id, concept_id, mastery_level, format, "
                "level, content, status, content_hash, content_key) "
                "values (%s, %s, 2, 'true_false', 'hard', %s::jsonb, 'published', "
                "%s, %s) returning id",
                (
                    topic_id,
                    concept_id,
                    json.dumps(LEGACY_SAMPLES[3][1]),
                    content_hash("true_false", parsed),
                    content_key("true_false", parsed),
                ),
            ).fetchone()[0]

        command.upgrade(config, "head")

        with psycopg.connect(_libpq_url()) as conn:
            rows = {
                row[1]: row
                for row in conn.execute(
                    "select content_hash, format, mastery_level, level, concept_title, "
                    'concept_key, concept_summary, content, "similar", status, '
                    "question_id, content_key from generation_candidates"
                )
            }
            jobs = {
                row[0]: row[1]
                for row in conn.execute("select id, params from generation_jobs")
            }
            columns = {
                row[0]
                for row in conn.execute(
                    "select column_name from information_schema.columns "
                    "where table_name = 'generation_candidates'"
                )
            }
    finally:
        command.upgrade(config, "head")

    assert "kind" not in columns

    # Params: flashcard -> L1, vocab -> L1, question -> mcq L2, per old level counts.
    assert jobs[job_ids["flashcard"]] == {
        "groups": [
            {"format": "flashcard", "mastery_level": 1, "level": "easy", "count": 2}
        ]
    }
    assert jobs[job_ids["vocab"]]["groups"][0]["format"] == "vocab"
    assert jobs[job_ids["question"]] == {
        "groups": [
            {"format": "mcq", "mastery_level": 2, "level": "easy", "count": 3},
            {"format": "mcq", "mastery_level": 2, "level": "hard", "count": 4},
        ]
    }

    migration = load_migration("0012_candidate_concepts")
    flashcard = rows["flashcard"]
    assert flashcard[2:4] == (1, "easy")
    assert flashcard[4] == "Lãi KÉP là gì?"
    assert flashcard[5] == migration._concept_key(flashcard[4])
    assert flashcard[6] == ""
    # Hash and key are recomputed with the per-format formula.
    assert flashcard[11] == "lãi kép là gì?"
    assert flashcard[0] == migration._content_hash("flashcard", flashcard[11])

    mcq = rows["mcq"]
    assert mcq[2] == 2
    assert "type" not in mcq[7]
    assert mcq[8][0]["question_id"] == 7 and mcq[8][0]["format"] == "mcq"
    assert "item_id" not in mcq[8][0] and "kind" not in mcq[8][0]

    # The saved candidate is linked back to the question committed before 0012.
    assert rows["true_false"][9] == "saved"
    assert rows["true_false"][10] == question_id
    discarded = rows["vocab"]
    assert discarded[10] is None and discarded[2] == 1 and discarded[9] == "discarded"


def test_candidates_have_concept_columns_after_upgrade():
    import psycopg

    from tests.conftest import _libpq_url

    with psycopg.connect(_libpq_url()) as conn:
        columns = {
            row[0]
            for row in conn.execute(
                "select column_name from information_schema.columns "
                "where table_name = 'generation_candidates'"
            )
        }
    assert {
        "format",
        "mastery_level",
        "concept_title",
        "concept_summary",
        "concept_key",
        "question_id",
    } <= columns
    assert "kind" not in columns
