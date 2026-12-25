"""Malformed JSON Schemas: refused when saved, and reported (not crashing the job) when an old one is used."""
from __future__ import annotations

import pytest

from app.validation import _schema_issues

BAD = [
    {"type": "object", "properties": {"a": {"type": "nope"}}},
    {"type": "object", "properties": {"a": {"type": "string", "pattern": "("}}},
    {"type": "object", "properties": {"a": {"type": "string", "minLength": "x"}}},
    # An ECMAScript Unicode class: Python's re refuses it (mejora 83, see docs/API.md).
    {"type": "object", "properties": {"a": {"type": "string", "pattern": "^\\p{L}+$"}}},
]


@pytest.mark.parametrize("schema", BAD)
def test_a_malformed_schema_is_refused_when_created(client, register, schema) -> None:
    acct = register()
    response = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=bad", json=schema,
                           headers=acct.headers)
    assert response.status_code == 422 and response.json()["detail"] == "SCHEMA_INVALID"


def test_a_malformed_schema_is_refused_as_a_new_version(client, register) -> None:
    acct = register()
    created = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=ok",
                          json={"type": "object", "properties": {"a": {"type": "string"}}}, headers=acct.headers)
    assert created.status_code == 201
    schema_id = created.json()["id"]
    response = client.post(f"/api/v1/schemas/{schema_id}/versions?organization_id={acct.org}",
                           json=BAD[0], headers=acct.headers)
    assert response.status_code == 422 and response.json()["detail"] == "SCHEMA_INVALID"


@pytest.mark.parametrize("schema", BAD)
def test_a_malformed_saved_schema_is_an_issue_not_a_crash(schema) -> None:
    assert _schema_issues(schema, {"a": "x"}) == [
        {"field": None, "rule": "schema", "message": "SCHEMA_DEFINITION_INVALID"}]


def test_a_valid_schema_still_reports_field_errors() -> None:
    issues = _schema_issues({"type": "object", "properties": {"a": {"type": "integer"}}}, {"a": "x"})
    assert [i["field"] for i in issues] == ["a"]


def _ref(target: str) -> dict[str, object]:
    return {"type": "object", "properties": {"a": {"$ref": target}}}


REMOTE = _ref("http://169.254.169.254/latest/meta-data/")
MISSING = _ref("#/$defs/nope")
# Every way a reference could leave the schema: a URL, a file, a path next to the schema, an anchor.
OUTSIDE = [REMOTE, _ref("https://example.invalid/s.json"), _ref("file:///etc/passwd"), _ref("other.json"),
           _ref("../schemas/other.json#/x"), _ref("#anchor"),
           {"type": "object", "properties": {"a": {"$dynamicRef": "https://example.invalid/s.json"}}}]
LOCAL = {"type": "object", "$defs": {"name": {"type": "string"}}, "properties": {"a": {"$ref": "#/$defs/name"}}}


@pytest.mark.parametrize("schema", [*OUTSIDE, MISSING])
def test_a_reference_outside_the_schema_is_refused_when_created(client, register, schema) -> None:
    acct = register()
    response = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=ref", json=schema,
                           headers=acct.headers)
    assert response.status_code == 422 and response.json()["detail"] == "SCHEMA_INVALID"


def test_a_reference_inside_the_schema_is_accepted(client, register) -> None:
    acct = register()
    response = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=ref", json=LOCAL,
                           headers=acct.headers)
    assert response.status_code == 201, response.text
    assert [i["field"] for i in _schema_issues(LOCAL, {"a": 1})] == ["a"]


@pytest.mark.parametrize("schema", [*OUTSIDE, MISSING])
def test_a_saved_schema_with_a_bad_reference_is_an_issue_and_never_fetched(schema, monkeypatch) -> None:
    import builtins
    import urllib.request

    real_open = builtins.open

    def no_fetch(*_: object, **__: object) -> None:
        raise AssertionError("a schema reference made a network request")

    def no_reference_file(file: object, *args: object, **kwargs: object) -> object:
        if str(file).endswith(("passwd", "other.json")):
            raise AssertionError(f"a schema reference opened {file}")
        return real_open(file, *args, **kwargs)  # type: ignore[call-overload]

    # urlopen also serves file:// URLs, so this covers the network and local files alike.
    monkeypatch.setattr(urllib.request, "urlopen", no_fetch)
    monkeypatch.setattr(builtins, "open", no_reference_file)
    assert _schema_issues(schema, {"a": "x"}) == [
        {"field": None, "rule": "schema", "message": "SCHEMA_DEFINITION_INVALID"}]


