"""RUT propio de la organización: migración 0026, validación, API con rol y auditoría, y filtro del libro de
compras por RUT receptor (nota 127.3).

DATOS SINTÉTICOS: todos los RUT, folios y montos de este archivo son inventados para las pruebas. Los RUT
válidos se calculan con app.rut (módulo 11); los inválidos cambian su dígito verificador.
"""

import csv
import io
import uuid
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select

from alembic import command
from app import rut, tax_cl
from app.db import SessionLocal, SystemSessionLocal
from app.models import AuditLog, Base, Organization, OrganizationMember, Role
from tests import test_tax_cl
from tests.conftest import RLS_ENFORCED, Account
from tests.test_tax_cl import EMISOR_B, add_document, dte, get, invalid_rut, valid_rut, value


@pytest.fixture(autouse=True)
def _arrange_as_system(monkeypatch: pytest.MonkeyPatch) -> None:
    """add_document (from test_tax_cl) writes rows of an organization directly. Under RLS_ENFORCED the
    conftest switches only this module's SessionLocal to docmind_system, so switch the helper's too."""
    if RLS_ENFORCED:
        monkeypatch.setattr(test_tax_cl, "SessionLocal", SystemSessionLocal)

OWN = valid_rut("76123456")
OTHER = valid_rut("78999999")
# The same RUT as OWN, spelled with dots and with its body padded the way some DTE print it.
OWN_DOTTED = f"76.123.456-{OWN[-1]}"


def profile_url(org: str) -> str:
    return f"/api/v1/organizations/profile?organization_id={org}"


def set_rut(client: Any, acct: Account, raw: str | None, org: str | None = None) -> Any:
    return client.patch(profile_url(org or acct.org), json={"rut": raw}, headers=acct.headers)


def join(client: Any, register: Any, owner: Account, label: str, role: Role) -> Account:
    """A new person added to the owner's organization with ``role``, acting in it."""
    person = register(label)
    user_id = client.get("/api/v1/auth/me", headers=person.headers).json()["id"]
    with SessionLocal.begin() as db:
        db.add(
            OrganizationMember(
                organization_id=uuid.UUID(owner.org), user_id=uuid.UUID(user_id), role=role
            )
        )
    return Account(client, person.token, owner.org, person.email)


def audits(org: str) -> list[AuditLog]:
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(AuditLog)
                .where(
                    AuditLog.organization_id == uuid.UUID(org),
                    AuditLog.action == "organization.rut.update",
                )
                .order_by(AuditLog.created_at)
            ).all()
        )


# ------------------------------------------------------------------------------------------- migration


