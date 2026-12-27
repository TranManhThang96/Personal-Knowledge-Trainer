import pytest
from pydantic import ValidationError

from app.config import Settings


def test_origin_setting_ignores_a_trailing_slash():
    # A trailing slash would never match a browser's Origin header and every
    # write request would be rejected with 403.
    settings = Settings(
        database_url="postgresql+psycopg://u:p@localhost/db",
        app_origin="https://quizz.test/",
    )

    assert settings.app_origin == "https://quizz.test"


def test_grading_timeout_defaults_to_20_seconds_and_reads_the_env(monkeypatch):
    monkeypatch.delenv("QUIZZ_GRADING_TIMEOUT_SECONDS", raising=False)
    settings = Settings(database_url="postgresql+psycopg://u:p@localhost/db")
    assert settings.grading_timeout_seconds == 20.0

    monkeypatch.setenv("QUIZZ_GRADING_TIMEOUT_SECONDS", "7.5")
    assert (
        Settings(
            database_url="postgresql+psycopg://u:p@localhost/db"
        ).grading_timeout_seconds
        == 7.5
    )


def test_a_non_positive_grading_timeout_is_rejected():
    with pytest.raises(ValidationError):
        Settings(
            database_url="postgresql+psycopg://u:p@localhost/db",
            grading_timeout_seconds=0,
        )
