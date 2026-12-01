from __future__ import annotations

import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .errors import AppError

PARENT_ONLY_SCHEMA_VERSION = 1
SUBPROJECT_SCHEMA_VERSION = 2
APPLICATION_ID = 0x52444D44
MAX_SQLITE_ID = (1 << 63) - 1

_PARENT_ONLY_SCOPE = """CREATE TABLE scope (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        endpoint_hash TEXT NOT NULL CHECK (length(endpoint_hash) = 64),
        project_id INTEGER NOT NULL CHECK (project_id > 0),
        include_subprojects INTEGER NOT NULL CHECK (include_subprojects = 0),
        user_id INTEGER NOT NULL CHECK (user_id > 0)
    )"""
_SUBPROJECT_SCOPE = """CREATE TABLE scope (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        endpoint_hash TEXT NOT NULL CHECK (length(endpoint_hash) = 64),
        project_id INTEGER NOT NULL CHECK (project_id > 0),
        include_subprojects INTEGER NOT NULL CHECK (include_subprojects = 1),
        user_id INTEGER NOT NULL CHECK (user_id > 0),
        project_tree_hash TEXT NOT NULL CHECK (
            length(project_tree_hash) = 64 AND project_tree_hash NOT GLOB '*[^0-9a-f]*'
        )
    )"""
_SCHEMA = (
    """CREATE TABLE runs (
        id INTEGER PRIMARY KEY CHECK (id > 0),
        completed_at TEXT NOT NULL CHECK (
            completed_at GLOB ('[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T' ||
                '[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00')
        ),
        issue_count INTEGER NOT NULL CHECK (issue_count >= 0),
        observed_count INTEGER NOT NULL CHECK (observed_count >= issue_count)
    )""",
    """CREATE TABLE issues (
        id INTEGER PRIMARY KEY CHECK (id > 0),
        first_seen_run INTEGER NOT NULL REFERENCES runs (id),
        last_seen_run INTEGER NOT NULL REFERENCES runs (id),
        state TEXT,
        hold_reason TEXT,
        CHECK (first_seen_run <= last_seen_run),
        CHECK (
            (first_seen_run = 1 AND state IS NULL AND hold_reason IS NULL)
            OR (first_seen_run > 1 AND state IS NOT NULL AND (
                (state = 'pending' AND hold_reason IS NULL)
                OR (state = 'held' AND hold_reason IS NOT NULL AND hold_reason IN (
                    'no_longer_visible', 'visibility_changed', 'bulk_detection',
                    'creation_time_unknown', 'created_before_last_success'
                ))
            ))
        )
    )""",
    "CREATE INDEX issues_by_last_seen ON issues (last_seen_run)",
)


@dataclass(frozen=True)
class Run:
    id: int
    completed_at: str
    issue_count: int
    observed_count: int


@dataclass(frozen=True)
class Candidate:
    issue_id: int
    first_seen_at: str
    state: str
    hold_reason: str | None
    visible: bool


def _state_path(path: Path, initialize: bool) -> Path:
    if not path.name or (
        os.name == "nt"
        and (":" in path.name or path.name.endswith((".", " ")) or path.is_reserved())
    ):
        raise AppError("invalid state DB path")
    path = path.parent.resolve(strict=True) / path.name
    if os.name == "nt" and path.anchor.startswith("\\\\"):
        raise AppError("state DB must be on a local file system")
    if initialize:
        for suffix in ("-journal", "-wal", "-shm"):
            if os.path.lexists(path.with_name(path.name + suffix)):
                raise AppError("state DB has a SQLite sidecar; inspect it before init")
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            raise AppError(
                "state DB already exists; init will not overwrite it"
            ) from None
        os.close(descriptor)
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise AppError(
            "state DB is missing; restore it, or use detect init for a new baseline"
        ) from None
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise AppError("state DB must be a regular local file without file links")
    return path.resolve(strict=True)


@contextmanager
def open_state(path: Path, *, initialize: bool = False) -> Iterator[sqlite3.Connection]:
    """Use the database's own lock for the whole command, including HTTP calls."""
    try:
        path = _state_path(path, initialize)
    except (OSError, RuntimeError, ValueError):
        raise AppError("state DB path could not be accessed") from None
    uri = path.as_uri() + "?mode=rw"
    try:
        with closing(
            sqlite3.connect(uri, uri=True, timeout=0, isolation_level=None)
        ) as db:
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA synchronous = FULL")
            with db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                    raise AppError("state DB uses an unsupported SQLite journal mode")
                yield db
    except sqlite3.Error as exc:
        code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
        if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise AppError(
                "state DB is busy; another process may be using it"
            ) from None
        raise AppError(
            "state DB could not be read or saved; inspect it before retrying"
        ) from None


