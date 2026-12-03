import io
import tempfile
import unittest
from pathlib import Path

from fixture_lens.report import report_output


class OutputTests(unittest.TestCase):
    def test_failed_write_preserves_the_previous_report(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            target = directory / "report.json"
            target.write_text("original", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                with report_output(target, directory / "db.sqlite3", io.StringIO()) as out:
                    out.write("partial")
                    raise RuntimeError("interrupted report")
            self.assertEqual(target.read_text(encoding="utf-8"), "original")
            self.assertEqual(list(directory.iterdir()), [target])
