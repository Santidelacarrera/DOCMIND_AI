"""Configurable document classification per organization (DocuMind 2.0, M3).

An organization defines its own categories as plain keyword rules (``ClassificationRule``). A keyword is
lowercase text matched as a substring of the file name and the first pages, exactly as the built-in rules
of :func:`app.intelligence.classify_document` do. There is no regular expression anywhere, so a rule cannot
be slow on hostile text, and the text looked at is capped (:data:`MAX_TEXT_CHARS`).

Decision, in order:

1. Each active rule of the organization counts its distinct keywords found (``hits``). Rules with at least
   ``min_hits`` are candidates. The candidate with most hits wins; ``priority`` breaks a tie in hits. If the
   two best candidates are still tied (same hits and same priority) the category is uncertain: the first by
   name is kept and the document goes to the review queue (``needs_review``).
2. With no candidate, the built-in rules apply (source ``builtin``). The built-in ``general`` category means
   nothing matched, so it also goes to the review queue.

Document text is untrusted data: it is only searched for the configured keywords, never interpreted.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import intelligence
from app.models import ClassificationRule

# Same window as classify_document (file name + first pages), capped so rules x keywords stays cheap.
PAGES_LOOKED_AT = 5
MAX_TEXT_CHARS = 50_000
MAX_RULES_PER_ORG = 100
MAX_KEYWORDS = 50
MAX_KEYWORD_CHARS = 80
MAX_LABEL_CHARS = 120
MIN_HITS_RANGE = (1, 20)
PRIORITY_RANGE = (-100, 100)
CATEGORY_PATTERN = re.compile(r"[a-z0-9_-]{1,64}")

SOURCE_BUILTIN = "builtin"
SOURCE_ORG_RULE = "org_rule"
SOURCE_MANUAL = "manual"
# Sources that processing and reclassification may replace (a person's choice is never replaced).
AUTOMATIC_SOURCES = (SOURCE_BUILTIN, SOURCE_ORG_RULE)


class RuleError(ValueError):
    """A rule that cannot be stored. ``code`` is stable and returned to the client."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def clean_category(value: str) -> str:
    category = (value or "").strip().lower()
    if not CATEGORY_PATTERN.fullmatch(category):
        raise RuleError("CLASSIFICATION_CATEGORY_INVALID")
    return category


def clean_label(value: str) -> str:
    label = " ".join((value or "").split())
    if not label or len(label) > MAX_LABEL_CHARS:
        raise RuleError("CLASSIFICATION_LABEL_INVALID")
    return label


def clean_keywords(values: Sequence[str]) -> list[str]:
    """Lowercase, whitespace-collapsed keywords; 1..50 of 1..80 characters, no duplicates."""
    if not isinstance(values, (list, tuple)):
        raise RuleError("CLASSIFICATION_KEYWORDS_INVALID")
    cleaned: list[str] = []
    for raw in values:
        if not isinstance(raw, str):
            raise RuleError("CLASSIFICATION_KEYWORDS_INVALID")
        keyword = " ".join(raw.split()).lower()
        if not keyword or len(keyword) > MAX_KEYWORD_CHARS or not keyword.isprintable():
            raise RuleError("CLASSIFICATION_KEYWORD_INVALID")
        if keyword in cleaned:
            raise RuleError("CLASSIFICATION_KEYWORD_DUPLICATE")
        cleaned.append(keyword)
    if not 1 <= len(cleaned) <= MAX_KEYWORDS:
        raise RuleError("CLASSIFICATION_KEYWORDS_INVALID")
    return cleaned


