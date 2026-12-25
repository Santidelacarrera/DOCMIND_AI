"""Duplicate and near-duplicate detection (DocuMind 2.0, módulo 4).

Three signals, strongest first, all within one organization and the projects the caller can see:

* ``identical``: same SHA-256 of the file bytes (a renamed copy, or the same file in another project);
* ``near_identical`` / ``similar``: the 64-bit SimHash of the extracted text differs in at most
  ``NEAR_BITS`` / ``SIMILAR_BITS`` bits (the same text re-saved, a re-scan with OCR noise);
* ``same_key_fields``: both documents' latest extractions carry the same folio and the same RUT
  (the same invoice uploaded twice as different files).

Nothing here deletes or merges anything: it only reports candidates for a person to decide.
"""

import hashlib
import re
import unicodedata
import uuid
from collections import Counter
from collections.abc import Sequence
from typing import Any

from app.field_index import FOLIO_CONTAINS, FOLIO_EXACT, name_matches

# Measured on a synthetic 93-word contract: one changed word moves the fingerprint 0-6 bits (mean 2.5),
# an unrelated text of the same words in another order about 15-25. Longer documents move less per edit.
NEAR_BITS = 4
SIMILAR_BITS = 10
MIN_WORDS = 20
# Words fingerprinted per document: the first 20.000 (about 40 pages), so a huge file stays fast.
MAX_WORDS = 20_000
# Features: each word and each pair of consecutive words (the pairs keep word order in the fingerprint).
SHINGLES = (1, 2)
_WORD = re.compile(r"\w+", re.UNICODE)


def simhash(pages_text: Sequence[str]) -> int | None:
    """Signed 64-bit SimHash of the text (fits a BIGINT), or None when there are too few words."""
    folded = unicodedata.normalize("NFKD", " ".join(pages_text))
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch)).lower()
    words = _WORD.findall(folded)[:MAX_WORDS]
    if len(words) < MIN_WORDS:
        return None
    features: Counter[str] = Counter()
    for size in SHINGLES:
        features.update(" ".join(words[i : i + size]) for i in range(len(words) - size + 1))
    weights = [0] * 64
    for feature, count in features.items():
        value = int.from_bytes(hashlib.blake2b(feature.encode(), digest_size=8).digest(), "big")
        for bit in range(64):
            weights[bit] += count if value >> bit & 1 else -count
    unsigned = sum(1 << bit for bit in range(64) if weights[bit] > 0)
    return unsigned - (1 << 64) if unsigned >= 1 << 63 else unsigned


def distance(a: int, b: int) -> int:
    return ((a ^ b) & ((1 << 64) - 1)).bit_count()


def classify(bits: int) -> str | None:
    if bits <= NEAR_BITS:
        return "near_identical"
    if bits <= SIMILAR_BITS:
        return "similar"
    return None


def is_folio_field(name: str) -> bool:
    return name_matches(name, FOLIO_CONTAINS, exact=FOLIO_EXACT)


def key_pairs(rows: Sequence[Any]) -> dict[uuid.UUID, set[tuple[str, str]]]:
    """(folio, rut) pairs per document from document_field_index rows (document_id, field_name, value_text, rut)."""
    folios: dict[uuid.UUID, set[str]] = {}
    ruts: dict[uuid.UUID, set[str]] = {}
    for document_id, field_name, value_text, rut in rows:
        if rut:
            ruts.setdefault(document_id, set()).add(rut)
        elif value_text and is_folio_field(field_name):
            folios.setdefault(document_id, set()).add(value_text)
    return {
        doc: {(f, r) for f in folios[doc] for r in ruts.get(doc, set())}
        for doc in folios
        if ruts.get(doc)
    }
