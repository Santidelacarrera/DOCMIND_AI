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
    # A warning passes but says the check could not prove what it is meant to (e.g. no data yet).
    warning: bool = False


_CONTEXT_MARKERS = ("app.org_id", "app.user_id")


def _policy_problem(table: str, expression: str | None) -> str | None:
    """Why one policy expression would not restrict rows to the context's organization (None if fine)."""
    if expression is None:
        return None
    compact = expression.replace(" ", "").strip("()").lower()
    if compact in ("true", "1=1"):
        return f"{table}: permissive policy ({expression})"
    if any(marker in expression for marker in _CONTEXT_MARKERS):
        return None
    parent = rls.CHILD_TABLES.get(table, (None, None))[1]
    if parent and f"from {parent} " in expression.lower():
        return None  # child tables are visible only through their (filtered) parent
    return f"{table}: policy does not use the organization context ({expression[:120]})"


def _app_checks(session: Session) -> list[Check]:
    problems = rls.role_problems(session)
    out = [Check("app_role_is_subject_to_policies", not problems, "; ".join(problems))]
    if problems == ["not PostgreSQL: no row-level security"]:
        return out
    enabled = {r[0] for r in session.execute(
        text("SELECT relname FROM pg_class WHERE relrowsecurity AND relnamespace = 'public'::regnamespace")
    )}
    policies: dict[str, list[tuple[str | None, str | None]]] = {}
    for table, qual, with_check in session.execute(
        text("SELECT tablename, qual, with_check FROM pg_policies WHERE schemaname = 'public'")
    ):
        policies.setdefault(table, []).append((qual, with_check))
    missing = sorted(t for t in PROTECTED_TABLES if t not in enabled or t not in policies)
    out.append(Check("every_tenant_table_has_rls_and_a_policy", not missing, ", ".join(missing)))
    loose = [
        problem
        for table in PROTECTED_TABLES
        for qual, with_check in policies.get(table, [])
        for problem in (_policy_problem(table, qual), _policy_problem(table, with_check))
        if problem
    ]
    out.append(Check("every_policy_filters_by_the_organization", not loose, "; ".join(loose)))
    # FORCE would filter the SECURITY DEFINER lookups too (ADR-004) and change the rollback.
    forced = sorted(r[0] for r in session.execute(
        text("SELECT relname FROM pg_class WHERE relforcerowsecurity AND relnamespace = 'public'::regnamespace")
    ))
    out.append(Check("no_table_forces_rls", not forced, ", ".join(forced)))
    functions = {r[0] for r in session.execute(text("SELECT proname FROM pg_proc WHERE proname = ANY(:n)"),
                                                 {"n": list(rls.LOOKUPS)})}
    absent = sorted(set(rls.LOOKUPS) - functions)
    out.append(Check("lookup_functions_exist", not absent, ", ".join(absent)))
    return out


def _row_counts(session: Session) -> dict[str, int]:
    # Table names come from the constants above, never from input.
    return {
        table: int(session.scalar(text(f"SELECT count(*) FROM {table}")) or 0)  # nosec B608
        for table in PROTECTED_TABLES
    }


def _visibility_check(app_counts: dict[str, int], system_counts: dict[str, int] | None) -> Check:
    """Without an organization in context the application must see no tenant row at all."""
    leaking = sorted(f"{t} ({n})" for t, n in app_counts.items() if n)
    if leaking:
        return Check("no_rows_visible_without_context", False, "visible: " + ", ".join(leaking))
    if system_counts is not None and not any(system_counts.values()):
        return Check("no_rows_visible_without_context", True,
                     "no data to verify: the tables are empty for the system role too", warning=True)
    return Check("no_rows_visible_without_context", True)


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
    app_counts: dict[str, int] | None = None
    engine = create_engine(app_url)
    try:
        with Session(engine) as session:
            results += _app_checks(session)
            if results[0].ok:
                app_counts = _row_counts(session)
            session.rollback()
    finally:
        engine.dispose()
    if not system_url:
        results.append(Check("system_url_is_set", False, "DATABASE_SYSTEM_URL is required with RLS_ENFORCED"))
        return results
    system_counts: dict[str, int] | None = None
    system = create_engine(system_url)
    try:
        with Session(system) as session:
            results += _system_checks(session)
            if results[-1].ok:
                system_counts = _row_counts(session)
            session.rollback()
    finally:
        system.dispose()
    if app_counts is not None:
        results.append(_visibility_check(app_counts, system_counts))
    return results


def main() -> int:
    app_url = os.environ.get("DATABASE_URL")
    if not app_url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    results = run_checks(app_url, os.environ.get("DATABASE_SYSTEM_URL"))
    for check in results:
        status = "FAIL" if not check.ok else "WARN" if check.warning else "OK"
        print(f"[{status}] {check.name}" + (f": {check.detail}" if check.detail and status != "OK" else ""))
    return 0 if all(check.ok for check in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
