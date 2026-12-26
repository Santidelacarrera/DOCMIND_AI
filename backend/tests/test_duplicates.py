"""Duplicados y casi duplicados (DocuMind 2.0, módulo 4). Datos sintéticos."""

import ast
import importlib.util
import json
import uuid
from pathlib import Path
from typing import Any

from alembic.config import Config
from sqlalchemy import create_engine, inspect, select

from alembic import command
from app import duplicates, worker
from app.db import Base, SessionLocal
from app.evaluation.pdfgen import digital_pdf
from app.models import Document

_TEXT = (
    "el arrendatario pagara mensualmente la renta pactada dentro de los primeros cinco dias de cada mes "
    "mediante transferencia a la cuenta indicada por el arrendador quien emitira el recibo correspondiente "
    "las partes acuerdan que el inmueble se destina exclusivamente a oficinas y que cualquier cambio de destino "
    "requiere autorizacion escrita el arrendatario respondera de los danos causados por su culpa y mantendra "
    "el inmueble en buen estado de conservacion el contrato rige por doce meses renovables por periodos iguales "
    "salvo aviso escrito con sesenta dias de anticipacion documento sintetico para pruebas de duplicados"
)
WORDS = _TEXT.split()


def _lines(words: list[str], per_line: int = 12) -> list[str]:
    return [" ".join(words[i : i + per_line]) for i in range(0, len(words), per_line)]


def _upload(acct: Any, project: str, words: list[str], filename: str, content: bytes | None = None) -> str:
    up = acct.upload(project, content or digital_pdf([_lines(words)]), filename).json()
    worker.process_document.run(up["job_id"])  # type: ignore[attr-defined]
    return str(up["document_id"])


def _dups(acct: Any, document_id: str, headers: Any = None) -> Any:
    return acct.client.get(
        f"/api/v1/documents/{document_id}/duplicates?organization_id={acct.org}", headers=headers or acct.headers
    )


def _by_id(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["document_id"]: c for c in body["candidates"]}


def test_simhash_is_stable_close_for_small_edits_and_far_for_other_text() -> None:
    base = duplicates.simhash([" ".join(WORDS)])
    assert base is not None and base == duplicates.simhash([" ".join(WORDS)])
    assert -(1 << 63) <= base < (1 << 63)
    edited = list(WORDS)
    edited[10] = "quincena"
    close = duplicates.simhash([" ".join(edited)])
    assert close is not None and duplicates.classify(duplicates.distance(base, close)) is not None
    other = duplicates.simhash([" ".join(reversed(WORDS))])
    assert other is not None and duplicates.classify(duplicates.distance(base, other)) is None
    assert duplicates.simhash(["muy poco texto"]) is None
    # Case, accents and spacing do not change the fingerprint.
    assert duplicates.simhash(["  ".join(w.upper() for w in WORDS)]) == base


def test_key_pairs_need_both_a_folio_and_a_rut() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    rows = [
        (a, "invoice_number", "f-100", None), (a, "rut_emisor", "76.086.428-5", "76086428-5"),
        (b, "phone_number", "f-100", None), (b, "rut_emisor", "76.086.428-5", "76086428-5"),
    ]
    assert duplicates.key_pairs(rows) == {a: {("f-100", "76086428-5")}}


def test_identical_near_and_unrelated_documents(client: Any, register: Any) -> None:
    acct = register()
    first, second = acct.project("uno"), acct.project("dos")
    pdf = digital_pdf([_lines(WORDS)])
    original = _upload(acct, first, WORDS, "contrato.pdf", pdf)
    edited_words = list(WORDS)
    edited_words[5] = "segundos"
    edited = _upload(acct, first, edited_words, "contrato_v2.pdf")
    other = _upload(acct, first, list(reversed(WORDS)), "otro.pdf")
    # The same bytes in another project are allowed on upload; here they are reported as identical.
    same = acct.upload(second, pdf, "copia.pdf").json()
    assert "document_id" in same, same

    response = _dups(acct, original)
    assert response.status_code == 200, response.text
    found = _by_id(response.json())
    assert response.json()["text_fingerprint"] is True
    assert edited in found and found[edited]["reasons"][0] in ("near_identical", "similar")
    assert found[edited]["similarity"] is not None
    assert other not in found
    copy = found.get(str(same["document_id"]))
    assert copy is not None and "identical" in copy["reasons"]
    # Identical first in the ranking.
    assert response.json()["candidates"][0]["document_id"] == str(same["document_id"])


