"""Reproducible synthetic comparison. Each sample gets a fresh interpreter."""

import argparse
import hashlib
import json
import os
import platform
import random
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path
from xml.etree import ElementTree

from fixture_lens.cli import main as cli
from fixture_lens.junit import Case, JUnitReader, Limits, duration, identity

MODES = ("tree", "stream", "pipeline")
RANKS = ("passed", "failed", "error", "skipped")
OUTCOME_TAGS = ("", "<failure/>", "<error/>", "<skipped/>")


def generate(path, size, seed, shifted=False):
    rng = random.Random(seed)
    counts = Counter()
    transitions = Counter(rows=size, slowdown=0)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write("<testsuites>\n")
        for offset in range(0, size, 1000):
            stream.write(f'<testsuite name="suite-{offset // 1000}">\n')
            for index in range(offset, min(offset + 1000, size)):
                selected = rng.choices(range(4), weights=(94, 3, 1, 2))[0]
                if shifted and index % 59 == 0 and selected in (0, 1):
                    transitions["regression" if selected == 0 else "recovered"] += 1
                    selected = 1 - selected
                elif selected in (1, 2):
                    transitions["persistent_failure"] += 1
                else:
                    transitions["unchanged"] += 1
                seconds = rng.randrange(1, 2000) + (100 if shifted else 0)
                counts[RANKS[selected]] += 1
                stream.write(
                    f'<testcase classname="Synthetic" name="case-{index:07}" '
                    f'time="{seconds / 1000:.3f}">{OUTCOME_TAGS[selected]}</testcase>\n'
                )
            stream.write("</testsuite>\n")
        stream.write("</testsuites>\n")
    return dict(counts), dict(transitions)


def parse_tree(path, collect):
    # Full-tree baseline for this workload's flat JUnit dialect, with the same key,
    # duration, outcome counts and input fingerprint as the streaming parser.
    raw = path.read_bytes()
    root = ElementTree.fromstring(raw)
    for suite in root.findall("testsuite"):
        suites = [suite.get("name")]
        for testcase in suite.iterfind("testcase"):
            outcome = "passed"
            for tag, result in zip(("failure", "error", "skipped"), RANKS[1:], strict=True):
                if testcase.find(tag) is not None:
                    outcome = result
                    break
            collect(
                Case(
                    identity(suites, testcase.get("classname"), testcase.get("name")),
                    outcome,
                    duration(testcase.get("time")),
                    0,
                )
            )
    return hashlib.sha256(raw).hexdigest()


def parse_workload(mode, path):
    counts = Counter()
    digest = hashlib.sha256()

    def collect(case):
        counts[case.outcome] += 1
        digest.update(f"{case.key}\t{case.outcome}\t{case.seconds}\n".encode())

    if mode == "tree":
        fingerprint = parse_tree(path, collect)
    else:
        with path.open("rb") as stream:
            fingerprint = JUnitReader(Limits()).parse(stream, collect)
    return {"counts": dict(counts), "case_digest": digest.hexdigest(), "input_sha256": fingerprint}


def pipeline(base, head):
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        args = ["--db", str(directory / "history.sqlite3")]
        out = directory / "comparison.json"
        with (
            (directory / "ingest.ndjson").open("w", encoding="utf-8") as stream,
            redirect_stdout(stream),
        ):
            for run_id, revision, path in (("1", "base", base), ("2", "head", head)):
                if cli([*args, "ingest", "--run-id", run_id, "--revision", revision, str(path)]):
                    raise RuntimeError("Ingest failed")
            if cli(
                [
                    *args,
                    "compare",
                    "--baseline",
                    "base",
                    "--candidate",
                    "head",
                    "--output",
                    str(out),
                ]
            ):
                raise RuntimeError("Comparison failed")
        # Read only the last line to check the streamed report, without loading its rows.
        with out.open("rb") as stream:
            stream.seek(max(0, out.stat().st_size - 4096))
            summary = json.loads(stream.read().split(b'\n],"summary":')[-1].rstrip()[:-1])
        return {
            "summary": summary,
            "report_bytes": out.stat().st_size,
            "database_bytes": (directory / "history.sqlite3").stat().st_size,
        }


