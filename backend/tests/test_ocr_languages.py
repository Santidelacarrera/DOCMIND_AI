"""A language in ``OCR_LANGUAGES`` that is not installed stops the document with a stable code.

Tesseract alone only prints a warning when at least one of the languages loads, so without the check
``spa+eng`` on a host with no Spanish data reads Spanish scans with the English model.
"""

import logging
import uuid
from typing import Any

import pdf2image
import pytesseract
import pytest
from PIL import Image
from qdrant_client import QdrantClient

from app import worker
from app.core import settings
from app.db import SessionLocal
from app.ingestion.embeddings import HashingEmbedder
from app.ingestion.pipeline import IngestionPipeline, IngestionRefused
from app.ingestion.vectorstore import QdrantStore
from app.models import JobStatus, ProcessingJob
from app.ocr import TesseractProvider
from app.processing import ProcessingError
from tests.conftest import make_pdf
from tests.test_multiformat_ingestion import _png_bytes

WORD = {"text": ["Factura"], "conf": [95], "block_num": [1], "par_num": [1], "line_num": [1]}


@pytest.fixture
def tesseract(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Tesseract with English only, configured for Spanish and English. Returns the ``lang`` of each read."""
    read_with: list[str] = []

    def image_to_data(image: Any, lang: str, **_: Any) -> dict[str, list[Any]]:
        read_with.append(lang)
        return WORD

    monkeypatch.setattr(settings(), "ocr_languages", "spa+eng")
    monkeypatch.setattr(pytesseract, "get_languages", lambda: ["eng", "osd"])
    monkeypatch.setattr(pytesseract, "image_to_data", image_to_data)
    monkeypatch.setattr(pdf2image, "convert_from_bytes", lambda *a, **k: [Image.new("RGB", (10, 10))])
    return read_with


def test_a_missing_language_is_named_in_the_log_and_nothing_is_read(tesseract, caplog) -> None:
    with caplog.at_level(logging.ERROR, logger="docmind.ocr"), pytest.raises(ProcessingError) as error:
        TesseractProvider().extract_images([Image.new("RGB", (10, 10))])
    assert error.value.code == "OCR_LANGUAGE_MISSING" and not error.value.retryable
    assert [r.getMessage() for r in caplog.records] == ["ocr language not installed: spa"]
    assert tesseract == []


def test_installed_languages_are_all_passed_to_tesseract(tesseract, monkeypatch) -> None:
    monkeypatch.setattr(pytesseract, "get_languages", lambda: ["eng", "osd", "spa"])
    assert TesseractProvider().extract_images([Image.new("RGB", (10, 10))]) == ["Factura"]
    assert tesseract == ["spa+eng"]


def test_the_job_fails_once_with_the_code_and_is_not_retried(register, tesseract, monkeypatch) -> None:
    monkeypatch.setattr(worker, "TesseractProvider", TesseractProvider)  # conftest stubs it for every test
    acct = register("idioma")
    body = acct.upload(acct.project(), make_pdf(1)).json()
    worker.process_document.run(body["job_id"])  # type: ignore[attr-defined]
    with SessionLocal() as db:
        job = db.get(ProcessingJob, uuid.UUID(body["job_id"]))
        assert job is not None
        assert (job.status, job.failure_code, job.retry_count) == (JobStatus.failed, "OCR_LANGUAGE_MISSING", 0)
        assert "language is not installed" in (job.failure_message or "")


def test_the_vector_index_refuses_the_document_with_the_same_code(tesseract) -> None:
    pipeline = IngestionPipeline(QdrantStore(QdrantClient(":memory:"), "ocr_lang"), HashingEmbedder(256))
    with pytest.raises(IngestionRefused) as refused:
        pipeline.ingest(tenant_id=str(uuid.uuid4()), document_id=str(uuid.uuid4()), content=_png_bytes(),
                        source_name="factura.png", project_id=str(uuid.uuid4()))
    assert refused.value.code == "OCR_LANGUAGE_MISSING"
