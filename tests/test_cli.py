import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


class CLITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "history.sqlite3"

    def invoke(self, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "fixture_lens", "--db", str(self.db), *map(str, args)],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        return result

    def load(self, run, revision, *paths, code=0, flags=()):
        return self.invoke(
            "ingest", "--run-id", run, "--revision", revision, *flags, *paths, code=code
        )

    def setup_pair(self):
        self.load("1", "base", FIXTURES / "stable-a.xml")
        self.load("2", "base", FIXTURES / "stable-b.xml")

    def test_spec_acceptance_and_duplicate(self):
        self.setup_pair()
        result = json.loads(self.load("1", "base", FIXTURES / "stable-a.xml").stdout)
        self.assertEqual(result["status"], "duplicate")
        report = json.loads(self.invoke("analyze", "--revision", "base").stdout)
        self.assertEqual(report["selected_runs"], 2)
        cases = {row["test"]["name"]: row for row in report["results"]}
        self.assertEqual(cases["retryable"]["classification"], "mixed")
        self.assertTrue(cases["retryable"]["flaky"])
        self.assertEqual(cases["retryable"]["failure_rate"], 0.5)
        self.assertAlmostEqual(cases["retryable"]["failure_rate_ci95"][0], 0.09453, places=4)
        self.assertEqual(cases["retryable"]["outcome_switches"], 1)
        self.assertEqual(cases["broken"]["classification"], "always_failed")
        self.assertEqual(cases["disabled"]["classification"], "skip_only")
        self.assertIsNone(cases["disabled"]["failure_rate"])
        report = json.loads(self.invoke("analyze", "--revision", "base", "--last", 1).stdout)
        self.assertEqual(report["selected_runs"], 1)
        self.assertEqual(report["summary"]["flaky"], 0)

    def test_compare_gates_html_and_history(self):
        self.setup_pair()
        self.load("3", "head", FIXTURES / "candidate-a.xml")
        self.load("4", "head", FIXTURES / "candidate-b.xml")
        args = ("compare", "--baseline", "base", "--candidate", "head")
        report = json.loads(self.invoke(*args, "--fail-on", "slowdown", code=3).stdout)
        self.assertEqual(
            report["summary"],
            {
                "rows": 6,
                "added": 1,
                "removed": 1,
                "persistent_failure": 1,
                "stabilized": 1,
                "unchanged": 2,
                "slowdown": 1,
            },
        )
        target = self.root / "result.html"
        self.invoke(*args, "--format", "html", "--output", target)
        self.assertIn("Result counts", target.read_text(encoding="utf-8"))
        self.assertIn("59.1%", target.read_text(encoding="utf-8"))
        listing = json.loads(self.invoke("history", "--limit", 2).stdout)
        self.assertEqual([r["run_id"] for r in listing["results"]], ["4", "3"])

    def test_retry_rows_and_shard_order(self):
        a, b = (FIXTURES / f"stable-{name}.xml" for name in ("a", "b"))
        self.load("1", "base", a, b)
        result = json.loads(self.load("1", "base", b, a).stdout)
        self.assertEqual(result["status"], "duplicate")
        report = json.loads(self.invoke("analyze", "--revision", "base").stdout)
        cases = {row["test"]["name"]: row for row in report["results"]}
        self.assertEqual(cases["retryable"]["classification"], "within_run_mixed")
        self.assertFalse(cases["retryable"]["flaky"])
        self.assertEqual(cases["retryable"]["decisive_runs"], 0)
        duplicate = self.load("2", "base", a, a, code=2)
        self.assertEqual(json.loads(duplicate.stderr)["code"], "duplicate_shard")

    def test_conflict_rolls_back_and_scope_isolated(self):
        self.setup_pair()
        conflict = self.load("1", "base", FIXTURES / "candidate-a.xml", code=2)
        self.assertEqual(json.loads(conflict.stderr)["code"], "run_conflict")
        revision = self.load("1", "head", FIXTURES / "stable-a.xml", code=2)
        self.assertEqual(json.loads(revision.stderr)["code"], "run_conflict")
        malformed = self.root / "bad.xml"
        malformed.write_text("<testsuite>" + '<testcase name="case"/>' * 1500, encoding="utf-8")
        failed = self.load("3", "base", FIXTURES / "stable-a.xml", malformed, code=2)
        self.assertEqual(json.loads(failed.stderr)["code"], "malformed_xml")
        self.assertEqual(json.loads(self.invoke("history").stdout)["summary"]["rows"], 2)
        missing = self.invoke("--scope", "other", "analyze", "--revision", "base", code=2)
        self.assertEqual(json.loads(missing.stderr)["code"], "unknown_revision")
        retry = self.load("3", "base", FIXTURES / "stable-a.xml")
        self.assertEqual(json.loads(retry.stdout)["status"], "stored")

    def test_config_and_precedence(self):
        self.setup_pair()
        config = self.root / "fixture-lens.toml"
        config.write_text("[fixture_lens]\nmin_runs = 3\nlast = 2\n", encoding="utf-8")
        args = ("--config", config, "analyze", "--revision", "base", "--fail-on", "flaky")
        profile = json.loads(self.invoke(*args).stdout)
        self.assertEqual(profile["summary"]["mixed"], 1)
        self.assertEqual(profile["summary"]["flaky"], 0)
        self.invoke(*args, "--min-runs", 2, code=3)
        config.write_text("[fixture_lens]\nmin_runs = true\n", encoding="utf-8")
        self.assertEqual(json.loads(self.invoke(*args, code=2).stderr)["code"], "invalid_config")

    def test_escape_report_and_protect_database(self):
        xml = self.root / "markup.xml"
        xml.write_text(
            '<testsuite name="&lt;script&gt;"><testcase name="a&amp;b"/></testsuite>',
            encoding="utf-8",
        )
        self.load("one", "base", xml)
        args = ("analyze", "--revision", "base", "--format", "html")
        report = self.invoke(*args).stdout
        self.assertIn("&lt;script&gt;", report)
        self.assertIn("a&amp;b", report)
        self.assertNotIn("<script>", report)
        unsafe = self.invoke(*args, "--output", self.db, code=2)
        self.assertEqual(json.loads(unsafe.stderr)["code"], "unsafe_output")
        sidecar = self.invoke(*args, "--output", str(self.db) + "-journal", code=2)
        self.assertEqual(json.loads(sidecar.stderr)["code"], "unsafe_output")
        self.invoke("history")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX FIFO")
    def test_fifo_rejected(self):
        fifo = self.root / "pipe"
        os.mkfifo(fifo)
        error = self.load("one", "base", fifo, code=2)
        self.assertEqual(json.loads(error.stderr)["code"], "invalid_input")
