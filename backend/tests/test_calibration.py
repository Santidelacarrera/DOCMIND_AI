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
        [(0.3, False), (0.5, False), (0.6, True), (0.9, True), (0.9, True), (0.95, False), (0.99, True)], "openai"
    )
    assert list(fitted.values) == sorted(fitted.values)
    assert fitted.n == 7
    # 0.95 was wrong while 0.6 and 0.9 were right: pooled into one block of 3/4.
    assert fitted.apply(0.6) == fitted.apply(0.9) == fitted.apply(0.95) == 0.75
    assert fitted.apply(0.1) == 0.0 and fitted.apply(1.0) == 1.0  # below/above the fitted range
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


def _use_map(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, provider: str, values: list[float]) -> None:
    path = tmp_path / "calibration.json"
    bounds = [0.5, 1.0][: len(values)]
    path.write_text(json.dumps({"provider": provider, "upper_bounds": bounds, "values": values, "n": 50}))
    monkeypatch.setenv("CONFIDENCE_CALIBRATION_FILE", str(path))
    settings.cache_clear()
    calibration.load.cache_clear()


def test_a_map_for_another_provider_is_not_used(monkeypatch, tmp_path) -> None:
    _use_map(monkeypatch, tmp_path, "openai", [0.5])
    try:
        assert calibration.active("mock") is None
        assert calibration.active("openai") is not None
    finally:
        settings.cache_clear()


def test_without_a_map_confidence_is_the_models_own(monkeypatch) -> None:
    monkeypatch.delenv("CONFIDENCE_CALIBRATION_FILE", raising=False)
    settings.cache_clear()
    assert calibration.active("mock") is None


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
    _fit_calibration(observations, "openai", out)
    data = json.loads(out.read_text())
    assert data["provider"] == "openai" and data["n"] == 10
    assert data["values"] == [0.5]
    assert data["holdout"]["n"] == 10
    assert data["holdout"]["ece_before"] == pytest.approx(0.45) and data["holdout"]["ece_after"] == 0.0
