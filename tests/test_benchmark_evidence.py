"""Check the README's parser comparison against the recorded paired samples."""

import json
import re
import tempfile
import unittest
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]


class BenchmarkEvidenceTests(unittest.TestCase):
    def test_pipeline_checks_exact_transitions_even_for_small_workloads(self):
        from benchmarks.measure import generate, pipeline, verify

        with tempfile.TemporaryDirectory() as tmp:
            base, head = (Path(tmp) / name for name in ("base.xml", "head.xml"))
            generate(base, 1000, 17)
            _, expected = generate(head, 1000, 17, shifted=True)
            result = pipeline(base, head)
            verify(result, "pipeline", {}, expected, None)
            self.assertEqual(result["summary"]["rows"], 1000)
            wrong = dict(result["summary"])
            # Preserve the total and keep both transition counts positive.
            wrong["regression"] -= 1
            wrong["recovered"] = wrong.get("recovered", 0) + 1
            with self.assertRaises(ValueError):
                verify({"summary": wrong}, "pipeline", {}, expected, None)

    def test_readme_matches_paired_parser_measurements(self):
        report = json.loads((ROOT / "benchmarks/results.json").read_text(encoding="utf-8"))
        workload = max(report["workloads"], key=lambda item: item["cases_per_report"])
        samples = workload["samples"]
        peaks = {"stream": [], "tree": []}
        for repeat in range(1, report["repeats"] + 1):
            pair = [s for s in samples if s["repeat"] == repeat and s["mode"] in peaks]
            self.assertCountEqual([s["mode"] for s in pair], ["stream", "tree"])
            for field in ("input_sha256", "case_digest", "counts"):
                self.assertEqual(pair[0][field], pair[1][field], (repeat, field))
            for sample in pair:
                peaks[sample["mode"]].append(sample["peak_rss_bytes"] / (1024 * 1024))

        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        claim = re.search(
            r"At ([\d,]+) cases, median peak parser RSS was \*\*([\d.]+) MiB\*\* "
            r"with streaming and \*\*([\d.]+) MiB\*\* with the full-tree baseline",
            readme,
        )
        self.assertIsNotNone(claim, "Expected a paired parser comparison in README.md")
        self.assertEqual(int(claim[1].replace(",", "")), workload["cases_per_report"])
        self.assertEqual(claim[2], f"{median(peaks['stream']):.1f}")
        self.assertEqual(claim[3], f"{median(peaks['tree']):.1f}")
