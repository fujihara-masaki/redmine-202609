from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from hashlib import sha256

import pytest
import requests
from conftest import FakeResponse, FakeSession, issue, page

from redmine_readonly import detection
from redmine_readonly.cli import run

PROJECT = 10
CREATED_RECENTLY = "2026-01-02T10:00:00+09:00"
BASELINE_TIME = "2026-01-01T00:00:00.000000+00:00"
ENDPOINT = "https://redmine.example.invalid/redmine"
API_KEY = "TEST-ONLY-API-KEY"


def listed(number, **overrides):
    item = issue(number, subject="private subject")
    item.update(created_on=CREATED_RECENTLY, description="private description")
    item.update(overrides)
    return item


def pages(items):
    size = 2
    return [
        page(items[i : i + size], len(items), i) for i in range(0, len(items), size)
    ] or [page([], 0)]


@pytest.fixture
def cli(tmp_path, monkeypatch, capsys):
    config = tmp_path / "config file.toml"
    monkeypatch.setenv("REDMINE_API_KEY", API_KEY)
    monkeypatch.setattr(detection, "_completed_at", lambda: BASELINE_TIME)

    def invoke(
        command,
        path,
        *,
        ids=(),
        responses=None,
        endpoint=ENDPOINT,
        project=PROJECT,
        user=7,
        returned_project=None,
        options=(),
        code=0,
    ):
        config.write_text(f'base_url="{endpoint}"\npage_size=2\n', encoding="utf-8")
        identity = [
            FakeResponse(payload={"user": {"id": user, "login": "private login"}}),
            FakeResponse(
                payload={
                    "project": {
                        "id": project if returned_project is None else returned_project,
                        "identifier": "sample-project",
                        "name": "private project name",
                    }
                }
            ),
        ]
        if responses is None:
            responses = (
                [] if command == "status" else pages([listed(number) for number in ids])
            )
        session = FakeSession([*identity, *responses])
        monkeypatch.setattr("requests.Session", lambda: session)
        exit_code = run(
            [
                "--config",
                str(config),
                "detect",
                command,
                "--project",
                str(project),
                "--state-db",
                str(path),
                *options,
            ]
        )
        captured = capsys.readouterr()
        assert exit_code == code, captured
        assert all(
            call[0] == "GET" and call[2]["allow_redirects"] is False
            for call in session.calls
        )
        return session, captured

    return invoke


def state_rows(path):
    with closing(sqlite3.connect(path)) as db:
        return [
            db.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
            for table in ("scope", "runs", "issues")
        ]


def test_baseline_scan_status_and_candidate_deduplication(cli, tmp_path):
    folder = tmp_path / "承認済み データ"
    folder.mkdir()
    path = folder / "観測 履歴 #1.db"
    session, captured = cli("init", path, ids=[1, 2, 3])
    assert "New candidates: 0" in captured.out
    assert [call[1] for call in session.calls] == [
        ENDPOINT + "/users/current.json",
        ENDPOINT + "/projects/10.json",
        ENDPOINT + "/issues.json",
        ENDPOINT + "/issues.json",
    ]
    for offset, call in zip((0, 2), session.calls[2:], strict=True):
        assert call[2]["params"] == {
            "project_id": "10",
            "status_id": "*",
            "subproject_id": "!*",
            "sort": "id:asc",
            "offset": offset,
            "limit": 2,
        }
    _, captured = cli("scan", path, ids=[1, 2, 3, 4])
    assert "New candidates: 1\nNew candidate IDs: 4" in captured.out
    assert "Carried-over candidates: 0\nPending: 1\nHeld: 0" in captured.out

    _, captured = cli("scan", path, ids=[1, 2, 3, 4])
    assert "New candidates: 0\nCarried-over candidates: 1" in captured.out
    before = state_rows(path)
    session, captured = cli("status", path, endpoint=ENDPOINT + "/")
    assert len(session.calls) == 2
    assert state_rows(path) == before
    assert f"4: pending, visible=yes, first_seen={BASELINE_TIME}" in captured.out
    assert str(path) in captured.out
    for private in (
        API_KEY,
        ENDPOINT,
        "private subject",
        "private description",
        "private login",
        "private project name",
        CREATED_RECENTLY,
    ):
        assert private not in captured.out
        assert private.encode() not in path.read_bytes()


