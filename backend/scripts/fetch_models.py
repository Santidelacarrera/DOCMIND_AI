"""Provision the local ONNX models once, with disk-space and SHA-256 integrity checks.

    EMBEDDING_CACHE_DIR=/opt/models EMBEDDING_LOCAL_FILES_ONLY=false python scripts/fetch_models.py

Downloads ``EMBEDDING_MODEL`` (when ``EMBEDDING_PROVIDER=local``) and ``RERANK_MODEL`` (when set) into
``EMBEDDING_CACHE_DIR``, verifies free disk space before downloading, removes incomplete ``.tmp``/``.part``
artifacts, loads each model with ``local_files_only=True``, and writes/verifies ``models_manifest.json``
with SHA-256 checksums of all ONNX artifacts.

``models.lock.json`` (next to this script's parent, ``backend/``) pins each model by the SHA-256 of all
its files (weights, tokenizer, configuration). They are checked on every run, also when the files came from a cache, so a model that
changed upstream or a cache that was tampered with stops here instead of moving the evaluation gates.
Exit codes: 0 ok, 1 a model does not load, 2 no cache directory, 3 low disk space, 4 the download
failed (network or hub: re-run, this is not a quality regression), 5 the files differ from the lock
(or, with ``--require-lock``, a model is not in it). Without it, an unlisted model only gets a warning.
"""

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

LOCK = Path(__file__).resolve().parent.parent / "models.lock.json"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _clean_partial_downloads(cache_path: Path) -> int:
    removed = 0
    for ext in ("*.tmp", "*.part", "*.incomplete"):
        for p in cache_path.rglob(ext):
            if p.is_file():
                p.unlink(missing_ok=True)
                removed += 1
    return removed


def _build_manifest(cache_path: Path) -> dict[str, dict[str, object]]:
    entries: dict[str, dict[str, object]] = {}
    for p in sorted(cache_path.rglob("*.onnx")):
        if p.is_file():
            rel = p.relative_to(cache_path).as_posix()
            entries[rel] = {"size_bytes": p.stat().st_size, "sha256": _sha256_file(p)}
    return entries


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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--min-free-mb", type=int, default=500, help="minimum free disk space in MB")
    parser.add_argument("--verify-only", action="store_true", help="verify existing manifest and offline load only")
    parser.add_argument("--lock", type=Path, default=LOCK, help="models pinned by file SHA-256 (default: backend/models.lock.json)")
    parser.add_argument("--require-lock", action="store_true", help="fail when a model is not in the lock (CI)")
    args = parser.parse_args()

    from app.core import settings
    from app.ingestion.embeddings import EmbedderUnavailable, LocalEmbedder
    from app.rag.rerank import CrossEncoderReranker, RerankerError

    cfg = settings()
    if cfg.embedding_cache_dir is None:
        print("EMBEDDING_CACHE_DIR is not set: models would go to a temporary directory", file=sys.stderr)
        return 2
    cache_path = Path(cfg.embedding_cache_dir)
    cache_path.mkdir(parents=True, exist_ok=True)
    cache = str(cache_path)

    free_mb = shutil.disk_usage(cache_path).free // (1024 * 1024)
    if free_mb < args.min_free_mb:
        print(f"[FAIL] insufficient disk space in {cache}: {free_mb} MB < {args.min_free_mb} MB", file=sys.stderr)
        return 3

    cleaned = _clean_partial_downloads(cache_path)
    if cleaned:
        print(f"[info] cleaned {cleaned} partial download file(s)")

    wanted: list[tuple[str, str]] = []
    if cfg.embedding_provider == "local":
        wanted.append(("embedding", cfg.embedding_model))
    if cfg.rerank_model:
        wanted.append(("rerank", cfg.rerank_model))
    if not wanted:
        print("nothing to fetch: EMBEDDING_PROVIDER is not local and RERANK_MODEL is empty")
        return 0

    manifest_file = cache_path / "models_manifest.json"
    if args.verify_only and manifest_file.exists():
        saved = json.loads(manifest_file.read_text(encoding="utf-8")).get("files", {})
        current = _build_manifest(cache_path)
        if saved != current:
            print("[FAIL] ONNX checksum mismatch against models_manifest.json", file=sys.stderr)
            return 1

    lock = json.loads(args.lock.read_text(encoding="utf-8")).get("models", {}) if args.lock.exists() else {}
    failed = False
    modes = (True,) if args.verify_only else (cfg.embedding_local_files_only, True)
    for kind, model in wanted:
        for offline in modes:
            try:
                if kind == "embedding":
                    LocalEmbedder(model, cache_dir=cache, local_files_only=offline)
                else:
                    CrossEncoderReranker(model, cache_dir=cache, local_files_only=offline)
            except (EmbedderUnavailable, RerankerError) as exc:
                if not offline:
                    print(f"[FAIL] download of {kind} {model} failed: {exc}. This is a network or model hub "
                          "problem, not a quality regression: re-run the job.", file=sys.stderr)
                    return 4
                print(f"[FAIL] {kind} {model} (offline={offline}): {exc}", file=sys.stderr)
                failed = True
                break
        else:
            print(f"[ok] {kind} {model} available offline in {cache}")
            mismatch = check_lock(cache_path, model, lock, require=args.require_lock)
            if mismatch:
                print(f"[FAIL] {mismatch}. If fastembed or the model changed on purpose, update "
                      f"{args.lock.name} in the same pull request and check the semantic evaluation gates.",
                      file=sys.stderr)
                return 5
            if model in lock:
                print(f"[ok] {kind} {model} matches {args.lock.name}")
            else:
                print(f"[warn] {kind} {model} is not in {args.lock.name}: its files are not pinned", file=sys.stderr)

    if not failed:
        files = _build_manifest(cache_path)
        manifest_file.write_text(
            json.dumps({"models": dict(wanted), "files": files}, indent=2),
            encoding="utf-8",
        )
        print(f"[ok] manifest written to {manifest_file} ({len(files)} ONNX artifact(s), free={free_mb} MB)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
