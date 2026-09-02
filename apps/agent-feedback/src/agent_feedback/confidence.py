"""Reproducible paired-eval confidence calculations and safety gates."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math
import random
from typing import Iterable, Literal


Direction = Literal["either", "improvement", "degradation"]


@dataclass(frozen=True)
class PairedResult:
    case_id: str
    baseline_score: float
    candidate_score: float
    split: str = "train"
    repeat: int = 1
    baseline_operational_failure: bool = False
    candidate_operational_failure: bool = False

    @property
    def delta(self) -> float:
        return self.candidate_score - self.baseline_score


@dataclass(frozen=True)
class ConfidenceConfig:
    min_pairs: int = 20
    min_noisy_repeats: int = 3
    min_material_delta: float = 0.10
    bootstrap_samples: int = 10_000
    seed: int = 20260902
    min_holdout_pairs: int = 1
    direction: Direction = "either"


@dataclass(frozen=True)
class ConfidenceResult:
    passed: bool
    reasons: tuple[str, ...]
    eligible_pairs: int
    excluded_baseline_failures: int
    candidate_operational_failures: int
    delta: float | None
    ci95: tuple[float, float] | None
    holdout_delta: float | None
    noisy_cases: tuple[str, ...]


def paired_bootstrap_ci(
    deltas: Iterable[float], *, samples: int = 10_000, seed: int = 20260902
) -> tuple[float, float]:
    """Two-sided percentile bootstrap CI for the paired mean, reproducibly."""

    values = tuple(float(value) for value in deltas)
    if not values:
        raise ValueError("at least one delta is required")
    if samples < 1:
        raise ValueError("at least one bootstrap sample is required")
    generator = random.Random(seed)
    count = len(values)
    means = sorted(sum(values[generator.randrange(count)] for _ in range(count)) / count for _ in range(samples))
    lower = means[math.floor((samples - 1) * 0.025)]
    upper = means[math.ceil((samples - 1) * 0.975)]
    return lower, upper


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def evaluate_confidence(
    pairs: Iterable[PairedResult], config: ConfidenceConfig = ConfidenceConfig()
) -> ConfidenceResult:
    """Gate a paired experiment without silently discarding operational errors.

    Candidate operational failures veto a proposed change. Baseline operational
    failures are excluded because they cannot form a fair pair, and are reported.
    """

    submitted = tuple(pairs)
    candidate_failures = sum(pair.candidate_operational_failure for pair in submitted)
    baseline_excluded = sum(
        not pair.candidate_operational_failure and pair.baseline_operational_failure
        for pair in submitted
    )
    eligible = tuple(
        pair
        for pair in submitted
        if not pair.candidate_operational_failure and not pair.baseline_operational_failure
    )
    reasons: list[str] = []
    if candidate_failures:
        reasons.append(f"veto: {candidate_failures} candidate operational failure(s)")
    if len(eligible) < config.min_pairs:
        reasons.append(f"requires at least {config.min_pairs} eligible pairs; found {len(eligible)}")

    by_case: dict[str, list[PairedResult]] = defaultdict(list)
    for pair in eligible:
        by_case[pair.case_id].append(pair)
    noisy = tuple(
        sorted(
            case_id
            for case_id, case_pairs in by_case.items()
            if len({(pair.baseline_score, pair.candidate_score) for pair in case_pairs}) > 1
        )
    )
    for case_id in noisy:
        if len(by_case[case_id]) < config.min_noisy_repeats:
            reasons.append(
                f"noisy case {case_id!r} needs {config.min_noisy_repeats} repeats; found {len(by_case[case_id])}"
            )

    all_deltas = [pair.delta for pair in eligible]
    delta = _mean(all_deltas)
    ci95 = (
        paired_bootstrap_ci(all_deltas, samples=config.bootstrap_samples, seed=config.seed)
        if all_deltas
        else None
    )
    holdout = [pair.delta for pair in eligible if pair.split == "holdout"]
    holdout_delta = _mean(holdout)
    if len(holdout) < config.min_holdout_pairs:
        reasons.append(f"requires {config.min_holdout_pairs} holdout pair(s); found {len(holdout)}")
    if delta is not None and abs(delta) < config.min_material_delta:
        reasons.append(f"absolute delta {delta:.3f} is below {config.min_material_delta:.3f}")
    if ci95 is not None and ci95[0] <= 0.0 <= ci95[1]:
        reasons.append("95% paired bootstrap confidence interval includes zero")
    if delta is not None and holdout_delta is not None and delta * holdout_delta <= 0:
        reasons.append("holdout direction does not agree with the main result")
    if config.direction == "improvement" and (delta is None or delta <= 0):
        reasons.append("expected an improvement, not a non-positive change")
    if config.direction == "degradation" and (delta is None or delta >= 0):
        reasons.append("expected a degradation, not a non-negative change")
    return ConfidenceResult(
        passed=not reasons,
        reasons=tuple(reasons),
        eligible_pairs=len(eligible),
        excluded_baseline_failures=baseline_excluded,
        candidate_operational_failures=candidate_failures,
        delta=delta,
        ci95=ci95,
        holdout_delta=holdout_delta,
        noisy_cases=noisy,
    )
