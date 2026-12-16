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
