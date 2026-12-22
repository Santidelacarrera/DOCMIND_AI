"""Calibrated field confidence: map the model's self-reported confidence to observed accuracy.

The model's ``confidence`` is a ranking hint, not a probability (``docs/API.md``). Given a labelled
evaluation run, :func:`fit` learns a monotone, piecewise-constant map from stated confidence to the
share of values that were right (isotonic regression, pool-adjacent-violators). The worker applies it
only when ``CONFIDENCE_CALIBRATION_FILE`` points at a fitted map, and the API then reports
``confidence_calibrated: true``. The run's ``result.confidence`` keeps what the model said.

A map is only valid for the provider *and model* it was fitted on, and only as good as the labelled
documents behind it: fit it on real, representative documents (``docs/EVALUATION.md``), never ship
one fitted on the synthetic corpus. So :func:`active` uses a map only when its provider and model
match the running ones and it was fitted on at least :data:`MIN_VALUES` values; a missing or broken
file, or one fitted for another provider or model, is logged once and the worker carries on uncalibrated. :func:`load` caches the file, so a new
map takes effect when the worker restarts.
"""

import json
import logging
from bisect import bisect_left
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

logger = logging.getLogger("docmind.calibration")

MIN_BLOCK = 10  # labelled values per step: a step fitted on 2 or 3 values is noise, not accuracy
CLIP = (0.02, 0.98)  # never claim a value is certainly wrong or certainly right
MIN_VALUES = 200  # a map fitted on fewer labelled values is not used


@dataclass(frozen=True)
class Calibration:
    provider: str
    upper_bounds: tuple[float, ...]  # ascending: block i covers stated confidence <= upper_bounds[i]
    values: tuple[float, ...]  # non-decreasing accuracy of each block
    n: int  # labelled values the map was fitted on
    model: str = ""  # the model it was fitted on ("" for a provider without one, such as the mock)
    counts: tuple[int, ...] = ()  # labelled values in each block; they add up to ``n`` (older maps: none)

    def apply(self, confidence: float | None) -> float | None:
        if confidence is None or not self.values:
            return confidence
        i = bisect_left(self.upper_bounds, confidence)
        return self.values[min(i, len(self.values) - 1)]

    def to_json(self) -> dict[str, Any]:
        return {"provider": self.provider, "model": self.model, "upper_bounds": list(self.upper_bounds),
                "values": list(self.values), "counts": list(self.counts), "n": self.n}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Calibration":
        bounds = tuple(float(b) for b in data["upper_bounds"])
        values = tuple(float(v) for v in data["values"])
        if len(bounds) != len(values) or list(bounds) != sorted(bounds) or list(values) != sorted(values):
            raise ValueError("CALIBRATION_INVALID")
        if any(not 0.0 <= v <= 1.0 for v in (*bounds, *values)):
            raise ValueError("CALIBRATION_INVALID")
        n = int(data.get("n", 0))
        if n < 0:
            raise ValueError("CALIBRATION_INVALID")
        # The per-block counts, when present, must add up to n: a map edited by hand to claim more
        # labelled values than it was fitted on is refused, not trusted.
        counts = tuple(int(c) for c in data.get("counts") or ())
        if counts and (len(counts) != len(values) or any(c <= 0 for c in counts) or sum(counts) != n):
            raise ValueError("CALIBRATION_INVALID")
        return cls(str(data.get("provider", "")), bounds, values, n, str(data.get("model") or ""), counts)


def fit(pairs: list[tuple[float, bool]], provider: str, model: str = "", *, min_block: int = MIN_BLOCK) -> Calibration:
    """Isotonic fit of correctness on stated confidence (pool adjacent violators).

    ``pairs`` are (stated confidence, value was correct). Ties in confidence share one block. Blocks
    with fewer than ``min_block`` values are pooled with a neighbour (pooling adjacent blocks of a
    monotone fit keeps it monotone), and every value is clipped to :data:`CLIP`."""
    points = sorted((c, 1.0 if ok else 0.0) for c, ok in pairs)
    # Each block: [upper confidence, sum of correctness, count]
    blocks: list[list[float]] = []
    for conf, ok in points:
        if blocks and blocks[-1][0] == conf:
            blocks[-1][1] += ok
            blocks[-1][2] += 1
        else:
            blocks.append([conf, ok, 1.0])
        while len(blocks) > 1 and blocks[-2][1] / blocks[-2][2] > blocks[-1][1] / blocks[-1][2]:
            upper, total, count = blocks.pop()
            blocks[-1] = [upper, blocks[-1][1] + total, blocks[-1][2] + count]
    while len(blocks) > 1:
        small = next((i for i, b in enumerate(blocks) if b[2] < min_block), None)
        if small is None:
            break
        i = small if small < len(blocks) - 1 else small - 1  # pool with the next block, the last with the previous
        upper, total, count = blocks.pop(i + 1)
        blocks[i] = [upper, blocks[i][1] + total, blocks[i][2] + count]
    low, high = CLIP
    return Calibration(
        provider,
        tuple(b[0] for b in blocks),
        tuple(round(min(max(b[1] / b[2], low), high), 4) for b in blocks),
        len(points),
        model,
        tuple(int(b[2]) for b in blocks),
    )


@lru_cache(maxsize=4)
def load(path: str) -> Calibration:
    return Calibration.from_json(json.loads(Path(path).read_text(encoding="utf-8")))


@lru_cache(maxsize=4)
def _usable(path: str) -> Calibration | None:
    """The map at ``path``, or None (logged once per path) when it cannot be read, is too small, or
    lacks the per-step counts (required for every provider but the mock)."""
    try:
        calibration = load(path)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.error("confidence calibration file unusable, confidence stays uncalibrated",
                     extra={"path": path, "error": type(exc).__name__})
        return None
    if calibration.n < MIN_VALUES:
        logger.error("confidence calibration fitted on too few values, confidence stays uncalibrated",
                     extra={"path": path, "n": calibration.n, "min_values": MIN_VALUES})
        return None
    # counts and n are what the file says: these checks catch a map that contradicts itself or was
    # edited by hand, not one that lies consistently. Reviewing the map against the fit's own output
    # before it is configured (docs/EVALUATION.md) stays the real control.
    if not calibration.counts and calibration.provider != "mock":
        logger.error("confidence calibration has no per-step counts (fit it again), confidence stays uncalibrated",
                     extra={"path": path, "provider": calibration.provider})
        return None
    if len(calibration.counts) > 1 and min(calibration.counts) < MIN_BLOCK:
        logger.error("confidence calibration has a step fitted on too few values, confidence stays uncalibrated",
                     extra={"path": path, "smallest_step": min(calibration.counts), "min_block": MIN_BLOCK})
        return None
    return calibration


def active(provider: str, model: str | None) -> Calibration | None:
    """The configured map, if it is usable and was fitted for this provider and model."""
    from app.core import settings

    path = settings().confidence_calibration_file
    if not path:
        return None
    calibration = _usable(path)
    if calibration is None:
        return None
    if (calibration.provider, calibration.model) != (provider, model or ""):
        _log_mismatch(path, calibration.provider, calibration.model, provider, model or "")
        return None
    return calibration


@lru_cache(maxsize=16)
def _log_mismatch(path: str, fitted_provider: str, fitted_model: str, provider: str, model: str) -> None:
    """Say once, per map and running model, why a configured map is not applied."""
    logger.warning("confidence calibration fitted for another provider or model, confidence stays uncalibrated",
                   extra={"path": path, "fitted_provider": fitted_provider, "fitted_model": fitted_model,
                          "provider": provider, "model": model})