def clean_min_hits(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not MIN_HITS_RANGE[0] <= value <= MIN_HITS_RANGE[1]:
        raise RuleError("CLASSIFICATION_MIN_HITS_INVALID")
    return value


def clean_priority(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not PRIORITY_RANGE[0] <= value <= PRIORITY_RANGE[1]:
        raise RuleError("CLASSIFICATION_PRIORITY_INVALID")
    return value


@dataclass(frozen=True)
class Rule:
    """What classification needs of a rule (a stored row, or a proposed one that is not saved)."""

    category: str
    keywords: tuple[str, ...]
    min_hits: int = 1
    priority: int = 0
    label: str = ""
    rule_id: uuid.UUID | None = None

    @classmethod
    def of(cls, row: ClassificationRule) -> "Rule":
        return cls(
            category=row.category,
            keywords=tuple(str(k) for k in (row.keywords or [])),
            min_hits=int(row.min_hits),
            priority=int(row.priority),
            label=row.label,
            rule_id=row.id,
        )


@dataclass
class Classification:
    category: str
    source: str
    needs_review: bool
    tags: list[str]
    matched_keywords: list[str]
    rule_id: uuid.UUID | None = None
    # Every rule that reached its minimum, best first (explains why one won or why it is uncertain).
    candidates: list[dict[str, Any]] = field(default_factory=list)
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "source": self.source,
            "needs_review": self.needs_review,
            "tags": list(self.tags),
            "matched_keywords": list(self.matched_keywords),
            "rule_id": str(self.rule_id) if self.rule_id else None,
            "candidates": list(self.candidates),
            "reason": self.reason,
        }


def searchable_text(filename: str, pages_text: Sequence[str]) -> str:
    combined = f"{filename}\n" + "\n".join(pages_text[:PAGES_LOOKED_AT])
    return combined[:MAX_TEXT_CHARS].lower()


def active_rules(db: Session, org_id: uuid.UUID) -> list[Rule]:
    rows = db.scalars(
        select(ClassificationRule)
        .where(ClassificationRule.organization_id == org_id, ClassificationRule.active.is_(True))
        .order_by(ClassificationRule.category.asc())
        .limit(MAX_RULES_PER_ORG)
    ).all()
    return [Rule.of(r) for r in rows]


def match_rules(text: str, rules: Sequence[Rule]) -> list[dict[str, Any]]:
    """Candidates (rules with at least ``min_hits`` keywords found in ``text``), best first."""
    found: dict[str, bool] = {}
    candidates: list[dict[str, Any]] = []
    for rule in rules:
        matched = []
        for keyword in rule.keywords:
            if keyword not in found:  # a keyword shared by several rules is searched once
                found[keyword] = keyword in text
            if found[keyword]:
                matched.append(keyword)
        if matched and len(matched) >= rule.min_hits:
            candidates.append({
                "category": rule.category,
                "label": rule.label,
                "rule_id": str(rule.rule_id) if rule.rule_id else None,
                "hits": len(matched),
                "min_hits": rule.min_hits,
                "priority": rule.priority,
                "matched_keywords": matched,
            })
    candidates.sort(key=lambda c: (-c["hits"], -c["priority"], c["category"]))
    return candidates


def builtin_categories() -> list[str]:
    """Categories the built-in rules can produce (used when no rule of the organization matches)."""
    return [name for name, _ in intelligence._CATEGORY_RULES] + ["spreadsheet", "presentation", "general"]


def _builtin_matches(text: str, category: str) -> list[str]:
    for name, keywords in intelligence._CATEGORY_RULES:
        if name == category:
            return [k for k in keywords if k in text]
    return []


def classify_with_rules(
    rules: Sequence[Rule],
    filename: str,
    pages_text: Sequence[str],
    *,
    format_name: str | None = None,
    ocr_used: bool = False,
    tables_detected: int = 0,
) -> Classification:
    """Pure decision (no database): the organization's rules first, then the built-in ones."""
    builtin_category, tags = intelligence.classify_document(
        filename, pages_text, format_name=format_name, ocr_used=ocr_used, tables_detected=tables_detected
    )
    text = searchable_text(filename, pages_text)
    candidates = match_rules(text, rules)
    if candidates:
        best = candidates[0]
        tied = len(candidates) > 1 and (candidates[1]["hits"], candidates[1]["priority"]) == (
            best["hits"], best["priority"],
        )
        category = best["category"]
        # The organization's category replaces the built-in one among the automatic tags.
        tags = sorted((set(tags) - {builtin_category}) | {category})[:12]
        return Classification(
            category=category,
            source=SOURCE_ORG_RULE,
            needs_review=tied,
            tags=tags,
            matched_keywords=list(best["matched_keywords"]),
            rule_id=uuid.UUID(best["rule_id"]) if best["rule_id"] else None,
            candidates=candidates,
            reason="tie" if tied else "org_rule",
        )
    general = builtin_category == "general"
    return Classification(
        category=builtin_category,
        source=SOURCE_BUILTIN,
        needs_review=general,
        tags=tags,
        matched_keywords=_builtin_matches(text, builtin_category),
        candidates=[],
        reason="no_match" if general else "builtin",
    )


def classify(
    db: Session,
    org_id: uuid.UUID,
    filename: str,
    pages_text: Sequence[str],
    *,
    format_name: str | None = None,
    ocr_used: bool = False,
    tables_detected: int = 0,
    rules: Sequence[Rule] | None = None,
) -> Classification:
    """Classify with the organization's active rules (or ``rules`` when given, e.g. a proposed rule)."""
    chosen = active_rules(db, org_id) if rules is None else rules
    return classify_with_rules(
        chosen, filename, pages_text, format_name=format_name, ocr_used=ocr_used, tables_detected=tables_detected
    )


def may_replace(category: str | None, source: str | None, *, include_unknown_source: bool = False) -> bool:
    """Whether automatic classification may set a document's category.

    A person's choice (``manual``) is never replaced. A document with no category always gets one. A category
    with no recorded source predates this module: it may have been chosen by a person through the old metadata
    endpoint, so it is kept unless the caller explicitly opts in (an administrator's reclassification).
    """
    if source == SOURCE_MANUAL:
        return False
    if not category:
        return True
    if source in AUTOMATIC_SOURCES:
        return True
    return include_unknown_source
