"""SQLite history and all-or-nothing, idempotent run ingestion."""

import hashlib
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from .errors import LensError
from .junit import Case, JUnitReader, Limits, regular_file

APPLICATION_ID = 0x464C454E  # FLEN
DATABASE_VERSION = 1
BATCH_SIZE = 1024

DDL = (
    """CREATE TABLE runs (
        id INTEGER PRIMARY KEY,
        scope TEXT NOT NULL,
        run_id TEXT NOT NULL,
        revision TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        files INTEGER NOT NULL,
        cases INTEGER NOT NULL,
        inserted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE (scope, run_id)
    ) STRICT""",
    "CREATE INDEX runs_by_revision ON runs (scope, revision, id DESC)",
    "CREATE INDEX runs_by_scope ON runs (scope, id DESC)",
    """CREATE TABLE observations (
        run INTEGER NOT NULL REFERENCES runs(id),
        test_key TEXT NOT NULL,
        passed INTEGER NOT NULL,
        failed INTEGER NOT NULL,
        errors INTEGER NOT NULL,
        skipped INTEGER NOT NULL,
        retries INTEGER NOT NULL,
        pass_seconds REAL NOT NULL,
        timed_passes INTEGER NOT NULL,
        PRIMARY KEY (run, test_key)
    ) STRICT, WITHOUT ROWID""",
)

UPSERT = """
    INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(run, test_key) DO UPDATE SET
        passed = passed + excluded.passed,
        failed = failed + excluded.failed,
        errors = errors + excluded.errors,
        skipped = skipped + excluded.skipped,
        retries = retries + excluded.retries,
        pass_seconds = pass_seconds + excluded.pass_seconds,
        timed_passes = timed_passes + excluded.timed_passes
"""


def overlaps_database(path: Path, db: Path) -> bool:
    resolved_db = db.resolve()
    for root in (db, resolved_db):
        for suffix in ("", "-wal", "-shm", "-journal"):
            protected = Path(str(root) + suffix)
            if path.resolve() == protected.resolve() or (
                path.exists() and protected.exists() and path.samefile(protected)
            ):
                return True
    return False


@contextmanager
def connection(path: Path, *, write: bool, busy_ms: int) -> Iterator[sqlite3.Connection]:
    target = path if write else path.resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(target, uri=not write, timeout=busy_ms / 1000)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA temp_store = FILE")
            db.execute("PRAGMA cache_size = -4096")
            # One transaction covers schema validation, run registration, and all shards.
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                initialize(db, write=write)
                yield db
    except sqlite3.Error as error:
        base_code = getattr(error, "sqlite_errorcode", 0) & 0xFF
        if base_code in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
            raise LensError("database_busy", "History is busy. Retry the operation.") from error
        if base_code in {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}:
            raise LensError(
                "database_schema", "History is not a supported Fixture Lens database."
            ) from error
        raise LensError("database_error", "Unable to access or update history.") from error


def initialize(db: sqlite3.Connection, *, write: bool) -> None:
    app_id = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if (app_id, version) == (APPLICATION_ID, DATABASE_VERSION):
        return
    if write and (app_id, version) == (0, 0):
        if db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone() is None:
            for statement in DDL:
                db.execute(statement)
            db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            db.execute(f"PRAGMA user_version = {DATABASE_VERSION}")
            return
    raise LensError("database_schema", "History is not a supported Fixture Lens database.")


def observation(run: int, case: Case) -> tuple:
    timed_pass = case.outcome == "passed" and case.seconds is not None
    return (
        run,
        case.key,
        int(case.outcome == "passed"),
        int(case.outcome == "failed"),
        int(case.outcome == "error"),
        int(case.outcome == "skipped"),
        case.retries,
        case.seconds if timed_pass else 0.0,
        int(timed_pass),
    )


def ingest(
    db: sqlite3.Connection,
    scope: str,
    run_id: str,
    revision: str,
    paths: list[Path],
    limits: Limits,
) -> dict:
    if not 1 <= len(paths) <= limits.max_files:
        raise LensError("limit_files", "Report file count exceeds the configured limit.")
    existing = db.execute(
        "SELECT revision, fingerprint FROM runs WHERE scope = ? AND run_id = ?",
        (scope, run_id),
    ).fetchone()
    if existing is not None and existing["revision"] != revision:
        raise LensError("run_conflict", "Run ID already exists with a different revision.")

    run = None
    if existing is None:
        run = db.execute(
            """INSERT INTO runs (scope, run_id, revision, fingerprint, files, cases)
               VALUES (?, ?, ?, '', ?, 0)""",
            (scope, run_id, revision, len(paths)),
        ).lastrowid

    batch: list[tuple] = []

    def emit(case: Case) -> None:
        if run is not None:
            batch.append(observation(run, case))
            if len(batch) == BATCH_SIZE:
                db.executemany(UPSERT, batch)
                batch.clear()

    reader = JUnitReader(limits)
    digests: set[str] = set()
    for index, path in enumerate(paths, 1):
        try:
            with regular_file(path) as stream:
                digest = reader.parse(stream, emit)
            if digest in digests:
                raise LensError(
                    "duplicate_shard", "Identical report shards were supplied in one run."
                )
            digests.add(digest)
        except LensError as error:
            raise LensError(error.code, f"Report {index}: {error}") from error
        except OSError as error:
            raise LensError("input_io", f"Unable to read report {index}.") from error

    fingerprint = hashlib.sha256("".join(sorted(digests)).encode("ascii")).hexdigest()
    if existing is not None and fingerprint != existing["fingerprint"]:
        raise LensError("run_conflict", "Run ID already exists with different report content.")
    if run is not None:
        db.executemany(UPSERT, batch)
        db.execute(
            "UPDATE runs SET fingerprint = ?, cases = ? WHERE id = ?",
            (fingerprint, reader.total_cases, run),
        )
    return {
        "scope": scope,
        "run_id": run_id,
        "revision": revision,
        "status": "duplicate" if existing is not None else "stored",
        "cases": reader.total_cases,
        "files": len(paths),
    }


def run_count(db: sqlite3.Connection, scope: str, revision: str, last: int | None) -> int:
    count = db.execute(
        "SELECT COUNT(*) FROM runs WHERE scope = ? AND revision = ?", (scope, revision)
    ).fetchone()[0]
    if not count:
        raise LensError("unknown_revision", "No runs found for the selected scope and revision.")
    return count if last is None else min(last, count)


def observations(
    db: sqlite3.Connection, scope: str, revision: str, last: int | None
) -> Iterator[sqlite3.Row]:
    return iter(
        db.execute(
            """WITH selected AS (
               SELECT id FROM runs
               WHERE scope = ? AND revision = ?
               ORDER BY id DESC LIMIT ?
           )
           SELECT o.* FROM selected JOIN observations AS o ON o.run = selected.id
           ORDER BY o.test_key, o.run""",
            (scope, revision, -1 if last is None else last),
        )
    )


def history(db: sqlite3.Connection, scope: str, limit: int) -> Iterator[dict]:
    rows = db.execute(
        """SELECT run_id, revision, inserted_at, files, cases FROM runs
           WHERE scope = ? ORDER BY id DESC LIMIT ?""",
        (scope, limit),
    )
    return (dict(row) for row in rows)
