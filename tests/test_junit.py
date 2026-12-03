import io
import json
import unittest
from dataclasses import replace

from fixture_lens.errors import LensError
from fixture_lens.junit import MAX_PENDING_XML, JUnitReader, Limits


class JUnitTests(unittest.TestCase):
    def parse(self, xml, limits=Limits()):
        cases = []
        JUnitReader(limits).parse(io.BytesIO(xml), cases.append)
        return cases

    def assert_code(self, code, xml, **limits):
        with self.assertRaises(LensError) as caught:
            self.parse(xml, replace(Limits(), **limits))
        self.assertEqual(caught.exception.code, code)

    def test_namespaces_nested_suites_ignores_output(self):
        xml = b"""
        <j:testsuites xmlns:j="urn:test"><j:testsuite name="outer"><j:testsuite name="inner">
          <j:testcase name="case[a]" classname="C" time="1e-3">
            <j:system-out>ignored<j:failure/></j:system-out><j:flakyError/>
          </j:testcase><j:testcase name="case[b]"><j:skipped/></j:testcase>
        </j:testsuite></j:testsuite></j:testsuites>"""
        passed, skipped = self.parse(xml)
        self.assertEqual(json.loads(passed.key), [["outer", "inner"], "C", "case[a]"])
        self.assertEqual((passed.outcome, passed.seconds, passed.retries), ("passed", 0.001, 1))
        self.assertEqual((skipped.outcome, skipped.seconds), ("skipped", None))

    def test_utf16_and_doctype_rejected(self):
        self.assertEqual(
            len(self.parse('<testsuite><testcase name="é"/></testsuite>'.encode("utf-16"))), 1
        )
        xml = '<!DOCTYPE testsuite [<!ENTITY mock "hello">]><testsuite/>'
        for encoding in ("utf-8", "utf-16"):
            with self.subTest(encoding=encoding):
                self.assert_code("forbidden_doctype", xml.encode(encoding))

    def test_unsupported_encodings_are_input_errors(self):
        for encoding in ("x-unsupported", "shift_jis", "utf-7"):
            with self.subTest(encoding=encoding):
                xml = f'<?xml version="1.0" encoding="{encoding}"?><testsuite/>'.encode()
                self.assert_code("unsupported_encoding", xml)

    def test_validation_matrix(self):
        invalid = [
            ("invalid_root", b"<other/>"),
            ("malformed_xml", b"<testsuite>"),
            ("malformed_xml", b""),
            ("invalid_structure", b'<testsuites><testcase name="x"/></testsuites>'),
            (
                "invalid_structure",
                b'<testsuite><testcase name="x"><testsuites/></testcase></testsuite>',
            ),
            ("invalid_identifier", b'<testsuite><testcase name=" "/></testsuite>'),
            (
                "invalid_identifier",
                b'<testsuite><testcase name="' + b"a" * 1025 + b'"/></testsuite>',
            ),
            (
                "ambiguous_status",
                b'<testsuite><testcase name="x"><skipped/><error/></testcase></testsuite>',
            ),
        ]
        for code, xml in invalid:
            with self.subTest(code=code, xml=xml[:60]):
                self.assert_code(code, xml)
        for time in (b"nan", b"inf", b"-1", b"a", b"31536001"):
            xml = b'<testsuite><testcase name="x" time="' + time + b'"/></testsuite>'
            with self.subTest(time=time):
                self.assert_code("invalid_duration", xml)

    def test_limits_and_large_payload(self):
        xml = b'<testsuite><testcase name="a"/><testcase name="b"/></testsuite>'
        self.assertEqual(
            len(self.parse(xml, replace(Limits(), max_bytes=len(xml), max_cases=2))), 2
        )
        self.assert_code("limit_bytes", xml, max_bytes=len(xml) - 1)
        self.assert_code("limit_cases", xml, max_cases=1)
        self.assert_code("limit_depth", xml, max_depth=1)
        large = b"x" * (2 * MAX_PENDING_XML)
        valid = (
            b'<testsuite><testcase name="a"><system-out>'
            + large
            + b"</system-out></testcase></testsuite>"
        )
        self.assertEqual(len(self.parse(valid)), 1)
        self.assert_code("limit_token", b"<testsuite><!--" + large + b"--></testsuite>")