@pytest.mark.parametrize("schema", OUTSIDE[:-1])  # the last one is $dynamicRef, which does not resolve this way
def test_the_local_validator_never_fetches_even_when_asked_directly(schema, monkeypatch) -> None:
    import urllib.request

    from referencing.exceptions import Unresolvable

    from app.validation import local_validator

    def no_fetch(*_: object, **__: object) -> None:
        raise AssertionError("a schema reference made a network request")

    monkeypatch.setattr(urllib.request, "urlopen", no_fetch)
    with pytest.raises(Unresolvable):
        list(local_validator(schema).iter_errors({"a": "x"}))


def _deep(levels: int) -> dict[str, object]:
    node: dict[str, object] = {"type": "string"}
    for _ in range(levels):
        node = {"type": "object", "properties": {"a": node}}
    return node


SELF_LOOP = {"type": "object", "$defs": {"a": {"$ref": "#/$defs/a"}}, "properties": {"x": {"$ref": "#/$defs/a"}}}
ROOT_LOOP = {"type": "object", "allOf": [{"$ref": "#"}]}
TWO_STEP_LOOP = {"type": "object", "$defs": {"a": {"$ref": "#/$defs/b"}, "b": {"anyOf": [{"$ref": "#/$defs/a"}]}},
                 "properties": {"x": {"$ref": "#/$defs/a"}}}
# Each of these used to be saved and then fail every extraction that used it (RecursionError, or "#"
# read against another base), or to answer 500 when saved (a schema deeper than check_schema can walk).
UNUSABLE = [SELF_LOOP, ROOT_LOOP, TWO_STEP_LOOP,
            {"type": "object", "properties": {"x": {"$id": "https://example.invalid/x", "type": "string"}}},
            {"type": "object", "properties": {"x": {"$anchor": "a", "type": "string"}}},
            _deep(300)]
TREE = {"type": "object", "$defs": {"node": {"type": "object", "properties": {"child": {"$ref": "#/$defs/node"}}}},
        "properties": {"x": {"$ref": "#/$defs/node"}}}


@pytest.mark.parametrize("schema", UNUSABLE)
def test_a_schema_that_cannot_be_validated_safely_is_refused_when_created(client, register, schema) -> None:
    acct = register()
    response = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=loop", json=schema,
                           headers=acct.headers)
    assert response.status_code == 422 and response.json()["detail"] == "SCHEMA_INVALID"


@pytest.mark.parametrize("schema", UNUSABLE)
def test_an_unusable_saved_schema_is_an_issue_not_a_crash(schema) -> None:
    assert _schema_issues(schema, {"x": "v"}) == [
        {"field": None, "rule": "schema", "message": "SCHEMA_DEFINITION_INVALID"}]


def test_a_recursive_tree_schema_is_still_fine(client, register) -> None:
    acct = register()
    response = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=tree", json=TREE,
                           headers=acct.headers)
    assert response.status_code == 201, response.text
    assert _schema_issues(TREE, {"x": {"child": {"child": {}}}}) == []
    assert [i["field"] for i in _schema_issues(TREE, {"x": {"child": 3}})] == ["x.child"]


