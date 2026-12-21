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


def test_a_permissive_or_context_free_policy_is_reported() -> None:
    assert rls_preflight._policy_problem("documents", "true")
    assert rls_preflight._policy_problem("documents", "(organization_id IS NOT NULL)")
    assert rls_preflight._policy_problem(
        "documents", "(organization_id = (NULLIF(current_setting('app.org_id'::text, true), ''::text))::uuid)"
    ) is None
    child = "(EXISTS ( SELECT 1 FROM documents p WHERE (p.id = document_pages.document_id)))"
    assert rls_preflight._policy_problem("document_pages", child) is None
    assert rls_preflight._policy_problem("document_pages", None) is None


ORG = "(NULLIF(current_setting('app.org_id'::text, true), ''::text))::uuid"
USER = "(NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid"


def test_a_policy_must_compare_a_column_with_the_context_not_just_mention_it() -> None:
    assert rls_preflight._policy_problem("documents", "(current_setting('app.org_id'::text, true) IS NOT NULL)")
    assert rls_preflight._policy_problem("documents", f"((organization_id = {ORG}) OR true)")
    assert rls_preflight._policy_problem("documents", f"((organization_id = {ORG}) OR (1 = 1))")
    # The policies rls.py actually writes, as pg_policies prints them back.
    audit_check = f"((organization_id = {ORG}) OR ((organization_id IS NULL) AND (actor_id = {USER})))"
    assert rls_preflight._policy_problem("audit_logs", audit_check) is None
    assert rls_preflight._policy_problem("organization_members", f"(user_id = {USER})") is None
    assert rls_preflight._policy_problem("organizations", f"(id = {ORG})") is None
    # PostgreSQL prints subqueries over several lines.
    printed = "(EXISTS ( SELECT 1\n   FROM documents p\n  WHERE (p.id = document_pages.document_id)))"
    assert rls_preflight._policy_problem("document_pages", printed) is None
    wrong_parent = "(EXISTS ( SELECT 1 FROM projects p WHERE (p.id = document_pages.document_id)))"
    assert rls_preflight._policy_problem("document_pages", wrong_parent)


def test_rows_visible_without_context_fail_and_empty_tables_only_warn() -> None:
    leak = rls_preflight._visibility_check({"documents": True, "projects": False}, {"documents": True, "projects": True})
    assert not leak.ok and leak.detail == "visible: documents"
    empty = rls_preflight._visibility_check({"documents": False}, {"documents": False})
    assert empty.ok and empty.warning
    proven = rls_preflight._visibility_check({"documents": False}, {"documents": True})
    assert proven.ok and not proven.warning


def test_migrations_use_the_owner_url_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import Settings

    url = "postgresql+psycopg://owner:secret@db:5432/docmind"
    monkeypatch.setenv("MIGRATION_DATABASE_URL", url)
    assert Settings().migration_database_url == url


@pytest.mark.skipif(not RLS_ENFORCED, reason="needs the TEST_RLS_ENFORCED PostgreSQL roles")
def test_the_application_and_system_roles_pass_every_check() -> None:
    results = rls_preflight.run_checks(os.environ["DATABASE_URL"], os.environ["DATABASE_SYSTEM_URL"])
    assert all(c.ok for c in results), [c for c in results if not c.ok]


@pytest.mark.skipif(not RLS_ENFORCED, reason="needs the TEST_RLS_ENFORCED PostgreSQL roles")
def test_the_table_owner_is_refused_as_the_application_role() -> None:
    owner = os.environ["TEST_DATABASE_URL"]
    results = {c.name: c for c in rls_preflight.run_checks(owner, os.environ["DATABASE_SYSTEM_URL"])}
    assert not results["app_role_is_subject_to_policies"].ok
