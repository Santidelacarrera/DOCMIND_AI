"""Clasificación configurable por empresa (DocuMind 2.0, M3). Datos sintéticos, marcados como tales."""

import uuid
from typing import Any

import pytest
from sqlalchemy import select

from app import classification, worker
from app.db import SessionLocal
from app.evaluation.pdfgen import digital_pdf
from app.models import (
    AuditLog,
    ClassificationRule,
    Document,
    DocumentPage,
    OrganizationMember,
    Role,
)
from app.routers import classification as classification_router

SYNTHETIC = "Documento sintetico de prueba (M3)."
# Built-in "invoice" keywords: factura, folio, iva, subtotal.
INVOICE_TEXT = [SYNTHETIC, "Factura electronica folio 991", "Subtotal 10.000 IVA 1.900"]
LEASE_TEXT = [SYNTHETIC, "Orden de compra interna OC-77 del area de bodega", "Proveedor sintetico Ltda."]
NOTHING_TEXT = [SYNTHETIC, "Texto sin palabras clave conocidas, solo relleno neutro."]


# --------------------------------------------------------------------------- unit: the decision


def rule(category: str, keywords: list[str], min_hits: int = 1, priority: int = 0) -> classification.Rule:
    return classification.Rule(category=category, keywords=tuple(keywords), min_hits=min_hits, priority=priority)


def test_org_rule_wins_over_builtin_and_explains_its_keywords() -> None:
    rules = [rule("factura_proveedor", ["factura", "proveedor"])]
    result = classification.classify_with_rules(rules, "doc.pdf", ["Factura del proveedor X", "folio 1 iva"])
    assert (result.category, result.source, result.needs_review) == ("factura_proveedor", "org_rule", False)
    assert result.matched_keywords == ["factura", "proveedor"]
    assert "factura_proveedor" in result.tags and "invoice" not in result.tags
    # Without the organization's rule the built-in one decides, with its own keywords as explanation.
    builtin = classification.classify_with_rules([], "doc.pdf", ["Factura del proveedor X", "folio 1 iva"])
    assert (builtin.category, builtin.source, builtin.needs_review) == ("invoice", "builtin", False)
    assert set(builtin.matched_keywords) >= {"factura", "folio", "iva"}


def test_min_hits_must_be_reached() -> None:
    rules = [rule("orden_compra", ["orden de compra", "bodega", "oc-"], min_hits=3)]
    two = classification.classify_with_rules(rules, "a.pdf", ["orden de compra para bodega"])
    assert two.source == "builtin"
    three = classification.classify_with_rules(rules, "a.pdf", ["orden de compra OC-77 para bodega"])
    assert (three.category, three.source) == ("orden_compra", "org_rule")


def test_more_hits_win_then_priority_breaks_ties() -> None:
    text = ["alfa beta gamma"]
    more = classification.classify_with_rules(
        [rule("dos", ["alfa", "beta"], priority=-50), rule("uno", ["gamma"], priority=50)], "x.txt", text
    )
    assert more.category == "dos" and not more.needs_review
    prio = classification.classify_with_rules(
        [rule("baja", ["alfa"], priority=1), rule("alta", ["beta"], priority=9)], "x.txt", text
    )
    assert prio.category == "alta" and not prio.needs_review
    assert [c["category"] for c in prio.candidates] == ["alta", "baja"]


def test_exact_tie_goes_to_review() -> None:
    result = classification.classify_with_rules(
        [rule("zeta", ["alfa"]), rule("eta", ["beta"])], "x.txt", ["alfa beta"]
    )
    assert result.needs_review and result.source == "org_rule" and result.reason == "tie"
    assert result.category == "eta"  # deterministic: first by name


def test_general_without_hits_goes_to_review() -> None:
    result = classification.classify_with_rules([rule("otra", ["inexistente"])], "x.pdf", ["nada relevante"])
    assert (result.category, result.source, result.needs_review, result.reason) == (
        "general", "builtin", True, "no_match",
    )


