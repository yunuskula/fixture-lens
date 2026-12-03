"""Bounded JUnit parsing without an in-memory XML tree."""

import hashlib
import json
import math
import os
import stat
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from xml.parsers import expat

from .errors import LensError

CHUNK_SIZE = 64 * 1024
MAX_PENDING_XML = 1024 * 1024
MAX_ID_BYTES = 1024
MAX_DURATION = 31_536_000.0
OUTCOMES = {"failure": "failed", "error": "error", "skipped": "skipped"}
RETRIES = {"rerunFailure", "rerunError", "flakyFailure", "flakyError"}


@dataclass(frozen=True)
class Limits:
    max_bytes: int = 256 * 1024 * 1024
    max_cases: int = 2_000_000
    max_depth: int = 64
    max_files: int = 128


@dataclass(frozen=True, slots=True)
class Case:
    key: str
    outcome: str
    seconds: float | None
    retries: int


def identity(suites: list[str], classname: str, name: str) -> str:
    return json.dumps([suites, classname, name], ensure_ascii=False, separators=(",", ":"))


def identifier(value: str, label: str, *, required: bool = False) -> str:
    if (required and not value.strip()) or len(value.encode("utf-8")) > MAX_ID_BYTES:
        raise LensError("invalid_identifier", f"Missing or oversized {label}.")
    return value


def duration(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError as error:
        raise LensError(
            "invalid_duration", "Testcase time must be a finite number of seconds."
        ) from error
    if not math.isfinite(seconds) or not 0 <= seconds <= MAX_DURATION:
        raise LensError("invalid_duration", "Testcase time is outside the supported range.")
    return seconds


@contextmanager
def regular_file(path: Path):
    # Non-blocking open lets us reject FIFOs without waiting for a writer.
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise LensError("invalid_input", "Input must be a regular file.")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            yield stream
    finally:
        os.close(fd)


class JUnitReader:
    def __init__(self, limits: Limits):
        self.limits = limits
        self.total_bytes = 0
        self.total_cases = 0

    def parse(self, stream: BinaryIO, emit: Callable[[Case], None]) -> str:
        """Read one report and return its SHA-256. Limits are shared across shards."""
        parser = expat.ParserCreate(namespace_separator=" ")
        stack: list[str] = []
        suites: list[str] = []
        outcome = "passed"
        retries = 0
        key = ""
        seconds = None
        case_depth: int | None = None
        digest = hashlib.sha256()

        def start(qualified: str, attrs: dict[str, str]) -> None:
            nonlocal key, seconds, outcome, retries, case_depth
            tag = qualified.rsplit(" ", 1)[-1]
            parent = stack[-1] if stack else None
            stack.append(tag)
            if len(stack) > self.limits.max_depth:
                raise LensError("limit_depth", "XML nesting exceeds the configured limit.")
            if parent is None and tag not in {"testsuite", "testsuites"}:
                raise LensError("invalid_root", "Expected a testsuite or testsuites root.")
            if tag == "testsuites" and parent not in {None, "testsuites", "testsuite"}:
                raise LensError("invalid_structure", "Testsuites is outside a suite container.")
            if tag == "testsuite":
                if parent not in {None, "testsuite", "testsuites"}:
                    raise LensError("invalid_structure", "Testsuite is outside a suite container.")
                suites.append(identifier(attrs.get("name", ""), "suite name"))
            if tag == "testcase":
                if parent != "testsuite":
                    raise LensError("invalid_structure", "Testcase is outside a testsuite.")
                self.total_cases += 1
                if self.total_cases > self.limits.max_cases:
                    raise LensError("limit_cases", "Testcase count exceeds the configured limit.")
                name = identifier(attrs.get("name", ""), "testcase name", required=True)
                classname = identifier(attrs.get("classname", ""), "classname")
                key = identity(suites, classname, name)
                seconds = duration(attrs.get("time"))
                outcome, retries, case_depth = "passed", 0, len(stack)
            if case_depth is not None and len(stack) == case_depth + 1:
                if tag in OUTCOMES:
                    if outcome != "passed" and outcome != OUTCOMES[tag]:
                        raise LensError(
                            "ambiguous_status", "Testcase has conflicting terminal outcomes."
                        )
                    outcome = OUTCOMES[tag]
                if tag in RETRIES:
                    retries += 1

        def end(_qualified: str) -> None:
            nonlocal case_depth
            tag = stack.pop()
            if tag == "testcase":
                emit(Case(key, outcome, seconds, retries))
                case_depth = None
            if tag == "testsuite":
                suites.pop()

        def forbid_doctype(*_args: object) -> None:
            raise LensError("forbidden_doctype", "Document type declarations are prohibited.")

        parser.StartElementHandler = start
        parser.EndElementHandler = end
        parser.StartDoctypeDeclHandler = forbid_doctype
        file_bytes = 0
        try:
            while chunk := stream.read(CHUNK_SIZE):
                self.total_bytes += len(chunk)
                if self.total_bytes > self.limits.max_bytes:
                    raise LensError("limit_bytes", "Report bytes exceed the configured limit.")
                digest.update(chunk)
                file_bytes += len(chunk)
                parser.Parse(chunk, False)
                if file_bytes - parser.CurrentByteIndex > MAX_PENDING_XML:
                    raise LensError("limit_token", "Unprocessed XML markup exceeds 1 MiB.")
            parser.Parse(b"", True)
        except expat.ExpatError as error:
            raise LensError(
                "malformed_xml", f"Malformed XML at line {error.lineno}, column {error.offset}."
            ) from error
        except (LookupError, ValueError) as error:
            raise LensError(
                "unsupported_encoding", "XML declares an unsupported encoding."
            ) from error
        return digest.hexdigest()