def test_disappearing_candidate_is_held_and_returning_ids_are_never_new(cli, tmp_path):
    path = tmp_path / "state.db"
    cli("init", path, ids=[1, 2, 3])
    cli("scan", path, ids=[1, 2, 3, 4])
    _, captured = cli("scan", path, ids=[1, 2, 5])
    assert "New candidate IDs: 5" in captured.out
    assert "Carried-over candidates: 1\nPending: 0\nHeld: 2" in captured.out
    _, captured = cli("status", path)
    assert "4: held, reason=no_longer_visible, visible=no" in captured.out
    assert "5: held, reason=visibility_changed, visible=yes" in captured.out
    assert state_rows(path)[2] == [
        (1, 1, 3, None, None),
        (2, 1, 3, None, None),
        (3, 1, 2, None, None),
        (4, 2, 2, "held", "no_longer_visible"),
        (5, 3, 3, "held", "visibility_changed"),
    ]
    _, captured = cli("scan", path, ids=[1, 2, 3, 4, 5])
    assert "New candidates: 0\nCarried-over candidates: 2" in captured.out
    _, captured = cli("status", path)
    assert "4: held, reason=no_longer_visible, visible=yes" in captured.out
    assert state_rows(path)[2][3][1] == 2


def test_empty_baseline_and_bulk_threshold(cli, tmp_path):
    path = tmp_path / "state.db"
    cli("init", path)
    assert state_rows(path)[1:] == [[(1, BASELINE_TIME, 0, 0)], []]
    _, captured = cli("scan", path, ids=[1, 2], options=["--hold-threshold", "1"])
    assert "Pending: 0\nHeld: 2" in captured.out
    assert [row[-1] for row in state_rows(path)[2]] == [
        "bulk_detection",
        "bulk_detection",
    ]


@pytest.mark.parametrize("count", [20, 21])
def test_default_bulk_threshold_holds_only_when_exceeded(cli, tmp_path, count):
    path = tmp_path / "state.db"
    cli("init", path)
    _, captured = cli("scan", path, ids=range(1, count + 1))
    assert f"Held: {count if count > 20 else 0}" in captured.out


def test_old_or_unknown_creation_time_goes_to_review(cli, tmp_path):
    path = tmp_path / "state.db"
    cli("init", path)
    items = [
        listed(1, created_on="2025-12-31T20:00:00+01:00"),
        listed(2, created_on=None),
        listed(3, created_on="malformed"),
        listed(4, created_on="2026-01-02T00:00:00"),
        listed(5, created_on=BASELINE_TIME),
    ]
    cli("scan", path, responses=pages(items))
    assert [row[-1] for row in state_rows(path)[2]] == [
        "created_before_last_success",
        "creation_time_unknown",
        "creation_time_unknown",
        "creation_time_unknown",
        None,
    ]


@pytest.mark.parametrize("new_ids", [list(range(1, 21)), list(range(40, 99))])
def test_major_visibility_loss_keeps_prior_state_even_if_total_unchanged(
    cli, tmp_path, new_ids
):
    path = tmp_path / "state.db"
    cli("init", path, ids=range(1, 59))
    cli("scan", path, ids=range(1, 60))
    old_bytes = path.read_bytes()
    _, captured = cli("scan", path, ids=new_ids, code=2)
    assert "large visibility drop" in captured.err
    assert path.read_bytes() == old_bytes


