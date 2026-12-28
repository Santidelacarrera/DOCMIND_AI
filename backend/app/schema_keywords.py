"""Per-field settings a tenant schema can carry next to JSON Schema (M2, editor de campos sin código).

Two keywords, allowed only on the schema of a top-level field (``properties.<name>``):

* ``x-min-confidence`` (a number from 0 to 1): this field goes to review below that confidence. It can
  only raise the bar: the organization-wide ``CONFIDENCE_REVIEW_THRESHOLD`` still applies, so a field
  set to 0.5 is still flagged below the global 0.70.
* ``x-normalize`` (one of :data:`NORMALIZERS`): a deterministic rewrite of the model's string value
  before validation and evidence lookup. A value that cannot be read that way is left exactly as the
  model returned it (validation then flags it); nothing is guessed.

JSON Schema ignores unknown keywords, so these never change what the schema accepts. Both are refused on
save when malformed or placed anywhere else (:func:`keyword_problems`), and they are removed from the
schema sent to the model (:func:`for_model`).
"""

import copy
import re
from typing import Any

from app import field_index, rut

MIN_CONFIDENCE = "x-min-confidence"
NORMALIZE = "x-normalize"
KEYWORDS = (MIN_CONFIDENCE, NORMALIZE)
# trim: spaces collapsed; upper/lower: letter case; rut: 12345678-5; amount: a number; date: YYYY-MM-DD.
NORMALIZERS = ("trim", "upper", "lower", "rut", "amount", "date")
_SPACES = re.compile(r"\s+")


def _properties(json_schema: Any) -> dict[str, Any]:
    props = json_schema.get("properties") if isinstance(json_schema, dict) else None
    return props if isinstance(props, dict) else {}


def _nodes_outside_fields(json_schema: Any) -> list[Any]:
    """Every dict and list of the schema except the top-level field schemas themselves (their own
    subschemas are included)."""
    top = {id(spec) for spec in _properties(json_schema).values()}
    out: list[Any] = []
    stack: list[Any] = [json_schema]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if id(node) not in top:
                out.append(node)
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return out


def keyword_problems(json_schema: Any) -> list[tuple[str | None, str]]:
    """(field name or None, reason) for every misuse of the per-field keywords; empty when fine."""
    problems: list[tuple[str | None, str]] = []
    for name, spec in _properties(json_schema).items():
        if not isinstance(spec, dict):
            continue
        if MIN_CONFIDENCE in spec:
            value = spec[MIN_CONFIDENCE]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
                problems.append((name, f"{MIN_CONFIDENCE} must be a number from 0 to 1"))
        if NORMALIZE in spec and spec[NORMALIZE] not in NORMALIZERS:
            problems.append((name, f"{NORMALIZE} must be one of {', '.join(NORMALIZERS)}"))
    for node in _nodes_outside_fields(json_schema):
        if isinstance(node, dict) and any(key in node for key in KEYWORDS):
            problems.append((None, f"{MIN_CONFIDENCE} and {NORMALIZE} are only allowed on a top-level field"))
            break
    return problems


def min_confidence(json_schema: Any) -> dict[str, float]:
    """Field name -> its own review threshold, for the fields that set a valid one."""
    out: dict[str, float] = {}
    for name, spec in _properties(json_schema).items():
        value = spec.get(MIN_CONFIDENCE) if isinstance(spec, dict) else None
        if not isinstance(value, bool) and isinstance(value, (int, float)) and 0 <= value <= 1:
            out[name] = float(value)
    return out


def normalize_value(kind: str, value: Any) -> Any:
    """The value rewritten by ``kind``, or the value unchanged when it cannot be read that way."""
    if not isinstance(value, str):
        return value
    if kind == "trim":
        return _SPACES.sub(" ", value).strip()
    if kind == "upper":
        return value.upper()
    if kind == "lower":
        return value.lower()
    if kind == "rut":
        return rut.normalize(value.strip()) or value
    if kind == "amount":
        number = field_index.parse_number(value)
        if number is None:
            return value
        return int(number) if number.is_integer() and abs(number) < 2**53 else number
    if kind == "date":
        parsed = field_index.parse_date(value)
        return parsed.isoformat() if parsed else value
    return value


def normalize_fields(json_schema: Any, fields: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """A copy of ``fields`` with each field's ``x-normalize`` applied, and {field: kind} for the values
    it changed. Fields without the keyword, and values it cannot read, are kept as they are."""
    out = dict(fields)
    changed: dict[str, str] = {}
    for name, spec in _properties(json_schema).items():
        kind = spec.get(NORMALIZE) if isinstance(spec, dict) else None
        if kind not in NORMALIZERS or name not in out:
            continue
        new = normalize_value(str(kind), out[name])
        if new != out[name] or type(new) is not type(out[name]):
            out[name] = new
            changed[name] = str(kind)
    return out, changed


def _nullable(spec: dict[str, Any]) -> None:
    kind = spec.get("type")
    if isinstance(kind, str) and kind != "null":
        spec["type"] = [kind, "null"]
    elif isinstance(kind, list) and "null" not in kind:
        spec["type"] = [*kind, "null"]
    if isinstance(spec.get("enum"), list) and None not in spec["enum"]:
        spec["enum"] = [*spec["enum"], None]


def for_model(json_schema: dict[str, Any] | None) -> dict[str, Any] | None:
    """The schema as sent to the model: without the per-field keywords (a provider's strict mode may
    refuse unknown keywords), and with every top-level field that declares a ``type`` also accepting
    ``null``, so the model can say a value is absent instead of being forced to write one. The tenant's
    own schema, null-free types included, is still what validates the answer."""
    if not isinstance(json_schema, dict) or not _properties(json_schema):
        return json_schema
    out = dict(json_schema)
    props: dict[str, Any] = {}
    for name, spec in _properties(json_schema).items():
        if isinstance(spec, dict):
            spec = {key: copy.deepcopy(value) for key, value in spec.items() if key not in KEYWORDS}
            _nullable(spec)
        props[name] = spec
    out["properties"] = props
    return out
