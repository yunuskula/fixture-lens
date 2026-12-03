"""Command-line interface and configuration boundary."""

import argparse
import logging
import math
import sqlite3
import sys
import time
import tomllib
from pathlib import Path

from . import __version__
from .analysis import analysis_rows, comparison_rows, profiles
from .errors import LensError
from .junit import Limits, identifier, regular_file
from .report import dumps, json_document, report_output, write_html, write_json
from .store import connection, history, ingest, observations, overlaps_database, run_count

DEFAULTS = {
    "db": ".fixture-lens/history.sqlite3",
    "scope": "default",
    "busy_ms": 5000,
    "max_bytes": Limits().max_bytes,
    "max_cases": Limits().max_cases,
    "max_depth": Limits().max_depth,
    "max_files": Limits().max_files,
    "min_runs": 2,
    "last": None,
    "timing_threshold": 0.25,
    "min_timing_samples": 2,
}
INTEGER_BOUNDS = {
    "busy_ms": (0, 60_000),
    "max_bytes": (1, 2**31),
    "max_cases": (1, 10_000_000),
    "max_depth": (1, 128),
    "max_files": (1, 1024),
    "min_runs": (2, 10_000_000),
    "last": (1, 10_000_000),
    "min_timing_samples": (1, 10_000_000),
}


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise LensError("usage", "Invalid arguments. Use --help for command syntax.")


def parser() -> Parser:
    root = Parser(prog="fixture-lens", description="Analyze JUnit test history.")
    root.add_argument("--version", action="version", version=__version__)
    root.add_argument("--config", type=Path, help="Read settings from a TOML file.")
    root.add_argument("--db", help="SQLite history path.")
    root.add_argument("--scope", help="Partition history by CI job or environment.")
    root.add_argument("--busy-ms", type=int, help="SQLite lock wait in milliseconds.")
    root.add_argument("--verbose", action="store_true", help="Log command timing to stderr.")
    commands = root.add_subparsers(dest="command", required=True)

    load = commands.add_parser("ingest", help="Store one run from one or more XML shards.")
    load.add_argument("--run-id", required=True)
    load.add_argument("--revision", required=True)
    load.add_argument("xml", type=Path, nargs="+")
    for key in ("max-bytes", "max-cases", "max-depth", "max-files"):
        load.add_argument(f"--{key}", type=int)

    analyze = commands.add_parser("analyze", help="Profile tests within one revision.")
    analyze.add_argument("--revision", required=True)
    compare = commands.add_parser("compare", help="Compare two revision profiles.")
    compare.add_argument("--baseline", required=True)
    compare.add_argument("--candidate", required=True)
    compare.add_argument(
        "--timing-threshold", type=float, help="Relative passing-duration increase."
    )
    compare.add_argument("--min-timing-samples", type=int)
    for command in (analyze, compare):
        command.add_argument(
            "--last", type=int, help="Use the latest N ingested runs per revision."
        )
        command.add_argument(
            "--min-runs", type=int, help="Decisive runs required for a flaky flag."
        )
        command.add_argument("--format", choices=("json", "html"), default="json")
        command.add_argument(
            "--output", type=Path, help="Write atomically to a file instead of stdout."
        )
    analyze.add_argument("--fail-on", choices=("flaky",))
    compare.add_argument(
        "--fail-on", choices=("regression", "new_flaky", "slowdown"), action="append"
    )

    listing = commands.add_parser("history", help="List recent runs in the current scope.")
    listing.add_argument("--limit", type=int, default=50)
    return root


def config_file(path: Path) -> dict:
    try:
        with regular_file(path) as stream:
            raw = stream.read(65_537)
        if len(raw) > 65_536:
            raise LensError("invalid_config", "Configuration exceeds 64 KiB.")
        document = tomllib.loads(raw.decode("utf-8"))
    except (LensError, OSError, UnicodeError, tomllib.TOMLDecodeError) as error:
        raise LensError("invalid_config", "Unable to read TOML configuration.") from error
    if document.keys() != {"fixture_lens"} or not isinstance(document["fixture_lens"], dict):
        raise LensError("invalid_config", "Expected a single [fixture_lens] table.")
    return document["fixture_lens"]


