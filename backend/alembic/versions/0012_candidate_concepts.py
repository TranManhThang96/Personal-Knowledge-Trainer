"""candidate concepts

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-23

generation_candidates: mỗi dòng một câu kèm concept nháp (format, mastery_level,
concept_title/summary/key, question_id); bỏ `kind`. generation_jobs.params cũ
`{kind, levels}` được dịch sang `{groups}`. Hash/key tính lại theo format.

Tự chứa: không import app.*; `_fold`, `_title`, `_content_key`, `_content_hash`
chép từ app/text.py và app/content.py để code app đổi sau này không làm hỏng
migration (tests/test_migrations.py đối chiếu với app.content).

Backup trước khi upgrade. Downgrade chỉ khôi phục schema: candidate có format
không biểu diễn được bằng `kind` bị xoá, job đang chờ chuyển sang `failed`.
"""

import hashlib
import json
import re
import unicodedata
from typing import Any, Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: Union[str, Sequence[str], None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_WHITESPACE = re.compile(r"\s+")
FORMATS = "('flashcard','vocab','mcq','true_false','short_answer','scenario')"
LEGACY_MASTERY = {"flashcard": 1, "vocab": 1, "mcq": 2, "true_false": 2}
LEGACY_GROUP = {
    "flashcard": ("flashcard", 1),
    "vocab": ("vocab", 1),
    "question": ("mcq", 2),
}


def _fold(value: str) -> str:
    return _WHITESPACE.sub(" ", unicodedata.normalize("NFC", value).casefold()).strip()


def _format(kind: str, content: dict[str, Any]) -> str:
    if kind == "question":
        return "true_false" if content.get("type") == "true_false" else "mcq"
    return kind


def _content_key(fmt: str, content: dict[str, Any]) -> str:
    if fmt == "flashcard":
        return _fold(content["front"])
    if fmt == "vocab":
        return f"{_fold(content['word'])}\x1f{_fold(content['part_of_speech'])}"
    return _fold(content["prompt"])


def _content_hash(fmt: str, key: str) -> str:
    return hashlib.sha256(f"{fmt}\n{key}".encode()).hexdigest()


def _title(fmt: str, content: dict[str, Any]) -> str:
    if fmt == "flashcard":
        text = content["front"]
    elif fmt == "vocab":
        text = f"{content['word']} ({content['part_of_speech']})"
    else:
        text = content["prompt"]
    return text.strip()[:200]


def _concept_key(title: str) -> str:
    return hashlib.sha256(_fold(title).encode()).hexdigest()


def _legacy_groups(params: dict[str, Any]) -> dict[str, Any] | None:
    if "groups" in params or params.get("kind") not in LEGACY_GROUP:
        return None
    fmt, mastery = LEGACY_GROUP[params["kind"]]
    return {
        "groups": [
            {
                "format": fmt,
                "mastery_level": mastery,
                "level": entry["level"],
                "count": entry["count"],
            }
            for entry in params["levels"]
        ]
    }


def _similar(matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Đổi khoá cũ của `Match` (item_id, kind) sang khoá mới (question_id, format)."""
    converted = []
    for match in matches:
        match = dict(match)
        if "item_id" in match:
            match["question_id"] = match.pop("item_id")
        if "kind" in match:
            kind = match.pop("kind")
            match["format"] = "mcq" if kind == "question" else kind
        converted.append(match)
    return converted


def upgrade() -> None:
    op.add_column(
        "generation_candidates", sa.Column("format", sa.String(16), nullable=True)
    )
    op.add_column(
        "generation_candidates",
        sa.Column("mastery_level", sa.SmallInteger(), nullable=True),
    )
    op.add_column(
        "generation_candidates",
        sa.Column("concept_title", sa.String(200), nullable=True),
    )
    op.add_column(
        "generation_candidates",
        sa.Column("concept_summary", sa.Text(), server_default="", nullable=False),
    )
    op.add_column(
        "generation_candidates",
        sa.Column("concept_key", sa.String(64), nullable=True),
    )
    op.add_column(
        "generation_candidates",
        sa.Column("question_id", sa.Integer(), nullable=True),
    )

    bind = op.get_bind()
    rows = bind.execute(
        sa.text('select id, kind, content, "similar" from generation_candidates')
    ).mappings()
    updates = []
    for row in rows:
        content = {k: v for k, v in row["content"].items() if k != "type"}
        fmt = _format(row["kind"], row["content"])
        key = _content_key(fmt, content)
        title = _title(fmt, content)
        updates.append(
            {
                "id": row["id"],
                "format": fmt,
                "mastery": LEGACY_MASTERY[fmt],
                "title": title,
                "concept_key": _concept_key(title),
                "content": json.dumps(content),
                "key": key,
                "hash": _content_hash(fmt, key),
                "similar": json.dumps(_similar(row["similar"])),
            }
        )
    if updates:
        bind.execute(
            sa.text(
                "update generation_candidates set format = :format, "
                "mastery_level = :mastery, concept_title = :title, "
                "concept_key = :concept_key, content = cast(:content as jsonb), "
                'content_key = :key, content_hash = :hash, '
                '"similar" = cast(:similar as jsonb) where id = :id'
            ),
            updates,
        )

    jobs = bind.execute(
        sa.text("select id, params from generation_jobs")
    ).mappings()
    for job in jobs:
        translated = _legacy_groups(job["params"])
        if translated is not None:
            bind.execute(
                sa.text(
                    "update generation_jobs set params = cast(:params as jsonb) "
                    "where id = :id"
                ),
                {"id": job["id"], "params": json.dumps(translated)},
            )

    # A candidate saved before this step became a question with the same
    # per-format hash; link it back so the review screen can open the question.
    op.execute(
        "update generation_candidates c set question_id = q.id "
        "from generation_jobs j, questions q "
        "where c.status = 'saved' and j.id = c.job_id "
        "and q.topic_id = j.topic_id and q.content_hash = c.content_hash"
    )

    op.alter_column("generation_candidates", "format", nullable=False)
    op.alter_column("generation_candidates", "mastery_level", nullable=False)
    op.alter_column("generation_candidates", "concept_title", nullable=False)
    op.alter_column("generation_candidates", "concept_key", nullable=False)
    op.drop_constraint(
        op.f("ck_generation_candidates_kind"), "generation_candidates", type_="check"
    )
    op.drop_column("generation_candidates", "kind")
    op.create_check_constraint(
        op.f("ck_generation_candidates_format"),
        "generation_candidates",
        f"format in {FORMATS}",
    )
    op.create_check_constraint(
        op.f("ck_generation_candidates_mastery_level"),
        "generation_candidates",
        "mastery_level between 1 and 4",
    )
    op.create_foreign_key(
        op.f("fk_generation_candidates_question_id_questions"),
        "generation_candidates",
        "questions",
        ["question_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_generation_candidates_question_id_questions"),
        "generation_candidates",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("ck_generation_candidates_mastery_level"),
        "generation_candidates",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_generation_candidates_format"), "generation_candidates", type_="check"
    )
    op.add_column(
        "generation_candidates", sa.Column("kind", sa.String(16), nullable=True)
    )
    op.execute(
        "delete from generation_candidates where format not in "
        "('flashcard','vocab','mcq','true_false')"
    )
    op.execute(
        "update generation_candidates set kind = case "
        "when format in ('mcq','true_false') then 'question' else format end"
    )
    op.alter_column("generation_candidates", "kind", nullable=False)
    op.create_check_constraint(
        op.f("ck_generation_candidates_kind"),
        "generation_candidates",
        "kind in ('flashcard','vocab','question')",
    )
    for column in (
        "question_id",
        "concept_key",
        "concept_summary",
        "concept_title",
        "mastery_level",
        "format",
    ):
        op.drop_column("generation_candidates", column)
    op.execute(
        "update generation_jobs set status = 'failed', "
        "error = 'Job dùng params nhóm, không chạy được sau khi downgrade' "
        "where status in ('queued', 'running')"
    )
