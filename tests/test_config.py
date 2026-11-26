import pytest
from pydantic import ValidationError

from app.config import Settings


def test_session_secret_is_required(monkeypatch):
    monkeypatch.delenv("SESSION_SECRET", raising=False)

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url="postgresql+psycopg://user:pass@localhost/db",
        )


def test_session_secret_must_be_long_enough():
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url="postgresql+psycopg://user:pass@localhost/db",
            session_secret="too-short",
        )


def test_session_cookie_secure_is_boolean():
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://user:pass@localhost/db",
        session_secret="x" * 32,
        session_cookie_secure="true",
    )

    assert settings.session_cookie_secure is True
