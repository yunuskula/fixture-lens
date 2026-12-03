import math
import unittest

from fixture_lens.analysis import comparison_rows, summarize, transition, wilson
from fixture_lens.junit import identity


def row(outcome, *, seconds=0.0, retries=0):
    return {
        "passed": int("P" in outcome),
        "failed": int("F" in outcome),
        "errors": int("E" in outcome),
        "skipped": int("S" in outcome),
        "retries": retries,
        "timed_passes": int("P" in outcome),
        "pass_seconds": seconds,
    }


class AnalysisTests(unittest.TestCase):
    def test_switches_skip_ambiguous_runs_and_prior_retries(self):
        profile = summarize([row(s) for s in ("P", "S", "PF", "E", "E", "P")], 4)
        self.assertEqual(profile["decisive_runs"], 4)
        self.assertEqual(profile["outcome_switches"], 2)
        self.assertEqual(profile["switch_rate"], 2 / 3)
        self.assertEqual(
            profile["runs"],
            {
                "pass": 2,
                "fail": 2,
                "skip": 1,
                "mixed": 1,
                "with_retry_markers": 0,
            },
        )
        later = summarize([row("P", retries=4)], 2)
        self.assertEqual(later["classification"], "always_passed")
        self.assertFalse(later["flaky"])
        self.assertEqual(later["runs"]["with_retry_markers"], 1)
        self.assertEqual(later["cases"]["retry"], 4)

    def test_wilson_endpoints_and_single_sample(self):
        self.assertIsNone(wilson(0, 0))
        self.assertEqual(wilson(0, 3)[0], 0)
        self.assertEqual(wilson(3, 3)[1], 1)
        self.assertAlmostEqual(wilson(1, 1)[0], 0.20655, places=4)
        self.assertLess(wilson(50, 100)[1] - wilson(50, 100)[0], wilson(1, 2)[1] - wilson(1, 2)[0])

    def test_regressions_recoveries_and_flags(self):
        passing = summarize([row("P")], 2)
        failing = summarize([row("E")], 2)
        skip = summarize([row("S")], 2)
        mixed = summarize([row("P"), row("F")], 2)
        cases = (
            (passing, failing, "regression"),
            (failing, passing, "recovered"),
            (skip, failing, "changed"),
            (passing, mixed, "new_flaky"),
            (mixed, failing, "stabilized"),
            (failing, failing, "persistent_failure"),
        )
        for base, candidate, name in cases:
            with self.subTest(name=name):
                self.assertEqual(transition(base, candidate), name)

    def test_compare_merge_and_duration_edge_cases(self):
        key = identity([], "", "case")
        for baseline, limit, threshold, expected in (
            (0.0, 1, 0.25, None),
            (math.ulp(0.0), 1, 0.25, None),
            (4.0, 2, 0.25, None),
            (4.0, 1, 0.25, 0.25),
            (4.0, 1, 0.50, 0.25),
        ):
            with self.subTest(baseline=baseline, limit=limit, threshold=threshold):
                before = summarize([row("P", seconds=baseline)], 2)
                after = summarize([row("P", seconds=5.0)], 2)
                [result] = comparison_rows(
                    iter([(key, before)]), iter([(key, after)]), threshold, limit
                )
                self.assertEqual(result["duration_delta_ratio"], expected)
                self.assertEqual(result["slowdown"], expected == threshold)
