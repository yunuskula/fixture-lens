# Fixture Lens

[![CI and release](https://github.com/yunuskula/fixture-lens/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/yunuskula/fixture-lens/actions/workflows/ci.yml)

Fixture Lens compares test runs and separates repeatable failures from observed instability. It reads existing JUnit XML reports, stores results in SQLite, and produces versioned JSON and offline HTML reports. It runs from a shell or a CI job and has no third-party runtime dependencies.

[Quick start](#quick-start) · [Ingestion and analysis](#ingestion-and-analysis) · [Measurements](#measurements) · [Verification](#evidence-and-development)

## Quick start

Requirements are Python 3.11 or later, Python linked to SQLite 3.37 or later, and Bash for the demo.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install .
bash examples/demo.sh
```

The demo uses four synthetic executions over two revisions and can be rerun in the same directory. Open the generated `.fixture-lens/demo/comparison.html` locally or inspect the accompanying JSON. The baseline contains one mixed test, one consistently failing test and one skip-only test. The candidate stabilizes the mixed test and slows down one passing test. The demo retains the SQLite file so you can inspect the run history.

```sh
fixture-lens --db .fixture-lens/demo/history.sqlite3 --scope synthetic history
fixture-lens --db .fixture-lens/demo/history.sqlite3 --scope synthetic \
  analyze --revision stable --fail-on flaky
```

The second command emits the report and exits **3** because the synthetic baseline has a flagged test. A malformed XML report instead exits **2** and emits a structured diagnostic on stderr. For example, an XML file truncated after an opening `<testsuite>` reports `malformed_xml` with a line and column. A failed ingest rolls back all observations for that run.

## Your CI data

Use a consistent scope for comparable runs, such as a job, interpreter version and operating system. Use a distinct run ID for each independent execution and group all shards from that execution into a single ingest. Pass an immutable commit SHA or release identifier as the revision.

```sh
fixture-lens --scope linux-py312 ingest --run-id run-104-1 --revision v1 reports/base-*.xml
fixture-lens --scope linux-py312 ingest --run-id run-105-1 --revision v2 reports/head-*.xml
fixture-lens --scope linux-py312 compare --baseline v1 --candidate v2 \
  --fail-on regression --output comparison.json
```

Use `--config examples/fixture-lens.toml` before the command for shared limits or policy. Explicit flags take precedence over that TOML file, which takes precedence over defaults. A database path in TOML is relative to that file. A database path passed via `--db` is relative to the current directory. Run `fixture-lens --help` and `fixture-lens compare --help` for options.

| Command | Result |
| --- | --- |
| `ingest` | Stores one execution, or confirms an identical replay of its run ID. |
| `history` | Lists recent executions in a scope in receipt order, most recent first. |
| `analyze` | Profiles a revision using all runs or the latest `--last` per scope. |
| `compare` | Identifies added, removed, regressed, recovered, persistent and newly unstable tests. Flags passing-duration increases using configurable thresholds. |

Exit codes are **0** for success, **1** for unexpected failures, **2** for invalid input or operational errors, and **3** for a configured quality gate. The CLI includes a complete report on a gate exit. The [report contract](docs/report-contract.md) defines status and timing rules.

### GitHub Actions

The composite action ingests one execution directory. It reads only `*.xml` files under that directory, accepts paths with spaces, and uses the runner's existing Python. A same-repository consumer can use the checked-in action. A different repository can refer to this action by an immutable published commit or version after it is available.

```yaml
- uses: actions/checkout@v5
- uses: actions/setup-python@v6
  with:
    python-version: '3.12'
# Run the test runner and write JUnit reports into reports/ before this step.
- name: Store the test execution
  if: ${{ !cancelled() }}
  uses: ./.github/actions/ingest
  with:
    report-directory: reports
    scope: linux-py312
    run-id: ${{ github.run_id }}-${{ github.run_attempt }}
    revision: ${{ github.sha }}
```

For history across workflows, download the SQLite file from a trusted prior workflow run into the database path before ingest, then upload the updated file after every SQLite connection closes. Use a separate artifact name and a writer per history lineage. If multiple jobs contribute to the same execution, download their XML shards into one downstream ingest job. See the [CI guide](docs/ci.md) for trust boundaries, report uploads and release behavior.

## Ingestion and analysis

Expat consumes report bytes in 64 KiB chunks, emits an observation as each testcase closes and hashes the raw shard. It retains the suite stack and bounded pending markup instead of a full XML tree. SQLite upserts observation batches of up to 1,024 rows inside one run transaction. Test identity is the tuple of suite ancestry, class and name. Within a scope, a run ID can be replayed only with the same revision and shard fingerprints. Invalid input in any shard rolls back the run. [Parser](src/fixture_lens/junit.py) · [Run storage](src/fixture_lens/store.py) · [Identity and parser limits](docs/architecture.md)

SQLite returns observations ordered by test identity and run receipt order. Python folds one identity at a time and merges the two ordered profile streams for a comparison. Given $A$ selected observation rows and $U$ distinct identities across both revisions, folding and comparison take $O(A + U)$ application work for bounded identity lengths, excluding SQLite's query and sort costs. The Python fold keeps a fixed number of profiles in memory. SQLite history and sort space can grow, Expat retains distinct XML names, and a browser builds a DOM for the full HTML table. [Ordered query](src/fixture_lens/store.py) · [Profile fold and merge](src/fixture_lens/analysis.py)

### What counts as flaky evidence?

| Observations for one identity | Interpretation |
|---|---|
| Passing and adverse outcomes in different decisive runs | `mixed`. The flaky gate also requires the configured minimum number of decisive runs. |
| A pass and failure or error inside the same run | `within_run_mixed` if the selected runs lack both types of decisive vote. This run contributes no decisive vote. |
| Retry markers, skips or missing observations | Retry markers are tracked separately. Skips and absence do not add to the denominator. |

The failure rate is adverse decisive runs divided by all decisive runs. The **95% Wilson score interval** uses that same denominator, and the rate and interval are null when it is zero. The reported switches compare consecutive decisive outcomes in receipt order. This distinguishes repeated invocations within one execution from evidence across executions. Correlated runs, selective reporting and sparse samples still limit interpretation. Passing-duration flags compare means against a configured threshold and provide no statistical significance claim. [Report rules](docs/report-contract.md#status-and-statistics) · [Wilson and classification tests](tests/test_analysis.py)

## Measurements

At 250,000 cases, median peak parser RSS was **15.8 MiB** with streaming and **178.5 MiB** with the full-tree baseline.

| Cases per report | Mode | Median wall time | Median peak RSS |
|---:|---|---:|---:|
| 25,000 | Full-tree parser | 0.139 s | 31.75 MiB |
| 25,000 | Streaming parser | 0.140 s | 15.75 MiB |
| 25,000 | SQLite and JSON pipeline | 0.776 s | 23.88 MiB |
| 250,000 | Full-tree parser | 1.444 s | 178.50 MiB |
| 250,000 | Streaming parser | 1.309 s | 15.75 MiB |
| 250,000 | SQLite and JSON pipeline | 7.957 s | 29.01 MiB |

Five fresh processes per mode and size ran on the recorded Linux host. The separate ElementTree parser matched the streaming parser's input digest, normalized case digest and outcome counts for every pair. Streaming cut the large parser workload's median RSS by 91.2%. The wall-time ranges overlap at both sizes, so the measurements do not establish a consistent latency win. The pipeline timed ingestion of both revisions, SQLite analysis and a complete JSON report. Disk usage and browser rendering are separate costs. [Raw measurements](benchmarks/results.json) · [Protocol and observed ranges](docs/benchmark.md)

The retained timings predate the stronger exact transition-count check. The original pipeline sample checked row counts and the presence of regression and recovery outcomes. The current harness requires the exact expected summary. Its regression test rejects shifted transition counts even when the total row count stays correct. [Evidence test](tests/test_benchmark_evidence.py) · [Benchmark provenance](docs/development.md#evidence)

## Evidence and development

| What to verify | Evidence |
| --- | --- |
| Replayed run IDs, transactional ingestion, and incompatible schema rejection | [SQLite storage](src/fixture_lens/store.py) · [Store tests](tests/test_store.py) · [CLI tests](tests/test_cli.py) |
| Flake classification and duration regressions under fixed fixtures | [Analysis](src/fixture_lens/analysis.py) · [Classification tests](tests/test_analysis.py) · [End-to-end CI](.github/workflows/ci.yml) |
| XML streaming and bounded parser input | [Parser](src/fixture_lens/junit.py) · [Parser tests](tests/test_junit.py) · [Raw RSS and timing samples](benchmarks/results.json) |
| Versioned JSON and offline HTML reports | [Renderer](src/fixture_lens/report.py) · [Report tests](tests/test_report.py) |

```sh
python -m pip install -r requirements-dev.txt
python -m pip install --no-build-isolation --no-deps -e .
ruff check .
ruff format --check .
coverage run -m unittest discover -s tests -v
coverage combine --quiet
coverage report --fail-under=80
python -m build --no-isolation
```

- [Architecture and decisions](docs/architecture.md) covers ingestion transactions, identity, SQLite queries and resource limits.
- [Report contract](docs/report-contract.md) describes statistical interpretation, revision comparisons, exit codes and the versioned output format.
- [Benchmark](docs/benchmark.md) gives the workload, experimental method and reproduction command.
- [CI and release](docs/ci.md) explains artifact handoffs, the package smoke test and tag-based delivery.
- [Development provenance](docs/development.md) records AI assistance and how the evidence was collected.

Fixture Lens is released under the [MIT License](LICENSE).
