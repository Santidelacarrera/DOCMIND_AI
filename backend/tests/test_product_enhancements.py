"""Tests for Phase F product enhancements: real dashboard summary, trash view/restore and version history."""

from __future__ import annotations

from app import worker
from tests.conftest import make_pdf


def test_dashboard_summary_and_14d_activity_series(client, register):
    acc = register("dash-summary")
    proj = acc.project("Contabilidad")
    up = acc.upload(proj, make_pdf(2), "balance_2026.pdf")
    assert up.status_code == 202
    worker.process_document.run(up.json()["job_id"])  # type: ignore[attr-defined]

    res = client.get(f"/api/v1/dashboard/summary?organization_id={acc.org}", headers=acc.headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["documents"]["total"] == 1
    assert body["documents"]["completed"] == 1
    assert body["documents"]["total_pages"] == 2
    assert len(body["series_14d"]) == 14
    assert sum(day["documents"] for day in body["series_14d"]) == 1


def test_trash_include_deleted_restore_and_version_history(client, register):
    owner = register("trash-owner")
    member = register("trash-member")
    me_member = client.get("/api/v1/auth/me", headers=member.headers).json()
    add = client.post(
        f"/api/v1/members?organization_id={owner.org}&email={me_member['email']}&role=MEMBER",
        headers=owner.headers,
    )
    assert add.status_code == 201

    proj = owner.project("Expedientes")
    pdf_v1 = make_pdf(1)
    up = owner.upload(proj, pdf_v1, "contrato_v1.pdf")
    assert up.status_code == 202
    doc_id = up.json()["document_id"]
    worker.process_document.run(up.json()["job_id"])  # type: ignore[attr-defined]

    # Upload second version and inspect history
    pdf_v2 = pdf_v1 + b"\n% version 2\n"
    v2 = client.post(
        f"/api/v1/documents/{doc_id}/versions?organization_id={owner.org}",
        files={"file": ("contrato_v2.pdf", pdf_v2, "application/pdf")},
        headers=owner.headers,
    )
    assert v2.status_code == 202

    vers = client.get(f"/api/v1/documents/{doc_id}/versions?organization_id={owner.org}", headers=owner.headers)
    assert vers.status_code == 200
    assert len(vers.json()) == 2

    # Delete document -> visible only with include_deleted=true for admin/owner
    d_res = client.delete(f"/api/v1/documents/{doc_id}?organization_id={owner.org}", headers=owner.headers)
    assert d_res.status_code == 204

    active_list = client.get(f"/api/v1/documents?organization_id={owner.org}", headers=owner.headers).json()
    assert active_list == []

    # Plain member cannot query trash (admin required)
    denied = client.get(
        f"/api/v1/documents?organization_id={owner.org}&include_deleted=true",
        headers=member.headers,
    )
    assert denied.status_code == 403

    trash = client.get(
        f"/api/v1/documents?organization_id={owner.org}&include_deleted=true",
        headers=owner.headers,
    )
    assert trash.status_code == 200
    assert len(trash.json()) == 1
    assert trash.json()[0]["deleted_at"] is not None

    # Restore from trash brings it back to active listing
    rest = client.post(f"/api/v1/documents/{doc_id}/restore?organization_id={owner.org}", headers=owner.headers)
    assert rest.status_code == 200
    restored_list = client.get(f"/api/v1/documents?organization_id={owner.org}", headers=owner.headers).json()
    assert len(restored_list) == 1
    assert restored_list[0]["deleted_at"] is None


def test_document_version_diff_and_cross_tenant_isolation(client, register):
    owner = register("diff-owner")
    outsider = register("diff-outsider")
    proj = owner.project("Contratos")

    # Single version cannot diff yet -> 409
    up = client.post(
        f"/api/v1/documents?organization_id={owner.org}&project_id={proj}",
        files={"file": ("clausula.txt", b"Clausula 1: Plazo 30 dias.\nClausula 2: Monto 100 UF.", "text/plain")},
        headers=owner.headers,
    )
    assert up.status_code == 202, up.text
    doc_id = up.json()["document_id"]
    worker.process_document.run(up.json()["job_id"])  # type: ignore[attr-defined]
    assert (
        client.get(
            f"/api/v1/documents/{doc_id}/versions/diff?organization_id={owner.org}",
            headers=owner.headers,
        ).status_code
        == 409
    )

    # Upload v2 with changed clause
    v2 = client.post(
        f"/api/v1/documents/{doc_id}/versions?organization_id={owner.org}",
        files={"file": ("clausula.txt", b"Clausula 1: Plazo 60 dias.\nClausula 2: Monto 100 UF.\nClausula 3: Multa 5%.", "text/plain")},
        headers=owner.headers,
    )
    assert v2.status_code == 202, v2.text
    worker.process_document.run(v2.json()["job_id"])  # type: ignore[attr-defined]

    diff_res = client.get(
        f"/api/v1/documents/{doc_id}/versions/diff?organization_id={owner.org}",
        headers=owner.headers,
    )
    assert diff_res.status_code == 200, diff_res.text
    body = diff_res.json()
    assert body["from_version"] == 1 and body["to_version"] == 2
    assert body["stats"]["added"] >= 2 and body["stats"]["removed"] >= 1
    assert any(line["type"] == "add" and "Plazo 60 dias" in line["text"] for line in body["lines"])
    assert any(line["type"] == "remove" and "Plazo 30 dias" in line["text"] for line in body["lines"])

    # Unknown version returns 404; outsider receives 403
    assert (
        client.get(
            f"/api/v1/documents/{doc_id}/versions/diff?organization_id={owner.org}&from_version=99",
            headers=owner.headers,
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/documents/{doc_id}/versions/diff?organization_id={owner.org}",
            headers=outsider.headers,
        ).status_code
        == 403
    )
