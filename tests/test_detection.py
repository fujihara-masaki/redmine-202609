from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing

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
        db.execute("PRAGMA user_version = 2")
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