def load_state(
    db: sqlite3.Connection,
    endpoint_hash: str,
    project_id: int,
    include_subprojects: bool,
) -> tuple[int, str | None, Run, Run]:
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if db.execute("PRAGMA application_id").fetchone() != (
        APPLICATION_ID,
    ) or version not in (
        PARENT_ONLY_SCHEMA_VERSION,
        SUBPROJECT_SCHEMA_VERSION,
    ):
        raise AppError("state DB has an unknown schema or incomplete initialization")
    if (version == SUBPROJECT_SCHEMA_VERSION) != include_subprojects:
        raise AppError(
            "state DB does not match the configured endpoint or project scope (include-subprojects)"
        )
    if (
        db.execute("PRAGMA integrity_check(1)").fetchone() != ("ok",)
        or db.execute("PRAGMA foreign_key_check").fetchone() is not None
    ):
        raise AppError("state DB is inconsistent; restore a verified backup")
    scope_columns = "endpoint_hash, project_id, include_subprojects, user_id, "
    scope_columns += "project_tree_hash" if include_subprojects else "NULL"
    scope = db.execute(f"SELECT {scope_columns} FROM scope").fetchall()
    baseline = db.execute(
        "SELECT id, completed_at, issue_count, observed_count FROM runs WHERE id = 1"
    ).fetchone()
    latest = db.execute(
        "SELECT id, completed_at, issue_count, observed_count FROM runs ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if len(scope) != 1 or baseline is None or latest is None:
        raise AppError("state DB is inconsistent; restore a verified backup")
    saved_hash, saved_project, saved_subprojects, saved_user, tree_hash = scope[0]
    if (saved_hash, saved_project, saved_subprojects) != (
        endpoint_hash,
        project_id,
        int(include_subprojects),
    ):
        raise AppError(
            "state DB does not match the configured endpoint or project scope"
        )
    counts = db.execute(
        """SELECT count(*), count(CASE WHEN first_seen_run = 1 THEN 1 END),
                  count(CASE WHEN last_seen_run = ? THEN 1 END),
                  count(CASE WHEN last_seen_run <> ? AND state = 'pending' THEN 1 END)
           FROM issues""",
        (latest[0], latest[0]),
    ).fetchone()
    run_count = db.execute("SELECT count(*) FROM runs").fetchone()[0]
    if counts != (latest[3], baseline[2], latest[2], 0) or run_count != latest[0]:
        raise AppError("state DB is inconsistent; restore a verified backup")
    try:
        datetime.fromisoformat(baseline[1])
        datetime.fromisoformat(latest[1])
    except ValueError:
        raise AppError("state DB has invalid retrieval timestamps") from None
    return saved_user, tree_hash, Run(*baseline), Run(*latest)


def create_baseline(
    db: sqlite3.Connection,
    endpoint_hash: str,
    project_id: int,
    user_id: int,
    completed_at: str,
    issue_ids: set[int],
    project_tree_hash: str | None,
) -> Run:
    if project_tree_hash is None:
        version = PARENT_ONLY_SCHEMA_VERSION
        db.execute(_PARENT_ONLY_SCOPE)
        db.execute(
            "INSERT INTO scope VALUES (1, ?, ?, 0, ?)",
            (endpoint_hash, project_id, user_id),
        )
    else:
        version = SUBPROJECT_SCHEMA_VERSION
        db.execute(_SUBPROJECT_SCOPE)
        db.execute(
            "INSERT INTO scope VALUES (1, ?, ?, 1, ?, ?)",
            (endpoint_hash, project_id, user_id, project_tree_hash),
        )
    for statement in _SCHEMA:
        db.execute(statement)
    db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
    db.execute(f"PRAGMA user_version = {version}")
    baseline = Run(1, completed_at, len(issue_ids), len(issue_ids))
    db.execute(
        "INSERT INTO runs VALUES (1, ?, ?, ?)",
        (completed_at, len(issue_ids), len(issue_ids)),
    )
    db.executemany(
        "INSERT INTO issues VALUES (?, 1, 1, NULL, NULL)",
        ((issue_id,) for issue_id in issue_ids),
    )
    return baseline


def issue_sets(db: sqlite3.Connection, latest_id: int) -> tuple[set[int], set[int]]:
    previous: set[int] = set()
    observed: set[int] = set()
    for issue_id, last_seen_id in db.execute("SELECT id, last_seen_run FROM issues"):
        observed.add(issue_id)
        if last_seen_id == latest_id:
            previous.add(issue_id)
    return previous, observed


def save_scan(
    db: sqlite3.Connection,
    run: Run,
    seen_ids: set[int],
    new_candidates: dict[int, str | None],
    disappeared: set[int],
) -> None:
    db.execute(
        "INSERT INTO runs VALUES (?, ?, ?, ?)",
        (run.id, run.completed_at, run.issue_count, run.observed_count),
    )
    db.executemany(
        "UPDATE issues SET last_seen_run = ? WHERE id = ?",
        ((run.id, issue_id) for issue_id in seen_ids - new_candidates.keys()),
    )
    db.executemany(
        "INSERT INTO issues VALUES (?, ?, ?, ?, ?)",
        (
            (issue_id, run.id, run.id, "pending" if reason is None else "held", reason)
            for issue_id, reason in new_candidates.items()
        ),
    )
    db.executemany(
        "UPDATE issues SET state = 'held', hold_reason = 'no_longer_visible' "
        "WHERE id = ? AND state = 'pending'",
        ((issue_id,) for issue_id in disappeared),
    )


def list_candidates(db: sqlite3.Connection, latest_id: int) -> list[Candidate]:
    return [
        Candidate(issue_id, first_seen_at, state, hold_reason, bool(visible))
        for issue_id, first_seen_at, state, hold_reason, visible in db.execute(
            """SELECT issues.id, runs.completed_at, state, hold_reason, last_seen_run = ?
               FROM issues JOIN runs ON runs.id = first_seen_run
               WHERE state IS NOT NULL ORDER BY issues.id""",
            (latest_id,),
        )
    ]
