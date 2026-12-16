import base64
from datetime import UTC, datetime
from email import message_from_bytes
from threading import Event
from unittest.mock import MagicMock

import pytest

from database.store import Database
from integrations import accounts, oauth
from tools.registry import Denied, Registry, ToolError


@pytest.fixture
def service(tmp_path, monkeypatch):
    db = Database(tmp_path / "accounts.sqlite")
    db.open()
    keys = {}

    def vault(grant, create=False):
        if create:
            keys[grant] = b"test-key"
        return keys[grant]

    monkeypatch.setattr(oauth, "_vault_key", vault)
    monkeypatch.setattr(oauth, "_forget_key", keys.pop)
    # Simulate encrypted opaque blobs. Each mocked vault instance belongs to this test.
    blobs = {}

    def seal(value, key):
        ident = str(len(blobs)).encode()
        blobs[ident] = (value, key)
        return ident

    monkeypatch.setattr(oauth, "_seal", seal)
    monkeypatch.setattr(oauth, "_unseal", lambda blob, key: blobs[blob][0])
    monkeypatch.setattr(
        oauth,
        "authorize",
        lambda cap, run: {"access": "test-access", "refresh": None, "expires": None},
    )
    approve = MagicMock(return_value=True)
    registry = Registry(db, accounts.catalog(db), approve, lambda: None)
    remote = MagicMock()
    monkeypatch.setattr(accounts, "request", remote)
    try:
        yield lambda name, **p: registry.dispatch(name, p, Event()), approve, remote
    finally:
        db.close()


@pytest.mark.parametrize(
    "name,input_data,expected",
    [
        ("repositories", {}, "/user/repos"),
        ("repository", {"owner": "Acme", "repo": "Widgets"}, "/repos/Acme/Widgets"),
        (
            "issues",
            {"owner": "Acme", "repo": "Widgets", "number": 4},
            "/repos/Acme/Widgets/issues/4",
        ),
        ("pulls", {"owner": "Acme", "repo": "Widgets"}, "/repos/Acme/Widgets/pulls"),
        ("commits", {"owner": "Acme", "repo": "Widgets"}, "/repos/Acme/Widgets/commits"),
        ("branches", {"owner": "Acme", "repo": "Widgets"}, "/repos/Acme/Widgets/branches"),
    ],
)
def test_github_fixed_read_endpoints(service, name, input_data, expected):
    call, approval, remote = service
    call("accounts.connect", capability="github")
    remote.return_value = (200, {"number": 4} if name == "issues" else [])
    call("github." + name, **input_data)
    assert remote.call_args.args[:2] == ("GET", accounts.GITHUB + expected)
    assert remote.call_args.kwargs["headers"]["Authorization"] == "Bearer test-access"
    assert not remote.call_args.kwargs["mutation"]
    assert "test-access" not in repr(approval.call_args)


def test_expired_connection_is_invalidated_and_offline_disconnect(service):
    call, _, remote = service
    with pytest.raises(ToolError, match="Connect"):
        call("email.list")
    assert not remote.called
    call("accounts.connect", capability="email.read")
    remote.return_value = (401, {"error": "expired"})
    with pytest.raises(ToolError, match="revoked"):
        call("email.metadata", id="ab12")
    assert call("accounts.status")["email.read"] is None
    call("accounts.connect", capability="email.read")
    call("accounts.disconnect", capability="email.read")
    with pytest.raises(ToolError):
        call("email.list")
    assert remote.call_count == 1


def test_mail_requires_separate_send_grant_and_exact_approval(service):
    call, approve, remote = service
    mail = dict(to="recipient@example.org", subject="Review", body="Reviewed body")
    call("accounts.connect", capability="email.read")
    with pytest.raises(ToolError, match="email.send"):
        call("email.send", **mail)
    call("accounts.connect", capability="email.send")
    approve.return_value = False
    with pytest.raises(Denied):
        call("email.send", **mail)
    remote.assert_not_called()
    assert approve.call_args.args[1]["input"] == mail
    approve.return_value = True
    remote.return_value = (200, {"id": "abc"})
    assert call("email.send", **mail) == {"id": "abc"}
    encoded = remote.call_args.kwargs["json"]["raw"]
    msg = message_from_bytes(base64.urlsafe_b64decode(encoded))
    assert msg["To"] == mail["to"] and msg["Subject"] == mail["subject"]
    assert msg.get_payload().strip() == mail["body"]
    assert remote.call_args.kwargs["mutation"]
    remote.return_value = (200, {})
    with pytest.raises(ToolError, match="uncertain"):
        call("email.send", **mail)
    assert remote.call_count == 2


