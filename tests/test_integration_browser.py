from threading import Event
from unittest.mock import MagicMock

import pytest

from database.store import Database
from integrations import browser
from tools.registry import Denied, Registry, ToolError


@pytest.fixture
def integration(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_BROWSER_HOSTS", "example.org")
    approve = MagicMock(return_value=True)
    db = Database(tmp_path / "audit.sqlite3")
    db.open()
    try:
        yield Registry(db, browser.catalog(), approve, lambda: None), approve
    finally:
        db.close()


def test_browser_read_follow_and_summarize(integration, monkeypatch):
    registry, approve = integration
    page = "<h1>Notes</h1><p>The weekly review covered the latest release and next steps.</p>"
    page += '<script>hidden</script><a href="/next">Next</a><a href="https://other.com">Other</a>'
    read = MagicMock(return_value=("text/html", page))
    launch = MagicMock(return_value={"opened": True})
    monkeypatch.setattr(browser, "retrieve", read)
    monkeypatch.setattr(browser, "launch", launch)
    args = {"url": "https://example.org/"}
    approve.return_value = False
    with pytest.raises(Denied):
        registry.dispatch("browser.read", args, Event())
    read.assert_not_called()
    approve.return_value = True
    result = registry.dispatch("browser.read", args, Event())
    assert "weekly review" in result["text"] and "hidden" not in result["text"]
    assert result["links"] == [{"number": 1, "url": "https://example.org/next"}]
    follow = {"page_id": result["page_id"], "number": 1}
    registry.dispatch("browser.follow", follow, Event())
    launch.assert_called_once_with("https://example.org/next")
    assert approve.call_args.args[1]["open_link"] == "https://example.org/next"
    assert "weekly review" in registry.dispatch("browser.summarize", args, Event())["summary"]
    with pytest.raises(ToolError, match="numbered link"):
        registry.dispatch("browser.follow", follow, Event())


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org",
        "file:///c:/note",
        "https://example.org@other.com",
        "https://example.org:8443",
        "https://elsewhere.org",
    ],
)
def test_browser_rejects_unapproved_destinations(integration, url):
    reg, approve = integration
    with pytest.raises(ToolError):
        reg.dispatch("browser.open", {"url": url}, Event())
    approve.assert_not_called()


def test_search_requires_review_of_query(integration, monkeypatch):
    registry, approve = integration
    launch = MagicMock()
    monkeypatch.setattr(browser, "launch", launch)
    registry.dispatch("browser.search", {"query": "local documents & notes"}, Event())
    assert approve.call_args.args[1]["query"] == "local documents & notes"
    launch.assert_called_once_with("https://duckduckgo.com/?q=local+documents+%26+notes")