def sample(mode, base, head):
    import resource

    started = time.perf_counter()
    cpu_started = time.process_time()
    details = pipeline(base, head) if mode == "pipeline" else parse_workload(mode, base)
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {
        "mode": mode,
        "wall_seconds": time.perf_counter() - started,
        "cpu_seconds": time.process_time() - cpu_started,
        "peak_rss_bytes": rss if sys.platform == "darwin" else rss * 1024,
        **details,
    }


def environment():
    cpu = platform.processor()
    if Path("/proc/cpuinfo").is_file():
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    memory_limit = Path("/sys/fs/cgroup/memory.max")
    return {
        "os": platform.platform(),
        "cpu": cpu,
        "logical_cpus_visible": os.cpu_count(),
        "memory_bytes_visible": os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"),
        "cgroup_memory_max": memory_limit.read_text().strip() if memory_limit.exists() else None,
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
    }


def verify(sample_result, mode, expected, expected_summary, oracle):
    if mode == "pipeline":
        if sample_result["summary"] != expected_summary:
            raise ValueError(f"Expected {expected_summary}, observed {sample_result['summary']}")
    elif (
        sample_result["counts"] != expected
        or (sample_result["case_digest"], sample_result["input_sha256"]) != oracle
    ):
        raise ValueError("Parsers disagree on normalized cases or input digest")


def run(args):
    result = {
        "seed": args.seed,
        "repeats": args.repeats,
        "environment": environment(),
        "workloads": [],
    }
    order = random.Random(args.seed)
    with tempfile.TemporaryDirectory() as temp:
        base, head = (Path(temp) / (name + ".xml") for name in ("base", "head"))
        for size in args.sizes:
            expected, _ = generate(base, size, args.seed)
            _, expected_summary = generate(head, size, args.seed, shifted=True)
            oracle = None
            workload = {
                "cases_per_report": size,
                "input_bytes": [base.stat().st_size, head.stat().st_size],
                "expected_baseline_outcomes": expected,
                "expected_pipeline_summary": expected_summary,
                "samples": [],
                "errors": [],
            }
            result["workloads"].append(workload)
            for repeat in range(args.repeats):
                modes = list(MODES)
                order.shuffle(modes)
                for mode in modes:
                    proc = subprocess.run(
                        [sys.executable, __file__, "--worker", mode, str(base), str(head)],
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=120,
                    )
                    try:
                        if proc.returncode:
                            raise ValueError(
                                f"worker exited {proc.returncode}: {proc.stderr.strip()}"
                            )
                        item = json.loads(proc.stdout)
                        if oracle is None and mode != "pipeline":
                            oracle = (item["case_digest"], item["input_sha256"])
                        verify(item, mode, expected, expected_summary, oracle)
                        workload["samples"].append({"repeat": repeat + 1, **item})
                    except (ValueError, KeyError) as error:
                        workload["errors"].append(
                            {"repeat": repeat + 1, "mode": mode, "error": str(error)}
                        )
            workload["distribution"] = {}
            for mode in MODES:
                samples = [item for item in workload["samples"] if item["mode"] == mode]
                if not samples:
                    continue
                workload["distribution"][mode] = {
                    key: {
                        "min": min(values),
                        "median": statistics.median(values),
                        "max": max(values),
                    }
                    for key in ("wall_seconds", "cpu_seconds", "peak_rss_bytes")
                    if (values := [item[key] for item in samples])
                }
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(
        json.dumps(
            [
                {
                    "cases": w["cases_per_report"],
                    "distribution": w["distribution"],
                    "errors": w["errors"],
                }
                for w in result["workloads"]
            ],
            indent=2,
        )
    )
    return int(any(w["errors"] for w in result["workloads"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", choices=MODES, help=argparse.SUPPRESS)
    parser.add_argument("paths", nargs="*", type=Path)
    parser.add_argument("--sizes", type=int, nargs="+", default=[25_000, 250_000])
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--seed", type=int, default=20261203)
    parser.add_argument("--output", type=Path, default=Path("benchmarks/results.json"))
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(sample(args.worker, *args.paths)))
        return 0
    if args.repeats < 1 or any(not 1000 <= size <= 2_000_000 for size in args.sizes):
        parser.error("Expected at least one repetition and workloads of 1,000 to 2,000,000 cases.")
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
