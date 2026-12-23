"""The API and the worker check the local embedding model against models.lock.json when they first build
it (mejora 25): CI measured one model, and the deployed cache must hold that one."""

import hashlib
import json
from pathlib import Path
from typing import ClassVar

import pytest

from app import model_lock
from app.core import settings
from app.ingestion.embeddings import EmbedderUnavailable, build_embedder

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
SOURCE = "Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q"
_REAL_LOAD_LOCK = model_lock.load_lock  # the fixture below replaces it in each test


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


def _local(monkeypatch, policy: str, *, local_files_only: bool = True) -> None:
    monkeypatch.setenv("EMBEDDING_PROVIDER", "local")
    monkeypatch.setenv("EMBEDDING_MODEL", MODEL)
    monkeypatch.setenv("MODEL_LOCK_POLICY", policy)
    monkeypatch.setenv("EMBEDDING_LOCAL_FILES_ONLY", "true" if local_files_only else "false")
    monkeypatch.delenv("EMBEDDING_CACHE_DIR", raising=False)
    settings.cache_clear()


class _FakeLocal:
    """Stands in for fastembed: records where it loads from and, like a download, can write the model."""

    calls: ClassVar[list[str]] = []
    writes: ClassVar[bytes | None] = None

    def __init__(self, model_name: str, *, cache_dir: str, local_files_only: bool) -> None:
        _FakeLocal.calls.append(cache_dir)
        if _FakeLocal.writes is not None:
            _cache(Path(cache_dir), _FakeLocal.writes)


@pytest.fixture
def fake_local(monkeypatch):
    from app.ingestion import embeddings

    _FakeLocal.calls, _FakeLocal.writes = [], None
    monkeypatch.setattr(embeddings, "LocalEmbedder", _FakeLocal)
    return _FakeLocal


def test_without_embedding_cache_dir_fastembeds_own_folder_is_checked(tmp_path, monkeypatch, fake_local) -> None:
    # QA and security on #168: with no EMBEDDING_CACHE_DIR nothing was checked, even under enforce.
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", str(_cache(tmp_path, b"tampered")))
    _local(monkeypatch, "enforce")
    with pytest.raises(EmbedderUnavailable, match="MODEL_LOCK_MISMATCH"):
        build_embedder(settings())
    assert fake_local.calls == []  # a model that does not match is never loaded


def test_the_default_folder_is_the_one_fastembed_uses(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("FASTEMBED_CACHE_PATH", raising=False)
    monkeypatch.setattr(model_lock.tempfile, "gettempdir", lambda: str(tmp_path))
    assert model_lock.default_cache_dir() == tmp_path / "fastembed_cache"
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", str(tmp_path / "elsewhere"))
    assert model_lock.default_cache_dir() == tmp_path / "elsewhere"


def test_the_embedder_loads_from_the_folder_it_checked(tmp_path, monkeypatch, fake_local) -> None:
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", str(_cache(tmp_path, b"v1")))
    _local(monkeypatch, "enforce")
    build_embedder(settings())
    assert fake_local.calls == [str(tmp_path)]


def test_a_lock_that_cannot_be_read_is_reported_not_raised_under_warn(tmp_path, monkeypatch, caplog, fake_local) -> None:
    def broken(path=model_lock.LOCK):
        raise json.JSONDecodeError("Expecting value", "", 0)

    monkeypatch.setattr(model_lock, "load_lock", broken)
    cache = str(_cache(tmp_path, b"v1"))
    with caplog.at_level("ERROR", logger="docmind.model_lock"):
        assert "cannot be read" in model_lock.verify(cache, MODEL, "warn")
    with pytest.raises(ValueError, match="MODEL_LOCK_MISMATCH: models.lock.json cannot be read"):
        model_lock.verify(cache, MODEL, "enforce")
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", cache)
    _local(monkeypatch, "warn")
    build_embedder(settings())  # warn: the embedder still loads
    assert fake_local.calls == [cache]


def test_a_real_broken_lock_file_raises_when_read(tmp_path) -> None:
    bad = tmp_path / "models.lock.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        _REAL_LOAD_LOCK(bad)


def test_a_model_fastembed_may_download_is_checked_after_the_download(tmp_path, monkeypatch, fake_local) -> None:
    # QA on #168: with an empty cache and downloads allowed, checking first failed a model not yet fetched.
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", str(tmp_path))
    _local(monkeypatch, "enforce", local_files_only=False)
    fake_local.writes = b"v1"
    build_embedder(settings())
    assert fake_local.calls == [str(tmp_path)]


def test_a_download_that_does_not_match_is_refused_under_enforce(tmp_path, monkeypatch, fake_local) -> None:
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", str(tmp_path))
    _local(monkeypatch, "enforce", local_files_only=False)
    fake_local.writes = b"tampered"
    with pytest.raises(EmbedderUnavailable, match="MODEL_LOCK_MISMATCH"):
        build_embedder(settings())


def test_a_mismatch_says_which_folder_to_remove_and_leaves_the_files(tmp_path, caplog) -> None:
    # Security and QA on #168: a download that does not match stays on disk, so the error says what to remove.
    cache = _cache(tmp_path, b"tampered")
    folder = cache / ("models--" + SOURCE.replace("/", "--"))
    with pytest.raises(ValueError) as exc:
        model_lock.verify(str(cache), MODEL, "enforce")
    assert f"remove {folder}" in str(exc.value) and "fetch_models.py" in str(exc.value)
    assert (folder / "snapshots" / "abc" / "model_optimized.onnx").read_bytes() == b"tampered"
    with caplog.at_level("ERROR", logger="docmind.model_lock"):
        model_lock.verify(str(cache), MODEL, "warn")
    assert any(str(folder) in str(getattr(r, "remedy", "")) for r in caplog.records)
