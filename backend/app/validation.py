"""Business-rule validation layer applied to LLM extractions before they are
considered final.

Two independent checks run after every extraction:

1. JSON Schema conformance — the extracted ``fields`` object is validated against
   the tenant's own schema (type, required properties, enums, numeric bounds...).
2. Confidence thresholding — any field whose confidence score falls below
   ``CONFIDENCE_REVIEW_THRESHOLD`` is flagged for human review, independent of
   whether it is otherwise schema-valid.

Two further checks flag fields for review:

3. Missing confidence — a field the model returned without a confidence score is
   treated as unverified rather than trusted.
4. Unexpected fields — a field not declared in the tenant schema's ``properties``
   (typical of a prompt-injected or hallucinated key) is flagged.
5. Chilean RUT — a property declared with ``"format": "cl-rut"`` must carry a RUT whose
   modulo-11 check digit is right (JSON Schema ignores unknown formats, so this is explicit).

None of these checks raises: a run with issues is still persisted (so nothing is
silently dropped), but it is marked ``requires_review=True`` so the UI and API
consumers can route it for manual sign-off instead of trusting it blindly.

Separately, :func:`check_envelope` is the *rejection* gate: an LLM answer that is not
the ``{"fields": {...}, "confidence": {...}}`` envelope is never stored at all.
"""

import math
import multiprocessing
import os
import re
import re._constants as sre_constants  # type: ignore[import-not-found]  # no stubs; the deprecated sre_* aliases warn
import re._parser as sre_parse  # type: ignore[import-not-found]
import signal
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError
from referencing import Registry, Resource
from referencing.exceptions import NoSuchResource, Unresolvable

from app import rut, schema_keywords
from app.core import settings


