"""Temporary check for the pypdf 6 -> 7 upgrade (PR #136). Not for merge.

Dumps, for every PDF in the evaluation corpus plus a large generated one, what the app gets from
pypdf: per-page text, the inspection findings, whether sanitising works, and where locate() finds
each ground-truth value. Run once per pypdf version and diff the two JSON files.
"""

import json
import os
import sys
import tempfile
from pathlib import Path

work = Path(tempfile.mkdtemp(prefix="pypdf-cmp-"))
os.environ.update(
    ENVIRONMENT="development", DATABASE_URL=f"sqlite:///{(work / 'x.db').as_posix()}",
    LOCAL_STORAGE_PATH=str(work), STORAGE_PROVIDER="local", ANTIVIRUS_PROVIDER="disabled",
    JWT_SECRET="evaluation-secret-evaluation-secret-123", COOKIE_SECURE="false", LLM_PROVIDER="mock", MAX_PDF_PAGES="400",
)

import pypdf

from app.evaluation import corpus
from app.evaluation.pdfgen import digital_pdf
from app.ingestion.pdf import UnsafeDocument, inspect_pdf, sanitize_pdf
from app.processing import ProcessingError, extract_pdf_pages
from app.provenance import locate


def _flatten(prefix: str, value: object) -> list[tuple[str, object]]:
    if isinstance(value, dict):
        return [kv for k, v in value.items() for kv in _flatten(f"{prefix}.{k}", v)]
    if isinstance(value, list):
        return [kv for i, v in enumerate(value) for kv in _flatten(f"{prefix}[{i}]", v)]
    return [(prefix, value)]


def describe(content: bytes, truth: dict) -> dict:
    out: dict = {"bytes": len(content)}
    try:
        pages = extract_pdf_pages(content)
        out["pages"] = pages
    except ProcessingError as exc:
        out["extract_error"] = exc.code
        pages = []
    try:
        f = inspect_pdf(content)
        out["inspect"] = {"pages": f.pages, "active": sorted(f.active), "passive": sorted(f.passive),
                          "metadata_keys": f.metadata_keys, "has_xmp": f.has_xmp}
    except UnsafeDocument as exc:
        out["inspect_error"] = exc.code
    try:
        clean, _ = sanitize_pdf(content, reject_active_content=False)
        out["sanitized_text"] = extract_pdf_pages(clean)
    except (UnsafeDocument, ProcessingError) as exc:
        out["sanitize_error"] = getattr(exc, "code", type(exc).__name__)
    if pages:
        out["locate"] = {}
        for key, value in _flatten("", truth):
            ev = locate(value, pages)
            out["locate"][key] = [ev.status, ev.page]
    return out


docs: dict[str, dict] = {}
for spec in corpus.SPECS:
    docs[f"spec:{spec.id}"] = describe(corpus.render(spec), spec.truth)
for path in sorted((Path(__file__).resolve().parents[1] / "eval_corpus" / "pdfs").glob("*.pdf")):
    docs[f"file:{path.name}"] = describe(path.read_bytes(), {})
big_pages = [p for spec in corpus.SPECS if spec.kind in (corpus.DIGITAL, corpus.MULTIPAGE) for p in spec.pages]
big = digital_pdf((big_pages * (300 // max(len(big_pages), 1) + 1))[:300])
docs["generated:300_pages"] = describe(big, {})
Path(sys.argv[1]).write_text(json.dumps({"pypdf": pypdf.__version__, "docs": docs}, ensure_ascii=False, indent=1))
print(pypdf.__version__, len(docs), "documents")