def test_text_is_capped_and_only_first_pages_count() -> None:
    far = ["x" * (classification.MAX_TEXT_CHARS + 10) + " clavefinal"]
    assert classification.classify_with_rules([rule("fin", ["clavefinal"])], "a.pdf", far).source == "builtin"
    sixth = ["relleno"] * 5 + ["clavesexta"]
    assert classification.classify_with_rules([rule("seis", ["clavesexta"])], "a.pdf", sixth).source == "builtin"
    # The file name counts too.
    assert classification.classify_with_rules([rule("nombre", ["liquidacion"])], "Liquidacion-01.pdf", [""]).category == "nombre"


def test_rule_validators() -> None:
    assert classification.clean_keywords(["  Orden   de Compra ", "OC"]) == ["orden de compra", "oc"]
    for bad, code in (
        ([], "CLASSIFICATION_KEYWORDS_INVALID"),
        ([f"k{i}" for i in range(51)], "CLASSIFICATION_KEYWORDS_INVALID"),
        (["x" * 81], "CLASSIFICATION_KEYWORD_INVALID"),
        (["  "], "CLASSIFICATION_KEYWORD_INVALID"),
        (["dup", "DUP"], "CLASSIFICATION_KEYWORD_DUPLICATE"),
        (["tab\x00"], "CLASSIFICATION_KEYWORD_INVALID"),
    ):
        with pytest.raises(classification.RuleError) as err:
            classification.clean_keywords(bad)
        assert err.value.code == code
    with pytest.raises(classification.RuleError):
        classification.clean_category("Con Espacios")
    with pytest.raises(classification.RuleError):
        classification.clean_category("a" * 65)
    assert classification.clean_category(" Orden_Compra-2 ") == "orden_compra-2"
    with pytest.raises(classification.RuleError):
        classification.clean_min_hits(True)
    assert classification.may_replace(None, None)
    assert classification.may_replace("x", "builtin") and classification.may_replace("x", "org_rule")
    assert not classification.may_replace("x", "manual")
    assert not classification.may_replace("x", "manual", include_unknown_source=True)
    assert not classification.may_replace("x", None) and classification.may_replace("x", None, include_unknown_source=True)


# --------------------------------------------------------------------------- API helpers


def _upload(acct: Any, project: str, pages: list[str], filename: str = "sintetico.pdf") -> str:
    unique = [*pages, f"Ref {uuid.uuid4().hex[:12]}"]  # distinct bytes: identical uploads are refused
    up = acct.upload(project, digital_pdf([unique]), filename)
    assert up.status_code == 202, up.text
    body = up.json()
    worker.process_document.run(body["job_id"])  # type: ignore[attr-defined]
    return str(body["document_id"])


