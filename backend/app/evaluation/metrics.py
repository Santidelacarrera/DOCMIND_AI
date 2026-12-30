"""Quality metrics. Pure functions: no I/O, no randomness, so results are reproducible."""

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from typing import Any


# --------------------------------------------------------------------------- value matching
def normalize(value: Any) -> Any:
    """Canonical form used to compare an extracted value with the annotation.

    Text is case/whitespace/accent-insensitive; numbers compare to the cent; ``None`` and
    empty strings are both "no value".
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return round(float(value), 2)
    text = unicodedata.normalize("NFKC", str(value)).strip()
    if not text:
        return None
    text = re.sub(r"\s+", " ", text).casefold()
    return text.strip(" .,;:")


def values_match(expected: Any, predicted: Any) -> bool:
    return normalize(expected) == normalize(predicted)


def semantic_match(expected: Any, predicted: Any) -> bool:
    """Same value in a different spelling: a RUT with dots, an amount as text, a date not in ISO.

    Used to attribute an error to *normalization* (the right value, exported in the wrong form)
    rather than to extraction. Never used to count a field as correct.
    """
    if normalize(expected) is None or normalize(predicted) is None:
        return False
    from app import rut
    from app.evaluation.baseline import parse_amount, parse_date

    if isinstance(expected, str) and isinstance(predicted, str):
        a, b = rut.normalize(expected), rut.normalize(predicted)
        if a is not None and a == b:
            return True
        iso, _ = parse_date(predicted)
        if iso is not None and iso == expected.strip():
            return True
    if isinstance(expected, (int, float)) and isinstance(predicted, str):
        amount = parse_amount(predicted)
        return amount is not None and round(float(expected), 2) == amount
    return False


def field_valid(spec: dict[str, Any] | None, value: Any) -> bool:
    """``value`` satisfies its schema property (type, pattern, bounds) and, for ``format: cl-rut``,
    carries a valid check digit. ``None`` is not a validation error (it is a missing value)."""
    if value is None or not spec:
        return True
    from jsonschema import Draft202012Validator

    from app import rut

    if spec.get("format") == "cl-rut" and isinstance(value, str) and not rut.is_valid(value):
        return False
    return Draft202012Validator(spec).is_valid(value)


# --------------------------------------------------------------------------- field scoring
@dataclass
class Counts:
    """tp: correct value; fp: a value was given but it is wrong or should be absent;
    fn: an expected value was missed or wrong. A wrong value is both an FP and an FN."""

    tp: int = 0
    fp: int = 0
    fn: int = 0

    def add(self, other: "Counts") -> None:
        self.tp += other.tp
        self.fp += other.fp
        self.fn += other.fn

    @property
    def precision(self) -> float | None:
        return self.tp / (self.tp + self.fp) if (self.tp + self.fp) else None

    @property
    def recall(self) -> float | None:
        return self.tp / (self.tp + self.fn) if (self.tp + self.fn) else None

    @property
    def f1(self) -> float | None:
        p, r = self.precision, self.recall
        if p is None or r is None:
            return None
        return 2 * p * r / (p + r) if (p + r) else 0.0

    def as_dict(self) -> dict[str, Any]:
        def r(x: float | None) -> float | None:
            return None if x is None else round(x, 4)

        return {
            "tp": self.tp, "fp": self.fp, "fn": self.fn,
            "precision": r(self.precision), "recall": r(self.recall), "f1": r(self.f1),
        }


def score_field(expected: Any, predicted: Any) -> Counts:
    exp, pred = normalize(expected), normalize(predicted)
    if exp is None and pred is None:
        return Counts()  # correctly absent: neither a hit nor a miss
    if exp is None:
        return Counts(fp=1)  # hallucinated a value
    if pred is None:
        return Counts(fn=1)  # missed
    if exp == pred:
        return Counts(tp=1)
    return Counts(fp=1, fn=1)


def score_document(truth: dict[str, Any], predicted: dict[str, Any]) -> dict[str, Counts]:
    """Per-field counts. Predicted keys outside the annotation count as false positives."""
    scores = {name: score_field(value, predicted.get(name)) for name, value in truth.items()}
    for name, value in predicted.items():
        if name not in truth and normalize(value) is not None:
            scores[name] = Counts(fp=1)
    return scores


def aggregate(per_doc: list[dict[str, Counts]]) -> dict[str, Any]:
    by_field: dict[str, Counts] = defaultdict(Counts)
    total = Counts()
    for doc in per_doc:
        for name, counts in doc.items():
            by_field[name].add(counts)
            total.add(counts)
    macro = [c.f1 for c in by_field.values() if c.f1 is not None]
    return {
        "micro": total.as_dict(),
        "macro_f1": round(sum(macro) / len(macro), 4) if macro else None,
        "per_field": {name: by_field[name].as_dict() for name in sorted(by_field)},
    }


# --------------------------------------------------------------------------- text error rates
def edit_distance(a: list[str] | str, b: list[str] | str) -> int:
    """Exact Levenshtein distance over characters or tokens using prefix/suffix trim + Myers bit-parallel."""
    la, lb = len(a), len(b)
    start = 0
    while start < la and start < lb and a[start] == b[start]:
        start += 1
    end_a, end_b = la, lb
    while end_a > start and end_b > start and a[end_a - 1] == b[end_b - 1]:
        end_a -= 1
        end_b -= 1
    pa = a[start:end_a]
    tb = b[start:end_b]
    if len(pa) > len(tb):
        pa, tb = tb, pa
    m, n = len(pa), len(tb)
    if m == 0:
        return n
    if n == 0:
        return m
    peq: dict[str, int] = {}
    for i, item in enumerate(pa):
        peq[item] = peq.get(item, 0) | (1 << i)
    mask = (1 << m) - 1
    vp = mask
    vn = 0
    score = m
    msb = 1 << (m - 1)
    for item in tb:
        eq = peq.get(item, 0)
        xv = eq | vn
        xh = ((((eq & vp) + vp) ^ vp) | eq) & mask
        hp = vn | (~(xh | vp) & mask)
        hm = vp & xh
        if hp & msb:
            score += 1
        elif hm & msb:
            score -= 1
        hp_s = ((hp << 1) | 1) & mask
        hm_s = (hm << 1) & mask
        vp = hm_s | (~(xv | hp_s) & mask)
        vn = hp_s & xv
    return score


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip()


def cer(reference: str, hypothesis: str) -> float:
    """Character error rate, whitespace-insensitive. 0 = identical."""
    ref, hyp = squash(reference), squash(hypothesis)
    return edit_distance(ref, hyp) / max(1, len(ref))


def wer(reference: str, hypothesis: str) -> float:
    """Word error rate, whitespace-insensitive."""
    ref, hyp = squash(reference).split(), squash(hypothesis).split()
    return edit_distance(ref, hyp) / max(1, len(ref))


# --------------------------------------------------------------------------- confidence & review
@dataclass
class Observation:
    """One extracted field with the facts needed to judge confidence and review routing."""

    doc_id: str
    field: str
    correct: bool
    confidence: float | None
    flagged: bool  # would be routed to a human by the validation layer
    evidence: str | None = None  # exact | normalized | not_found | not_applicable (app.provenance)
    source: str | None = None  # where the evidence text came from: ocr | embedded_text | docx


BINS = ((0.0, 0.5), (0.5, 0.7), (0.7, 0.9), (0.9, 1.0001))


def evidence_breakdown(observations: list[Observation]) -> dict[str, Any]:
    """Does the textual-evidence status predict correctness? Unlike a stated confidence, this does not
    depend on any constant the rules assign: it asks whether the value was found in the extracted text.

    ``precision`` of a group = share of its values that are correct. A status is informative only if it
    separates correct from wrong values; a high ``precision`` for ``exact``/``normalized`` and a low one
    for ``not_found`` is the desired behaviour."""
    groups: dict[str, list[Observation]] = {}
    for o in observations:
        groups.setdefault(o.evidence or "unavailable", []).append(o)
    rows = {}
    for status, members in sorted(groups.items()):
        correct = sum(o.correct for o in members)
        rows[status] = {
            "n": len(members),
            "correct": correct,
            "wrong": len(members) - correct,
            "precision": round(correct / len(members), 4) if members else None,
            "flagged": sum(o.flagged for o in members),
        }
    return {"n": len(observations), "by_status": rows}


def wrong_evidence(observations: list[Observation]) -> dict[str, Any]:
    """Wrong values that the document text seems to support (``exact``/``normalized``).

    They are the dangerous errors: a reader sees a cited page and snippet and trusts the value. On a
    scan this is usually the OCR's own misreading copied by the model. ``auto_accepted`` counts the
    ones no review rule caught; the evaluation gate requires it to be 0."""
    wrong = [o for o in observations if not o.correct and o.evidence in ("exact", "normalized")]
    return {
        "n": len(wrong),
        "auto_accepted": sum(not o.flagged for o in wrong),
        "cases": [
            {"doc": o.doc_id, "field": o.field, "evidence": o.evidence, "source": o.source, "flagged": o.flagged}
            for o in wrong
        ],
    }


def calibration(observations: list[Observation]) -> dict[str, Any]:
    """Does a stated confidence mean what it says? Reports accuracy per confidence bin and
    the expected calibration error (ECE: mean |confidence - accuracy| weighted by bin size)."""
    rated = [o for o in observations if o.confidence is not None]
    bins = []
    ece = 0.0
    for low, high in BINS:
        members = [o for o in rated if low <= (o.confidence or 0.0) < high]
        if not members:
            bins.append({"range": [low, min(high, 1.0)], "n": 0, "accuracy": None, "mean_confidence": None})
            continue
        accuracy = sum(o.correct for o in members) / len(members)
        mean_conf = sum(o.confidence or 0.0 for o in members) / len(members)
        ece += len(members) / len(rated) * abs(mean_conf - accuracy)
        bins.append(
            {
                "range": [low, min(high, 1.0)], "n": len(members),
                "accuracy": round(accuracy, 4), "mean_confidence": round(mean_conf, 4),
            }
        )
    return {"n": len(rated), "ece": round(ece, 4) if rated else None, "bins": bins}


def calibration_breakdown(
    observations: list[Observation], groups: dict[str, frozenset[str]]
) -> dict[str, Any]:
    """Calibration per field and per document group (e.g. development vs added-later documents).

    Small subsets give unstable ECE values: every row carries its ``n`` so a reader can see that a
    field with a handful of fields says little. Nothing here is tuned; these are descriptive splits."""
    by_field = {
        name: calibration([o for o in observations if o.field == name])
        for name in sorted({o.field for o in observations})
    }
    by_group = {
        name: calibration([o for o in observations if o.doc_id in ids]) for name, ids in groups.items()
    }
    # Abstentions (no value extracted) are reported apart. The baseline gives them confidence 0.0, so a
    # correct empty answer counts as a "wrong prediction with confidence zero" in the ECE above. Calibration
    # of the values the system actually asserts is the number that matters for a reader; both are shown.
    asserted = [o for o in observations if o.evidence != "not_applicable"]
    abstained = [o for o in observations if o.evidence == "not_applicable"]
    return {
        "by_field": by_field,
        "by_group": by_group,
        "values_asserted": calibration(asserted),
        "values_asserted_by_group": {
            name: calibration([o for o in asserted if o.doc_id in ids]) for name, ids in groups.items()
        },
        "abstentions": {
            "n": len(abstained),
            "correct": sum(o.correct for o in abstained),
        },
    }


def review_routing(observations: list[Observation]) -> dict[str, Any]:
    """What the human-review gate buys.

    * ``error_capture_rate`` -- share of wrong fields routed to a person
    * ``review_load``        -- share of all fields routed to a person
    * ``auto_accept_accuracy`` -- accuracy of the fields that are *not* routed (the risk that remains)
    * ``raw_accuracy``       -- accuracy with no review at all
    """
    total = len(observations)
    wrong = [o for o in observations if not o.correct]
    flagged = [o for o in observations if o.flagged]
    accepted = [o for o in observations if not o.flagged]

    def ratio(n: int, d: int) -> float | None:
        return round(n / d, 4) if d else None

    return {
        "fields": total,
        "wrong": len(wrong),
        "flagged": len(flagged),
        "raw_accuracy": ratio(total - len(wrong), total),
        "error_capture_rate": ratio(sum(o.flagged for o in wrong), len(wrong)),
        "review_load": ratio(len(flagged), total),
        "auto_accept_accuracy": ratio(sum(o.correct for o in accepted), len(accepted)),
        "silent_errors": [f"{o.doc_id}:{o.field}" for o in wrong if not o.flagged],
    }


def auto_approval(outcomes: list[tuple[str, str]]) -> dict[str, Any]:
    """Documents approved without review over documents processed, in total and per type.

    ``outcomes`` has one ``(doc_type, outcome)`` per document the system was expected to process, with the
    outcome ``approved`` (nothing waits for a person), ``needs_review`` or ``not_completed`` (refused at
    upload or failed). The last two are both work for a person, so both stay in the denominator."""

    def row(members: list[str]) -> dict[str, Any]:
        approved = members.count("approved")
        return {
            "processed": len(members),
            "approved_without_review": approved,
            "needs_review": members.count("needs_review"),
            "not_completed": members.count("not_completed"),
            "rate": round(approved / len(members), 4) if members else None,
        }

    return {
        "total": row([outcome for _, outcome in outcomes]),
        "by_type": {
            doc_type: row([outcome for t, outcome in outcomes if t == doc_type])
            for doc_type in sorted({t for t, _ in outcomes})
        },
    }


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return round(ordered[index], 4)
