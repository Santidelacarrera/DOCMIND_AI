"""Temporary (not for merge): list the values locate() does not find.

Part 1 uses the evaluation pipeline's own report (real page text, OCR included).
Part 2 uses the pypdf-only dump (scripts/pypdf_compare.py), where scanned pages have no text.
"""

import json
import sys

from app.evaluation import corpus

kind = {s.id: s.kind + ("+" + "+".join(s.tags) if s.tags else "") for s in corpus.SPECS}


def walk(node, path=""):
    if isinstance(node, dict):
        if node.get("status") == "not_found" or node.get("evidence") == "not_found":
            yield path, node
        for k, v in node.items():
            yield from walk(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk(v, f"{path}[{i}]")


report = json.load(open(sys.argv[1]))
print("PIPELINE not_found entries")
for path, node in walk(report):
    print("PIPE", path, json.dumps(node, ensure_ascii=False)[:300])

dump = json.load(open(sys.argv[2]))["docs"]
truth = {s.id: s.truth for s in corpus.SPECS}
rows = []
for key, doc in dump.items():
    for field, (status, _page) in (doc.get("locate") or {}).items():
        if status == "not_found":
            sid = key.split(":", 1)[1]
            value = truth.get(sid, {})
            for part in field.strip(".").replace("[", ".[").split("."):
                if not part:
                    continue
                value = value[int(part[1:-1])] if part.startswith("[") else value.get(part) if isinstance(value, dict) else None
            text_chars = sum(len(p) for p in doc.get("pages", []))
            import re as _re
            digits = _re.sub(r"\D", "", str(value))
            hits = [m.group(0) for p in doc.get("pages", []) for m in _re.finditer(r"[0-9][0-9.\- kK]{4,}", p) if _re.sub(r"\D", "", m.group(0))[:6] == digits[:6]]
            print("CONTEXT", sid, field, hits[:3])
            rows.append((sid, kind.get(sid, "?"), field.strip("."), type(value).__name__, repr(value)[:60], text_chars))
for r in rows:
    print("HARN", " | ".join(map(str, r)))
print("HARN total", len(rows))
