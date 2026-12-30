"""LLM_PROVIDER=rules (extraction by label rules, no model) and scripts/seed_demo.py, which fills a running
DocuMind with a fictitious company through the public API. Everything here is synthetic."""

import importlib.util
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError
from qdrant_client import QdrantClient

from app import main, processing, vector_index, worker
from app.core import Settings, settings
from app.evaluation.baseline import FIELDS, RuleBasedProvider
from app.ingestion.embeddings import HashingEmbedder
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.vectorstore import QdrantStore
from app.intelligence import SCHEMA_TEMPLATES
from app.rag.generation import ExtractiveGenerator, build_generator
from tests.conftest import PASSWORD as REGISTERED
from tests.test_staging_settings import staging_settings

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "seed_demo.py"
EMAIL = "demo-prueba@example.com"
PASSWORD = "clave-solo-de-esta-prueba-9"


@pytest.fixture
def seed_demo(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(sys, "path", list(sys.path))  # the script adds its own folder
    spec = importlib.util.spec_from_file_location("seed_demo", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "seed_demo", module)  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------------------------------- the provider


def test_rules_provider_is_chosen_by_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings(), "llm_provider", "rules")
    assert isinstance(processing.llm(), RuleBasedProvider)
    assert processing.llm_model() is None and not processing.price_configured()
    assert isinstance(build_generator("rules"), ExtractiveGenerator)  # never a network client


@pytest.mark.parametrize("environment", ["staging", "production", "prod"])
def test_rules_provider_is_refused_outside_development(environment: str) -> None:
    with pytest.raises(ValidationError, match="LLM_PROVIDER=rules is for development and demos only"):
        staging_settings(environment=environment, llm_provider="rules")


def test_rules_provider_is_accepted_in_development() -> None:
    assert Settings(_env_file=None, environment="development", llm_provider="rules").llm_provider == "rules"


def _extract(text: str, names: list[str]) -> dict[str, tuple[Any, float]]:
    schema = processing.extraction_envelope({"type": "object", "properties": {n: {} for n in names}})
    out = RuleBasedProvider().extract(text, schema)
    return {n: (out["fields"][n], out["confidence"][n]) for n in names}


def test_a_field_named_like_a_method_is_just_missing() -> None:
    names = ["amount", "text_field", "date_field", "printed_rut", "missing", "_init__", "vendor name", ""]
    assert set(_extract("Total: $ 1.000", names).values()) == {(None, 0.0)}


def test_every_listed_field_has_its_rule() -> None:
    assert all(callable(getattr(RuleBasedProvider, f"_{name}")) for name in FIELDS)
    for template in ("dte_cl", "contract"):
        assert set(SCHEMA_TEMPLATES[template]["json_schema"]["properties"]) <= FIELDS


def test_a_label_that_is_not_printed_differs_from_one_that_cannot_be_read() -> None:
    boleta = _extract("BOLETA ELECTRÓNICA\nFolio: 12\nTotal: $ 500", ["iva", "folio", "emisor_rut"])
    assert boleta["iva"] == (None, 0.9)  # a boleta prints no IVA: nothing to review
    assert boleta["emisor_rut"] == (None, 0.0)  # every tax document has an issuer RUT: a person looks
    assert _extract("IVA: ilegible", ["iva"])["iva"] == (None, 0.0)


def test_a_rut_with_a_wrong_check_digit_is_returned_as_printed_with_a_low_score() -> None:
    assert _extract("RUT receptor: 77.654.321-8", ["receptor_rut"])["receptor_rut"] == ("77.654.321-8", 0.5)
    assert _extract("RUT receptor: 77.654.321-7", ["receptor_rut"])["receptor_rut"] == ("77654321-7", 0.95)


# --------------------------------------------------------------------------------------- the script


@pytest.mark.parametrize("url", ["http://localhost:8000", "http://127.0.0.1:8000", "http://[::1]:8000"])
def test_this_machine_is_accepted(seed_demo: Any, url: str) -> None:
    assert seed_demo.check_host(url, False) is True


@pytest.mark.parametrize("url", [
    "https://demo.example.com", "http://localhost@demo.example.com", "http://localhost.example.com",
    "http://10.0.0.5:8000", "http://0.0.0.0:8000",
])
def test_another_host_needs_the_explicit_option(seed_demo: Any, url: str) -> None:
    with pytest.raises(seed_demo.SeedError, match="--allow-remote"):
        seed_demo.check_host(url, False)
    assert seed_demo.check_host(url, True) is False
    assert seed_demo.main(["--base-url", url]) == 2