@pytest.mark.parametrize(
    ("second", "message"),
    [
        (requests.Timeout("private endpoint"), "timed out"),
        (FakeResponse(500, {"body": "private response"}), "HTTP 500"),
        (page([listed(4)], 3, 1), "count changed"),
        (page([], 2, 1), "empty page"),
        (page([listed(4)], 2, 0), "offset"),
        (page([listed(2)], 2, 1), "duplicate"),
        (page([listed(1)], 2, 1), "strictly ascending"),
        (page([listed(4, project={"id": 11})], 2, 1), "out-of-scope"),
        (page([listed(4, project=None)], 2, 1), "out-of-scope"),
        (page([listed(4, project={"id": True})], 2, 1), "out-of-scope"),
        (page([listed(2**63)], 2, 1), "positive"),
        (page([listed(4)], 2, True), "pagination structure"),
    ],
)
def test_incomplete_or_untrustworthy_pages_are_atomic(cli, tmp_path, second, message):
    path = tmp_path / "state.db"
    cli("init", path, ids=[1])
    cli("scan", path, ids=[1, 2])
    before = path.read_bytes()
    _, captured = cli("scan", path, responses=[page([listed(2)], 2), second], code=2)
    assert message in captured.err
    assert "private" not in captured.err
    assert path.read_bytes() == before


def test_sqlite_write_failure_rolls_back_successful_statements(cli, tmp_path):
    path = tmp_path / "state.db"
    cli("init", path, ids=[1])
    cli("scan", path, ids=[1, 2])
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            """CREATE TRIGGER fail_saved_candidate BEFORE INSERT ON issues
               WHEN NEW.id = 4 BEGIN SELECT RAISE(ABORT, 'private database detail'); END"""
        )
    before = path.read_bytes()
    _, captured = cli("scan", path, ids=[1, 2, 3, 4], code=2)
    assert "could not be read or saved" in captured.err
    assert "private" not in captured.err
    assert path.read_bytes() == before
    _, captured = cli("scan", path, ids=[1, 2, 3])
    assert "New candidate IDs: 3\nCarried-over candidates: 1" in captured.out


def test_commit_lock_failure_keeps_the_previous_snapshot(cli, tmp_path):
    path = tmp_path / "state.db"
    cli("init", path, ids=[1])
    cli("scan", path, ids=[1, 2])
    before = path.read_bytes()
    with closing(sqlite3.connect(path, isolation_level=None)) as reader:
        reader.execute("BEGIN")
        assert reader.execute("SELECT count(*) FROM issues").fetchone() == (2,)
        _, captured = cli("scan", path, ids=[1, 2, 3], code=2)
        assert "busy" in captured.err
    assert path.read_bytes() == before
    _, captured = cli("scan", path, ids=[1, 2, 3])
    assert "New candidate IDs: 3\nCarried-over candidates: 1" in captured.out


def test_sqlite_backup_retains_scope_and_candidates_when_restored(cli, tmp_path):
    original = tmp_path / "state.db"
    backup = tmp_path / "backup.db"
    cli("init", original, ids=[1, 2])
    cli("scan", original, ids=[1, 2, 3])
    cli("scan", original, ids=[1, 2])
    with (
        closing(sqlite3.connect(original)) as source,
        closing(sqlite3.connect(backup)) as dest,
    ):
        source.backup(dest)
        assert dest.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    restored = tmp_path / "recovered state.db"
    restored.write_bytes(backup.read_bytes())
    assert state_rows(original) == state_rows(restored)
    _, captured = cli("status", restored)
    assert "3: held, reason=no_longer_visible, visible=no" in captured.out
    _, captured = cli("scan", restored, ids=[1, 2, 3, 4])
    assert "New candidate IDs: 4\nCarried-over candidates: 1" in captured.out


