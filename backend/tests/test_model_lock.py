"""The API and the worker check the local embedding model against models.lock.json when they first build
it (mejora 25): CI measured one model, and the deployed cache must hold that one."""

import hashlib
from pathlib import Path

import pytest

from app import model_lock
from app.core import settings
from app.ingestion.embeddings import EmbedderUnavailable, build_embedder

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
SOURCE = "Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q"


def _cache(tmp_path: Path, weights: bytes) -> Path:
    snapshot = tmp_path / ("models--" + SOURCE.replace("/", "--")) / "snapshots" / "abc"
    snapshot.mkdir(parents=True)
    (snapshot / "model_optimized.onnx").write_bytes(weights)
    return tmp_path


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    lock = {MODEL: {"source": SOURCE, "files_sha256": {"model_optimized.onnx": hashlib.sha256(b"v1").hexdigest()}}}
    monkeypatch.setattr(model_lock, "load_lock", lambda path=model_lock.LOCK: lock)
    model_lock.verify.cache_clear()
    yield
    model_lock.verify.cache_clear()
    settings.cache_clear()


def test_a_matching_model_passes_and_is_checked_once_per_process(tmp_path) -> None:
    cache = str(_cache(tmp_path, b"v1"))
    assert model_lock.verify(cache, MODEL, "enforce") is None
    model_lock.verify(cache, MODEL, "enforce")
    assert model_lock.verify.cache_info().hits == 1  # the files are hashed once


def test_warn_logs_and_enforce_refuses(tmp_path, caplog) -> None:
    cache = str(_cache(tmp_path, b"tampered"))
    with caplog.at_level("ERROR", logger="docmind.model_lock"):
        problem = model_lock.verify(cache, MODEL, "warn")
    assert problem and "differ from the lock" in problem
    assert any("does not match models.lock.json" in r.getMessage() for r in caplog.records)
    with pytest.raises(ValueError, match="MODEL_LOCK_MISMATCH"):
        model_lock.verify(cache, MODEL, "enforce")
    assert model_lock.verify(cache, MODEL, "off") is None


def test_a_model_missing_from_the_lock_is_a_problem_too(tmp_path) -> None:
    assert "not in the lock" in model_lock.verify(str(_cache(tmp_path, b"v1")), "other/model", "warn")


def test_the_embedder_is_not_built_from_a_mismatched_cache_under_enforce(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("EMBEDDING_PROVIDER", "local")
    monkeypatch.setenv("EMBEDDING_MODEL", MODEL)
    monkeypatch.setenv("EMBEDDING_CACHE_DIR", str(_cache(tmp_path, b"tampered")))
    monkeypatch.setenv("MODEL_LOCK_POLICY", "enforce")
    settings.cache_clear()
    with pytest.raises(EmbedderUnavailable, match="MODEL_LOCK_MISMATCH"):
        build_embedder(settings())


def test_the_committed_lock_is_the_one_the_app_reads() -> None:
    assert model_lock.LOCK == Path(__file__).resolve().parents[1] / "models.lock.json"
