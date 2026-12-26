"""Read-only checks to run before setting RLS_ENFORCED=true (docs/rls/ACTIVATION_RAILWAY.md).

Usage, from backend/ with the two connection strings the API and worker will use::

    DATABASE_URL=postgresql+psycopg://docmind_app:...@host/db \\
    DATABASE_SYSTEM_URL=postgresql+psycopg://docmind_system:...@host/db \\
    python -m app.rls_preflight

It changes nothing: it only reads catalogs and checks whether rows exist. Exit code 0 when every check passes.
"""

import os
import re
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
    *rls.TENANT_TABLES_0018,
    *rls.TENANT_TABLES_0019,
    *rls.TENANT_TABLES_0021,
    *rls.TENANT_TABLES_0022,
    *rls.TENANT_TABLES_0023,
    *rls.TENANT_TABLES_0024,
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


# A column compared with the organization or user the request set, as rls.py writes it and as
# pg_policies prints it back: "organization_id = (NULLIF(current_setting('app.org_id'::text, true), ...".
_FILTERS_BY_CONTEXT = re.compile(
    r"\b(organization_id|user_id|actor_id|id)\s*=\s*\(*\s*nullif\s*\(\s*current_setting\s*\(\s*'app\.(org_id|user_id)'"
)
# "... OR true", "... OR (1 = 1)": any branch that is always true opens the whole table.
_ALWAYS_TRUE_BRANCH = re.compile(r"\bor\s*\(*\s*(true|1\s*=\s*1)\s*\)*\s*(\)|$)")


def _policy_problem(table: str, expression: str | None) -> str | None:
    """Why one policy expression would not restrict rows to the context's organization (None if fine).

    A heuristic over the text PostgreSQL prints for the policy, not a proof: it fails a policy that is
    always true, has an always-true OR branch, or never compares a column with app.org_id/app.user_id
    (or, for a child table, never goes through its parent). A policy that compares correctly but adds
    another loose OR branch still needs a reviewer's eye.
    """
    if expression is None:
        return None
    lowered = expression.lower()
    compact = lowered.replace(" ", "").strip("()")
    if compact in ("true", "1=1") or _ALWAYS_TRUE_BRANCH.search(lowered):
        return f"{table}: permissive policy ({expression[:120]})"
    if _FILTERS_BY_CONTEXT.search(lowered):
        return None
    fk, parent = rls.CHILD_TABLES.get(table, (None, None))
    if parent and re.search(
        rf"exists\s*\(\s*select\s+1\s+from\s+{parent}\s+p\s+where\s+\(*\s*p\.id\s*=\s*{table}\.{fk}\b", lowered
    ):
        return None  # child tables are visible only through their (filtered) parent
    return f"{table}: policy does not compare a column with the organization context ({expression[:120]})"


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


def _rows_present(session: Session) -> dict[str, bool]:
    # EXISTS stops at the first row instead of counting the table. Names come from the constants above.
    return {
        table: bool(session.scalar(text(f"SELECT EXISTS (SELECT 1 FROM {table})")))  # nosec B608
        for table in PROTECTED_TABLES
    }


def _visibility_check(app_rows: dict[str, bool], system_rows: dict[str, bool] | None) -> Check:
    """Without an organization in context the application must see no tenant row at all."""
    leaking = sorted(t for t, present in app_rows.items() if present)
    if leaking:
        return Check("no_rows_visible_without_context", False, "visible: " + ", ".join(leaking))
    if system_rows is not None and not any(system_rows.values()):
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
    app_rows: dict[str, bool] | None = None
    engine = create_engine(app_url)
    try:
        with Session(engine) as session:
            results += _app_checks(session)
            if results[0].ok:
                app_rows = _rows_present(session)
            session.rollback()
    finally:
        engine.dispose()
    if not system_url:
        results.append(Check("system_url_is_set", False, "DATABASE_SYSTEM_URL is required with RLS_ENFORCED"))
        return results
    system_rows: dict[str, bool] | None = None
    system = create_engine(system_url)
    try:
        with Session(system) as session:
            results += _system_checks(session)
            if results[-1].ok:
                system_rows = _rows_present(session)
            session.rollback()
    finally:
        system.dispose()
    if app_rows is not None:
        results.append(_visibility_check(app_rows, system_rows))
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