def test_calendar_validation_and_write_review(service):
    call, approve, remote = service
    call("accounts.connect", capability="calendar.write")
    data = dict(title="Review", start="2027-01-02T01:00:00Z", end="2027-01-02T02:00:00Z")
    approve.reset_mock()
    with pytest.raises(ToolError):
        call("calendar.create", **(data | {"start": data["end"]}))
    approve.assert_not_called()
    remote.return_value = (200, {"id": "event", "status": "confirmed"})
    assert call("calendar.create", **data)["id"] == "event"
    assert approve.call_args.args[1]["input"] == data
    assert remote.call_args.kwargs["params"] == {"sendUpdates": "none"}


def test_refresh_replaces_expired_token(service, monkeypatch):
    call, _, remote = service
    monkeypatch.setattr(
        oauth, "authorize", lambda cap, run: {"access": "old", "refresh": "refresh", "expires": 0}
    )
    monkeypatch.setenv("JARVIS_GOOGLE_CLIENT_ID", "id")
    monkeypatch.setenv("JARVIS_GOOGLE_CLIENT_SECRET", "secret")
    exchange = MagicMock(
        return_value=(200, {"access_token": "new", "token_type": "bearer", "expires_in": 3600})
    )
    monkeypatch.setattr(oauth, "request", exchange)
    call("accounts.connect", capability="calendar.read")
    remote.return_value = (200, {"items": [], "nextPageToken": "next"})
    assert call("calendar.events")["next_page_token"] == "next"
    call("calendar.events", page_token="next")
    assert remote.call_args.kwargs["headers"]["Authorization"] == "Bearer new"
    exchange.assert_called_once()


def test_calendar_continuation_reuses_original_query(service, monkeypatch):
    call, _, remote = service
    call("accounts.connect", capability="calendar.read")
    clock = MagicMock(wraps=datetime)
    clock.now.return_value = datetime(2026, 12, 11, 15, tzinfo=UTC)
    monkeypatch.setattr(accounts, "datetime", clock)
    remote.side_effect = [
        (200, {"items": [{"id": "first"}], "nextPageToken": "second-page"}),
        (200, {"items": [{"id": "second"}]}),
    ]
    first = call("calendar.events", limit=5)
    original = remote.call_args.kwargs["params"]
    assert original["timeMin"] == "2026-12-11T15:00:00+00:00"
    assert original["maxResults"] == 5

    clock.now.return_value = datetime(2026, 12, 11, 16, tzinfo=UTC)
    second = call("calendar.events", page_token=first["next_page_token"])

    assert second["items"] == [{"id": "second"}]
    assert remote.call_args.kwargs["params"] == original | {"pageToken": "second-page"}
    with pytest.raises(ToolError, match="Start a new calendar listing"):
        call("calendar.events", page_token="unknown-page")
    assert remote.call_count == 2


def test_changed_grant_during_send_review_never_dispatches(service):
    call, approve, remote = service
    call("accounts.connect", capability="email.send")

    def review(tool, preview, run):
        if tool.name == "email.send":
            call("accounts.disconnect", capability="email.send")
            call("accounts.connect", capability="email.send")
        return True

    approve.side_effect = review
    with pytest.raises(ToolError, match="changed"):
        call("email.send", to="person@example.org", subject="Hi", body="Test")
    remote.assert_not_called()


def test_oauth_rejects_expanded_scopes():
    with pytest.raises(ToolError, match="scopes"):
        oauth._parse_token(
            200, {"access_token": "test", "token_type": "bearer", "scope": "repo"}, "github"
        )
