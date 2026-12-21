"""The read-only checks run before turning RLS_ENFORCED on (docs/rls/ACTIVATION_RAILWAY.md)."""

import os

import pytest

from app import rls_preflight
from tests.conftest import RLS_ENFORCED


def test_sqlite_is_reported_as_having_no_row_level_security() -> None:
    results = {c.name: c for c in rls_preflight.run_checks("sqlite://", None)}
    assert not results["app_role_is_subject_to_policies"].ok
    assert "not PostgreSQL" in results["app_role_is_subject_to_policies"].detail
    assert not results["system_url_is_set"].ok


def test_main_fails_without_a_database_url(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert rls_preflight.main() == 2


def test_main_prints_each_check_and_fails_on_sqlite(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.delenv("DATABASE_SYSTEM_URL", raising=False)
    assert rls_preflight.main() == 1
    out = capsys.readouterr().out
    assert "[FAIL] app_role_is_subject_to_policies" in out and "[FAIL] system_url_is_set" in out


@pytest.mark.skipif(not RLS_ENFORCED, reason="needs the TEST_RLS_ENFORCED PostgreSQL roles")
def test_the_application_and_system_roles_pass_every_check() -> None:
    results = rls_preflight.run_checks(os.environ["DATABASE_URL"], os.environ["DATABASE_SYSTEM_URL"])
    assert all(c.ok for c in results), [c for c in results if not c.ok]


@pytest.mark.skipif(not RLS_ENFORCED, reason="needs the TEST_RLS_ENFORCED PostgreSQL roles")
def test_the_table_owner_is_refused_as_the_application_role() -> None:
    owner = os.environ["TEST_DATABASE_URL"]
    results = {c.name: c for c in rls_preflight.run_checks(owner, os.environ["DATABASE_SYSTEM_URL"])}
    assert not results["app_role_is_subject_to_policies"].ok
