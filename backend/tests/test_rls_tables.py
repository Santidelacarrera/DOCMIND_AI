"""Every table that holds an organization's data is under Row-Level Security (app/rls.py).

The PostgreSQL tests check the policies of the tables that app/rls.py lists; this one, which runs on
any database, checks the lists themselves against the models, so a new table with organization_id
cannot be added without a policy (mejora 39)."""

from app import (
    models,  # noqa: F401  (registers every table on Base.metadata)
    rls,
)
from app.db import Base

TENANT = {*rls.TENANT_TABLES, *rls.TENANT_TABLES_0011, *rls.TENANT_TABLES_0012, *rls.TENANT_TABLES_0014,
          *rls.TENANT_TABLES_0015, *rls.TENANT_TABLES_0018, *rls.TENANT_TABLES_0019, *rls.TENANT_TABLES_0021,
          *rls.TENANT_TABLES_0022, *rls.TENANT_TABLES_0023,
          *rls.TENANT_TABLES_0024}
# Outside tenant isolation on purpose: organizations has its own phase 3 policy (members see theirs);
# users and password reset tokens belong to a person, not to an organization.
NOT_TENANT = {"organizations", "users", "password_reset_tokens"}
TABLES = Base.metadata.tables


def test_every_table_with_an_organization_id_has_a_tenant_policy() -> None:
    with_org = {name for name, table in TABLES.items() if "organization_id" in table.c}
    assert with_org - TENANT == set(), "add the table to a TENANT_TABLES_* list and to its migration"


def test_every_table_is_either_isolated_or_explicitly_outside() -> None:
    unlisted = set(TABLES) - TENANT - set(rls.CHILD_TABLES) - NOT_TENANT
    assert unlisted == set(), "a new table needs a tenant or child policy, or a reason to stay outside"


def test_every_listed_table_exists_with_the_columns_its_policy_reads() -> None:
    for name in TENANT:
        assert name in TABLES and "organization_id" in TABLES[name].c, name
    for name, (fk, parent) in rls.CHILD_TABLES.items():
        assert name in TABLES and fk in TABLES[name].c, name
        assert parent in TENANT, f"{name}'s parent {parent} must itself be isolated"
        assert any(f.column.table.name == parent for f in TABLES[name].c[fk].foreign_keys), name


def test_the_policy_statements_cover_every_listed_table() -> None:
    # Exact text, as app/rls.py writes it: a reworded statement there fails here and should be matched here too.
    statements = rls.all_policy_statements()
    for name in (*TENANT, *rls.CHILD_TABLES):
        enable = f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY"
        assert enable in statements, f"{name}: no statement reads exactly {enable!r}"
        policy = f"CREATE POLICY {rls.POLICY} ON {name} "
        assert any(s.startswith(policy) for s in statements), f"{name}: no statement starts with {policy!r}"
