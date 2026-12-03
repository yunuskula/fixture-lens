"""Revision-local flakiness and deterministic two-revision comparison."""

import json
import math
from collections.abc import Iterable, Iterator
from itertools import groupby
from operator import itemgetter


def wilson(failures: int, total: int) -> list[float] | None:
    if total == 0:
        return None
    z = 1.959963984540054
    p = failures / total
    denominator = 1 + z**2 / total
    center = (p + z**2 / (2 * total)) / denominator
    radius = z * math.sqrt(p * (1 - p) / total + z**2 / (4 * total**2)) / denominator
    lower = 0.0 if failures == 0 else center - radius
    upper = 1.0 if failures == total else center + radius
    return [lower, upper]


def summarize(rows: Iterable, minimum: int) -> dict:
    pass_runs = fail_runs = skipped_runs = mixed_runs = retry_runs = switches = 0
    passes = failures = errors = skips = retries = timed_passes = 0
    pass_seconds = 0.0
    previous = None
    for row in rows:
        passed, failed, error, skipped, retry = (
            row["passed"],
            row["failed"],
            row["errors"],
            row["skipped"],
            row["retries"],
        )
        passes += passed
        failures += failed
        errors += error
        skips += skipped
        retries += retry
        timed_passes += row["timed_passes"]
        pass_seconds += row["pass_seconds"]
        retry_runs += bool(retry)
        if passed and (failed or error):
            mixed_runs += 1
        elif passed:
            pass_runs += 1
            switches += previous == "fail"
            previous = "pass"
        elif failed or error:
            fail_runs += 1
            switches += previous == "pass"
            previous = "fail"
        else:
            skipped_runs += 1

    decisive = pass_runs + fail_runs
    if pass_runs and fail_runs:
        classification = "mixed"
    elif mixed_runs:
        classification = "within_run_mixed"
    elif fail_runs:
        classification = "always_failed"
    elif pass_runs:
        classification = "always_passed"
    else:
        classification = "skip_only"
    return {
        "classification": classification,
        "flaky": classification == "mixed" and decisive >= minimum,
        "runs": {
            "pass": pass_runs,
            "fail": fail_runs,
            "skip": skipped_runs,
            "mixed": mixed_runs,
            "with_retry_markers": retry_runs,
        },
        "cases": {
            "pass": passes,
            "failure": failures,
            "error": errors,
            "skip": skips,
            "retry": retries,
        },
        "decisive_runs": decisive,
        "failure_rate": fail_runs / decisive if decisive else None,
        "failure_rate_ci95": wilson(fail_runs, decisive),
        "outcome_switches": switches,
        "switch_rate": switches / (decisive - 1) if decisive > 1 else None,
        "mean_pass_seconds": pass_seconds / timed_passes if timed_passes else None,
        "timed_passes": timed_passes,
    }


def profiles(rows: Iterable, minimum: int) -> Iterator[tuple[str, dict]]:
    for key, group in groupby(rows, key=itemgetter("test_key")):
        yield key, summarize(group, minimum)


def test_identity(key: str) -> dict:
    suite, classname, name = json.loads(key)
    return {"suite": suite, "classname": classname, "name": name}


def analysis_rows(items: Iterable[tuple[str, dict]]) -> Iterator[dict]:
    for key, profile in items:
        yield {"test": test_identity(key), **profile}


def transition(base: dict | None, head: dict | None) -> str:
    if base is None:
        return "added"
    if head is None:
        return "removed"
    before, after = base["classification"], head["classification"]
    if before == "always_passed" and after == "always_failed":
        return "regression"
    if before == "always_failed" and after == "always_passed":
        return "recovered"
    if before == after == "always_failed":
        return "persistent_failure"
    if head["flaky"] and not base["flaky"]:
        return "new_flaky"
    if base["flaky"] and after in {"always_passed", "always_failed"}:
        return "stabilized"
    return "unchanged" if before == after and base["flaky"] == head["flaky"] else "changed"


def comparison_rows(
    baseline: Iterator[tuple[str, dict]],
    candidate: Iterator[tuple[str, dict]],
    timing_threshold: float,
    min_timing_samples: int,
) -> Iterator[dict]:
    left, right = next(baseline, None), next(candidate, None)
    while left is not None or right is not None:
        if right is None or (left is not None and left[0] < right[0]):
            key, base = left
            left, head = next(baseline, None), None
        elif left is None or right[0] < left[0]:
            key, head = right
            right, base = next(candidate, None), None
        else:
            key, base = left
            _, head = right
            left, right = next(baseline, None), next(candidate, None)
        delta = ratio = None
        slowdown = False
        if base and head and min(base["timed_passes"], head["timed_passes"]) >= min_timing_samples:
            original, current = base["mean_pass_seconds"], head["mean_pass_seconds"]
            delta = current - original
            if original > 0:
                relative = delta / original
                if math.isfinite(relative):
                    ratio = relative
                    slowdown = ratio > 0 and ratio >= timing_threshold
        yield {
            "test": test_identity(key),
            "transition": transition(base, head),
            "baseline": base,
            "candidate": head,
            "duration_delta_seconds": delta,
            "duration_delta_ratio": ratio,
            "slowdown": slowdown,
        }