def settings(args: argparse.Namespace) -> dict:
    values = DEFAULTS.copy()
    if args.config is not None:
        configured = config_file(args.config)
        if configured.keys() - values.keys():
            raise LensError("invalid_config", "Configuration contains an unknown setting.")
        values.update(configured)
        if isinstance(configured.get("db"), str) and configured["db"]:
            values["db"] = str(args.config.parent / configured["db"])
    for key in values:
        flag = getattr(args, key, None)
        if flag is not None:
            values[key] = flag
    for key, (low, high) in INTEGER_BOUNDS.items():
        value = values[key]
        if key == "last" and value is None:
            continue
        if type(value) is not int or not low <= value <= high:
            raise LensError("invalid_config", f"{key} must be an integer between {low} and {high}.")
    threshold = values["timing_threshold"]
    if (
        type(threshold) not in (float, int)
        or not 0 <= threshold <= 100
        or not math.isfinite(threshold)
    ):
        raise LensError("invalid_config", "timing_threshold must be between 0 and 100.")
    if not isinstance(values["db"], str) or not values["db"].strip() or "\x00" in values["db"]:
        raise LensError("invalid_config", "db must be a non-empty path.")
    if not isinstance(values["scope"], str):
        raise LensError("invalid_config", "scope must be a string.")
    identifier(values["scope"], "scope", required=True)
    return values


def perform(args: argparse.Namespace, options: dict) -> int:
    path = Path(options["db"])
    scope = options["scope"]
    command = args.command
    write = command == "ingest"
    for name in ("run_id", "revision", "baseline", "candidate"):
        if hasattr(args, name):
            identifier(getattr(args, name), name, required=True)
    if write:
        if any(overlaps_database(source, path) for source in args.xml):
            raise LensError("invalid_input", "A report path overlaps the history database.")
        path.parent.mkdir(parents=True, exist_ok=True)
    with connection(path, write=write, busy_ms=options["busy_ms"]) as db:
        if write:
            limits = Limits(**{key: options[key] for key in Limits.__dataclass_fields__})
            result = ingest(db, scope, args.run_id, args.revision, args.xml, limits)
        elif command == "history":
            if not 1 <= args.limit <= 10_000:
                raise LensError("usage", "History limit must be between 1 and 10000.")
            write_json(sys.stdout, "history", {"scope": scope}, history(db, scope, args.limit))
        else:
            return render(args, options, db, path, scope)
    if write:
        print(dumps(json_document("ingest", result)))
    return 0


def render(
    args: argparse.Namespace, options: dict, db: sqlite3.Connection, path: Path, scope: str
) -> int:
    last, minimum = options["last"], options["min_runs"]
    metadata = {"scope": scope, "last": last, "min_runs": minimum}
    if args.command == "analyze":
        kind = "analysis"
        count = run_count(db, scope, args.revision, last)
        metadata.update(revision=args.revision, selected_runs=count)
        rows = analysis_rows(profiles(observations(db, scope, args.revision, last), minimum))
        gates = [args.fail_on] if args.fail_on else []
    else:
        kind = "comparison"
        if args.baseline == args.candidate:
            raise LensError("same_revision", "Select distinct baseline and candidate revisions.")
        base_count = run_count(db, scope, args.baseline, last)
        head_count = run_count(db, scope, args.candidate, last)
        threshold, samples = options["timing_threshold"], options["min_timing_samples"]
        metadata.update(
            baseline=args.baseline,
            candidate=args.candidate,
            baseline_runs=base_count,
            candidate_runs=head_count,
            timing_threshold=threshold,
            min_timing_samples=samples,
        )
        rows = comparison_rows(
            profiles(observations(db, scope, args.baseline, last), minimum),
            profiles(observations(db, scope, args.candidate, last), minimum),
            threshold,
            samples,
        )
        gates = args.fail_on or []
    writer = write_html if args.format == "html" else write_json
    with report_output(args.output, path, sys.stdout) as out:
        counts = writer(out, kind, metadata, rows)
    return 3 if any(counts[key] for key in gates) else 0


def main(argv: list[str] | None = None) -> int:
    started = time.monotonic()
    args = None
    outcome = "error"
    try:
        args = parser().parse_args(argv)
        result = perform(args, settings(args))
        outcome = "gate" if result == 3 else "ok"
        return result
    except LensError as error:
        print(dumps({"code": error.code, "message": str(error)}), file=sys.stderr)
        return 2
    except OSError:
        print(
            dumps({"code": "io_error", "message": "Unable to read or write a required file."}),
            file=sys.stderr,
        )
        return 2
    except Exception:
        print(
            dumps({"code": "internal_error", "message": "Unexpected processing failure."}),
            file=sys.stderr,
        )
        return 1
    finally:
        if args and args.verbose:
            logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
            logging.info(
                "event=command_complete command=%s outcome=%s elapsed_ms=%.1f",
                args.command,
                outcome,
                (time.monotonic() - started) * 1000,
            )
