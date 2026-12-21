"""Read-only checks to run before setting RLS_ENFORCED=true (docs/rls/ACTIVATION_RAILWAY.md).

Usage, from backend/ with the two connection strings the API and worker will use::

    DATABASE_URL=postgresql+psycopg://docmind_app:...@host/db \\
    DATABASE_SYSTEM_URL=postgresql+psycopg://docmind_system:...@host/db \\
    python -m app.rls_preflight

It changes nothing: it only reads catalogs and counts rows. Exit code 0 when every check passes.
"""

import os
import sys
from dataclasses import dataclass

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app import rls

# Every table a policy must cover: tenant tables, child tables and the phase 3 policies.
PROTECTED_TABLES = (
    *rls.TENANT_TABLES,
    *rls.TENANT_TABLES_0011,
    *rls.TENANT_TABLES_0012,
    *rls.TENANT_TABLES_0014,
    *rls.TENANT_TABLES_0015,
    *rls.CHILD_TABLES,
    "organizations",
)


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str = ""


def _app_checks(session: Session) -> list[Check]:
    problems = rls.role_problems(session)
    out = [Check("app_role_is_subject_to_policies", not problems, "; ".join(problems))]
    if problems == ["not PostgreSQL: no row-level security"]:
        return out
    enabled = {r[0] for r in session.execute(
        text("SELECT relname FROM pg_class WHERE relrowsecurity AND relnamespace = 'public'::regnamespace")
    )}
    with_policy = {r[0] for r in session.execute(text("SELECT tablename FROM pg_policies WHERE schemaname = 'public'"))}
    missing = sorted(t for t in PROTECTED_TABLES if t not in enabled or t not in with_policy)
    out.append(Check("every_tenant_table_has_rls_and_a_policy", not missing, ", ".join(missing)))
    functions = {r[0] for r in session.execute(text("SELECT proname FROM pg_proc WHERE proname = ANY(:n)"),
                                                 {"n": list(rls.LOOKUPS)})}
    absent = sorted(set(rls.LOOKUPS) - functions)
    out.append(Check("lookup_functions_exist", not absent, ", ".join(absent)))
    # With no organization in context the application must see no tenant rows at all.
    visible = session.scalar(text("SELECT count(*) FROM documents"))
    out.append(Check("no_rows_visible_without_context", visible == 0, f"{visible} documents visible"))
    return out


def _system_checks(session: Session) -> list[Check]:
    row = session.execute(
        text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
    ).one()
    ok = bool(row.rolbypassrls) and not row.rolsuper
    return [Check("system_role_has_bypassrls_not_superuser", ok,
                  f"rolsuper={row.rolsuper}, rolbypassrls={row.rolbypassrls}")]


def run_checks(app_url: str, system_url: str | None) -> list[Check]:
    """Read-only checks for the application and maintenance connections."""
    results: list[Check] = []
    engine = create_engine(app_url)
    try:
        with Session(engine) as session:
            results += _app_checks(session)
            session.rollback()
    finally:
        engine.dispose()
    if not system_url:
        results.append(Check("system_url_is_set", False, "DATABASE_SYSTEM_URL is required with RLS_ENFORCED"))
        return results
    system = create_engine(system_url)
    try:
        with Session(system) as session:
            results += _system_checks(session)
            session.rollback()
    finally:
        system.dispose()
    return results


def main() -> int:
    app_url = os.environ.get("DATABASE_URL")
    if not app_url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    results = run_checks(app_url, os.environ.get("DATABASE_SYSTEM_URL"))
    for check in results:
        print(f"[{'OK' if check.ok else 'FAIL'}] {check.name}" + (f": {check.detail}" if check.detail and not check.ok else ""))
    return 0 if all(check.ok for check in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
