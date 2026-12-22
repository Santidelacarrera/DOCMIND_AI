"""Confidence calibration (improvement 3): fit on labelled values, apply only when configured."""

import json
from pathlib import Path

import pytest

from app import calibration, worker
from app.core import settings
from app.evaluation import metrics
from app.evaluation.__main__ import _fit_calibration


def test_isotonic_fit_is_monotone_and_pools_violators() -> None:
    fitted = calibration.fit(
        [(0.3, False), (0.5, False), (0.6, True), (0.9, True), (0.9, True), (0.95, False), (0.99, True)], "openai",
        "gpt-4o-mini", min_block=1,
    )
    assert list(fitted.values) == sorted(fitted.values)
    assert fitted.n == 7
    # 0.95 was wrong while 0.6 and 0.9 were right: pooled into one block of 3/4.
    assert fitted.apply(0.6) == fitted.apply(0.9) == fitted.apply(0.95) == 0.75
    assert fitted.apply(0.1) == 0.02 and fitted.apply(1.0) == 0.98  # clipped: never certain either way
    assert fitted.apply(None) is None
    assert calibration.Calibration.from_json(fitted.to_json()) == fitted


@pytest.mark.parametrize(
    "data",
    [
        {"provider": "x", "upper_bounds": [0.9, 0.5], "values": [0.1, 0.2]},  # bounds not ascending
        {"provider": "x", "upper_bounds": [0.5, 0.9], "values": [0.8, 0.2]},  # not monotone
        {"provider": "x", "upper_bounds": [0.5], "values": [1.5]},  # not a probability
        {"provider": "x", "upper_bounds": [0.5, 0.9], "values": [0.2]},  # lengths differ
    ],
)
def test_an_invalid_map_is_refused(data: dict) -> None:
    with pytest.raises(ValueError, match="CALIBRATION_INVALID"):
        calibration.Calibration.from_json(data)