def test_a_schema_within_the_depth_limit_is_fine() -> None:
    from app.validation import MAX_SCHEMA_DEPTH, definition_problem

    # properties + child = two levels per step, so this stays just under the limit.
    assert definition_problem(_deep(MAX_SCHEMA_DEPTH // 2 - 1)) is None


def _diamond(levels: int) -> dict[str, object]:
    """Each level applies the one below twice: 2^levels subschemas for one value, in a tiny schema."""
    defs: dict[str, object] = {"l0": {"type": "string"}}
    for i in range(1, levels + 1):
        defs[f"l{i}"] = {"allOf": [{"$ref": f"#/$defs/l{i - 1}"}, {"$ref": f"#/$defs/l{i - 1}"}]}
    return {"type": "object", "$defs": defs, "properties": {"x": {"$ref": f"#/$defs/l{levels}"}}}


def test_a_schema_that_unfolds_into_too_much_work_is_refused_when_created(client, register) -> None:
    acct = register()
    response = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=diamond", json=_diamond(30),
                           headers=acct.headers)
    assert response.status_code == 422 and response.json()["detail"] == "SCHEMA_INVALID"


def test_a_saved_schema_that_unfolds_into_too_much_work_is_an_issue_and_cheap_to_detect() -> None:
    import time

    started = time.monotonic()
    assert _schema_issues(_diamond(60), {"x": "v"}) == [
        {"field": None, "rule": "schema", "message": "SCHEMA_DEFINITION_INVALID"}]
    # The check stops at the cap (about 40 ms locally); validating this schema would never end. One
    # second leaves room for a slow CI runner and still catches a check that walks much more than the cap.
    assert time.monotonic() - started < 1


def test_a_small_diamond_is_still_fine() -> None:
    from app.validation import definition_problem

    assert definition_problem(_diamond(10)) is None  # 1024 subschemas: well under the cap
    assert _schema_issues(_diamond(10), {"x": "v"}) == []


def test_a_value_deeper_than_the_limit_is_reported_not_validated() -> None:
    from app.validation import MAX_FIELDS_DEPTH

    value: dict[str, object] = {}
    for _ in range(MAX_FIELDS_DEPTH):
        value = {"child": value}
    assert _schema_issues(TREE, {"x": value}) == [{"field": None, "rule": "schema", "message": "FIELDS_TOO_DEEP"}]
    shallow: dict[str, object] = {}
    for _ in range(MAX_FIELDS_DEPTH - 2):
        shallow = {"child": shallow}
    assert _schema_issues(TREE, {"x": shallow}) == []


def _diamond_items(levels: int) -> dict[str, object]:
    """An accepted schema (2^levels subschemas, under the expansion cap) applied to every array element."""
    schema = _diamond(levels)
    schema["properties"] = {"x": {"type": "array", "items": {"$ref": f"#/$defs/l{levels}"}}}
    return schema


def test_a_long_array_under_a_heavy_schema_is_reported_not_validated() -> None:
    """Mejora 95: "items" applies the schema to every element, so the expansion cap alone does not bound
    the work. Past MAX_VALIDATION_WORK the answer is reported (FIELDS_TOO_LARGE) instead of validated."""
    import time

    from app.validation import NOT_REPAIRABLE, definition_problem

    schema = _diamond_items(12)  # 16 384 subschemas per element: accepted when saved
    assert definition_problem(schema) is None
    started = time.monotonic()
    assert _schema_issues(schema, {"x": ["v"] * 500}) == [
        {"field": None, "rule": "schema", "message": "FIELDS_TOO_LARGE"}]
    assert time.monotonic() - started < 1
    assert "FIELDS_TOO_LARGE" in NOT_REPAIRABLE  # asking the model again cannot make the schema lighter


def test_an_ordinary_schema_still_validates_long_arrays() -> None:
    schema = {"type": "object", "properties": {"lines": {"type": "array", "items": {
        "type": "object", "properties": {"name": {"type": "string"}, "qty": {"type": "number"}}}}}}
    assert _schema_issues(schema, {"lines": [{"name": "a", "qty": 1}] * 2000}) == []
    issues = _schema_issues(schema, {"lines": [{"name": "a", "qty": "x"}] + [{"name": "a", "qty": 1}] * 1999})
    assert [i["field"] for i in issues] == ["lines.0.qty"]


def test_the_schema_expansion_is_walked_once_per_check(monkeypatch) -> None:
    # Mejora 103 (QA note on #214): the definition check and the work bound share one walk.
    from app import validation

    calls = []
    real = validation._expansion_size
    monkeypatch.setattr(validation, "_expansion_size", lambda schema, *a: calls.append(1) or real(schema, *a))
    schema = {"type": "object", "properties": {"lines": {"type": "array", "items": {"type": "string"}}}}
    assert validation._schema_issues(schema, {"lines": ["a", "b"]}) == []
    assert len(calls) == 1


RISKY = [r"^(a+)+$", r"^(\w*\s?)*$", r"^((ab)*)*$", r"^(?:\s*\w+)*$", "x" * 1001,
         r"^(?>(a+)+b)$", r"^((a+)+b)++$"]  # an atomic or possessive wrapper doesn't hide the nesting
SAFE = [r"^[A-Z]{2}-\d+$", r"^\d{1,3}(\.\d{3})*,\d{2}$", r"^(\d+-)?\d+$", r"^(a++)+$", r"^(?>a+)+$"]


@pytest.mark.parametrize("pattern", RISKY)
def test_a_pattern_that_can_backtrack_forever_is_refused(client, register, pattern) -> None:
    # Mejoras 74 and 104 (security note on #214): validation has no timeout, so a nested unbounded repeat
    # could hold the worker on a string that almost matches.
    acct = register()
    schema = {"type": "object", "properties": {"a": {"type": "string", "pattern": pattern}}}
    response = client.post(f"/api/v1/schemas?organization_id={acct.org}&name=redos", json=schema,
                           headers=acct.headers)
    assert response.status_code == 422 and response.json()["detail"] == "SCHEMA_INVALID"
    assert _schema_issues(schema, {"a": "a" * 40 + "!"}) == [
        {"field": None, "rule": "schema", "message": "SCHEMA_DEFINITION_INVALID"}]


def test_a_risky_pattern_property_name_is_refused_too() -> None:
    from app.validation import definition_problem

    assert definition_problem({"type": "object", "patternProperties": {r"^(a+)+$": {"type": "string"}}})


@pytest.mark.parametrize("pattern", SAFE)
def test_ordinary_and_possessive_patterns_are_kept(pattern) -> None:
    from app.validation import definition_problem

    assert definition_problem({"type": "object", "properties": {"a": {"type": "string", "pattern": pattern}}}) is None


def test_a_slow_pattern_that_passes_the_save_check_is_stopped_by_the_time_limit(monkeypatch) -> None:
    """Mejora 108: overlapping alternatives such as (a|aa)+ pass the save check and can backtrack for
    seconds on a value the model wrote. Validation stops at MAX_VALIDATION_SECONDS and reports it instead."""
    import signal
    import time

    from app import validation
    from app.validation import NOT_REPAIRABLE, definition_problem

    monkeypatch.setattr(validation, "MAX_VALIDATION_SECONDS", 0.2)
    schema = {"type": "object", "properties": {"a": {"type": "string", "pattern": "^(a|aa)+$"}}}
    assert definition_problem(schema) is None  # a known limit of the save check
    started = time.monotonic()
    assert _schema_issues(schema, {"a": "a" * 60 + "!"}) == [
        {"field": None, "rule": "schema", "message": "FIELDS_VALIDATION_TIMEOUT"}]
    assert time.monotonic() - started < 1.5
    assert "FIELDS_VALIDATION_TIMEOUT" in NOT_REPAIRABLE  # asking the model again cannot make it faster
    # Not an Exception, so an "except Exception" inside the validator cannot swallow the stop.
    assert not issubclass(validation._ValidationTimeout, Exception)
    # The timer and the handler are left as they were, and an ordinary value still validates.
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)
    assert signal.getsignal(signal.SIGALRM) is signal.SIG_DFL
    assert _schema_issues(schema, {"a": "aaaa"}) == []
    assert _schema_issues(schema, {"a": "aab"})[0]["field"] == "a"


