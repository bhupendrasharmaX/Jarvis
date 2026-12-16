"""Reviewable browser navigation and bounded, cookie-free document retrieval."""

import http.client
import ipaddress
import os
import re
import socket
import ssl
import subprocess
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit
from uuid import uuid4

from pydantic import Field

from tools.registry import Action, Arguments, Permission, Tool, ToolError

DEFAULT_HOSTS = "github.com,docs.github.com,docs.python.org,python.org,www.python.org"
MAX_BYTES = 512 * 1024


class Location(Arguments):
    url: str = Field(min_length=1, max_length=2048)


class Search(Arguments):
    query: str = Field(min_length=1, max_length=400)


class Link(Arguments):
    page_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    number: int = Field(ge=1, le=32)


def approved_url(url):
    hosts = {h.strip().lower() for h in os.getenv("JARVIS_BROWSER_HOSTS", DEFAULT_HOSTS).split(",")}
    try:
        parts = urlsplit(url)
        if (
            len(url) <= 2048
            and url.isascii()
            and not re.search(r"[\x00-\x20\x7f\\]", url)
            and parts.scheme == "https"
            and parts.netloc.lower() == parts.hostname
            and parts.hostname in hosts
            and re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*", parts.hostname or "")
        ):
            return urlunsplit(("https", parts.hostname, parts.path or "/", parts.query, ""))
    except ValueError:
        pass
    raise ToolError("Choose a valid HTTPS URL on a configured browser host.")


class PublicConnection(http.client.HTTPSConnection):
    def connect(self):
        # Resolve once and connect to the validated address; TLS still authenticates the host.
        addresses = socket.getaddrinfo(self.host, 443, type=socket.SOCK_STREAM)
        if not addresses or any(
            not ipaddress.ip_address(addr[4][0]).is_global
            or ipaddress.ip_address(addr[4][0]).is_multicast
            for addr in addresses
        ):
            raise ToolError("The page host must resolve to a public address.")
        raw = socket.create_connection((addresses[0][4][0], 443), timeout=self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.text = []
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "template", "noscript", "form", "head"}:
            self.skip += 1
        if not self.skip and tag == "a" and len(self.hrefs) < 256:
            href = dict(attrs).get("href")
            if href:
                self.hrefs.append(href)

    def handle_endtag(self, tag):
        if tag in {"script", "style", "template", "noscript", "form", "head"} and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.text.append(data)


def retrieve(url, run):
    address = urlsplit(url)
    conn = PublicConnection(address.hostname, timeout=8, context=ssl.create_default_context())
    try:
        run.check()
        conn.request(
            "GET",
            urlunsplit(("", "", address.path, address.query, "")),
            headers={"Accept": "text/html, text/plain", "Accept-Encoding": "identity"},
        )
        with conn.getresponse() as res:
            content_type = res.headers.get_content_type()
            if (
                res.status != 200
                or content_type not in {"text/html", "text/plain"}
                or res.headers.get("Content-Encoding", "identity").lower() != "identity"
            ):
                raise ToolError(
                    "The server must return an uncompressed text or HTML page directly."
                )
            body = bytearray()
            while len(body) <= MAX_BYTES:
                run.check()
                chunk = res.read1(min(32768, MAX_BYTES + 1 - len(body)))
                if not chunk:
                    return content_type, body.decode(
                        res.headers.get_content_charset() or "utf-8", errors="replace"
                    )
                body.extend(chunk)
            raise ToolError("The page exceeds the 512 KiB retrieval limit.")
    except (OSError, http.client.HTTPException, LookupError, UnicodeError):
        raise ToolError("Page retrieval failed. Check the URL and connection.") from None
    finally:
        conn.close()


def launch(url):
    from win32com.shell import shell, shellcon

    for folder in (shellcon.CSIDL_PROGRAM_FILESX86, shellcon.CSIDL_PROGRAM_FILES):
        base = Path(shell.SHGetFolderPath(0, folder, 0, 0))
        edge = base / "Microsoft/Edge/Application/msedge.exe"
        if edge.is_file():
            break
    else:
        raise ToolError("Install Microsoft Edge to open an isolated browser window.")
    profile = tempfile.TemporaryDirectory(prefix="jarvis-browser-", ignore_cleanup_errors=True)
    try:
        process = subprocess.Popen(
            [
                str(edge),
                "--inprivate",
                "--no-first-run",
                "--disable-sync",
                "--disable-extensions",
                f"--user-data-dir={profile.name}",
                "--new-window",
                url,
            ],
            cwd=edge.parent,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        profile.cleanup()
        raise ToolError("Unable to start the isolated browser.") from None

    def cleanup():
        try:
            process.wait()
        finally:
            profile.cleanup()

    Thread(target=cleanup, name="jarvis-browser-cleanup", daemon=True).start()
    return {"opened": url}


def catalog():
    lock = Lock()
    latest = {}

    def page(params, run, stack, *, summary=False):
        url = approved_url(params.url)

        def read():
            mime, body = retrieve(approved_url(url), run)
            parsed = Page()
            if mime == "text/html":
                parsed.feed(body)
                parsed.close()
                body = " ".join(parsed.text)
            text = " ".join(body.split())
            links = []
            for href in parsed.hrefs:
                try:
                    target = approved_url(urljoin(url, href))
                except (ToolError, ValueError):
                    continue
                if target not in links:
                    links.append(target)
                if len(links) == 32:
                    break
            identifier = uuid4().hex
            with lock:
                latest.clear()
                latest[identifier] = links
            result = {
                "url": url,
                "page_id": identifier,
                "links": [{"number": i, "url": s} for i, s in enumerate(links, 1)],
            }
            if summary:
                sentences = re.split(r"(?<=[.!?])\s+", text)
                result["summary"] = " ".join([s for s in sentences if len(s) >= 35][:4])[:1200]
                result["summary"] = result["summary"] or text[:300]
            else:
                result.update(text=text[:16000], truncated=len(text) > 16000)
            return result

        return Action({"url": url, "action": "Retrieve page"}, read)

    def follow(params, run, stack):
        with lock:
            links = latest.get(params.page_id, [])
            if params.number > len(links):
                raise ToolError("Choose a numbered link from the most recently retrieved page.")
            url = approved_url(links[params.number - 1])
        return Action({"open_link": url}, lambda: launch(approved_url(url)))

    def open_page(params, run, stack):
        url = approved_url(params.url)
        return Action({"open": url}, lambda: launch(approved_url(url)))

    def search(params, run, stack):
        url = "https://duckduckgo.com/?" + urlencode({"q": params.query})
        return Action({"destination": "DuckDuckGo", "query": params.query}, lambda: launch(url))

    ask = Permission.APPROVAL
    return (
        Tool(
            "browser.open",
            "Open a reviewed HTTPS address in an isolated Edge window.",
            Location,
            ask,
            open_page,
        ),
        Tool("browser.search", "Open a web search for this exact query.", Search, ask, search),
        Tool("browser.read", "Retrieve page text and numbered links.", Location, ask, page),
        Tool(
            "browser.summarize",
            "Retrieve a page and extract a short local summary.",
            Location,
            ask,
            lambda p, r, s: page(p, r, s, summary=True),
        ),
        Tool(
            "browser.follow", "Open a selected link from the most recent page.", Link, ask, follow
        ),
    )
