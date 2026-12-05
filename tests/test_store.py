import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from fixture_lens.errors import LensError
from fixture_lens.junit import Limits
from fixture_lens.store import connection, ingest


class StoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.db = root / "history.sqlite3"
        self.xml = root / "valid.xml"
        self.xml.write_text('<testsuite><testcase name="test"/></testsuite>', encoding="utf-8")

    def test_independent_connections_race_to_register_one_run(self):
        barrier = threading.Barrier(2, timeout=5)

        def insert():
            barrier.wait()
            with connection(self.db, write=True, busy_ms=5000) as db:
                result = ingest(db, "ci", "42", "rev", [self.xml], Limits())
                return result["status"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(insert) for _ in range(2)]
            self.assertCountEqual([task.result(10) for task in attempts], ["stored", "duplicate"])
        with connection(self.db, write=False, busy_ms=5000) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 1)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM runs")

    def test_busy_timeout_is_retryable(self):
        with connection(self.db, write=True, busy_ms=0):
            with self.assertRaises(LensError) as caught:
                with connection(self.db, write=True, busy_ms=20):
                    self.fail("Second writer must wait")
        self.assertEqual(caught.exception.code, "database_busy")
        with connection(self.db, write=True, busy_ms=20) as db:
            self.assertEqual(
                ingest(db, "ci", "42", "rev", [self.xml], Limits())["status"], "stored"
            )

    def test_foreign_and_future_schemas_are_rejected_without_mutation(self):
        with closing(sqlite3.connect(self.db)) as other, other:
            other.execute("CREATE TABLE own_data (value TEXT)")
            other.execute("INSERT INTO own_data VALUES ('kept')")
        with self.assertRaises(LensError) as caught:
            with connection(self.db, write=True, busy_ms=0):
                self.fail("Foreign database should be rejected")
        self.assertEqual(caught.exception.code, "database_schema")
        with closing(sqlite3.connect(self.db)) as other, other:
            self.assertEqual(other.execute("SELECT value FROM own_data").fetchone(), ("kept",))
            other.execute("PRAGMA application_id = 1179403598")
            other.execute("PRAGMA user_version = 99")
        with self.assertRaises(LensError) as caught:
            with connection(self.db, write=False, busy_ms=0):
                self.fail("Future schema should be rejected")
        self.assertEqual(caught.exception.code, "database_schema")