def validate_fields(
    json_schema: dict[str, Any] | None,
    fields: dict[str, Any],
    confidence: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Return a list of validation issues; an empty list means the run is clean.

    ``json_schema`` is the tenant's field-level schema (as stored on
    ``ExtractionSchemaVersion.json_schema``), not the outer ``{"fields": ...}``
    envelope used for the LLM call.
    """
    issues: list[dict[str, Any]] = []
    issues.extend(_schema_issues(json_schema, fields))
    issues.extend(_unexpected_field_issues(json_schema, fields))
    issues.extend(_rut_issues(json_schema, fields))
    issues.extend(_confidence_issues(fields, confidence or {}, schema_keywords.min_confidence(json_schema)))
    issues.extend(_mandatory_review_issues(fields))
    return issues


def check_envelope(result: Any) -> list[str]:
    """Structural problems that make an LLM answer unusable (empty list = acceptable).

    Deliberately separate from :func:`validate_fields`: these are not "needs a human
    look" findings, they mean the answer must be rejected (and may be re-requested).
    """
    if not isinstance(result, dict):
        return ["answer is not a JSON object"]
    problems: list[str] = []
    if not isinstance(result.get("fields"), dict):
        problems.append("`fields` is missing or not an object")
    confidence = result.get("confidence")
    if confidence is not None and not isinstance(confidence, dict):
        problems.append("`confidence` is not an object")
    return problems


def ocr_issues(confidences: list[float | None]) -> list[dict[str, Any]]:
    """A scan the OCR engine itself is unsure about makes *every* field untrustworthy,
    including ones the LLM reported with high confidence (it cannot see the pixels)."""
    threshold = settings().ocr_review_threshold
    known = [c for c in confidences if c is not None]
    if not known:
        return [{"field": None, "rule": "low_ocr_confidence", "message": "OCR recognised no text."}]
    mean = sum(known) / len(known)
    if mean < threshold:
        return [
            {
                "field": None,
                "rule": "low_ocr_confidence",
                "message": f"OCR confidence {mean:.2f} is below the {threshold:.2f} review threshold.",
            }
        ]
    return []


def issues_require_review(issues: list[dict[str, Any]]) -> bool:
    """Does a run with these issues need a person? A low OCR confidence scoped to no field (a mixed PDF
    whose values all came from pages with embedded text) is kept as a record only."""
    return any(
        not (issue.get("rule") == "low_ocr_confidence" and issue.get("fields") == [])
        for issue in issues
    )


def has_schema_violations(issues: list[dict[str, Any]]) -> bool:
    return any(issue["rule"] == "schema" for issue in issues)


def _unexpected_field_issues(
    json_schema: dict[str, Any] | None, fields: dict[str, Any]
) -> list[dict[str, Any]]:
    declared = (json_schema or {}).get("properties")
    if not isinstance(declared, dict):
        return []
    return [
        {
            "field": name,
            "rule": "unexpected_field",
            "message": "Field is not declared in the extraction schema.",
        }
        for name in fields
        if name not in declared
    ]


def _rut_issues(json_schema: dict[str, Any] | None, fields: dict[str, Any]) -> list[dict[str, Any]]:
    declared = (json_schema or {}).get("properties")
    if not isinstance(declared, dict):
        return []
    return [
        {"field": name, "rule": "cl_rut", "message": "RUT check digit is not valid."}
        for name, spec in declared.items()
        if isinstance(spec, dict) and spec.get("format") == "cl-rut"
        and isinstance(fields.get(name), str) and fields[name].strip() and not rut.is_valid(fields[name])
    ]


def _no_remote(uri: str) -> Resource[Any]:
    raise NoSuchResource(ref=uri)  # type: ignore[call-arg]  # attrs class mypy cannot read


# Without a registry of its own, jsonschema still fetches a "$ref" to a URL with urllib (a deprecated
# fallback): a tenant schema could make the worker request any address, cloud metadata included. This
# registry knows only the schema itself and never fetches.
_LOCAL_ONLY: Registry[Any] = Registry(retrieve=_no_remote)  # type: ignore[call-arg]  # same


def local_validator(json_schema: dict[str, Any]) -> Draft202012Validator:
    """A validator for a tenant schema that resolves only references inside that schema."""
    return Draft202012Validator(json_schema, registry=_LOCAL_ONLY)


MAX_SCHEMA_DEPTH = 64
# Keywords that change where "#/..." points (a new base or a named anchor). The check below reads every
# pointer from the root, so a tenant schema may not use them.
_BASE_KEYWORDS = ("$id", "$anchor", "$dynamicAnchor")
# Subschemas applied to the same value as their parent: a loop through these never reaches a smaller
# value, so validation would recurse until Python's limit.
_SAME_VALUE_LISTS = ("allOf", "anyOf", "oneOf")
_SAME_VALUE_ONE = ("not", "if", "then", "else")


def _pointer_target(json_schema: Any, pointer: str) -> tuple[bool, Any]:
    node: Any = json_schema
    for raw in pointer[2:].split("/") if pointer != "#" else []:
        part = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            return False, None
    return True, node


def _too_deep(json_schema: Any) -> bool:
    stack: list[tuple[Any, int]] = [(json_schema, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > MAX_SCHEMA_DEPTH:
            return True
        children = node.values() if isinstance(node, dict) else node if isinstance(node, list) else ()
        stack.extend((child, depth + 1) for child in children)
    return False


def _nodes(json_schema: Any) -> list[Any]:
    """Every dict and list in the schema, without recursion."""
    out: list[Any] = []
    stack: list[Any] = [json_schema]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            out.append(node)
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return out


# A "pattern" runs with Python's backtracking re module, on text the model returned. An unbounded repeat
# inside another one, such as (a+)+ or (\w*\s?)*, can take exponential time on a string that almost
# matches, and validation has no timeout, so such patterns are refused when the schema is saved.
# Possessive repeats (a++) and atomic groups ((?>...)) don't backtrack into what they matched, so a repeat
# around one is allowed, but a nested repeat inside one is still refused.
MAX_PATTERN_LENGTH = 1000
_UNBOUNDED_REPEAT = 100  # a repeat that can run at least this many times counts as unbounded


def _nested_repeat(pattern: str) -> bool:
    try:
        parsed = sre_parse.parse(pattern)
    except (re.error, RecursionError, OverflowError):
        return False  # check_schema reports a pattern that doesn't compile
    stack: list[tuple[Any, bool]] = [(parsed, False)]
    while stack:
        items, inside = stack.pop()
        for op, arg in items:
            if op in (sre_constants.MAX_REPEAT, sre_constants.MIN_REPEAT):
                _low, high, body = arg
                unbounded = high >= _UNBOUNDED_REPEAT
                if unbounded and inside:
                    return True
                stack.append((body, inside or unbounded))
            elif op is sre_constants.POSSESSIVE_REPEAT:
                # The possessive repeat itself never gives back what it matched, but each attempt to
                # match its body can still backtrack: (a++)+ is fine, ((a+)+b)++ is not.
                stack.append((arg[2], False))
            elif op is sre_constants.ATOMIC_GROUP:
                stack.append((arg, False))  # same for (?>...): (?>a+)+ is fine, (?>(a+)+b) is not
            elif op is sre_constants.SUBPATTERN:
                stack.append((arg[-1], inside))
            elif op is sre_constants.BRANCH:
                stack.extend((branch, inside) for branch in arg[1])
            elif op in (sre_constants.ASSERT, sre_constants.ASSERT_NOT):
                stack.append((arg[1], inside))
            elif op is sre_constants.GROUPREF_EXISTS:
                stack.extend((branch, inside) for branch in arg[1:] if branch is not None)
    return False


def _risky_patterns(json_schema: Any) -> bool:
    """Whether any "pattern" (or "patternProperties" key) is too long or nests unbounded repeats."""
    for node in _nodes(json_schema):
        if not isinstance(node, dict):
            continue
        patterns = [node["pattern"]] if isinstance(node.get("pattern"), str) else []
        if isinstance(node.get("patternProperties"), dict):
            patterns.extend(node["patternProperties"])
        for pattern in patterns:
            if len(pattern) > MAX_PATTERN_LENGTH or _nested_repeat(pattern):
                return True
    return False


def bad_references(json_schema: Any) -> list[str]:
    """Every "$ref" / "$dynamicRef" in the schema that is not a JSON pointer into the schema itself
    ("#" or "#/..." that exists). An empty list means every reference can be resolved without a fetch."""
    found: list[str] = []
    for node in _nodes(json_schema):
        if not isinstance(node, dict):
            continue
        for key in ("$ref", "$dynamicRef"):
            if key in node:
                value = node[key]
                if not (isinstance(value, str) and (value == "#" or value.startswith("#/"))
                        and _pointer_target(json_schema, value)[0]):
                    found.append(str(value))
    return found


def _same_value_children(json_schema: Any, node: dict[str, Any]) -> list[Any]:
    children: list[Any] = []
    for key in ("$ref", "$dynamicRef"):
        if isinstance(node.get(key), str):
            ok, target = _pointer_target(json_schema, node[key])
            if ok:
                children.append(target)
    for key in _SAME_VALUE_LISTS:
        if isinstance(node.get(key), list):
            children.extend(node[key])
    children.extend(node[key] for key in _SAME_VALUE_ONE if key in node)
    if isinstance(node.get("dependentSchemas"), dict):
        children.extend(node["dependentSchemas"].values())
    return [child for child in children if isinstance(child, dict)]


def _has_reference_loop(json_schema: Any) -> bool:
    """Whether some subschema reaches itself through "$ref" and same-value keywords alone, e.g.
    {"$defs": {"a": {"$ref": "#/$defs/a"}}} or {"allOf": [{"$ref": "#"}]}. A loop through "properties" or
    "items" is fine: each step goes one level into the value, so it ends with the data."""
    state: dict[int, int] = {}  # 1 = on the current path, 2 = done
    for start in _nodes(json_schema):
        if not isinstance(start, dict) or state.get(id(start)):
            continue
        stack: list[tuple[dict[str, Any], list[Any]]] = [(start, _same_value_children(json_schema, start))]
        state[id(start)] = 1
        while stack:
            node, todo = stack[-1]
            if not todo:
                state[id(node)] = 2
                stack.pop()
                continue
            child = todo.pop()
            seen = state.get(id(child))
            if seen == 1:
                return True
            if seen is None:
                state[id(child)] = 1
                stack.append((child, _same_value_children(json_schema, child)))
    return False


# How many subschemas a schema may unfold into once every "$ref" is followed. Without a cap, a small
# schema whose references fan out and meet again ("diamonds": allOf: [{$ref: a}, {$ref: a}] where a does
# the same one level down) makes validation do 2^levels work and holds the worker for hours.
MAX_SCHEMA_EXPANSION = 20_000
# A recursive schema (a tree through "properties" or "items") unfolds once per level of the value, and
# the value is refused past this many levels (_fields_too_deep), so the expansion is counted that far.
MAX_FIELDS_DEPTH = 8
_ONE_SUBSCHEMA = ("not", "if", "then", "else", "items", "contains", "additionalProperties", "propertyNames",
                  "unevaluatedItems", "unevaluatedProperties")
_MANY_SUBSCHEMAS = ("allOf", "anyOf", "oneOf", "prefixItems")
_NAMED_SUBSCHEMAS = ("properties", "patternProperties", "dependentSchemas", "$defs")


def _subschemas(node: dict[str, Any]) -> list[Any]:
    """The subschemas validation can apply under ``node`` (not const/enum/default/examples values)."""
    out: list[Any] = [node[key] for key in _ONE_SUBSCHEMA if key in node]
    for key in _MANY_SUBSCHEMAS:
        if isinstance(node.get(key), list):
            out.extend(node[key])
    for key in _NAMED_SUBSCHEMAS:
        if key != "$defs" and isinstance(node.get(key), dict):
            out.extend(node[key].values())
    return [child for child in out if isinstance(child, dict)]


def _expansion_size(json_schema: Any, cap: int = MAX_SCHEMA_EXPANSION) -> int:
    """How many subschemas the schema unfolds into once every "$ref" is followed, counted up to ``cap + 1``
    (the walk stops there, so the check itself costs at most the cap). A reference already open
    MAX_FIELDS_DEPTH times on the current path is not followed again: that is a recursive tree as deep as
    any value we accept."""
    count = 0
    stack: list[tuple[dict[str, Any], tuple[int, ...]]] = (
        [(json_schema, ())] if isinstance(json_schema, dict) else [])
    while stack:
        node, open_refs = stack.pop()
        count += 1
        if count > cap:
            return count
        children = [(child, open_refs) for child in _subschemas(node)]
        for key in ("$ref", "$dynamicRef"):
            if isinstance(node.get(key), str):
                ok, target = _pointer_target(json_schema, node[key])
                if ok and isinstance(target, dict) and open_refs.count(id(target)) < MAX_FIELDS_DEPTH:
                    children.append((target, (*open_refs, id(target))))
        stack.extend(children)
    return count


# The expansion cap bounds the work for one value, but "items", "additionalProperties" and the like apply a
# subschema to every element, so a long array (or arrays of arrays) multiplies it. Validation applies at
# most (subschemas in the expansion) x (values in the fields) checks; past this budget the answer is
# reported instead of validated. A typical schema (tens of subschemas) still allows thousands of values.
MAX_VALIDATION_WORK = 200_000


def _value_count(fields: Any) -> int:
    count = 0
    stack: list[Any] = [fields]
    while stack:
        value = stack.pop()
        count += 1
        if isinstance(value, dict):
            stack.extend(value.values())
        elif isinstance(value, list):
            stack.extend(value)
    return count


def _fields_too_deep(fields: Any) -> bool:
    stack: list[tuple[Any, int]] = [(fields, 0)]
    while stack:
        value, depth = stack.pop()
        if isinstance(value, (dict, list)):
            if depth >= MAX_FIELDS_DEPTH:
                return True
            stack.extend((child, depth + 1) for child in (value.values() if isinstance(value, dict) else value))
    return False


def definition_problem(json_schema: Any) -> str | None:
    """Why a tenant schema cannot be used as it is, beyond JSON Schema's own meta-schema, or None: too
    deep to check safely, a keyword that moves "#", a reference outside the schema, or a reference loop
    that would recurse forever on any value, or references that unfold into too much work per value."""
    return _definition_problem_and_expansion(json_schema)[0]


def _definition_problem_and_expansion(json_schema: Any) -> tuple[str | None, int]:
    """definition_problem, plus the expansion size it measured (0 when it stopped before measuring), so
    _schema_issues can bound the validation work without walking the schema a second time."""
    if _too_deep(json_schema):
        return f"nested deeper than {MAX_SCHEMA_DEPTH} levels", 0
    for node in _nodes(json_schema):
        if isinstance(node, dict) and any(key in node for key in _BASE_KEYWORDS):
            return "uses $id, $anchor or $dynamicAnchor", 0
    if bad_references(json_schema):
        return "has a reference outside the schema", 0
    if _has_reference_loop(json_schema):
        return "has a reference loop", 0
    if _risky_patterns(json_schema):
        return f"has a pattern longer than {MAX_PATTERN_LENGTH} characters or with nested unbounded repeats", 0
    expansion = _expansion_size(json_schema)
    if expansion > MAX_SCHEMA_EXPANSION:
        return f"unfolds into more than {MAX_SCHEMA_EXPANSION} subschemas once its references are followed", expansion
    return None, expansion


# Schema issues that asking the model again cannot fix: the schema itself is unusable, or the value was
# refused before validation (or took too long to validate). The worker leaves them out of the paid repair
# request.
NOT_REPAIRABLE = frozenset(
    {"SCHEMA_DEFINITION_INVALID", "FIELDS_TOO_DEEP", "FIELDS_TOO_LARGE", "FIELDS_VALIDATION_TIMEOUT"})

# A pattern can still backtrack for seconds: overlapping alternatives under a repeat, such as (a|aa)+, are
# not refused when the schema is saved, and the model writes the value the pattern runs on. Python's re
# checks for signals while it matches, so in the worker's main thread a timer stops it (_time_limit); off the
# main thread (the API's thread pool, POST /schemas/preview) the validation runs in a separate process that
# is killed at this limit (_error_rows_isolated). Either way, past this time the answer is reported
# (FIELDS_VALIDATION_TIMEOUT) instead of validated.
MAX_VALIDATION_SECONDS = 2.0


class _ValidationTimeout(BaseException):
    """A BaseException, like KeyboardInterrupt, so that no ``except Exception`` inside the validator (a
    format checker, for example) can swallow the stop."""


def _replaceable_alarm_handler(handler: Any) -> bool:
    """SIGALRM handlers that _time_limit may borrow for a moment: the default one, and the one billiard (the
    pool behind Celery's prefork worker) installs in every child process, _shutdown_cleanup, which only
    stops the child if SIGALRM arrives from outside. Any other handler belongs to someone else."""
    return handler is signal.SIG_DFL or (
        getattr(handler, "__module__", None) == "billiard.common"
        and getattr(handler, "__name__", None) == "_shutdown_cleanup")


def _alarm_usable() -> bool:
    """Can _time_limit set its timer here: the main thread, no other real-time timer running, and a SIGALRM
    handler it may borrow (see _replaceable_alarm_handler)?"""
    return (
        hasattr(signal, "setitimer")
        and threading.current_thread() is threading.main_thread()
        and signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)
        and _replaceable_alarm_handler(signal.getsignal(signal.SIGALRM)))


@contextmanager
def _time_limit(seconds: float) -> Iterator[None]:
    """Raise _ValidationTimeout after ``seconds``, where a timer can be set safely: the main thread (where
    a Celery prefork worker runs its task) with no other real-time timer running and a SIGALRM handler that
    is the default one or billiard's (see _replaceable_alarm_handler); that handler is put back afterwards.
    Elsewhere nothing is bounded here: _schema_issues checks _alarm_usable first and, where the timer cannot be
    set (the API runs its synchronous endpoints, such as POST /schemas/preview, in a thread pool), validates in a
    separate process instead (_error_rows_isolated)."""
    if not _alarm_usable():
        yield
        return
    previous = signal.getsignal(signal.SIGALRM)
    armed = [True]

    def _expire(_signum: int, _frame: object) -> None:
        if armed[0]:
            raise _ValidationTimeout

    # While the timer runs, a SIGALRM sent from outside to stop a billiard child reads as a validation
    # timeout and the child is not stopped then. billiard does not send SIGALRM in its normal flow, and
    # the task's own time limits still apply.
    signal.signal(signal.SIGALRM, _expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        armed[0] = False  # a timer that fires from here on does nothing
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _schema_issues(json_schema: dict[str, Any] | None, fields: dict[str, Any]) -> list[dict[str, Any]]:
    if not json_schema:
        return []
    try:
        # The constructor accepts any dict, and a bad keyword ("type": "nope", a broken "pattern") only
        # raises while validating, so check the schema itself first. Schemas saved before the API checked
        # them can still be malformed; surface that instead of failing the whole job.
        # A reference outside the schema is never fetched (see _LOCAL_ONLY) and counts as malformed.
        problem, expansion = _definition_problem_and_expansion(json_schema)
        if problem:
            raise SchemaError(problem)
        Draft202012Validator.check_schema(json_schema)
        # The expansion cap above assumes values no deeper than MAX_FIELDS_DEPTH; a deeper one (from the
        # model) could unfold a recursive schema further, so it is reported instead of validated.
        if _fields_too_deep(fields):
            return [{"field": None, "rule": "schema", "message": "FIELDS_TOO_DEEP"}]
        if expansion * _value_count(fields) > MAX_VALIDATION_WORK:
            return [{"field": None, "rule": "schema", "message": "FIELDS_TOO_LARGE"}]
        if _alarm_usable():
            with _time_limit(MAX_VALIDATION_SECONDS):
                rows = _error_rows(json_schema, fields)
        else:
            isolated = _error_rows_isolated(json_schema, fields)
            if isolated is None:
                raise _ValidationTimeout
            rows = isolated
    except _ValidationTimeout:
        return [{"field": None, "rule": "schema", "message": "FIELDS_VALIDATION_TIMEOUT"}]
    except _VALIDATION_DEFINITION_ERRORS:
        return [{"field": None, "rule": "schema", "message": "SCHEMA_DEFINITION_INVALID"}]
    issues: list[dict[str, Any]] = []
    for path, message in rows:
        field_name = ".".join(str(p) for p in path) or None
        issues.append(
            {
                "field": field_name,
                "rule": "schema",
                "message": message[:500],
            }
        )
    return issues


# What validating a value can raise when the schema itself is unusable; reported as SCHEMA_DEFINITION_INVALID.
_VALIDATION_DEFINITION_ERRORS = (SchemaError, Unresolvable, RecursionError, TypeError, ValueError)


def _error_rows(json_schema: dict[str, Any], fields: dict[str, Any]) -> list[tuple[list[Any], str]]:
    """The validation errors as (path, message), sorted by path: the part of _schema_issues that a pattern
    can make slow, and the only part that runs in a separate process when no timer can be set."""
    errors: list[ValidationError] = sorted(
        local_validator(json_schema).iter_errors(fields), key=lambda e: list(e.path))
    return [(list(error.path), error.message) for error in errors]


# Off the main thread (the API runs its synchronous endpoints in a thread pool) no timer can stop a slow
# pattern: SIGALRM only reaches the main thread, and Python's re cannot be stopped from another thread. There
# the validation runs in a single-use process that is killed once MAX_VALIDATION_SECONDS have passed since it
# started validating. At most _ISOLATED_SLOTS such processes run at once per API process; a request that
# cannot get one within _SLOT_WAIT_SECONDS gets ValidationUnavailable (503 at the API) instead of waiting longer.
_ISOLATED_SLOTS = threading.BoundedSemaphore(max(1, min(4, os.cpu_count() or 1)))
_SLOT_WAIT_SECONDS = 10.0
# How long a new process may take to start and report that it is ready (not attacker-controlled: the values
# are only read after this point). Forkserver children start in milliseconds; spawn (Windows) is slower.
_STARTUP_SECONDS = 30.0
# The child also stops itself (SIGALRM with the default action ends the process) this long after its own
# limit, so that it cannot outlive an API process that died before killing it.
_SELF_STOP_MARGIN_SECONDS = 1.0
_CONTEXT_LOCK = threading.Lock()
_context: Any = None


class ValidationUnavailable(RuntimeError):
    """The isolated validation could not run now: every slot stayed taken for _SLOT_WAIT_SECONDS, or the
    separate process did not start. Says nothing about the value; the API answers 503 VALIDATION_UNAVAILABLE."""


def _isolated_context() -> Any:
    """forkserver where the platform has it (a fork from a small single-threaded server, safe from a process
    with threads, with this module already imported), spawn otherwise (Windows)."""
    global _context
    with _CONTEXT_LOCK:
        if _context is None:
            if "forkserver" in multiprocessing.get_all_start_methods():
                _context = multiprocessing.get_context("forkserver")
                _context.set_forkserver_preload([__name__])
            else:
                _context = multiprocessing.get_context("spawn")
        return _context


def _isolated_child(conn: Any, json_schema: dict[str, Any], fields: dict[str, Any], limit: float) -> None:
    """Runs in the separate process: reports that it is ready, validates, sends the outcome."""
    try:
        if hasattr(signal, "setitimer"):
            signal.signal(signal.SIGALRM, signal.SIG_DFL)
            signal.setitimer(signal.ITIMER_REAL, limit + _SELF_STOP_MARGIN_SECONDS)
        conn.send(("ready",))
        try:
            rows = _error_rows(json_schema, fields)
        except _VALIDATION_DEFINITION_ERRORS:
            conn.send(("invalid",))
            return
        except Exception as exc:  # reported to the parent, which raises it as a RuntimeError
            conn.send(("crash", type(exc).__name__))
            return
        conn.send(("ok", rows))
    finally:
        conn.close()


def _error_rows_isolated(json_schema: dict[str, Any], fields: dict[str, Any]) -> list[tuple[list[Any], str]] | None:
    """_error_rows in a separate process, or None when it took longer than MAX_VALIDATION_SECONDS (the
    process is then killed). Raises SchemaError where _error_rows would have raised one of
    _VALIDATION_DEFINITION_ERRORS, so the caller reports SCHEMA_DEFINITION_INVALID as before."""
    limit = MAX_VALIDATION_SECONDS
    if not _ISOLATED_SLOTS.acquire(timeout=_SLOT_WAIT_SECONDS):
        raise ValidationUnavailable("no isolated validation slot became free")
    receiver = sender = process = None
    started = False
    try:
        context = _isolated_context()
        receiver, sender = context.Pipe(duplex=False)
        process = context.Process(target=_isolated_child, args=(sender, json_schema, fields, limit))
        process.start()
        started = True
        sender.close()
        if not receiver.poll(_STARTUP_SECONDS) or receiver.recv() != ("ready",):
            raise ValidationUnavailable("the validation process did not start")
        if not receiver.poll(limit):
            return None
        outcome = receiver.recv()
    except EOFError as exc:  # the process ended without an answer (before or after saying it was ready)
        raise ValidationUnavailable("the validation process ended without an answer") from exc
    except OSError as exc:  # it could not be started (no forkserver, no free process or descriptor)
        raise ValidationUnavailable("the validation process did not start") from exc
    finally:
        for end in (sender, receiver):
            if end is not None:
                end.close()
        if process is not None:
            if started:
                if process.is_alive():
                    process.kill()
                process.join()  # reaped here: no process is left behind, whatever happened above
            process.close()
        _ISOLATED_SLOTS.release()
    if outcome[0] == "ok":
        rows: list[tuple[list[Any], str]] = outcome[1]
        return rows
    if outcome[0] == "invalid":
        raise SchemaError("the schema raised while validating")
    raise RuntimeError(f"validation failed in the separate process: {outcome[1]}")


def _confidence_issues(
    fields: dict[str, Any], confidence: dict[str, float], per_field: dict[str, float] | None = None
) -> list[dict[str, Any]]:
    """``per_field`` (a field's own ``x-min-confidence``) can only raise the organization-wide bar."""
    default = settings().confidence_review_threshold
    issues: list[dict[str, Any]] = []
    for name in fields:
        threshold = max(default, (per_field or {}).get(name, 0.0))
        score = confidence.get(name)
        if score is None:
            issues.append(
                {
                    "field": name,
                    "rule": "no_confidence",
                    "message": "The model reported no usable confidence for this field.",
                }
            )
            continue
        try:
            score = float(score)
        except (TypeError, ValueError):
            continue
        if score < threshold:
            issues.append(
                {
                    "field": name,
                    "rule": "low_confidence",
                    "message": f"Confidence {score:.2f} is below the {threshold:.2f} review threshold.",
                }
            )
    return issues


def _mandatory_review_issues(fields: dict[str, Any]) -> list[dict[str, Any]]:
    """Fields that are always confirmed by a person, independent of the model's confidence."""
    mandatory = {n.strip() for n in settings().always_review_fields.split(",") if n.strip()}
    return [
        {
            "field": name,
            "rule": "mandatory_review",
            "message": "This field type is always confirmed by a person.",
        }
        for name in fields
        if name in mandatory and fields[name] is not None
    ]


def clamp_confidence(value: Any) -> float | None:
    """Coerce an arbitrary LLM-reported confidence value into [0, 1] or None."""
    try:
        score = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(score):
        return None
    return max(0.0, min(1.0, score))
