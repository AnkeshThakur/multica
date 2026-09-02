from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from agent_feedback.confidence import ConfidenceConfig, PairedResult, evaluate_confidence, paired_bootstrap_ci


def pairs(delta: float = 0.2) -> list[PairedResult]:
    # 19 train cases plus a fixed holdout: enough independent paired evidence.
    return [
        PairedResult(f"train-{index}", 0.5, 0.5 + delta)
        for index in range(19)
    ] + [PairedResult("holdout-1", 0.5, 0.5 + delta, split="holdout")]


class ConfidenceTests(unittest.TestCase):
    def test_bootstrap_is_seeded_and_reproducible(self) -> None:
        left = paired_bootstrap_ci([0.0, 0.2, 0.4], samples=500, seed=7)
        right = paired_bootstrap_ci([0.0, 0.2, 0.4], samples=500, seed=7)
        self.assertEqual(left, right)

    def test_material_confident_holdout_agreeing_change_passes(self) -> None:
        result = evaluate_confidence(pairs(), ConfidenceConfig(bootstrap_samples=500, seed=3))
        self.assertTrue(result.passed, result.reasons)
        self.assertEqual(result.eligible_pairs, 20)
        self.assertGreater(result.ci95[0], 0.0)  # type: ignore[index]

    def test_small_change_or_confidence_crossing_zero_fails(self) -> None:
        result = evaluate_confidence(pairs(0.05), ConfidenceConfig(bootstrap_samples=500))
        self.assertFalse(result.passed)
        self.assertTrue(any("below" in reason for reason in result.reasons))

    def test_candidate_operational_failure_is_a_veto_baseline_failure_is_reported(self) -> None:
        values = pairs()
        values[0] = PairedResult("train-0", 0.5, 0.7, candidate_operational_failure=True)
        result = evaluate_confidence(values, ConfidenceConfig(bootstrap_samples=100))
        self.assertFalse(result.passed)
        self.assertEqual(result.candidate_operational_failures, 1)
        self.assertTrue(any(reason.startswith("veto") for reason in result.reasons))

        baseline = pairs()
        baseline.append(PairedResult("bad-baseline", 0, 1, baseline_operational_failure=True))
        result = evaluate_confidence(baseline, ConfidenceConfig(bootstrap_samples=100))
        self.assertTrue(result.passed, result.reasons)
        self.assertEqual(result.excluded_baseline_failures, 1)

    def test_noisy_case_requires_three_repetitions(self) -> None:
        values = pairs()
        values[0] = PairedResult("noisy", 0.0, 1.0, repeat=1)
        values[1] = PairedResult("noisy", 1.0, 0.0, repeat=2)
        result = evaluate_confidence(values, ConfidenceConfig(bootstrap_samples=100))
        self.assertFalse(result.passed)
        self.assertIn("noisy", result.noisy_cases)
        self.assertTrue(any("needs 3 repeats" in reason for reason in result.reasons))

    def test_direction_and_holdout_disagreement_fail(self) -> None:
        values = pairs()
        values[-1] = PairedResult("holdout-1", 0.9, 0.7, split="holdout")
        result = evaluate_confidence(values, ConfidenceConfig(bootstrap_samples=100))
        self.assertFalse(result.passed)
        self.assertTrue(any("holdout direction" in reason for reason in result.reasons))
        result = evaluate_confidence(pairs(), ConfidenceConfig(direction="degradation", bootstrap_samples=100))
        self.assertFalse(result.passed)
        self.assertTrue(any("expected a degradation" in reason for reason in result.reasons))
