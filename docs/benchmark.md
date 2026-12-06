# Benchmark

The benchmark generates deterministic synthetic JUnit XML on disk with seed `20261203`. The workloads contain 25,000 and 250,000 unique test identities per report, in suites of 1,000, with seeded pass/failure/error/skip outcomes. The candidate revision changes selected outcomes and durations. Each mode runs five times per workload in a fresh Python process. Mode order is shuffled deterministically. The samples use the same local filesystem and naturally warmed caches. Wall time excludes fixture generation and interpreter startup. RSS is the process peak reported by `getrusage`, including interpreter overhead.

| Mode | Work performed |
| --- | --- |
| Tree | Parse a complete ElementTree in memory and normalize each testcase. This baseline implements the synthetic workload's dialect. |
| Stream | Parse with the production Expat reader and normalize cases with the same identity, duration and outcome checksum. |
| Pipeline | Ingest the baseline and candidate into a fresh SQLite file and write the full JSON comparison. |

Both parser modes produce identical input SHA-256 digests, normalized record digests and outcome counts. The recorded run has 30 samples and zero failed samples. Its pipeline check required the expected row count and at least one regression and recovery. The current harness derives exact transition counts from the generated changes before timing and compares the full summary for every pipeline sample. A workload may legitimately contain zero recoveries.

## Results

Linux x86_64, AMD EPYC 9V74, five visible logical CPUs, 32 GiB cgroup memory limit, Python 3.12.14, SQLite 3.53.1. XML sizes are 1.85 MiB and 18.5 MiB per report to the precision shown.

| Cases per report | Mode | Median wall s | Wall min–max s | Median peak RSS MiB |
| ---: | --- | ---: | ---: | ---: |
| 25,000 | Tree | 0.139 | 0.127–0.166 | 31.75 |
| 25,000 | Stream | 0.140 | 0.132–0.143 | 15.75 |
| 25,000 | Pipeline | 0.776 | 0.707–0.861 | 23.88 |
| 250,000 | Tree | 1.444 | 1.323–1.469 | 178.50 |
| 250,000 | Stream | 1.309 | 1.269–1.454 | 15.75 |
| 250,000 | Pipeline | 7.957 | 7.513–8.351 | 29.01 |

At 250,000 cases the streaming reader used 91.2% less peak RSS than the tree baseline on this workload. The wall-time ranges overlap. The pipeline result is a separate end-to-end measurement. Its large workload wrote about 212 MiB of JSON and 33 MiB of SQLite data. Disk use is part of the low-memory trade-off.

The raw file preserves per-sample CPU time, wall time, peak RSS, digests and pipeline result counts. Measurements cover synthetic flat suite payloads on one host. Real reports with different XML structure, longer names, deeper histories and different storage may behave differently. Browser rendering, Windows and network drives were outside the benchmark. [Raw benchmark data](../benchmarks/results.json).

## Reproduce

After installing the project, run on Linux or macOS with ample temporary storage.

```sh
python benchmarks/measure.py --seed 20261203 --sizes 25000 250000 --repeats 5 \
  --output .fixture-lens-benchmark.json
```