@pytest.fixture
def running_server(client: Any, monkeypatch: pytest.MonkeyPatch, seed_demo: Any) -> Any:
    """The API with ``LLM_PROVIDER=rules`` and an in-memory index; the worker runs the queued jobs while the
    script sleeps between polls, as a separate process would."""
    store = QdrantStore(QdrantClient(":memory:"), "seed_demo_test")
    pipeline = IngestionPipeline(store, HashingEmbedder(256))
    monkeypatch.setattr(settings(), "llm_provider", "rules")
    monkeypatch.setattr(settings(), "qdrant_url", "http://in-memory")
    monkeypatch.setattr(settings(), "conversation_encryption_key", SecretStr("seed-demo-secret-0123456789"))
    monkeypatch.setattr(vector_index, "get_store", lambda: store)
    monkeypatch.setattr(vector_index, "get_pipeline", lambda: pipeline)
    monkeypatch.setattr(worker, "_enqueue_index", lambda org, doc: vector_index.index_document(str(org), str(doc)))

    today = datetime.now(UTC).date()
    scanned = seed_demo._plain(seed_demo._dte(
        seed_demo.HARDWARE, "FACTURA ELECTRÓNICA", 9034, today - timedelta(days=24), seed_demo._afecta(1_200_000),
        due=today + timedelta(days=16), detail="Materiales de bodega"))

    class ScanOCR:
        def extract_pages(self, content: bytes, page_numbers: list[int] | None = None) -> list[str]:
            return ["\n".join(page) for page in scanned]

    monkeypatch.setattr(worker, "TesseractProvider", ScanOCR)

    def work(_seconds: float) -> None:
        queued = main.queued_jobs  # type: ignore[attr-defined]
        while queued:
            worker.process_document.run(queued.pop(0))  # type: ignore[attr-defined]

    monkeypatch.setattr(seed_demo, "time", SimpleNamespace(sleep=work, monotonic=time.monotonic))
    return client


def _sign_in(client: Any) -> tuple[dict[str, str], str]:
    token = client.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()["access_token"]
    client.cookies.clear()
    headers = {"Authorization": f"Bearer {token}"}
    return headers, client.get("/api/v1/organizations", headers=headers).json()[0]["id"]


