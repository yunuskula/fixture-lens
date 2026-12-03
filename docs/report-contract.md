# Report contract v1

JSON documents include `schema_version: 1` and a `kind` field. `ingest` yields `stored` or `duplicate` with scope, run ID, revision and file/case counts. `history`, `analysis` and `comparison` contain scope metadata, a `results` array, and an aggregate `summary`. The summary contains `rows` and counts of present result categories or flags. Omitted categories and flags can be treated as zero. Empty reports have `rows: 0`. Reports are ordered by encoded test identity. History is ordered by ingestion sequence, with the latest run first.

## Status and statistics

A terminal JUnit failure or error is adverse. If one identity has both a pass and an adverse terminal result within an execution, the execution is mixed for that identity. An execution with only skips has no decisive vote. A missing identity contributes no vote. Retry markers are evidence recorded alongside terminal outcomes.

| Classification | Rule across the selected runs |
| --- | --- |
| `mixed` | At least one decisive passing and one decisive adverse execution. |
| `within_run_mixed` | Mixed terminal cases within an execution, without both kinds of decisive vote across executions. |
| `always_failed` | At least one decisive adverse execution, without a decisive pass or mixed execution. |
| `always_passed` | At least one decisive pass, without a decisive adverse or mixed execution. |
| `skip_only` | All observed cases were skipped. |

The `flaky` flag requires `mixed` and at least `min_runs` decisive observations, with a default of two. `failure_rate` is adverse decisive runs divided by all decisive runs. `failure_rate_ci95` is the 95% Wilson score interval for the rate. Both are null when there are no decisive runs. `outcome_switches` counts adjacent changes in receipt order after excluding skipped, missing and mixed executions. `switch_rate` divides that count by decisive runs minus one, and is null for fewer than two decisive runs. Case counts preserve the difference between a failure and an error. The number of runs with retry markers and total retry markers are separate fields.

Multiple identical test invocations can share dependencies or CI conditions. The Wilson interval is a descriptive uncertainty estimate under a binomial model. It cannot establish cause or compensate for correlated, selective or sparse runs. Compare like-for-like scopes and limit the sample window when the source environment changes.

## Revision comparison

Comparison returns one row per identity in either revision. It includes the two profiles, or null for an absent identity. Transitions are evaluated in the following order.

1. Added or removed when the identity is missing on one side.
2. Regression, recovery or persistent failure for `always_passed` → `always_failed`, its inverse, or `always_failed` on both sides.
3. Newly flaky when the candidate crosses the flaky flag threshold. Stabilized when a flagged baseline becomes consistently passing or failing.
4. Changed when classification or flag differs. Otherwise unchanged.

A slowdown compares the mean durations of passing testcase elements. Both revisions must meet `min_timing_samples` (default two). The relative increase must be positive and at least `timing_threshold` (default 0.25). A zero baseline yields an absolute change and a null ratio, with no slowdown flag. Timing flags are threshold observations, with no significance test. They depend on comparable environments and adequate samples.

Comparison gates can be combined by repeating `--fail-on regression`, `--fail-on new_flaky` or `--fail-on slowdown`. Analysis offers `--fail-on flaky`. Gate exit 3 is distinct from processing failure. A changed test that became skip-only, for example, is visible as changed and does not trigger the regression gate.

## Errors

Expected errors return exit 2 and one JSON object on stderr with stable `code` and a human-readable `message`. Examples include `run_conflict`, `duplicate_shard`, `invalid_config`, `unknown_revision`, `malformed_xml`, `unsupported_encoding`, `limit_bytes`, `database_schema` and `database_busy`. Unexpected internal failures return exit 1 with `internal_error`. With `--verbose`, stderr also includes a completion event with the command, outcome and elapsed time. XML payloads, failure messages and user-supplied paths are excluded from diagnostics.