def test_same_folio_and_rut_are_reported_even_with_different_text(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project()
    one = _upload(acct, project, WORDS, "factura_a.pdf")
    two = _upload(acct, project, list(reversed(WORDS)), "factura_b.pdf")

    def patch(document_id: str, name: str, value: object) -> None:
        data = client.get(
            f"/api/v1/documents/{document_id}/extraction?organization_id={acct.org}", headers=acct.headers
        ).json()
        field = next(f for f in data["fields"] if f["name"] == name)
        r = client.patch(
            f"/api/v1/extraction-fields/{field['id']}?organization_id={acct.org}&reason=prueba",
            content=json.dumps(value), headers={**acct.headers, "Content-Type": "application/json"},
        )
        assert r.status_code == 200, r.text

    for doc in (one, two):
        patch(doc, "invoice_number", "F-100")
        patch(doc, "customer_name", "76.086.428-5")
    found = _by_id(_dups(acct, one).json())
    assert found[two]["reasons"] == ["same_key_fields"]
    assert found[two]["shared_keys"] == [{"folio": "f-100", "rut": "76086428-5"}]


# Two different invoices printed from one template (same issuer, other folio and total). SYNTHETIC data.
_INVOICE = (
    "factura electronica sintetica emitida por comercial ejemplo limitada giro venta de articulos de oficina "
    "direccion avenida siempre viva numero cien comuna de prueba ciudad de ejemplo cliente empresa sintetica de "
    "pruebas detalle de la venta resmas de papel carta cajas de lapices pasta azul archivadores de palanca "
    "corchetes y clips condiciones de pago treinta dias desde la emision de la factura forma de pago "
    "transferencia bancaria a la cuenta corriente del emisor documento generado solo para pruebas de duplicados "
    "folio {folio} monto total {total} pesos timbre electronico sintetico verifique este documento en el sitio "
    "de pruebas"
)


def _patch_field(acct: Any, document_id: str, name: str, value: object) -> None:
    data = acct.client.get(
        f"/api/v1/documents/{document_id}/extraction?organization_id={acct.org}", headers=acct.headers
    ).json()
    field = next(f for f in data["fields"] if f["name"] == name)
    r = acct.client.patch(
        f"/api/v1/extraction-fields/{field['id']}?organization_id={acct.org}&reason=prueba",
        content=json.dumps(value), headers={**acct.headers, "Content-Type": "application/json"},
    )
    assert r.status_code == 200, r.text


def test_template_invoices_with_different_folios_are_at_most_similar(client: Any, register: Any) -> None:
    acct = register()
    project = acct.project()
    first_words = _INVOICE.format(folio="1001", total="150000").split()
    second_words = _INVOICE.format(folio="1002", total="238000").split()
    # Precondition: the text alone would call them near-identical.
    a, b = duplicates.simhash([" ".join(first_words)]), duplicates.simhash([" ".join(second_words)])
    assert a is not None and b is not None
    assert duplicates.classify(duplicates.distance(a, b)) == "near_identical"

    one = _upload(acct, project, first_words, "factura_1001.pdf")
    two = _upload(acct, project, second_words, "factura_1002.pdf")
    # Without folios in the extraction (the mock gives both TEST-001) the text signal stands.
    found = _by_id(_dups(acct, one).json())
    assert found[two]["reasons"] == ["near_identical"]
    assert found[two]["different_key_fields"] == []

    _patch_field(acct, one, "invoice_number", "1001")
    _patch_field(acct, two, "invoice_number", "1002")
    found = _by_id(_dups(acct, one).json())
    assert found[two]["reasons"] == ["similar"]
    assert found[two]["different_key_fields"] == ["folio"]
    assert found[two]["distance_bits"] == duplicates.distance(a, b)

    _patch_field(acct, two, "total_amount", 238000)
    found = _by_id(_dups(acct, two).json())
    assert found[one]["reasons"] == ["similar"]
    assert found[one]["different_key_fields"] == ["folio", "total"]

    # Same folio again: the text match is near-identical again and nothing is marked as different
    # (the total still differs, which is shown but does not lower the match).
    _patch_field(acct, two, "invoice_number", "1001")
    found = _by_id(_dups(acct, one).json())
    assert found[two]["reasons"] == ["near_identical"]
    assert found[two]["different_key_fields"] == ["total"]


def test_key_values_and_guard() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    rows = [
        (a, "invoice_number", "f-1", None), (a, "total_amount", "15000", 15000.0),
        (a, "folio_total", "f-9", None),  # a folio, never read as a total
        (b, "numero_factura", "f-2", None), (b, "monto_total", "15000", 15000.0),
        (b, "customer_name", "x", None),
    ]
    keys = duplicates.key_values(rows)
    assert keys[a] == {"folio": {"f-1", "f-9"}, "total": {15000.0}}
    assert keys[b] == {"folio": {"f-2"}, "total": {15000.0}}
    assert duplicates.different_key_fields(keys[a], keys[b]) == ["folio"]
    assert duplicates.different_key_fields(keys[a], {}) == []
    assert duplicates.guard_text_kind("near_identical", ["folio"]) == "similar"
    assert duplicates.guard_text_kind("near_identical", ["total"]) == "near_identical"
    assert duplicates.guard_text_kind("similar", ["folio"]) == "similar"


def test_migration_0020_keeps_its_own_copy_of_simhash() -> None:
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0020_document_text_simhash.py"
    imported = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "app" not in imported, imported
    spec = importlib.util.spec_from_file_location("migration_0020", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    samples = [
        [" ".join(WORDS)],
        [" ".join(reversed(WORDS))],
        ["  ".join(w.upper() for w in WORDS)],
        [_INVOICE.format(folio="1001", total="150000"), "Página dos: Ñandú, acción, cédula ÁRBOL."],
        ["muy poco texto"],
        [""],
        [" ".join(f"palabra{i}" for i in range(25_000))],
    ]
    for pages in samples:
        assert module.simhash(pages) == duplicates.simhash(pages)


def test_deleted_and_other_organizations_documents_are_never_candidates(client: Any, register: Any) -> None:
    owner = register("tenant-a")
    other = register("tenant-b")
    mine = _upload(owner, owner.project(), WORDS, "a.pdf")
    deleted = _upload(owner, owner.project("b"), WORDS, "b.pdf")
    theirs = _upload(other, other.project(), WORDS, "c.pdf")
    assert client.delete(f"/api/v1/documents/{deleted}?organization_id={owner.org}", headers=owner.headers).status_code == 204
    found = _by_id(_dups(owner, mine).json())
    assert deleted not in found and theirs not in found
    # Another organization cannot ask about my document, with its org id or with mine.
    assert client.get(
        f"/api/v1/documents/{mine}/duplicates?organization_id={other.org}", headers=other.headers
    ).status_code == 404
    assert client.get(
        f"/api/v1/documents/{mine}/duplicates?organization_id={owner.org}", headers=other.headers
    ).status_code in (403, 404)


def test_alembic_0020_backfills_the_fingerprint_and_downgrades(
    client: Any, register: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    from app.core import settings

    acct = register()
    document_id = uuid.UUID(_upload(acct, acct.project(), WORDS, "a.pdf"))
    with SessionLocal() as db:
        source = db.get_bind()
        stored = db.get(Document, document_id)
        assert stored is not None and stored.text_simhash is not None
        expected = stored.text_simhash
    db_url = f"sqlite:///{(tmp_path / 'mig0020.db').as_posix()}"
    copy = create_engine(db_url)
    Base.metadata.create_all(copy)
    with source.connect() as src, copy.begin() as dst:
        for table in Base.metadata.sorted_tables:
            rows = [dict(r._mapping) for r in src.execute(table.select())]
            if table.name == "documents":
                rows = [{**r, "text_simhash": None} for r in rows]
            if rows:
                dst.execute(table.insert(), rows)
    monkeypatch.setenv("DATABASE_URL", db_url)
    settings.cache_clear()
    try:
        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", db_url)
        command.stamp(cfg, "0020_document_text_simhash")
        command.downgrade(cfg, "0019_extraction_field_corrections")
        assert "text_simhash" not in {c["name"] for c in inspect(create_engine(db_url)).get_columns("documents")}
        command.upgrade(cfg, "head")
        table = Document.__table__
        with create_engine(db_url).connect() as conn:
            value = conn.execute(select(table.c.text_simhash).where(table.c.id == document_id)).scalar_one()
        assert value == expected
    finally:
        monkeypatch.undo()
        settings.cache_clear()