def test_the_demo_fills_every_screen_and_can_be_repeated(running_server: Any, seed_demo: Any, capsys: Any) -> None:
    client = running_server
    today = datetime.now(UTC).date()
    assert seed_demo.seed(client, email=EMAIL, password=PASSWORD, today=today, ask_timeout=5) == 0
    printed = capsys.readouterr().out
    assert "Demo lista" in printed and "responde con su cita" in printed
    assert PASSWORD not in printed

    headers, org = _sign_in(client)

    def get(path: str, **params: Any) -> Any:
        response = client.get(f"/api/v1/{path}", params={"organization_id": org, **params}, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    documents = {d["filename"]: d for d in get("documents")}
    assert set(documents) == {d.filename for d in seed_demo.demo_documents(today)}
    assert {d["status"] for d in documents.values()} == {"COMPLETED"}
    # The free plan's 20 pages a month leave room to upload something live.
    assert sum(d["pages"] for d in documents.values()) <= 17

    invoice = get(f"documents/{documents['factura_andes_4512.pdf']['id']}/extraction")
    values = {f["name"]: f["value"] for f in invoice["fields"]}
    assert values["emisor_rut"] == "76123456-0" and values["receptor_rut"] == "77654321-7"
    assert (values["monto_neto"], values["iva"], values["monto_total"]) == (1_000_000, 190_000, 1_190_000)
    assert values["fecha_vencimiento"] == (today - timedelta(days=65)).isoformat()
    # Shown as rules, not as a model, and free.
    assert invoice["method"]["kind"] == "rules"
    assert (invoice["model"]["provider"], invoice["model"]["name"]) == ("rules", None)
    assert not invoice["model"]["estimated_cost_usd"]

    review = {row["filename"]: row["flagged_fields"] for row in get("review/queue")}
    assert review["factura_transportes_1207_rut_invalido.pdf"] == ["receptor_rut"]
    assert "contrato_mantencion_andes.pdf" in review and "factura_andes_4512.pdf" not in review

    finance = get("finance/summary")
    assert finance["kpis"]["count"] == 11 and finance["kpis"]["credit_notes"] == 1
    assert len(finance["top_suppliers"]) == 6 and len(finance["monthly"]) >= 3
    assert [o["filename"] for o in get("finance/outliers")["outliers"]] == ["factura_andes_4640_equipos.pdf"]

    tax = get("tax/cl/review")
    assert tax["summary"]["by_type"] == {"folio_repetido": 1, "iva_descuadre": 1, "rut_invalido": 1}
    assert get("tax/cl/purchase-book")["documents_included"] == 10  # all but the one with the wrong RUT

    notices = get("alerts/notifications", limit=100)["items"]
    assert {n["payload"]["kind"] for n in notices} == {"date_due", "field_threshold", "low_confidence"}
    upcoming = get("calendar", **{"from": today.isoformat(), "to": (today + timedelta(days=70)).isoformat()})
    assert upcoming["total"] >= 6
    contract = documents["contrato_mantencion_andes.pdf"]["id"]
    assert {"multas", "renovacion_automatica"} <= {f["category"] for f in get(f"documents/{contract}/contract-risks")["findings"]}

    chat = client.post(f"/api/v1/assistant/chat?organization_id={org}", headers=headers, json={"question": seed_demo.QUESTION})
    assert chat.status_code == 200 and seed_demo.ANSWER in chat.json()["answer"]

    # The step of the script where a person corrects the wrong RUT: the invoice enters the purchase book.
    wrong = documents["factura_transportes_1207_rut_invalido.pdf"]["id"]
    field = next(f for f in get(f"documents/{wrong}/extraction")["fields"] if f["name"] == "receptor_rut")
    assert field["value"] == "77.654.321-8" and field["needs_review"]
    fixed = client.patch(f"/api/v1/extraction-fields/{field['id']}?organization_id={org}&reason=RUT+mal+impreso",
                         headers=headers, json="77654321-7")
    assert fixed.status_code == 200, fixed.text
    assert get("tax/cl/purchase-book")["documents_included"] == 11
    assert "rut_invalido" not in get("tax/cl/review")["summary"]["by_type"]

    # Again, another day: the same files by name, so nothing is uploaded or created twice.
    assert seed_demo.seed(client, email=EMAIL, password=PASSWORD, today=today + timedelta(days=1), ask_timeout=5) == 0
    assert "subido:" not in capsys.readouterr().out
    assert len(get("documents")) == len(documents)
    assert len(get("projects")) == 2 and len(get("schemas")) == 3 and len(get("alerts/rules")) == 3

    # The account exists and the password is another one: say so, never create a second one.
    with pytest.raises(seed_demo.SeedError, match="ya existe"):
        seed_demo.seed(client, email=EMAIL, password="otra-clave-de-prueba-123")


def test_the_password_is_asked_for_and_never_printed(
    running_server: Any, seed_demo: Any, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert seed_demo.main([]) == 2
    assert "--password o DEMO_PASSWORD" in capsys.readouterr().err
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(seed_demo.getpass, "getpass", lambda prompt: PASSWORD)
    assert seed_demo.ask_password(EMAIL) == PASSWORD
    seed_demo.sign_in(seed_demo.Api(running_server), EMAIL, PASSWORD)
    assert PASSWORD not in capsys.readouterr().out


def test_an_account_without_the_demo_organization_is_left_alone(
    running_server: Any, seed_demo: Any, register: Any
) -> None:
    account = register("empresa-de-otro")
    with pytest.raises(seed_demo.SeedError, match="no es de demo"):
        seed_demo.seed(running_server, email=account.email, password=REGISTERED)
    listed = running_server.get(f"/api/v1/projects?organization_id={account.org}", headers=account.headers)
    assert listed.json() == []


def test_the_fixed_values_of_mock_stop_the_demo(
    running_server: Any, seed_demo: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings(), "llm_provider", "mock")
    with pytest.raises(seed_demo.SeedError, match="LLM_PROVIDER=rules"):
        seed_demo.seed(running_server, email=EMAIL, password=PASSWORD)


def test_a_document_that_fails_is_reported(
    running_server: Any, seed_demo: Any, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    class NoOCR:
        def extract_pages(self, content: bytes, page_numbers: list[int] | None = None) -> list[str]:
            raise RuntimeError("tesseract is not installed")

    monkeypatch.setattr(worker, "TesseractProvider", NoOCR)
    assert seed_demo.seed(running_server, email=EMAIL, password=PASSWORD, ask_timeout=5) == 1
    printed = capsys.readouterr().out
    assert "FAILED (OCR_FAILED)" in printed and "--no-scan" in printed
