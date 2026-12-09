from __future__ import annotations

import codecs
import ctypes
import os
from pathlib import Path

import pytest
import requests
from conftest import FakeResponse, issue, page

from redmine_readonly.cli import run
from redmine_readonly.config import load_config
from redmine_readonly.credentials import MAX_API_KEY_FILE_BYTES, read_api_key
from redmine_readonly.errors import AppError

KEY = "FAKE-KEY-FOR-FILE-TESTS_~+123"
BASE = "https://redmine.example.invalid/redmine"


@pytest.fixture
def key_file(tmp_path: Path) -> Path:
    directory = tmp_path / "認証 用"
    directory.mkdir()
    return directory / "API キー.key"


@pytest.fixture
def cli_check(tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    for name in ("REDMINE_API_KEY", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)

    def no_prompt(*args, **kwargs):
        pytest.fail("must not prompt for credentials")

    def no_http(*args, **kwargs):
        pytest.fail("must not send HTTP before credentials are validated")

    monkeypatch.setattr("getpass.getpass", no_prompt)
    monkeypatch.setattr(requests.Session, "send", no_http)

    def invoke(key_path=None, *, base=BASE, args=("check",)):
        setting = "" if key_path is None else f"api_key_file = '{key_path}'\n"
        config.write_text(f'base_url = "{base}"\n' + setting, encoding="utf-8")
        return run(["--config", str(config), *args])

    return invoke


@pytest.mark.parametrize("bom", [b"", codecs.BOM_UTF8])
@pytest.mark.parametrize("ending", [b"", b"\n", b"\r\n"])
def test_read_key_with_optional_bom_and_line_ending(key_file, bom, ending):
    key_file.write_bytes(bom + KEY.encode() + ending)
    assert read_api_key(str(key_file)) == KEY


@pytest.mark.parametrize(
    "content",
    [
        b"",
        codecs.BOM_UTF8,
        b" \t\r\n",
        b" " + KEY.encode(),
        KEY.encode() + b" \n",
        KEY.encode() + b"\n\n",
        KEY.encode() + b"\r\n\r\n",
        KEY.encode() + b"\r",
        KEY.encode() + b"\nsecond",
        KEY.encode() + b"\rsecond",
        KEY.encode() + b" second",
        KEY.encode() + b"\tsecond",
        KEY.encode() + b"\x00second",
        KEY.encode() + b"\x7f",
        KEY.encode() + "\u00a0".encode(),
        KEY.encode() + codecs.BOM_UTF8,
        KEY.encode() + b"\xff",
        KEY.encode("utf-16"),
    ],
)
def test_invalid_contents_fail_without_fallback_or_echo(
    cli_check, key_file, content, capsys, caplog
):
    key_file.write_bytes(content)
    assert cli_check(key_file) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "ERROR: api_key_file" in captured.err
    assert KEY not in captured.err + caplog.text
    assert str(key_file) not in captured.err
    assert "Traceback" not in captured.err


def test_file_size_is_bounded(key_file, cli_check, capsys):
    key_file.write_bytes(b"x" * MAX_API_KEY_FILE_BYTES)
    assert len(read_api_key(str(key_file))) == MAX_API_KEY_FILE_BYTES
    with key_file.open("ab") as stream:
        stream.write(b"\n")
    assert cli_check(key_file) == 2
    assert "size limit" in capsys.readouterr().err


def test_missing_file_stops_before_http(cli_check, key_file, capsys):
    assert cli_check(key_file) == 2
    captured = capsys.readouterr()
    assert "api_key_file was not found" in captured.err
    assert str(key_file) not in captured.err


def test_unreadable_file_stops_before_http(cli_check, key_file, monkeypatch, capsys):
    key_file.write_text(KEY, encoding="utf-8")

    def deny_access(*args):
        raise PermissionError(f"{key_file}: {KEY}")

    monkeypatch.setattr("redmine_readonly.credentials._open_readonly", deny_access)
    assert cli_check(key_file) == 2
    assert capsys.readouterr().err == "ERROR: api_key_file could not be read\n"


@pytest.mark.parametrize("env_key", [KEY, ""])
def test_conflicting_sources_stop_before_open(
    cli_check, key_file, env_key, monkeypatch, capsys
):
    monkeypatch.setenv("REDMINE_API_KEY", env_key)

    def no_read(*args):
        pytest.fail("must not open API key file for conflicting sources")

    monkeypatch.setattr("redmine_readonly.cli.read_api_key", no_read)
    assert cli_check(key_file) == 2
    assert "cannot both be set" in capsys.readouterr().err


@pytest.mark.parametrize("source", ["environment", "prompt"])
def test_existing_sources_are_used_without_file(cli_check, source, monkeypatch, capsys):
    if source == "environment":
        monkeypatch.setenv("REDMINE_API_KEY", KEY)
    else:
        prompts = []

        def getpass(message):
            prompts.append(message)
            return KEY

        monkeypatch.setattr("sys.stdin.isatty", lambda: True)
        monkeypatch.setattr("getpass.getpass", getpass)

    def send(session, request, **kwargs):
        assert request.headers["X-Redmine-API-Key"] == KEY
        return FakeResponse(payload={"user": {"id": 7}})

    monkeypatch.setattr(requests.Session, "send", send)
    assert cli_check() == 0
    assert KEY not in capsys.readouterr().out
    if source == "prompt":
        assert len(prompts) == 1


def test_file_path_is_not_in_config_repr(tmp_path, key_file):
    config = tmp_path / "config.toml"
    config.write_text(
        f"base_url = '{BASE}'\napi_key_file = '{key_file}'\n", encoding="utf-8"
    )
    settings = load_config(config)
    assert settings.api_key_file == str(key_file)
    assert "api_key_file" not in repr(settings)


@pytest.mark.parametrize(
    "value", ["api-key.key", "//share.example.invalid/secret/api.key"]
)
def test_relative_and_network_paths_are_refused(value):
    with pytest.raises(AppError, match="absolute local path"):
        read_api_key(value)


def test_directory_and_parent_traversal_are_refused(key_file):
    key_file.write_text(KEY, encoding="utf-8")
    with pytest.raises(AppError, match="regular file"):
        read_api_key(str(key_file.parent))
    with pytest.raises(AppError, match="absolute local path"):
        read_api_key(str(key_file.parent / ".." / key_file.parent.name / key_file.name))


@pytest.mark.parametrize("git_marker", ["directory", "file"])
def test_git_worktrees_are_refused(key_file, git_marker):
    marker = key_file.parent.parent / ".git"
    if git_marker == "directory":
        marker.mkdir()
        (marker / "HEAD").touch()
    else:
        marker.touch()
    key_file.write_text(KEY, encoding="utf-8")
    with pytest.raises(AppError, match="outside Git repositories"):
        read_api_key(str(key_file))


def test_hard_link_is_refused(key_file):
    key_file.write_text(KEY, encoding="utf-8")
    alias = key_file.with_name("alias.key")
    alias.hardlink_to(key_file)
    with pytest.raises(AppError, match="without links"):
        read_api_key(str(alias))


@pytest.mark.parametrize("directory", [False, True])
def test_symlinks_are_refused(key_file, directory):
    key_file.write_text(KEY, encoding="utf-8")
    alias = (
        key_file.parent.with_name("alias")
        if directory
        else key_file.with_name("alias.key")
    )
    try:
        alias.symlink_to(
            key_file.parent if directory else key_file,
            target_is_directory=directory,
        )
    except OSError:
        if os.name != "nt":
            raise
        pytest.skip("creating symbolic links needs a Windows privilege")
    with pytest.raises(AppError, match="links or reparse points"):
        read_api_key(str(alias / key_file.name if directory else alias))


@pytest.mark.skipif(os.name != "nt", reason="Windows drive classification")
@pytest.mark.parametrize(
    "value", [r"Z:\secrets\api.key", r"\\share.example.invalid\secrets\api.key"]
)
def test_windows_network_paths_are_refused(value, monkeypatch):
    monkeypatch.setattr(ctypes.windll.kernel32, "GetDriveTypeW", lambda root: 4)
    with pytest.raises(AppError, match="fixed local drive"):
        read_api_key(value)


@pytest.mark.parametrize(
    "base",
    [
        "https://@redmine.example.invalid",
        BASE + "?",
        BASE + "#",
        "https://redmine.example.invalid:65536/redmine",
        "https://redmine.example.invalid/red mine",
    ],
)
def test_ambiguous_base_url_stops_before_open(cli_check, key_file, base, capsys):
    assert cli_check(key_file, base=base) == 2
    assert "invalid base_url for api_key_file" in capsys.readouterr().err


def test_key_unencodable_as_header_has_safe_error(cli_check, key_file, capsys):
    key_file.write_text(KEY + "界", encoding="utf-8")
    assert cli_check(key_file) == 2
    assert (
        capsys.readouterr().err
        == "ERROR: API key cannot be encoded as an HTTP header\n"
    )


def test_request_error_and_response_body_do_not_leak_key(
    cli_check, key_file, monkeypatch, capsys, caplog
):
    key_file.write_text(KEY, encoding="utf-8")

    def send(session, request, **kwargs):
        assert request.headers["X-Redmine-API-Key"] == KEY
        assert KEY not in repr(request)
        assert KEY not in repr(request.headers)
        return FakeResponse(status=401, payload={"api_key": KEY})

    monkeypatch.setattr(requests.Session, "send", send)
    assert cli_check(key_file) == 2
    assert capsys.readouterr().err == "ERROR: authentication failed (HTTP 401)\n"
    assert KEY not in caplog.text

    def request_error(session, request, **kwargs):
        raise requests.RequestException(f"sensitive header: {request.headers}")

    monkeypatch.setattr(requests.Session, "send", request_error)
    assert cli_check(key_file) == 2
    assert capsys.readouterr().err == "ERROR: request failed: RequestException\n"
    assert KEY not in caplog.text


def test_all_commands_use_file_key_without_persisting_it(
    cli_check, key_file, tmp_path, monkeypatch, capsys, caplog
):
    key_file.write_bytes(codecs.BOM_UTF8 + KEY.encode() + b"\r\n")
    project = {"id": 10, "identifier": "sample-project", "name": "Example"}
    items = [dict(issue(1), api_key=KEY)]
    responses = {
        BASE + "/users/current.json": FakeResponse(
            payload={"user": {"id": 7, "api_key": KEY}}
        ),
        BASE + "/projects/10.json": FakeResponse(payload={"project": project}),
        BASE + "/issues.json": page(items, 1),
    }
    calls = []

    def send(session, request, **kwargs):
        assert request.method == "GET"
        assert request.headers["X-Redmine-API-Key"] == KEY
        assert kwargs["verify"] is True
        assert kwargs["allow_redirects"] is False
        assert KEY not in request.url
        assert "REDMINE_API_KEY" not in os.environ
        path = request.url.split("?", 1)[0]
        calls.append(path)
        return responses[path]

    output = tmp_path / "exports"
    state = tmp_path / "state.db"
    identity = [BASE + "/users/current.json", BASE + "/projects/10.json"]
    monkeypatch.setattr(requests.Session, "send", send)
    for args, expected_calls in [
        (("check",), identity[:1]),
        (("resolve-project", "--project", "10"), identity[1:]),
        (
            ("export", "--project", "10", "--output-dir", str(output)),
            [BASE + "/issues.json"],
        ),
        *[
            (
                ("detect", action, "--project", "10", "--state-db", str(state)),
                identity if action == "status" else [*identity, BASE + "/issues.json"],
            )
            for action in ("init", "scan", "status")
        ],
    ]:
        calls.clear()
        assert cli_check(key_file, args=args) == 0
        assert calls == expected_calls
        captured = capsys.readouterr()
        assert captured.err == ""
        assert KEY not in captured.out
        assert str(key_file) not in captured.out

    outputs = [*output.glob("run-*/issues.*"), state]
    assert {path.suffix for path in outputs} == {".csv", ".json", ".db"}
    assert all(KEY.encode() not in path.read_bytes() for path in outputs)
    assert KEY not in caplog.text