def test_missing_corrupt_uninitialized_or_future_db_is_never_recreated(cli, tmp_path):
    path = tmp_path / "state.db"
    for action in ("scan", "status"):
        session, captured = cli(action, path, code=2)
        assert "missing" in captured.err
        assert not session.calls and not path.exists()
    for contents in (b"private corrupt database", b""):
        path.write_bytes(contents)
        for action in ("scan", "status", "init"):
            session, captured = cli(action, path, code=2)
            assert not session.calls and path.read_bytes() == contents
            assert "private" not in captured.err
    path.unlink()
    cli("init", path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA user_version = 99")
    before = path.read_bytes()
    session, captured = cli("scan", path, code=2)
    assert "unknown schema" in captured.err
    assert not session.calls and path.read_bytes() == before


def test_incomplete_initialization_and_orphan_journal_require_review(cli, tmp_path):
    path = tmp_path / "state.db"
    journal = path.with_name(path.name + "-journal")
    journal.write_bytes(b"orphan journal")
    session, captured = cli("init", path, code=2)
    assert "sidecar" in captured.err
    assert not session.calls and not path.exists()
    journal.unlink()
    cli("init", path, responses=[FakeResponse(500, {})], code=2)
    assert path.exists()
    session, captured = cli("scan", path, code=2)
    assert not session.calls and "incomplete initialization" in captured.err
    session, captured = cli("init", path, code=2)
    assert not session.calls and "already exists" in captured.err


def test_coherent_sqlite_file_with_inconsistent_history_stops(cli, tmp_path):
    path = tmp_path / "state.db"
    cli("init", path, ids=[1])
    cli("scan", path, ids=[1, 2])
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM issues WHERE id = 2")
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    session, captured = cli("scan", path, code=2)
    assert not session.calls and "inconsistent" in captured.err


@pytest.mark.parametrize(
    ("kwargs", "calls", "message"),
    [
        ({"user": 8}, 1, "authenticated Redmine user"),
        ({"user": True}, 1, "invalid user ID"),
        ({"project": 11}, 0, "endpoint or project scope"),
        ({"endpoint": ENDPOINT + "/other"}, 0, "endpoint or project scope"),
        ({"returned_project": 11}, 2, "requested project ID"),
    ],
)
def test_state_scope_must_match_before_fetching_issues(
    cli, tmp_path, kwargs, calls, message
):
    path = tmp_path / "state.db"
    cli("init", path, ids=[1])
    before = path.read_bytes()
    for action in ("scan", "status"):
        session, captured = cli(action, path, code=2, **kwargs)
        assert len(session.calls) == calls and message in captured.err
        assert path.read_bytes() == before


@pytest.mark.parametrize(
    "value", ["sample-project", "0", "-1", "01", "9223372036854775808"]
)
def test_detection_requires_a_positive_numeric_project_before_setup(value, tmp_path):
    with pytest.raises(SystemExit) as error:
        run(
            [
                "--config",
                "unused",
                "detect",
                "scan",
                "--project",
                value,
                "--state-db",
                str(tmp_path / "state.db"),
            ]
        )
    assert error.value.code == 2


def test_lock_is_held_during_http_retrieval(cli, tmp_path, monkeypatch):
    path = tmp_path / "state.db"
    cli("init", path)
    original_get = FakeSession.get

    def get_while_locked(self, url, **kwargs):
        with (
            closing(sqlite3.connect(path, timeout=0)) as competitor,
            pytest.raises(sqlite3.OperationalError, match="locked"),
        ):
            competitor.execute("BEGIN IMMEDIATE")
        return original_get(self, url, **kwargs)

    monkeypatch.setattr(FakeSession, "get", get_while_locked)
    cli("scan", path, ids=[1])


def test_other_process_blocks_scans_and_kill_recovers_hot_journal(cli, tmp_path):
    path = tmp_path / "state.db"
    ready = tmp_path / "writer-ready"
    cli("init", path, ids=[1])
    cli("scan", path, ids=[1, 2])
    before = state_rows(path)
    writer = subprocess.Popen(
        [
            sys.executable,
            "-c",
            """
import sqlite3, sys, time
from pathlib import Path
db = sqlite3.connect(sys.argv[1], isolation_level=None)
db.execute("PRAGMA cache_size = 2")
db.execute("BEGIN IMMEDIATE")
db.execute("DELETE FROM issues WHERE id = 2")
db.execute("CREATE TABLE interrupted_work (payload BLOB)")
for _ in range(20):
    db.execute("INSERT INTO interrupted_work VALUES (zeroblob(8192))")
Path(sys.argv[2]).touch()
time.sleep(60)
""",
            str(path),
            str(ready),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 10
        while (
            not ready.exists() and writer.poll() is None and time.monotonic() < deadline
        ):
            time.sleep(0.02)
        assert ready.exists(), "writer never reached the interrupted transaction"
        assert path.with_name(path.name + "-journal").exists()
        session, captured = cli("scan", path, code=2)
        assert not session.calls and "busy" in captured.err
        session, captured = cli("init", path, code=2)
        assert not session.calls and (
            "already exists" in captured.err or "sidecar" in captured.err
        )
    finally:
        if writer.poll() is None:
            writer.kill()
        writer.communicate(timeout=10)
    _, captured = cli("status", path)
    assert "2: pending, visible=yes" in captured.out
    assert state_rows(path) == before
    _, captured = cli("scan", path, ids=[1, 2, 3])
    assert "New candidate IDs: 3\nCarried-over candidates: 1" in captured.out


def test_init_refuses_to_overwrite_an_existing_state(cli, tmp_path):
    path = tmp_path / "state.db"
    cli("init", path)
    before = path.read_bytes()
    session, captured = cli("init", path, code=2)
    assert "already exists" in captured.err
    assert not session.calls and path.read_bytes() == before


def test_scanning_a_file_link_stops_before_http(cli, tmp_path):
    path = tmp_path / "state.db"
    cli("init", path)
    alias = tmp_path / "alias.db"
    os.link(path, alias)
    session, captured = cli("scan", alias, code=2)
    assert not session.calls and "file links" in captured.err


INCLUDE = ("--include-subprojects",)
PROJECTS = [
    {"id": 12, "parent": {"id": 11}, "inherit_members": True},
    {"id": 10, "status": 1, "is_public": False},
    {"id": 13},
    {"id": 11, "parent": {"id": 10}},
]


def project_page(projects, total, offset=0):
    return FakeResponse(
        payload={"projects": projects, "total_count": total, "offset": offset}
    )


def project_pages(projects=PROJECTS):
    return [
        project_page(projects[i : i + 2], len(projects), i)
        for i in range(0, len(projects), 2)
    ] or [project_page([], 0)]


def in_project(issue_id, project_id, **overrides):
    return listed(issue_id, project={"id": project_id}, **overrides)


def scoped_responses(items):
    samples = []
    for project_id in (10, 11, 12):
        owned = [item for item in items if item["project"]["id"] == project_id]
        samples.append(page(owned[:1], len(owned)))
    # Reversing the second catalog proves the saved tree is independent of page order.
    return [*project_pages(), *pages(items), *samples, *project_pages(PROJECTS[::-1])]


def test_subproject_baseline_scan_status_and_deduplication(cli, tmp_path):
    path = tmp_path / "children.db"
    existing = [in_project(1, 10), in_project(2, 11), in_project(3, 12)]
    session, captured = cli(
        "init", path, options=INCLUDE, responses=scoped_responses(existing)
    )
    assert "Include subprojects: yes (3 verified projects)" in captured.out
    assert "Issues in last retrieval: 3" in captured.out
    assert "New candidates: 0" in captured.out
    assert [call[1].removeprefix(ENDPOINT) for call in session.calls] == [
        "/users/current.json",
        "/projects/10.json",
        "/projects.json",
        "/projects.json",
        "/issues.json",
        "/issues.json",
        "/issues.json",
        "/issues.json",
        "/issues.json",
        "/projects.json",
        "/projects.json",
    ]
    for call, offset in zip(session.calls[2:4], (0, 2), strict=True):
        assert call[2]["params"] == {"limit": 2, "offset": offset}
    for call, offset in zip(session.calls[4:6], (0, 2), strict=True):
        assert call[2]["params"] == {
            "project_id": "10",
            "status_id": "*",
            "subproject_id": "*",
            "sort": "id:asc",
            "limit": 2,
            "offset": offset,
        }
    for call, project_id in zip(session.calls[6:9], (10, 11, 12), strict=True):
        assert call[2]["params"] == {
            "project_id": str(project_id),
            "status_id": "*",
            "subproject_id": "!*",
            "sort": "id:asc",
            "limit": 1,
            "offset": 0,
        }
    scope, runs, issues = state_rows(path)
    assert scope[0][2:5] == (10, 1, 7)
    assert len(scope[0][5]) == 64
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (2,)
    assert runs == [(1, BASELINE_TIME, 3, 3)]
    assert issues == [(number, 1, 1, None, None) for number in (1, 2, 3)]

    # Issue 2 moved within the verified tree. Only the first-seen ID is new.
    items = [in_project(1, 10), in_project(2, 12), in_project(3, 12), in_project(4, 11)]
    _, captured = cli("scan", path, options=INCLUDE, responses=scoped_responses(items))
    assert "New candidate IDs: 4" in captured.out
    assert "Pending: 1\nHeld: 0" in captured.out
    _, captured = cli("scan", path, options=INCLUDE, responses=scoped_responses(items))
    assert "New candidates: 0\nCarried-over candidates: 1" in captured.out
    before = path.read_bytes()
    session, captured = cli("status", path, options=INCLUDE, responses=project_pages())
    assert [call[1] for call in session.calls[2:]] == [ENDPOINT + "/projects.json"] * 2
    assert "4: pending, visible=yes" in captured.out
    assert path.read_bytes() == before


def test_parent_only_v1_and_subprojects_v2_db_cannot_be_reused(cli, tmp_path):
    parent_only = tmp_path / "existing.db"
    with closing(sqlite3.connect(parent_only)) as db, db:
        # Schema and data shape from PR-3a v1, independently of the new writer.
        db.executescript("""PRAGMA application_id = 1380207940;
            PRAGMA user_version = 1;
            CREATE TABLE scope (singleton INTEGER PRIMARY KEY, endpoint_hash TEXT NOT NULL,
                project_id INTEGER NOT NULL, include_subprojects INTEGER NOT NULL
                CHECK (include_subprojects = 0), user_id INTEGER NOT NULL);
            CREATE TABLE runs (id INTEGER PRIMARY KEY, completed_at TEXT NOT NULL,
                issue_count INTEGER NOT NULL, observed_count INTEGER NOT NULL);
            CREATE TABLE issues (id INTEGER PRIMARY KEY, first_seen_run INTEGER NOT NULL
                REFERENCES runs (id), last_seen_run INTEGER NOT NULL REFERENCES runs (id),
                state TEXT, hold_reason TEXT);
        """)
        db.execute(
            "INSERT INTO scope VALUES (1, ?, 10, 0, 7)",
            (sha256(ENDPOINT.encode()).hexdigest(),),
        )
        db.execute("INSERT INTO runs VALUES (1, ?, 1, 1)", (BASELINE_TIME,))
        db.execute("INSERT INTO issues VALUES (1, 1, 1, NULL, NULL)")
    before = parent_only.read_bytes()
    cli("status", parent_only)
    assert parent_only.read_bytes() == before
    cli("scan", parent_only, ids=[1, 2])
    with closing(sqlite3.connect(parent_only)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (1,)
        assert db.execute("SELECT include_subprojects FROM scope").fetchone() == (0,)

    subprojects = tmp_path / "children.db"
    cli("init", subprojects, options=INCLUDE, responses=scoped_responses([]))
    for path, flags in ((parent_only, INCLUDE), (subprojects, ())):
        before = path.read_bytes()
        for action in ("status", "scan"):
            session, captured = cli(action, path, options=flags, code=2)
            assert not session.calls and "include-subprojects" in captured.err
            assert path.read_bytes() == before
        session, captured = cli("init", path, options=flags, code=2)
        assert not session.calls and "already exists" in captured.err
        assert path.read_bytes() == before


@pytest.mark.parametrize("owner", [13, 99, True])
def test_subprojects_reject_unverified_issue_owners(cli, tmp_path, owner):
    path = tmp_path / "children.db"
    cli("init", path, options=INCLUDE, responses=scoped_responses([in_project(1, 10)]))
    before = path.read_bytes()
    _, captured = cli(
        "scan",
        path,
        options=INCLUDE,
        code=2,
        responses=[
            *project_pages(),
            *pages([in_project(1, 10), in_project(2, 11), in_project(3, owner)]),
        ],
    )
    assert "out-of-scope project ID" in captured.err
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "changed_projects",
    [
        [*PROJECTS, {"id": 14, "parent": {"id": 10}}],  # empty new child
        PROJECTS[1:],  # private descendant no longer visible
        [*PROJECTS[:-1], {"id": 11, "parent": {"id": 13}}],  # moved outside
        [{"id": 12, "parent": {"id": 10}}, *PROJECTS[1:]],  # reparented within tree
        [{**PROJECTS[0], "inherit_members": False}, *PROJECTS[1:]],
        [PROJECTS[0], {**PROJECTS[1], "is_public": True}, *PROJECTS[2:]],
    ],
)
def test_subprojects_stop_on_saved_scope_drift(cli, tmp_path, changed_projects):
    path = tmp_path / "children.db"
    cli("init", path, options=INCLUDE, responses=scoped_responses([]))
    before = path.read_bytes()
    for action in ("scan", "status"):
        session, captured = cli(
            action,
            path,
            options=INCLUDE,
            code=2,
            responses=project_pages(changed_projects),
        )
        assert "scope changed since init" in captured.err
        assert all(not call[1].endswith("/issues.json") for call in session.calls)
        assert path.read_bytes() == before


@pytest.mark.parametrize(
    ("responses", "message"),
    [
        ([FakeResponse(403, {})], "permission denied"),
        ([project_page([], 10**9)], "inconsistent pagination"),
        ([project_page([{"id": 10}], 10**9)], "pagination limits"),
        (
            [project_page([{"id": 10}], 2), project_page([], 2, 1)],
            "inconsistent pagination",
        ),
        ([project_page([{"id": 10}], 1, 1)], "inconsistent pagination"),
        (
            [project_page([{"id": 10}], 2), project_page([{"id": 11}], 3, 1)],
            "count changed",
        ),
        (project_pages([{"id": 10}, {"id": 10}]), "duplicate project ID"),
        (project_pages([{"id": 13}]), "requested project is missing"),
        (
            project_pages([{"id": 10}, {"id": 11, "parent": {"id": 404}}]),
            "unverified parent",
        ),
        (
            project_pages([{"id": 10}, {"id": 11, "parent": {"id": True}}]),
            "invalid parent ID",
        ),
        (
            project_pages(
                [{"id": 10, "parent": {"id": 11}}, {"id": 11, "parent": {"id": 10}}]
            ),
            "cycle",
        ),
    ],
)
def test_subprojects_stop_when_project_metadata_is_untrustworthy(
    cli, tmp_path, responses, message
):
    path = tmp_path / "children.db"
    session, captured = cli("init", path, options=INCLUDE, responses=responses, code=2)
    assert message in captured.err
    assert all(not call[1].endswith("/issues.json") for call in session.calls)
    assert path.read_bytes() == b""


def test_subprojects_stop_on_scope_drift_during_issue_retrieval(cli, tmp_path):
    path = tmp_path / "children.db"
    cli("init", path, options=INCLUDE, responses=scoped_responses([]))
    before = path.read_bytes()
    responses = scoped_responses([in_project(1, 11)])[:-2]
    responses += project_pages([*PROJECTS, {"id": 14, "parent": {"id": 10}}])
    _, captured = cli("scan", path, options=INCLUDE, code=2, responses=responses)
    assert "scope changed during retrieval" in captured.err
    assert path.read_bytes() == before


def test_subprojects_stop_if_wildcard_silently_omits_child_issues(cli, tmp_path):
    path = tmp_path / "children.db"
    cli("init", path, options=INCLUDE, responses=scoped_responses([]))
    before = path.read_bytes()
    _, captured = cli(
        "scan",
        path,
        options=INCLUDE,
        code=2,
        responses=[
            *project_pages(),
            page([], 0),
            page([], 0),
            page([in_project(1, 11)], 1),
        ],
    )
    assert "per-project issue count could not be verified" in captured.err
    assert path.read_bytes() == before


def test_subprojects_hold_disappearing_and_newly_visible_issues(cli, tmp_path):
    path = tmp_path / "children.db"
    cli("init", path, options=INCLUDE, responses=scoped_responses([in_project(1, 10)]))
    first = [in_project(1, 10), in_project(2, 11)]
    cli("scan", path, options=INCLUDE, responses=scoped_responses(first))
    second = [in_project(1, 10), in_project(3, 12)]
    cli("scan", path, options=INCLUDE, responses=scoped_responses(second))
    _, captured = cli("status", path, options=INCLUDE, responses=project_pages())
    assert "2: held, reason=no_longer_visible, visible=no" in captured.out
    assert "3: held, reason=visibility_changed, visible=yes" in captured.out