def test_alembic_0026_adds_and_drops_the_organization_rut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0026 adds organizations.rut (nullable), is idempotent over a database that already has it, and the
    downgrade drops it; an existing organization keeps its row and starts without a RUT."""
    from app.core import settings

    db_url = f"sqlite:///{(tmp_path / 'mig0026.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    settings.cache_clear()
    try:
        eng = create_engine(db_url)
        Base.metadata.create_all(eng)
        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", db_url)

        def columns() -> set[str]:
            return {c["name"] for c in inspect(create_engine(db_url)).get_columns("organizations")}

        # The models already have the column: upgrading over them changes nothing (idempotent).
        command.stamp(cfg, "0025_processing_job_document_version")
        command.upgrade(cfg, "0026_organization_rut")
        assert "rut" in columns()

        command.downgrade(cfg, "0025_processing_job_document_version")
        assert "rut" not in columns()
        org = uuid.uuid4()
        with eng.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO organizations (id, name, plan, created_at) VALUES (?, 'Sintetica', 'free', '2026-12-01 12:00:00')",
                (org.hex,),
            )
        command.upgrade(cfg, "head")
        assert "rut" in columns()
        with eng.connect() as conn:
            assert conn.exec_driver_sql("SELECT name, rut FROM organizations").all() == [
                ("Sintetica", None)
            ]
        # The downgrade is idempotent too: run over a database that already lacks the column, it does nothing.
        command.downgrade(cfg, "0025_processing_job_document_version")
        command.stamp(cfg, "0026_organization_rut")
        command.downgrade(cfg, "0025_processing_job_document_version")
        assert "rut" not in columns()
        command.upgrade(cfg, "head")
        assert "rut" in columns()
    finally:
        monkeypatch.undo()
        settings.cache_clear()


# ------------------------------------------------------------------------------------------ validation


@pytest.mark.parametrize(
    ("raw", "stored"),
    [
        (OWN, OWN),
        (OWN_DOTTED, OWN),
        (f" {OWN} ", OWN),
        (f"{OWN[:-2]}{OWN[-1]}", OWN),  # without the hyphen
    ],
)
def test_valid_spellings_are_stored_canonical(
    client: Any, register: Any, raw: str, stored: str
) -> None:
    acct = register("rut")
    response = set_rut(client, acct, raw)
    assert response.status_code == 200, response.text
    assert response.json()["rut"] == stored
    assert client.get(profile_url(acct.org), headers=acct.headers).json()["rut"] == stored


def test_k_check_digit_is_stored_upper_case(client: Any, register: Any) -> None:
    body = next(b for b in (str(n) for n in range(10000000, 10000200)) if rut.check_digit(b) == "K")
    acct = register("rutk")
    response = set_rut(client, acct, f"{body}-k")
    assert response.status_code == 200 and response.json()["rut"] == f"{body}-K"


@pytest.mark.parametrize(
    "raw", [invalid_rut("76123456"), "76123456", "no es un rut", "1-9", "123456789-0", "00000000-0", "１２３４５６７８-5"]
)
def test_invalid_rut_is_rejected_and_changes_nothing(client: Any, register: Any, raw: str) -> None:
    acct = register("rutmalo")
    assert set_rut(client, acct, OWN).status_code == 200
    response = set_rut(client, acct, raw)
    assert response.status_code == 422 and response.json()["detail"] == "ORGANIZATION_RUT_INVALID"
    assert client.get(profile_url(acct.org), headers=acct.headers).json()["rut"] == OWN
    assert len(audits(acct.org)) == 1


def test_rut_can_be_cleared(client: Any, register: Any) -> None:
    acct = register("rutborrar")
    assert set_rut(client, acct, OWN).status_code == 200
    for empty in (None, "", "   "):
        response = set_rut(client, acct, empty)
        assert response.status_code == 200 and response.json()["rut"] is None
    trail = audits(acct.org)
    # Set, then cleared once; clearing what is already empty writes nothing.
    assert [(a.metadata_["previous"], a.metadata_["new"]) for a in trail] == [
        (None, OWN),
        (OWN, None),
    ]


# ------------------------------------------------------------------------------------------------- API


def test_new_organization_starts_without_rut(client: Any, register: Any) -> None:
    acct = register("nueva")
    data = client.get(profile_url(acct.org), headers=acct.headers).json()
    assert data == {"id": acct.org, "name": "nueva", "rut": None}


def test_change_is_audited_with_previous_and_new_value(client: Any, register: Any) -> None:
    acct = register("auditada")
    me = client.get("/api/v1/auth/me", headers=acct.headers).json()["id"]
    assert set_rut(client, acct, OWN).status_code == 200
    assert set_rut(client, acct, OWN_DOTTED).status_code == 200  # same RUT: no new entry
    assert set_rut(client, acct, OTHER).status_code == 200
    trail = audits(acct.org)
    assert [(a.metadata_["previous"], a.metadata_["new"]) for a in trail] == [
        (None, OWN),
        (OWN, OTHER),
    ]
    assert all(a.target_type == "organization" and a.target_id == acct.org for a in trail)
    assert all(str(a.actor_id) == me for a in trail)


@pytest.mark.parametrize(
    ("role", "allowed"),
    [
        (Role.owner, True),
        (Role.admin, True),
        (Role.member, False),
        (Role.viewer, False),
    ],
)
def test_only_owners_and_admins_change_it_and_every_member_reads_it(
    client: Any, register: Any, role: Role, allowed: bool
) -> None:
    owner = register("roles")
    assert set_rut(client, owner, OWN).status_code == 200
    person = join(client, register, owner, f"rol-{role.value.lower()}", role)
    assert client.get(profile_url(owner.org), headers=person.headers).json()["rut"] == OWN
    response = set_rut(client, person, OTHER)
    if allowed:
        assert response.status_code == 200 and response.json()["rut"] == OTHER
    else:
        assert response.status_code == 403
        # An invalid RUT from a member is also 403: the role is checked before the value.
        assert set_rut(client, person, "no es un rut").status_code == 403
        assert client.get(profile_url(owner.org), headers=owner.headers).json()["rut"] == OWN


def test_api_keys_read_with_scope_but_never_change_it(client: Any, register: Any) -> None:
    owner = register("claves")
    assert set_rut(client, owner, OWN).status_code == 200
    key = client.post(
        f"/api/v1/api-keys?organization_id={owner.org}&name=k",
        json=["documents:read"],
        headers=owner.headers,
    ).json()["key"]
    as_key = Account(client, key, owner.org, "")
    assert client.get(profile_url(owner.org), headers=as_key.headers).json()["rut"] == OWN
    assert set_rut(client, as_key, OTHER).status_code == 403
    no_scope = client.post(
        f"/api/v1/api-keys?organization_id={owner.org}&name=k2",
        json=["exports:read"],
        headers=owner.headers,
    ).json()["key"]
    assert (
        client.get(
            profile_url(owner.org), headers={"Authorization": f"Bearer {no_scope}"}
        ).status_code
        == 403
    )


def test_never_reads_or_changes_another_organization(client: Any, register: Any) -> None:
    victim, attacker = register("victima"), register("atacante")
    assert set_rut(client, victim, OWN).status_code == 200
    assert client.get(profile_url(victim.org), headers=attacker.headers).status_code == 403
    assert set_rut(client, attacker, OTHER, org=victim.org).status_code == 403
    # The attacker's own change touches only the attacker's organization.
    assert set_rut(client, attacker, OTHER).status_code == 200
    with SessionLocal() as db:
        victim_org = db.get(Organization, uuid.UUID(victim.org))
        assert victim_org is not None and victim_org.rut == OWN
    assert [a.metadata_["new"] for a in audits(victim.org)] == [OWN]
    assert client.get(profile_url(str(uuid.uuid4())), headers=attacker.headers).status_code == 403
    assert (
        client.get(
            "/api/v1/organizations/profile?organization_id=nope", headers=attacker.headers
        ).status_code
        == 400
    )


# --------------------------------------------------------------------------------------- purchase book


def test_scope_without_own_rut_keeps_every_document() -> None:
    docs = [
        tax_cl.TaxDocument("a", "a.pdf", "p"),
        tax_cl.TaxDocument("b", "b.pdf", "p"),
    ]
    docs[0].values = {"receptor_rut": value("receptor_rut", OTHER)}
    kept, scope = tax_cl.purchase_book_scope(docs, None)
    assert kept == docs
    assert scope == {
        "own_rut_configured": False,
        "own_rut": None,
        "documents_reviewed": 2,
        "documents_included": 2,
        "excluded": {
            "receptor_mismatch": 0,
            "receptor_missing": 0,
            "receptor_invalid": 0,
            "purchase_invoice_not_own": 0,
        },
    }


def test_scope_with_own_rut_counts_each_reason_apart() -> None:
    def doc(doc_id: str, receiver: str | None) -> tax_cl.TaxDocument:
        d = tax_cl.TaxDocument(doc_id, f"{doc_id}.pdf", "p")
        if receiver is not None:
            d.values = {"receptor_rut": value("receptor_rut", receiver)}
        return d

    docs = [
        doc("mine", OWN),
        doc("dotted", OWN_DOTTED),
        doc("other", OTHER),
        doc("none", None),
        doc("bad", invalid_rut("76123456")),
    ]
    kept, scope = tax_cl.purchase_book_scope(docs, OWN)
    assert [d.document_id for d in kept] == ["mine", "dotted"]
    assert scope["own_rut_configured"] is True and scope["own_rut"] == OWN
    assert scope["documents_reviewed"] == 5 and scope["documents_included"] == 2
    assert scope["excluded"] == {
        "receptor_mismatch": 1,
        "receptor_missing": 1,
        "receptor_invalid": 1,
        "purchase_invoice_not_own": 0,
    }


def test_scope_keeps_a_purchase_invoice_the_organization_issued() -> None:
    """A factura de compra (46) is issued by the buyer: it belongs to the purchases of its issuer."""

    def doc(doc_id: str, tipo: str, issuer: str | None, receiver: str | None) -> tax_cl.TaxDocument:
        d = tax_cl.TaxDocument(doc_id, f"{doc_id}.pdf", "p")
        d.values = {"tipo": value("tipo", tipo)}
        if issuer is not None:
            d.values["emisor_rut"] = value("emisor_rut", issuer)
        if receiver is not None:
            d.values["receptor_rut"] = value("receptor_rut", receiver)
        return d

    docs = [
        doc("compra-propia", "46", OWN_DOTTED, OTHER),
        doc("compra-sin-receptor", "Factura de compra electrónica", OWN, None),
        doc("compra-ajena", "46", OTHER, OTHER),
        # A 46 issued by someone else to the organization is a sale for it (the receiver is the seller).
        doc("venta-por-compra-ajena", "46", OTHER, OWN),
        doc("compra-sin-emisor", "46", None, OWN),
        doc("compra-emisor-invalido", "46", invalid_rut("76123456"), OWN),
        doc("factura-emitida", "33", OWN, OTHER),
        doc("factura-recibida", "33", OTHER, OWN),
    ]
    kept, scope = tax_cl.purchase_book_scope(docs, OWN)
    assert [d.document_id for d in kept] == ["compra-propia", "compra-sin-receptor", "factura-recibida"]
    assert scope["documents_included"] == 3
    assert scope["excluded"] == {
        "receptor_mismatch": 1,
        "receptor_missing": 0,
        "receptor_invalid": 0,
        "purchase_invoice_not_own": 4,
    }


def _book_ids(client: Any, acct: Account) -> tuple[list[str], Any]:
    response = get(client, acct, "export", "format=csv")
    assert response.status_code == 200, response.text
    rows = list(csv.DictReader(io.StringIO(response.text)))
    return [r["documento_id"] for r in rows], response


def test_purchase_book_without_rut_is_unchanged_and_says_so(client: Any, register: Any) -> None:
    acct = register("sinrut")
    project = acct.project("compras")
    mine = add_document(acct, project, dte(folio="1", receptor_rut=OWN))
    sale = add_document(acct, project, dte(folio="2", emisor_rut=OWN, receptor_rut=OTHER))
    missing = add_document(acct, project, dte(folio="3", receptor_rut=None))
    ids, response = _book_ids(client, acct)
    assert sorted(ids) == sorted([mine, sale, missing])
    assert response.headers["x-documind-own-rut-configured"] == "false"
    assert response.headers["x-documind-excluded-receptor-mismatch"] == "0"
    summary = get(client, acct, "purchase-book").json()
    assert summary["own_rut_configured"] is False and summary["own_rut"] is None
    assert summary["documents_included"] == 3
    assert summary["excluded"] == {
        "receptor_mismatch": 0,
        "receptor_missing": 0,
        "receptor_invalid": 0,
        "purchase_invoice_not_own": 0,
    }


def test_purchase_book_with_rut_keeps_only_documents_received_by_it(
    client: Any, register: Any
) -> None:
    acct = register("conrut")
    project = acct.project("compras")
    mine = add_document(acct, project, dte(folio="1", receptor_rut=OWN))
    dotted = add_document(
        acct, project, dte(folio="2", emisor_rut=EMISOR_B, receptor_rut=OWN_DOTTED)
    )
    sale = add_document(acct, project, dte(folio="3", emisor_rut=OWN, receptor_rut=OTHER))
    missing = add_document(acct, project, dte(folio="4", receptor_rut=None))
    unreadable = add_document(acct, project, dte(folio="5", receptor_rut=invalid_rut("76123456")))
    assert set_rut(client, acct, OWN_DOTTED).status_code == 200

    ids, response = _book_ids(client, acct)
    assert sorted(ids) == sorted([mine, dotted])
    assert (
        sale not in response.text
        and missing not in response.text
        and unreadable not in response.text
    )
    assert response.headers["x-documind-own-rut-configured"] == "true"
    assert response.headers["x-documind-excluded-receptor-mismatch"] == "1"
    assert response.headers["x-documind-excluded-receptor-missing"] == "1"
    assert response.headers["x-documind-excluded-receptor-invalid"] == "1"
    summary = get(client, acct, "purchase-book").json()
    assert summary["own_rut_configured"] is True and summary["own_rut"] == OWN
    assert summary["documents_reviewed"] == 5 and summary["documents_included"] == 2
    assert summary["excluded"] == {
        "receptor_mismatch": 1,
        "receptor_missing": 1,
        "receptor_invalid": 1,
        "purchase_invoice_not_own": 0,
    }
    # The review and the supplier summary still read every document.
    assert get(client, acct, "review").json()["documents_reviewed"] == 5
    assert get(client, acct, "suppliers").json()["documents_reviewed"] == 5

    # Clearing the RUT brings the previous behaviour back.
    assert set_rut(client, acct, None).status_code == 200
    ids, response = _book_ids(client, acct)
    assert len(ids) == 5 and response.headers["x-documind-own-rut-configured"] == "false"


def test_purchase_book_uses_only_its_own_organizations_rut(client: Any, register: Any) -> None:
    first, second = register("primera"), register("segunda")
    a, b = first.project("compras"), second.project("compras")
    to_first = add_document(first, a, dte(folio="1", receptor_rut=OWN))
    to_second = add_document(second, b, dte(folio="1", receptor_rut=OWN))
    assert set_rut(client, first, OTHER).status_code == 200  # first's RUT is OTHER, second has none
    ids, _ = _book_ids(client, first)
    assert ids == []
    assert get(client, first, "purchase-book").json()["excluded"]["receptor_mismatch"] == 1
    ids, response = _book_ids(client, second)
    assert ids == [to_second] and to_first not in response.text
    assert response.headers["x-documind-own-rut-configured"] == "false"
    assert get(client, second, "purchase-book", org=first.org).status_code == 403


def test_purchase_book_summary_respects_project_visibility(client: Any, register: Any) -> None:
    owner = register("visibilidad")
    granted, hidden = owner.project("visible"), owner.project("oculto")
    add_document(owner, granted, dte(folio="1", receptor_rut=OWN))
    add_document(owner, hidden, dte(folio="2", receptor_rut=OTHER))
    assert set_rut(client, owner, OWN).status_code == 200
    member = join(client, register, owner, "miembro", Role.member)
    assert get(client, member, "purchase-book").json()["documents_reviewed"] == 0
    assert get(client, member, "purchase-book", f"project_id={hidden}").status_code == 404
    data = get(client, owner, "purchase-book").json()
    assert data["documents_included"] == 1 and data["excluded"]["receptor_mismatch"] == 1
