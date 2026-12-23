"""The local models pinned by hash (``backend/models.lock.json``), checked against the model cache.

``scripts/fetch_models.py`` checks them when it provisions or verifies the cache. The API and the worker
check the configured embedding model again when they first build it (``MODEL_LOCK_POLICY``), so what
runs is the model CI measured, not just the one that was downloaded at some point.
"""

import hashlib
import json
import logging
import os
import re
import tempfile
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger("docmind.model_lock")

LOCK = Path(__file__).resolve().parents[1] / "models.lock.json"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _model_dir(cache_path: Path, source: str) -> Path:
    """Where the Hugging Face hub cache keeps ``source`` (``Qdrant/x`` -> ``models--Qdrant--x``)."""
    return cache_path / ("models--" + source.replace("/", "--"))


_REVISION = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")  # a git commit hash, as the hub writes it


class SnapshotError(ValueError):
    """The hub cache holds more than one revision of a model and none is marked as current."""


def _snapshot(cache_path: Path, source: str) -> Path | None:
    """The snapshot folder that is checked: the one ``refs/main`` points at, or the only one.

    Files are compared by name, so two revisions side by side would let a changed file in one
    hide behind the other; with no ``refs/main`` to say which is current, that is refused."""
    root = _model_dir(cache_path, source)
    snapshots = root / "snapshots"
    if not snapshots.is_dir():
        return None
    ref = root / "refs" / "main"
    if ref.exists():
        # When the hub says which revision is current, that one is checked or nothing is: falling back
        # to "the only folder" could verify another revision than the one the hub would load.
        revision = ref.read_text(encoding="utf-8").strip() if ref.is_file() else ""
        if not _REVISION.fullmatch(revision):
            raise SnapshotError(f"{source}: refs/main does not hold a revision hash")
        current = snapshots / revision
        if not current.is_dir():
            raise SnapshotError(f"{source}: refs/main points at {revision}, which is not in the cache")
        return current
    folders = sorted(p for p in snapshots.iterdir() if p.is_dir())
    if len(folders) > 1:
        raise SnapshotError(f"{source} has {len(folders)} snapshots in the cache and no refs/main: "
                            "remove the old ones or download it again")
    return folders[0] if folders else None


def _model_files(cache_path: Path, source: str) -> dict[str, str]:
    """SHA-256 of every file of ``source``'s current snapshot in the hub cache, by its name
    (``model_optimized.onnx``, ``tokenizer.json``, ``config.json``...). The tokenizer and the config
    change the vectors as much as the weights do, so all of them are pinned."""
    snapshot = _snapshot(cache_path, source)
    files: dict[str, str] = {}
    if snapshot is not None:
        for path in sorted(snapshot.rglob("*")):
            if path.is_file():  # the hub links snapshot files to blobs: is_file follows the link
                files[path.relative_to(snapshot).as_posix()] = _sha256_file(path)
    return files


def check_lock(cache_path: Path, model: str, lock: dict[str, object], *, require: bool = False) -> str | None:
    """None when ``model``'s files match the lock, else what differs. A model the lock does not list
    fails with ``require`` (CI) and is otherwise reported by the caller as unchecked."""
    entry = lock.get(model)
    if not isinstance(entry, dict):
        return f"{model} is not in the lock" if require else None
    source = str(entry.get("source", ""))
    wanted = {str(k): str(v) for k, v in dict(entry.get("files_sha256") or {}).items()}
    try:
        found = _model_files(cache_path, source) if source else {}
    except SnapshotError as exc:
        return str(exc)
    if not wanted:
        return f"the lock has no hashes for {model}; found {json.dumps(found, sort_keys=True)}"
    if found != wanted:
        changed = sorted(set(found) ^ set(wanted) | {k for k in found.keys() & wanted.keys() if found[k] != wanted[k]})
        return f"{model}: files {changed} differ from the lock; found {json.dumps(found, sort_keys=True)}"
    return None


def load_lock(path: Path = LOCK) -> dict[str, object]:
    """The ``models`` table of the lock file, or {} when there is no lock file."""
    if not path.exists():
        return {}
    models = json.loads(path.read_text(encoding="utf-8")).get("models", {})
    return models if isinstance(models, dict) else {}


def fingerprint(model: str, lock: dict[str, object] | None = None) -> str | None:
    """A short hash over everything the lock pins for ``model``: every file (weights, tokenizer,
    configuration), the hub repository it comes from and the fastembed version that loads it, so a
    measurement can name the exact model it ran with. None when the lock does not list the model. A change
    to any of these gives another fingerprint."""
    entry = (load_lock() if lock is None else lock).get(model)
    files = dict(entry.get("files_sha256") or {}) if isinstance(entry, dict) else {}
    if not isinstance(entry, dict) or not files:
        return None
    pinned = {
        "files_sha256": {str(k): str(v) for k, v in files.items()},
        "source": str(entry.get("source", "")),
        "fastembed": str(entry.get("fastembed", "")),
    }
    canonical = json.dumps(pinned, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def default_cache_dir() -> Path:
    """Where fastembed keeps its models when ``EMBEDDING_CACHE_DIR`` is not set: ``FASTEMBED_CACHE_PATH``,
    else ``fastembed_cache`` in the system's temp directory (as ``fastembed.common.utils.define_cache_dir``)."""
    return Path(os.getenv("FASTEMBED_CACHE_PATH") or os.path.join(tempfile.gettempdir(), "fastembed_cache"))


def is_cached(cache_dir: str, model: str) -> bool:
    """Whether the cache already holds a snapshot of ``model``. A model the lock does not list (or a lock
    that cannot be read) counts as cached, so that :func:`verify` runs and reports it."""
    try:
        entry = load_lock().get(model)
    except (OSError, ValueError):
        return True
    if not isinstance(entry, dict) or not entry.get("source"):
        return True
    snapshots = _model_dir(Path(cache_dir), str(entry["source"])) / "snapshots"
    return snapshots.is_dir() and any(p.is_dir() for p in snapshots.iterdir())


@lru_cache(maxsize=8)
def verify(cache_dir: str, model: str, policy: str) -> str | None:
    """Check ``model`` in ``cache_dir`` against the lock once per process (hashing the files takes a
    moment). ``off`` skips it; ``warn`` logs a problem and returns it; ``enforce`` raises. A lock file
    that cannot be read is such a problem too: with ``warn`` the model still loads."""
    if policy == "off":
        return None
    try:
        problem = check_lock(Path(cache_dir), model, load_lock(), require=True)
    except (OSError, TypeError, ValueError) as exc:  # broken JSON, wrong shape, unreadable file
        problem = f"models.lock.json cannot be read: {exc}"
    if problem is None:
        return None
    remedy = _remedy(cache_dir, model)
    if policy == "enforce":
        raise ValueError(f"MODEL_LOCK_MISMATCH: {problem}; {remedy}")
    logger.error("local model does not match models.lock.json",
                 extra={"model": model, "problem": problem, "remedy": remedy})
    return problem


def _remedy(cache_dir: str, model: str) -> str:
    """What an operator does about a mismatch. The files are left in place: deleting a shared cache from a
    running process could pull it from under another worker, and the next start would refuse it anyway."""
    try:
        entry = load_lock().get(model)
    except (OSError, ValueError):
        entry = None
    folder = _model_dir(Path(cache_dir), str(entry["source"])) if isinstance(entry, dict) and entry.get("source") \
        else Path(cache_dir)
    return f"remove {folder} and run scripts/fetch_models.py, which downloads the model again and checks it"
