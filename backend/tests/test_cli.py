"""Admin CLI: password prompts and reset."""

import pytest

from src import cli
from src.auth.security import verify_password
from tests.helpers import fresh

NEW = "a-long-new-password"


def _typed(monkeypatch, *answers):
    monkeypatch.delenv("SUPERADMIN_PASSWORD", raising=False)
    it = iter(answers)
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": next(it))


def test_create_superadmin_refuses_mismatched_confirmation(db, monkeypatch):
    _typed(monkeypatch, NEW, NEW + "x")
    with pytest.raises(SystemExit, match="do not match"):
        cli.create_superadmin("boss@example.org", "Boss", "Person")
    assert not cli._user_exists(db, "boss@example.org")


def test_set_password_replaces_hash_and_revokes_sessions(db, make_user, monkeypatch):
    user = make_user("Superadmin")
    _typed(monkeypatch, NEW, NEW)
    cli.set_password(user.email.upper())
    stored = fresh(user)
    assert verify_password(NEW, stored.hashed_password)[0]
    assert stored.token_version == user.token_version + 1


def test_set_password_unknown_email_exits(db, monkeypatch):
    _typed(monkeypatch, NEW, NEW)
    with pytest.raises(SystemExit, match="No user"):
        cli.set_password("nobody@example.org")