def test_the_time_limit_stays_out_of_the_way_of_another_timer_and_of_threads(monkeypatch) -> None:
    import signal
    import threading

    from app import validation

    with validation._time_limit(5):  # sets the timer in the main thread
        assert signal.getitimer(signal.ITIMER_REAL)[0] > 0
        with validation._time_limit(5):  # nested: a timer is already running, so this one leaves it alone
            pass
        assert signal.getitimer(signal.ITIMER_REAL)[0] > 0
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)

    seen: list[tuple[float, float]] = []

    def in_thread() -> None:
        with validation._time_limit(5):
            seen.append(signal.getitimer(signal.ITIMER_REAL))

    worker = threading.Thread(target=in_thread)
    worker.start()
    worker.join()
    assert seen == [(0.0, 0.0)]  # no timer outside the main thread: the task's time limit is the backstop


def _validate_slow_pattern_in_pool_child() -> tuple[bool, list[dict[str, object]], bool]:
    """Runs inside a billiard pool child, as a Celery prefork task does."""
    import signal

    import billiard.common

    from app import validation

    validation.MAX_VALIDATION_SECONDS = 0.2
    borrowed = signal.getsignal(signal.SIGALRM) is billiard.common._shutdown_cleanup
    schema = {"type": "object", "properties": {"a": {"type": "string", "pattern": "^(a|aa)+$"}}}
    issues = _schema_issues(schema, {"a": "a" * 60 + "!"})
    restored = signal.getsignal(signal.SIGALRM) is billiard.common._shutdown_cleanup
    return borrowed, issues, restored


def test_the_time_limit_works_in_a_prefork_pool_child() -> None:
    """Security on #236: billiard (the pool behind Celery's prefork worker) gives every child its own SIGALRM
    handler, so a limit that only accepted the default handler never armed in the real worker. This runs the
    validation in a real billiard pool child and expects the stop, with billiard's handler put back."""
    import billiard.pool

    pool = billiard.pool.Pool(processes=1)
    try:
        borrowed, issues, restored = pool.apply_async(_validate_slow_pattern_in_pool_child).get(timeout=60)
    finally:
        pool.terminate()
        pool.join()
    assert borrowed, "the pool child no longer has billiard's SIGALRM handler: revisit _replaceable_alarm_handler"
    assert issues == [{"field": None, "rule": "schema", "message": "FIELDS_VALIDATION_TIMEOUT"}]
    assert restored
