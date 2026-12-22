"""scripts/fetch_models.py checks every model file against models.lock.json (mejora 16, QA and security
notes on #146): a model that changed upstream or a tampered cache stops before the evaluation gates."""

import hashlib
import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "fetch_models.py"
MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
SOURCE = "Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q"


def _script():
    spec = importlib.util.spec_from_file_location("fetch_models", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _cache(tmp_path: Path, weights: bytes, tokenizer: bytes = b"tokenizer v1") -> Path:
    snapshot = tmp_path / ("models--" + SOURCE.replace("/", "--")) / "snapshots" / "abc"
    snapshot.mkdir(parents=True)
    (snapshot / "model_optimized.onnx").write_bytes(weights)
    (snapshot / "tokenizer.json").write_bytes(tokenizer)
    return tmp_path


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _lock(weights: bytes, tokenizer: bytes = b"tokenizer v1") -> dict:
    return {MODEL: {"source": SOURCE, "files_sha256": {
        "model_optimized.onnx": _sha(weights), "tokenizer.json": _sha(tokenizer)}}}


def test_matching_files_pass_and_changed_files_fail(tmp_path) -> None:
    fm = _script()
    cache = _cache(tmp_path, b"model v1")
    assert fm.check_lock(cache, MODEL, _lock(b"model v1")) is None
    problem = fm.check_lock(cache, MODEL, _lock(b"model v2"))
    assert problem and "model_optimized.onnx" in problem and "differ from the lock" in problem


def test_a_changed_tokenizer_fails_like_changed_weights(tmp_path) -> None:
    fm = _script()
    cache = _cache(tmp_path, b"model v1", tokenizer=b"tokenizer v2")
    problem = fm.check_lock(cache, MODEL, _lock(b"model v1"))
    assert problem and "tokenizer.json" in problem


def test_a_missing_model_folder_fails_and_an_unlisted_model_needs_require(tmp_path) -> None:
    fm = _script()
    assert "differ from the lock" in fm.check_lock(tmp_path, MODEL, _lock(b"model v1"))
    assert fm.check_lock(tmp_path, "BAAI/bge-reranker-v2-m3-int8", _lock(b"model v1")) is None
    assert "not in the lock" in fm.check_lock(tmp_path, "BAAI/bge-reranker-v2-m3-int8", _lock(b"model v1"), require=True)


def test_a_lock_without_hashes_fails_and_shows_what_was_found(tmp_path) -> None:
    fm = _script()
    cache = _cache(tmp_path, b"model v1")
    problem = fm.check_lock(cache, MODEL, {MODEL: {"source": SOURCE, "files_sha256": {}}})
    assert problem and _sha(b"model v1") in problem and "tokenizer.json" in problem


def test_the_committed_lock_pins_the_default_model() -> None:
    from app.core import Settings

    lock = json.loads((SCRIPT.parents[1] / "models.lock.json").read_text(encoding="utf-8"))["models"]
    entry = lock[Settings.model_fields["embedding_model"].default]
    assert entry["source"] and entry["files_sha256"]
    assert any(name.endswith(".onnx") for name in entry["files_sha256"]) and "tokenizer.json" in entry["files_sha256"]
    assert all(len(h) == 64 and int(h, 16) >= 0 for h in entry["files_sha256"].values())


CURRENT = "a" * 40
OLD = "b" * 40


def _two_snapshots(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / ("models--" + SOURCE.replace("/", "--"))
    for name, weights in ((CURRENT, b"model v1"), (OLD, b"tampered")):
        snapshot = root / "snapshots" / name
        snapshot.mkdir(parents=True)
        (snapshot / "model_optimized.onnx").write_bytes(weights)
        (snapshot / "tokenizer.json").write_bytes(b"tokenizer v1")
    return tmp_path, root


def test_only_the_snapshot_refs_main_points_at_is_checked(tmp_path) -> None:
    fm = _script()
    cache, root = _two_snapshots(tmp_path)
    # Two revisions and nothing saying which is current: refused, not compared by name.
    problem = fm.check_lock(cache, MODEL, _lock(b"model v1"))
    assert problem and "2 snapshots" in problem
    (root / "refs").mkdir()
    (root / "refs" / "main").write_text(CURRENT + "\n")
    assert fm.check_lock(cache, MODEL, _lock(b"model v1")) is None  # the current one matches
    (root / "refs" / "main").write_text(OLD)
    assert "differ from the lock" in fm.check_lock(cache, MODEL, _lock(b"model v1"))


def test_a_refs_main_that_cannot_be_used_fails_instead_of_falling_back(tmp_path) -> None:
    fm = _script()
    cache = _cache(tmp_path, b"model v1")  # one snapshot, named "abc"
    refs = tmp_path / ("models--" + SOURCE.replace("/", "--")) / "refs"
    refs.mkdir()
    for revision in ("c" * 40, "", ".", "..", "../abc", "abc", "a\\b", "A" * 40):
        (refs / "main").write_text(revision)
        problem = fm.check_lock(cache, MODEL, _lock(b"model v1"))
        assert problem and "refs/main" in problem, revision