def _doc(acct: Any, document_id: str, headers: Any = None) -> dict[str, Any]:
    response = acct.client.get(
        f"/api/v1/documents/{document_id}?organization_id={acct.org}", headers=headers or acct.headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _rules_url(acct: Any, suffix: str = "", org: str | None = None) -> str:
    return f"/api/v1/classification/rules{suffix}?organization_id={org or acct.org}"


def _create(acct: Any, **body: Any) -> Any:
    payload = {"category": "orden_compra", "label": "Orden de compra", "keywords": ["orden de compra", "bodega"]}
    payload.update(body)
    return acct.client.post(_rules_url(acct), json=payload, headers=acct.headers)


def _person(client: Any, register: Any, org: str, label: str, role: Role) -> Any:
    acct = register(label)
    user = client.get("/api/v1/auth/me", headers=acct.headers).json()["id"]
    with SessionLocal.begin() as db:
        db.add(OrganizationMember(organization_id=uuid.UUID(org), user_id=uuid.UUID(user), role=role))
    acct.user = user
    acct.org = org
    return acct


def _grant(owner: Any, project: str, user: str, access: str) -> None:
    response = owner.client.put(
        f"/api/v1/projects/{project}/members?organization_id={owner.org}",
        json={"user_id": user, "access": access}, headers=owner.headers,
    )
    assert response.status_code == 200, response.text


def _reprocess(acct: Any, document_id: str) -> None:
    response = acct.client.post(
        f"/api/v1/documents/{document_id}/process?organization_id={acct.org}", headers=acct.headers
    )
    assert response.status_code == 202, response.text
    worker.process_document.run(response.json()["job_id"])  # type: ignore[attr-defined]


# --------------------------------------------------------------------------- API: processing


def test_processing_uses_org_rules_then_builtin_and_flags_uncertain(client, register) -> None:
    acct = register("m3-proc")
    project = acct.project()
    assert _create(acct).status_code == 201
    ruled = _doc(acct, _upload(acct, project, LEASE_TEXT))
    assert (ruled["category"], ruled["category_source"], ruled["category_needs_review"]) == (
        "orden_compra", "org_rule", False,
    )
    builtin = _doc(acct, _upload(acct, project, INVOICE_TEXT))
    assert (builtin["category"], builtin["category_source"]) == ("invoice", "builtin")
    unknown = _doc(acct, _upload(acct, project, NOTHING_TEXT))
    assert (unknown["category"], unknown["category_needs_review"]) == ("general", True)


def test_manual_category_is_never_overwritten_on_reprocess(client, register) -> None:
    acct = register("m3-manual")
    project = acct.project()
    document = _upload(acct, project, INVOICE_TEXT)
    patched = client.patch(
        f"/api/v1/documents/{document}/metadata?organization_id={acct.org}",
        json={"category": "Mi_Categoria"}, headers=acct.headers,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["category"] == "mi_categoria" and patched.json()["category_source"] == "manual"
    assert _create(acct, keywords=["factura"]).status_code == 201
    _reprocess(acct, document)
    after = _doc(acct, document)
    assert (after["category"], after["category_source"], after["category_needs_review"]) == (
        "mi_categoria", "manual", False,
    )
    # An automatic category is re-decided on reprocess (here, by the new rule).
    other = _upload(acct, project, INVOICE_TEXT, "otra.pdf")
    assert _doc(acct, other)["category"] == "orden_compra"
    client.delete(_rules_url(acct, f"/{_rule_id(acct)}"), headers=acct.headers)
    _reprocess(acct, other)
    assert _doc(acct, other)["category"] == "invoice"


def _rule_id(acct: Any, category: str = "orden_compra") -> str:
    rules = acct.client.get(_rules_url(acct), headers=acct.headers).json()["rules"]
    return next(r["id"] for r in rules if r["category"] == category)


def test_patch_clears_review_flag_and_legacy_category_is_kept(client, register) -> None:
    acct = register("m3-patch")
    project = acct.project()
    document = _upload(acct, project, NOTHING_TEXT)
    assert _doc(acct, document)["category_needs_review"] is True
    response = client.patch(
        f"/api/v1/documents/{document}/metadata?organization_id={acct.org}",
        json={"category": "contract"}, headers=acct.headers,
    )
    assert response.status_code == 200
    doc = _doc(acct, document)
    assert (doc["category"], doc["category_source"], doc["category_needs_review"]) == ("contract", "manual", False)
    # A category that predates M3 (no source recorded) is kept by processing, as before.
    with SessionLocal.begin() as db:
        row = db.get(Document, uuid.UUID(document))
        assert row is not None
        row.category, row.category_source = "legado", None
    _reprocess(acct, document)
    assert _doc(acct, document)["category"] == "legado"


# --------------------------------------------------------------------------- API: rules


def test_rule_crud_validations_and_audit(client, register) -> None:
    acct = register("m3-crud")
    created = _create(acct, keywords=["Orden de Compra", "bodega"], min_hits=2, priority=5)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["keywords"] == ["orden de compra", "bodega"] and body["min_hits"] == 2 and body["active"]
    rid = body["id"]
    for bad in (
        {"category": "Con espacio"},
        {"category": "x" * 65},
        {"label": ""},
        {"label": "x" * 121},
        {"keywords": []},
        {"keywords": [f"k{i}" for i in range(51)]},
        {"keywords": ["x" * 81]},
        {"keywords": ["a", "A"]},
        {"min_hits": 0},
        {"min_hits": 21},
        {"priority": 101},
        {"priority": -101},
        {"keywords": ["solo"], "min_hits": 2},
    ):
        response = _create(acct, **{"category": "nueva", **bad})
        assert response.status_code == 422, (bad, response.status_code, response.text)
    assert _create(acct).status_code == 409  # same category twice
    patched = client.patch(_rules_url(acct, f"/{rid}"), json={"active": False, "priority": -3}, headers=acct.headers)
    assert patched.status_code == 200 and patched.json()["active"] is False and patched.json()["priority"] == -3
    assert client.patch(_rules_url(acct, f"/{rid}"), json={"min_hits": 50}, headers=acct.headers).status_code == 422
    assert _create(acct, category="otra").status_code == 201
    taken = client.patch(_rules_url(acct, f"/{rid}"), json={"category": "otra"}, headers=acct.headers)
    assert taken.status_code == 409
    listed = client.get(_rules_url(acct), headers=acct.headers).json()
    assert {r["category"] for r in listed["rules"]} == {"orden_compra", "otra"}
    assert "invoice" in listed["builtin_categories"] and listed["limits"]["max_rules"] == 100
    assert client.delete(_rules_url(acct, f"/{rid}"), headers=acct.headers).status_code == 204
    assert client.delete(_rules_url(acct, f"/{rid}"), headers=acct.headers).status_code == 404
    with SessionLocal() as db:
        actions = set(db.scalars(select(AuditLog.action).where(AuditLog.organization_id == uuid.UUID(acct.org))))
    assert {"classification.rule_create", "classification.rule_update", "classification.rule_delete"} <= actions


def test_rule_limit_per_organization(client, register) -> None:
    acct = register("m3-limit")
    with SessionLocal.begin() as db:
        for i in range(classification.MAX_RULES_PER_ORG):
            db.add(ClassificationRule(
                organization_id=uuid.UUID(acct.org), category=f"c{i}", label=f"C {i}", keywords=[f"k{i}"],
            ))
    response = _create(acct, category="una_mas")
    assert response.status_code == 409 and response.json()["detail"] == "CLASSIFICATION_RULE_LIMIT"


def test_only_admins_change_rules_and_reclassify(client, register) -> None:
    owner = register("m3-roles")
    member = _person(client, register, owner.org, "m3-member", Role.member)
    admin = _person(client, register, owner.org, "m3-admin", Role.admin)
    rid = _create(owner).json()["id"]
    assert client.get(_rules_url(owner), headers=member.headers).status_code == 200
    assert _create(member, category="intento").status_code == 403
    assert client.patch(_rules_url(owner, f"/{rid}"), json={"active": False}, headers=member.headers).status_code == 403
    assert client.delete(_rules_url(owner, f"/{rid}"), headers=member.headers).status_code == 403
    assert client.post(
        f"/api/v1/classification/reclassify?organization_id={owner.org}", json={}, headers=member.headers
    ).status_code == 403
    assert _create(admin, category="del_admin").status_code == 201
    # API keys read rules with documents:read but never change them.
    key = client.post(
        f"/api/v1/api-keys?organization_id={owner.org}&name=k", json=["documents:read", "documents:write"],
        headers=owner.headers,
    ).json()["key"]
    key_headers = {"Authorization": f"Bearer {key}"}
    assert client.get(_rules_url(owner), headers=key_headers).status_code == 200
    assert client.post(
        _rules_url(owner), json={"category": "k", "label": "K", "keywords": ["k"]}, headers=key_headers
    ).status_code == 403


# --------------------------------------------------------------------------- API: dry run


def test_dry_run_with_current_and_proposed_rule_saves_nothing(client, register) -> None:
    acct = register("m3-test")
    project = acct.project()
    document = _upload(acct, project, LEASE_TEXT)
    url = f"/api/v1/classification/test?organization_id={acct.org}"
    current = client.post(url, json={"document_id": document}, headers=acct.headers)
    assert current.status_code == 200, current.text
    assert current.json()["result"]["source"] == "builtin" and current.json()["proposed_rule"] is None
    proposed = client.post(url, json={
        "document_id": document,
        "rule": {"category": "orden_compra", "keywords": ["orden de compra", "bodega", "no-esta"], "min_hits": 2},
    }, headers=acct.headers)
    body = proposed.json()
    assert body["result"]["category"] == "orden_compra" and body["result"]["source"] == "org_rule"
    assert body["proposed_rule"]["matched_keywords"] == ["orden de compra", "bodega"]
    assert body["proposed_rule"]["wins"] and body["proposed_rule"]["reaches_min_hits"]
    assert client.get(_rules_url(acct), headers=acct.headers).json()["rules"] == []
    assert _doc(acct, document)["category"] != "orden_compra"
    bad = client.post(url, json={"document_id": document, "rule": {"category": "X Y", "keywords": ["a"]}}, headers=acct.headers)
    assert bad.status_code == 422
    # Editing: the proposal replaces the stored rule it names.
    rid = _create(acct, keywords=["proveedor"], min_hits=1).json()["id"]
    edit = client.post(url, json={
        "document_id": document, "rule": {"category": "orden_compra", "keywords": ["inexistente"], "rule_id": rid},
    }, headers=acct.headers).json()
    assert edit["result"]["source"] == "builtin" and not edit["proposed_rule"]["reaches_min_hits"]


# --------------------------------------------------------------------------- API: review queue


def test_review_queue_only_visible_live_documents_and_resolution(client, register) -> None:
    owner = register("m3-review")
    p1, p2 = owner.project("p1"), owner.project("p2")
    d1 = _upload(owner, p1, NOTHING_TEXT, "uno.pdf")
    d2 = _upload(owner, p2, NOTHING_TEXT, "dos.pdf")
    d3 = _upload(owner, p1, NOTHING_TEXT, "tres.pdf")
    _upload(owner, p1, INVOICE_TEXT, "factura.pdf")  # clear: not in the queue
    assert client.delete(f"/api/v1/documents/{d3}?organization_id={owner.org}", headers=owner.headers).status_code == 204
    url = f"/api/v1/classification/review?organization_id={owner.org}"
    full = client.get(url, headers=owner.headers).json()
    assert {i["document_id"] for i in full["items"]} == {d1, d2} and full["total"] == 2
    page = client.get(url + "&limit=1", headers=owner.headers).json()
    assert len(page["items"]) == 1 and page["next_offset"] == 1
    assert client.get(url + f"&project_id={p2}", headers=owner.headers).json()["total"] == 1

    reader = _person(client, register, owner.org, "m3-reader", Role.member)
    _grant(owner, p1, reader.user, "read")
    seen = client.get(url, headers=reader.headers).json()
    assert [i["document_id"] for i in seen["items"]] == [d1]
    assert client.get(url + f"&project_id={p2}", headers=reader.headers).json()["total"] == 0
    resolve = f"/api/v1/classification/review/{d1}?organization_id={owner.org}"
    assert client.post(resolve, json={"category": "contract"}, headers=reader.headers).status_code == 403
    hidden = f"/api/v1/classification/review/{d2}?organization_id={owner.org}"
    assert client.post(hidden, json={"category": "contract"}, headers=reader.headers).status_code == 404
    assert client.post(resolve, json={"category": "No Valida"}, headers=owner.headers).status_code == 422
    done = client.post(resolve, json={"category": "contract"}, headers=owner.headers)
    assert done.status_code == 200 and done.json()["previous_category"] == "general"
    doc = _doc(owner, d1)
    assert (doc["category"], doc["category_source"], doc["category_needs_review"]) == ("contract", "manual", False)
    assert client.get(url, headers=owner.headers).json()["total"] == 1
    confirmed = client.post(hidden, json={"category": "general"}, headers=owner.headers)
    assert confirmed.status_code == 200
    with SessionLocal() as db:
        actions = list(db.scalars(select(AuditLog.action).where(AuditLog.target_id.in_([d1, d2]))))
    assert "document.category_change" in actions and "document.category_confirm" in actions


# --------------------------------------------------------------------------- API: reclassify


def test_reclassify_respects_manual_cap_and_unknown_source(client, register, monkeypatch) -> None:
    acct = register("m3-reclass")
    project = acct.project()
    docs = [_upload(acct, project, LEASE_TEXT, f"oc-{i}.pdf") for i in range(3)]
    manual = _upload(acct, project, LEASE_TEXT, "manual.pdf")
    legacy = _upload(acct, project, LEASE_TEXT, "legado.pdf")
    client.patch(
        f"/api/v1/documents/{manual}/metadata?organization_id={acct.org}", json={"category": "propia"}, headers=acct.headers
    )
    with SessionLocal.begin() as db:
        row = db.get(Document, uuid.UUID(legacy))
        assert row is not None
        row.category, row.category_source = "antigua", None
    assert _create(acct).status_code == 201
    monkeypatch.setattr(classification_router, "RECLASSIFY_MAX", 2)
    url = f"/api/v1/classification/reclassify?organization_id={acct.org}"
    first = client.post(url, json={}, headers=acct.headers).json()
    assert first["processed"] == 2 and first["has_more"] and first["next_offset"] == 2 and first["changed"] == 2
    second = client.post(url, json={"offset": 2}, headers=acct.headers).json()
    assert second["has_more"] is False and second["next_offset"] is None
    assert second["changed"] == 1 and second["skipped_unknown_source"] == 1
    assert all(_doc(acct, d)["category"] == "orden_compra" for d in docs)
    assert _doc(acct, manual)["category"] == "propia" and _doc(acct, legacy)["category"] == "antigua"
    again = client.post(url, json={"include_unknown_source": True}, headers=acct.headers).json()
    again2 = client.post(url, json={"include_unknown_source": True, "offset": 2}, headers=acct.headers).json()
    assert again["changed"] + again2["changed"] == 1
    assert _doc(acct, legacy)["category"] == "orden_compra" and _doc(acct, manual)["category"] == "propia"
    # Time budget: a call that runs out of time stops early and says where to continue.
    monkeypatch.setattr(classification_router, "RECLASSIFY_SECONDS", -1.0)
    stopped = client.post(url, json={}, headers=acct.headers).json()
    assert stopped["processed"] == 0 and stopped["has_more"] and stopped["next_offset"] == 0


def test_reclassify_project_filter(client, register) -> None:
    acct = register("m3-reclass-p")
    p1, p2 = acct.project("p1"), acct.project("p2")
    a, b = _upload(acct, p1, LEASE_TEXT), _upload(acct, p2, LEASE_TEXT)
    _create(acct)
    url = f"/api/v1/classification/reclassify?organization_id={acct.org}"
    assert client.post(url, json={"project_id": p1}, headers=acct.headers).json()["changed"] == 1
    assert _doc(acct, a)["category"] == "orden_compra" and _doc(acct, b)["category"] != "orden_compra"
    assert client.post(url, json={"project_id": str(uuid.uuid4())}, headers=acct.headers).status_code == 404


def test_reclassify_uses_file_name_without_pages_and_skips_unprocessed(client, register) -> None:
    acct = register("m3-reclass-empty")
    project = acct.project()
    no_text = _upload(acct, project, NOTHING_TEXT, "bodega-oc.pdf")
    never = _upload(acct, project, NOTHING_TEXT, "nunca.pdf")
    with SessionLocal.begin() as db:
        # Synthetic states: a processed document whose extraction kept no text pages, and one never processed.
        db.query(DocumentPage).filter(DocumentPage.document_id.in_([uuid.UUID(no_text), uuid.UUID(never)])).delete(
            synchronize_session=False
        )
        empty = db.get(Document, uuid.UUID(no_text))
        unprocessed = db.get(Document, uuid.UUID(never))
        assert empty is not None and unprocessed is not None
        empty.page_count = 0
        unprocessed.page_count = None
    assert _create(acct, keywords=["bodega"]).status_code == 201
    result = client.post(
        f"/api/v1/classification/reclassify?organization_id={acct.org}", json={}, headers=acct.headers
    ).json()
    assert result["skipped_unprocessed"] == 1 and result["changed"] == 1
    assert _doc(acct, no_text)["category"] == "orden_compra"
    assert _doc(acct, never)["category"] == "general"


# --------------------------------------------------------------------------- isolation


def test_two_organizations_never_see_each_other(client, register) -> None:
    a, b = register("m3-org-a"), register("m3-org-b")
    pa, pb = a.project(), b.project()
    rid = _create(a, keywords=["orden de compra"]).json()["id"]
    doc_a = _upload(a, pa, NOTHING_TEXT, "secreto-a.pdf")
    doc_a_lease = _upload(a, pa, LEASE_TEXT, "secreto-oc.pdf")
    doc_b = _upload(b, pb, LEASE_TEXT, "b.pdf")
    # A's rule does not classify B's documents.
    assert _doc(b, doc_b)["category_source"] == "builtin"
    # Rules.
    assert client.get(_rules_url(b), headers=b.headers).json()["rules"] == []
    assert client.get(_rules_url(a), headers=b.headers).status_code == 403
    assert client.patch(_rules_url(b, f"/{rid}"), json={"active": False}, headers=b.headers).status_code == 404
    assert client.delete(_rules_url(b, f"/{rid}"), headers=b.headers).status_code == 404
    assert client.patch(_rules_url(a, f"/{rid}"), json={"active": False}, headers=b.headers).status_code == 403
    assert client.delete(_rules_url(a, f"/{rid}"), headers=b.headers).status_code == 403
    # Review queue.
    queue_b = client.get(f"/api/v1/classification/review?organization_id={b.org}", headers=b.headers).json()
    assert doc_a not in {i["document_id"] for i in queue_b["items"]}
    assert client.get(f"/api/v1/classification/review?organization_id={a.org}", headers=b.headers).status_code == 403
    assert client.get(
        f"/api/v1/classification/review?organization_id={b.org}&project_id={pa}", headers=b.headers
    ).json()["total"] == 0
    assert client.post(
        f"/api/v1/classification/review/{doc_a}?organization_id={b.org}", json={"category": "x"}, headers=b.headers
    ).status_code == 404
    # Dry run.
    assert client.post(
        f"/api/v1/classification/test?organization_id={b.org}", json={"document_id": doc_a}, headers=b.headers
    ).status_code == 404
    assert client.post(
        f"/api/v1/classification/test?organization_id={a.org}", json={"document_id": doc_a}, headers=b.headers
    ).status_code == 403
    # Reclassify in B never touches A, and B cannot name A's project.
    before = _doc(a, doc_a_lease)["category"]
    with SessionLocal.begin() as db:
        row = db.get(Document, uuid.UUID(doc_a_lease))
        assert row is not None
        row.category, row.category_source = "invoice", "builtin"
    reclass = client.post(f"/api/v1/classification/reclassify?organization_id={b.org}", json={}, headers=b.headers)
    assert reclass.status_code == 200 and reclass.json()["processed"] == 1
    assert _doc(a, doc_a_lease)["category"] == "invoice"
    assert client.post(
        f"/api/v1/classification/reclassify?organization_id={b.org}", json={"project_id": pa}, headers=b.headers
    ).status_code == 404
    assert before == "orden_compra"
    for response in (
        client.get(_rules_url(b), headers=b.headers),
        client.get(f"/api/v1/classification/review?organization_id={b.org}", headers=b.headers),
    ):
        assert "secreto" not in response.text and "orden_compra" not in response.text
