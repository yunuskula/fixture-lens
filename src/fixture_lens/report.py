"""Streaming, versioned JSON and self-contained HTML reports."""

import json
import os
import tempfile
from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from html import escape
from pathlib import Path
from typing import TextIO

from . import SCHEMA_VERSION
from .errors import LensError
from .store import overlaps_database


@contextmanager
def report_output(path: Path | None, db: Path, stdout: TextIO) -> Iterator[TextIO]:
    if path is None:
        yield stdout
        return
    if overlaps_database(path, db):
        raise LensError("unsafe_output", "Report output overlaps the history database.")
    # Sibling temporary file keeps replacement atomic on the destination filesystem.
    temp = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
        ) as out:
            temp = Path(out.name)
            yield out
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"))


def json_document(kind: str, metadata: dict) -> dict:
    return {"schema_version": SCHEMA_VERSION, "kind": kind, **metadata}


def summarize_row(counts: Counter, kind: str, row: dict) -> None:
    counts["rows"] += 1
    if kind == "analysis":
        counts[row["classification"]] += 1
        counts["flaky"] += row["flaky"]
    if kind == "comparison":
        counts[row["transition"]] += 1
        counts["slowdown"] += row["slowdown"]


def write_json(out: TextIO, kind: str, metadata: dict, rows: Iterable[dict]) -> Counter:
    counts = Counter(rows=0)
    out.write(dumps(json_document(kind, metadata))[:-1] + ',"results":[')
    separator = ""
    for row in rows:
        summarize_row(counts, kind, row)
        out.write(separator + "\n" + dumps(row))
        separator = ","
    out.write('\n],"summary":' + dumps(dict(counts)) + "}\n")
    return counts


HTML_START = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Fixture Lens</title>
<style>
body { font: 1rem system-ui,sans-serif; color: #172638; background: #f7fafc; margin: 0 auto;
       padding: 1.5rem; max-width: 92rem }
h1, h2 { line-height: 1.15 }
table { border-collapse: collapse; width: 100%; background: white }
th, td { text-align: left; vertical-align: top; border: 1px solid #cbd5e1; padding: .5rem }
caption { text-align: left; padding: .75rem 0; font-weight: 600 }
.scroll { overflow-x: auto }
tbody tr:nth-child(even) { background: #edf3f7 }
dl dt { font-weight: 650 }
dd { margin: 0 0 .45rem }
meter { width: min(20rem, 40vw); margin: 0 .5rem }
code { overflow-wrap: anywhere }
details { min-width: 8rem }
</style>
"""


def cell(value: object) -> str:
    if value is None:
        return "—"
    return escape(str(value))


def percent(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def seconds(value: float | None) -> str:
    return "—" if value is None else f"{value:.6g} s"


def profile_cell(profile: dict | None) -> str:
    if profile is None:
        return "—"
    runs = profile["runs"]
    low_high = profile["failure_rate_ci95"]
    interval = "—" if low_high is None else " to ".join(map(percent, low_high))
    details = (
        f"Runs: {runs['pass']} pass, {runs['fail']} fail, {runs['skip']} skip, "
        f"{runs['mixed']} mixed, {runs['with_retry_markers']} with retry markers. "
        f"95% interval: {interval}. Switches: {profile['outcome_switches']}. "
        f"Mean passing duration: {seconds(profile['mean_pass_seconds'])}."
    )
    status = cell(profile["classification"])
    flagged = " · flagged" if profile["flaky"] else ""
    return (
        f"<details><summary>{status}{flagged} · {percent(profile['failure_rate'])}</summary>"
        f"{escape(details)}</details>"
    )


def write_html(out: TextIO, kind: str, metadata: dict, rows: Iterable[dict]) -> Counter:
    counts = Counter(rows=0)
    out.write(HTML_START + f"<main><h1>Fixture Lens {cell(kind)}</h1><dl>")
    for label, value in metadata.items():
        out.write(f"<dt>{cell(label.replace('_', ' ').capitalize())}</dt><dd>{cell(value)}</dd>")
    out.write(
        '</dl><div class="scroll" tabindex="0"><table><caption>Test results</caption><thead><tr>'
    )
    headers = ("Suite", "Class", "Test")
    headers += (
        ("Profile · failure rate",)
        if kind == "analysis"
        else (
            "Transition",
            "Baseline · failure rate",
            "Candidate · failure rate",
            "Duration change",
        )
    )
    out.write(
        "".join(f'<th scope="col">{cell(header)}</th>' for header in headers)
        + "</tr></thead><tbody>"
    )
    for row in rows:
        summarize_row(counts, kind, row)
        test = row["test"]
        cells = [cell(" / ".join(test["suite"])), cell(test["classname"]), cell(test["name"])]
        if kind == "analysis":
            cells.append(profile_cell(row))
        else:
            timing = (
                f"{seconds(row['duration_delta_seconds'])} ({percent(row['duration_delta_ratio'])})"
            )
            if row["slowdown"]:
                timing += " · slowdown"
            cells.extend(
                [
                    cell(row["transition"]),
                    profile_cell(row["baseline"]),
                    profile_cell(row["candidate"]),
                    timing,
                ]
            )
        out.write("<tr>" + "".join(f"<td>{content}</td>" for content in cells) + "</tr>\n")
    out.write("</tbody></table></div><h2>Result counts</h2><dl>")
    for label, count in sorted(counts.items()):
        name = cell(label.replace("_", " "))
        meter = ""
        if label != "rows" and counts["rows"]:
            meter = f'<meter min="0" max="{counts["rows"]}" value="{count}" aria-label="{name}"></meter>'
        out.write(f"<dt>{name}</dt><dd>{meter}{count}</dd>")
    out.write("</dl></main>\n")
    return counts
