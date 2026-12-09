import pytest
import requests
from conftest import FakeResponse, FakeSession

from redmine_readonly.client import RedmineClient
from redmine_readonly.errors import AppError


def test_check_returns_only_minimum_and_get_with_security_options(config):
    session = FakeSession(
        [
            FakeResponse(
                payload={"user": {"id": 3, "login": "alice", "mail": "secret@example"}}
            )
        ]
    )
    client = RedmineClient(config, "TOP-SECRET", session)
    assert client.current_user() == {"id": 3, "login": "alice"}
    method, url, options = session.calls[0]
    assert method == "GET"
    assert url == "https://redmine.example.invalid/redmine/users/current.json"
    assert options["allow_redirects"] is False
    assert options["verify"] is True
    assert options["timeout"] == (5.0, 30.0)
    assert session.headers["X-Redmine-API-Key"] == "TOP-SECRET"
    assert "TOP-SECRET" not in repr(session.headers)
    assert "TOP-SECRET" not in repr(client)


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (FakeResponse(401, {}), "authentication failed"),
        (FakeResponse(403, {}), "permission denied"),
        (FakeResponse(404, {}), "not found"),
        (FakeResponse(500, {"secret": "LEAK"}), "HTTP 500"),
        (FakeResponse(302, {}), "redirect response refused"),
        (FakeResponse(200, "<html>LEAK</html>", "text/html"), "non-JSON"),
        (FakeResponse(200, json_error=ValueError("SECRET RESPONSE")), "malformed JSON"),
        (requests.ConnectTimeout("URL WITH SECRET"), "timed out"),
    ],
)
def test_safe_distinct_errors(config, response, message):
    client = RedmineClient(config, "TOP-SECRET", FakeSession([response]))
    with pytest.raises(AppError, match=message) as caught:
        client.current_user()
    rendered = str(caught.value)
    assert "TOP-SECRET" not in rendered
    assert "LEAK" not in rendered
    assert "SECRET RESPONSE" not in rendered
    assert "URL WITH SECRET" not in rendered


def test_no_api_key_is_rejected(config):
    with pytest.raises(AppError, match="API key"):
        RedmineClient(config, "  ", FakeSession([]))


def test_invalid_ca_bundle_os_error_is_sanitized(config):
    secret_path = "/private/SECRET-CA-PATH/corporate.pem"
    ca_config = config.__class__(config.base_url, ca_bundle=secret_path)
    client = RedmineClient(
        ca_config,
        "TOP-SECRET",
        FakeSession(
            [
                OSError(
                    f"Could not find a suitable TLS CA certificate bundle: {secret_path}"
                )
            ]
        ),
    )

    with pytest.raises(AppError, match="CA bundle could not be accessed") as caught:
        client.current_user()

    rendered = str(caught.value)
    assert secret_path not in rendered
    assert "TOP-SECRET" not in rendered


@pytest.mark.parametrize("reference", ["sample-project", "42"])
def test_project_resolution_is_minimal_encoded_get(config, reference):
    session = FakeSession(
        [
            FakeResponse(
                payload={
                    "project": {
                        "id": 42,
                        "identifier": "sample-project",
                        "name": "Example Project",
                        "description": "discard this",
                    }
                }
            )
        ]
    )
    client = RedmineClient(config, "TEST-ONLY-KEY", session)

    assert client.project(reference) == {
        "id": 42,
        "identifier": "sample-project",
        "name": "Example Project",
    }
    method, url, _ = session.calls[0]
    assert method == "GET"
    assert url.endswith(f"/projects/{reference}.json")


def test_project_resolution_404_is_safe(config):
    client = RedmineClient(config, "TOP-SECRET", FakeSession([FakeResponse(404, {})]))
    with pytest.raises(AppError, match="not found") as caught:
        client.project("missing-project")
    assert "TOP-SECRET" not in str(caught.value)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"project": []},
        {"project": {"id": "42", "identifier": "p", "name": "Project"}},
        {"project": {"id": 42, "identifier": None, "name": "Project"}},
    ],
)
def test_project_resolution_rejects_malformed_structure(config, payload):
    client = RedmineClient(
        config, "TEST-ONLY-KEY", FakeSession([FakeResponse(payload=payload)])
    )
    with pytest.raises(AppError, match="unexpected structure"):
        client.project("sample-project")


@pytest.mark.parametrize(
    "reference", ["../issues", "project/name", "project?x=1", "Project Name", ""]
)
def test_project_resolution_rejects_path_injection_before_request(config, reference):
    session = FakeSession([])
    client = RedmineClient(config, "TEST-ONLY-KEY", session)
    with pytest.raises(AppError, match="project"):
        client.project(reference)
    assert session.calls == []