def _use_map(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, provider: str, values: list[float], *,
             model: str = "", n: int = calibration.MIN_VALUES) -> None:
    path = tmp_path / "calibration.json"
    bounds = [0.5, 1.0][: len(values)]
    counts = [n // len(values)] * len(values)
    counts[-1] += n - sum(counts)
    path.write_text(json.dumps({"provider": provider, "model": model, "upper_bounds": bounds, "values": values,
                                "counts": counts, "n": n}))
    monkeypatch.setenv("CONFIDENCE_CALIBRATION_FILE", str(path))
    settings.cache_clear()
    calibration.load.cache_clear()
    calibration._usable.cache_clear()


def test_a_map_for_another_provider_or_model_is_not_used(monkeypatch, tmp_path) -> None:
    _use_map(monkeypatch, tmp_path, "openai", [0.5], model="gpt-4o-mini")
    try:
        assert calibration.active("mock", None) is None
        assert calibration.active("openai", "gpt-4.1") is None  # same provider, another model
        assert calibration.active("openai", None) is None
        assert calibration.active("openai", "gpt-4o-mini") is not None
    finally:
        settings.cache_clear()


def test_a_map_fitted_on_too_few_values_is_not_used(monkeypatch, tmp_path, caplog) -> None:
    _use_map(monkeypatch, tmp_path, "openai", [0.5], model="gpt-4o-mini", n=calibration.MIN_VALUES - 1)
    try:
        with caplog.at_level("ERROR", logger="docmind.calibration"):
            assert calibration.active("openai", "gpt-4o-mini") is None
            assert calibration.active("openai", "gpt-4o-mini") is None
    finally:
        settings.cache_clear()
    assert len([r for r in caplog.records if "too few values" in r.getMessage()]) == 1  # logged once


@pytest.mark.parametrize("content", [None, "{not json", '{"provider": "openai"}',
                                     '{"provider": "openai", "upper_bounds": [0.9, 0.5], "values": [0.1, 0.2]}'])
def test_a_missing_or_broken_file_leaves_confidence_uncalibrated(monkeypatch, tmp_path, caplog, content) -> None:
    path = tmp_path / "calibration.json"
    if content is not None:
        path.write_text(content)
    monkeypatch.setenv("CONFIDENCE_CALIBRATION_FILE", str(path))
    settings.cache_clear()
    calibration.load.cache_clear()
    calibration._usable.cache_clear()
    try:
        with caplog.at_level("ERROR", logger="docmind.calibration"):
            assert calibration.active("openai", "gpt-4o-mini") is None
            assert calibration.active("openai", "gpt-4o-mini") is None
    finally:
        settings.cache_clear()
    assert len([r for r in caplog.records if "unusable" in r.getMessage()]) == 1  # logged once, no crash


def test_small_steps_are_pooled_and_the_fit_stays_monotone() -> None:
    # 3 wrong values at 0.4, then 12 right at 0.6 and 2 wrong at 0.95: the 3 and the 2 are too few
    # to be a step of their own.
    pairs = [(0.4, False)] * 3 + [(0.6, True)] * 12 + [(0.95, False)] * 2
    fitted = calibration.fit(pairs, "openai", "gpt-4o-mini")
    assert list(fitted.values) == sorted(fitted.values)
    assert len(fitted.values) == 1  # everything pooled: no step had 10 values on its own after PAV
    assert fitted.values[0] == round(12 / 17, 4)
    many = [(0.3, False)] * 10 + [(0.3, True)] * 2 + [(0.9, True)] * 20
    two = calibration.fit(many, "openai", "gpt-4o-mini")
    assert two.values == (round(2 / 12, 4), 0.98)  # two steps of 10+ values; the top one clipped
    assert two.model == "gpt-4o-mini"


def test_without_a_map_confidence_is_the_models_own(monkeypatch) -> None:
    monkeypatch.delenv("CONFIDENCE_CALIBRATION_FILE", raising=False)
    settings.cache_clear()
    assert calibration.active("mock", None) is None


def test_the_worker_reviews_against_calibrated_confidence(register, client, monkeypatch, tmp_path) -> None:
    # The mock model says 0.93-0.99; this map says its values are right half of the time.
    _use_map(monkeypatch, tmp_path, "mock", [0.5, 0.5])
    try:
        acct = register()
        upload = acct.upload(acct.project()).json()
        worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
        data = client.get(
            f"/api/v1/documents/{upload['document_id']}/extraction?organization_id={acct.org}",
            headers=acct.headers,
        ).json()
    finally:
        settings.cache_clear()
    fields = {f["name"]: f for f in data["fields"]}
    assert data["method"]["confidence_calibrated"] is True
    assert fields["invoice_number"]["confidence"] == 0.5
    assert fields["invoice_number"]["needs_review"] is True  # 0.5 < CONFIDENCE_REVIEW_THRESHOLD
    assert data["result"]["confidence"]["invoice_number"] == 0.99  # what the model said is kept


def test_the_evaluation_fits_on_development_documents_and_measures_on_the_rest(tmp_path) -> None:
    from app.evaluation import corpus

    dev = min(corpus.DEVELOPMENT_IDS)
    o = metrics.Observation
    observations = (
        [o(dev, f"f{i}", i % 2 == 0, 0.95, False, evidence="exact") for i in range(10)]
        + [o("added_later_doc", f"g{i}", i % 2 == 0, 0.95, False, evidence="exact") for i in range(10)]
        + [o(dev, "abstained", True, 0.0, False, evidence="not_applicable")]  # not fitted on
    )
    out = tmp_path / "map.json"
    _fit_calibration(observations, "openai", out, "gpt-4o-mini")
    data = json.loads(out.read_text())
    assert data["provider"] == "openai" and data["model"] == "gpt-4o-mini" and data["n"] == 10
    assert data["usable"] is False  # 10 values: the worker would not apply this map
    assert data["values"] == [0.5]
    assert data["holdout"]["n"] == 10
    assert data["holdout"]["ece_before"] == pytest.approx(0.45) and data["holdout"]["ece_after"] == 0.0


def test_the_worker_records_which_map_it_used(register, client, monkeypatch, tmp_path) -> None:
    _use_map(monkeypatch, tmp_path, "mock", [0.5, 0.5])
    try:
        acct = register()
        upload = acct.upload(acct.project()).json()
        worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
        data = client.get(
            f"/api/v1/documents/{upload['document_id']}/extraction?organization_id={acct.org}",
            headers=acct.headers,
        ).json()
    finally:
        settings.cache_clear()
    assert data["result"]["confidence_calibration"] == {"provider": "mock", "model": "", "n": calibration.MIN_VALUES}


def test_a_broken_map_does_not_stop_the_worker(register, client, monkeypatch, tmp_path) -> None:
    path = tmp_path / "calibration.json"
    path.write_text("{not json")
    monkeypatch.setenv("CONFIDENCE_CALIBRATION_FILE", str(path))
    settings.cache_clear()
    calibration.load.cache_clear()
    calibration._usable.cache_clear()
    try:
        acct = register()
        upload = acct.upload(acct.project()).json()
        worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
        data = client.get(
            f"/api/v1/documents/{upload['document_id']}/extraction?organization_id={acct.org}",
            headers=acct.headers,
        ).json()
    finally:
        settings.cache_clear()
    assert data["method"]["confidence_calibrated"] is False
    assert data["result"]["confidence"]["invoice_number"] == 0.99


def test_the_block_counts_must_add_up_to_n() -> None:
    fitted = calibration.fit([(0.4 + i / 100, i % 3 != 0) for i in range(30)], "openai", "gpt-4o-mini")
    assert sum(fitted.counts) == fitted.n == 30
    data = fitted.to_json()
    assert calibration.Calibration.from_json(data) == fitted
    with pytest.raises(ValueError, match="CALIBRATION_INVALID"):
        calibration.Calibration.from_json({**data, "n": 300})  # claims more values than it was fitted on
    with pytest.raises(ValueError, match="CALIBRATION_INVALID"):
        calibration.Calibration.from_json({**data, "counts": [*data["counts"], 5]})
    # A map written before the counts existed still loads; its n cannot be checked.
    older = {k: v for k, v in data.items() if k != "counts"}
    assert calibration.Calibration.from_json(older).counts == ()


def test_a_map_for_another_model_says_why_once(monkeypatch, tmp_path, caplog) -> None:
    _use_map(monkeypatch, tmp_path, "openai", [0.5], model="gpt-4o-mini")
    calibration._log_mismatch.cache_clear()
    try:
        with caplog.at_level("WARNING", logger="docmind.calibration"):
            assert calibration.active("openai", "gpt-4.1") is None
            assert calibration.active("openai", "gpt-4.1") is None
    finally:
        settings.cache_clear()
    mismatches = [r for r in caplog.records if "another provider or model" in r.getMessage()]
    assert len(mismatches) == 1
    assert (mismatches[0].fitted_model, mismatches[0].model) == ("gpt-4o-mini", "gpt-4.1")  # type: ignore[attr-defined]


def test_mandatory_review_fields_go_to_review_even_when_the_map_says_0_98(register, client, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("ALWAYS_REVIEW_FIELDS", "invoice_number")
    _use_map(monkeypatch, tmp_path, "mock", [0.98, 0.98])
    try:
        acct = register()
        upload = acct.upload(acct.project()).json()
        worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
        data = client.get(
            f"/api/v1/documents/{upload['document_id']}/extraction?organization_id={acct.org}",
            headers=acct.headers,
        ).json()
    finally:
        settings.cache_clear()
    fields = {f["name"]: f for f in data["fields"]}
    assert data["method"]["confidence_calibrated"] is True
    assert fields["invoice_number"]["confidence"] == 0.98
    assert fields["invoice_number"]["needs_review"] is True  # always confirmed by a person


def test_the_ocr_cap_applies_after_calibration() -> None:
    from app.provenance import Evidence, ocr_capped_confidence

    fitted = calibration.Calibration("mock", (1.0,), (0.98,), calibration.MIN_VALUES)
    stated = {"total": fitted.apply(0.99)}
    evidence = {"total": Evidence(status="exact", page=1, snippet="1.000")}
    capped, issues = ocr_capped_confidence(evidence, stated, [0.55], threshold=0.70)
    assert stated["total"] == 0.98 and capped["total"] == 0.55
    assert [i["rule"] for i in issues] == ["low_confidence"]  # the bad scan still sends it to review


def _write_map(monkeypatch, tmp_path: Path, data: dict) -> None:
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps(data))
    monkeypatch.setenv("CONFIDENCE_CALIBRATION_FILE", str(path))
    settings.cache_clear()
    calibration.load.cache_clear()
    calibration._usable.cache_clear()


def test_a_map_without_counts_is_used_only_for_the_mock(monkeypatch, tmp_path, caplog) -> None:
    base = {"upper_bounds": [1.0], "values": [0.5], "n": calibration.MIN_VALUES}
    try:
        _write_map(monkeypatch, tmp_path, {**base, "provider": "openai", "model": "gpt-4o-mini"})
        with caplog.at_level("ERROR", logger="docmind.calibration"):
            assert calibration.active("openai", "gpt-4o-mini") is None
        assert any("no per-step counts" in r.getMessage() for r in caplog.records)
        _write_map(monkeypatch, tmp_path, {**base, "provider": "mock", "model": ""})
        assert calibration.active("mock", None) is not None  # the first maps (#145) were for the mock
    finally:
        settings.cache_clear()


def test_a_map_with_a_step_under_min_block_is_not_used(monkeypatch, tmp_path, caplog) -> None:
    n = calibration.MIN_VALUES
    data = {"provider": "openai", "model": "gpt-4o-mini", "upper_bounds": [0.5, 1.0], "values": [0.4, 0.9],
            "counts": [calibration.MIN_BLOCK - 1, n - calibration.MIN_BLOCK + 1], "n": n}
    try:
        _write_map(monkeypatch, tmp_path, data)
        with caplog.at_level("ERROR", logger="docmind.calibration"):
            assert calibration.active("openai", "gpt-4o-mini") is None
        assert any("step fitted on too few values" in r.getMessage() for r in caplog.records)
    finally:
        settings.cache_clear()


def test_a_scanned_value_ends_capped_and_in_review_even_with_a_map_at_0_98(register, client, monkeypatch, tmp_path) -> None:
    from app.evaluation.pdfgen import digital_pdf

    class OCR:
        def __init__(self) -> None:
            self.last_confidences: list[float | None] = []
            self.last_low_words: list[set[str]] = []

        def extract_pages(self, content: bytes, page_numbers: list[int] | None = None) -> list[str]:
            self.last_confidences = [0.60]
            self.last_low_words = [set()]
            return ["Customer: Juan Pérez"]

    monkeypatch.setattr(worker, "TesseractProvider", OCR)
    _use_map(monkeypatch, tmp_path, "mock", [0.98, 0.98])
    pdf = digital_pdf([
        ["Invoice TEST-001 (test_document)", "This first page has embedded text."],
        [],
        ["Closing page, also with embedded text that is long enough."],
    ])
    try:
        acct = register()
        upload = acct.upload(acct.project(), pdf).json()
        worker.process_document.run(upload["job_id"])  # type: ignore[attr-defined]
        data = client.get(
            f"/api/v1/documents/{upload['document_id']}/extraction?organization_id={acct.org}",
            headers=acct.headers,
        ).json()
    finally:
        settings.cache_clear()
    fields = {f["name"]: f for f in data["fields"]}
    assert data["method"]["confidence_calibrated"] is True
    assert fields["customer_name"]["confidence"] == 0.60  # the scan's OCR confidence, not the map's 0.98
    assert fields["customer_name"]["needs_review"] is True



@pytest.mark.parametrize("seed", range(40))
def test_fit_never_leaves_a_step_under_min_block(seed) -> None:
    """QA on #167: the worker refuses a map with a step under MIN_BLOCK, so fit() must never write one,
    whatever the data (ties, runs of the same answer, a short tail at either end)."""
    import random

    rng = random.Random(seed)
    size = rng.randint(calibration.MIN_BLOCK, 400)
    levels = [round(rng.random(), rng.choice([1, 2, 3])) for _ in range(rng.randint(1, 25))]  # many ties
    pairs = [(c, rng.random() < c) for c in (rng.choice(levels) for _ in range(size))]
    fitted = calibration.fit(pairs, "openai", "gpt-4o-mini")
    assert sum(fitted.counts) == fitted.n == size
    assert len(fitted.counts) == len(fitted.values) == len(fitted.upper_bounds)
    assert min(fitted.counts) >= calibration.MIN_BLOCK
    assert list(fitted.values) == sorted(fitted.values) and list(fitted.upper_bounds) == sorted(fitted.upper_bounds)
    assert calibration.Calibration.from_json(fitted.to_json()) == fitted  # the worker can read it back


def test_fit_on_fewer_values_than_one_step_gives_one_step() -> None:
    pairs = [(0.2, False), (0.5, True), (0.9, True)]
    fitted = calibration.fit(pairs, "openai")
    assert fitted.counts == (3,) and fitted.n == 3  # below MIN_VALUES, so the worker would not use it anyway
