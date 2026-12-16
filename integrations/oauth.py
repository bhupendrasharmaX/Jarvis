"""Desktop OAuth grants, isolated per capability and Windows profile."""

import base64
import hashlib
import json
import os
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from time import monotonic, time
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import httpx
from sqlalchemy import text

from tools.registry import ToolError

GOOGLE_SCOPE = "https://www.googleapis.com/auth/"
SCOPES = {
    "github": "",
    "calendar.read": GOOGLE_SCOPE + "calendar.events.owned.readonly",
    "calendar.write": GOOGLE_SCOPE + "calendar.events.owned",
    "email.read": GOOGLE_SCOPE + "gmail.metadata",
    "email.send": GOOGLE_SCOPE + "gmail.send",
}


def request(method, url, run, *, mutation=False, **kwargs):
    """Return bounded JSON and HTTP status; suppress remote error bodies in diagnostics."""
    run.check()
    uncertain = "Delivery uncertain. Inspect the remote service before retrying."
    try:
        with httpx.Client(trust_env=False, follow_redirects=False) as client:
            with client.stream(
                method, url, timeout=max(0.1, min(15, run.deadline - monotonic())), **kwargs
            ) as response:
                data = bytearray()
                for chunk in response.iter_bytes(65536):
                    if not mutation:
                        run.check()
                    if len(data) + len(chunk) > 2_000_000:
                        raise ToolError(uncertain if mutation else "Response too large.")
                    data.extend(chunk)
                try:
                    payload = json.loads(data)
                except (ValueError, UnicodeError):
                    payload = None
                if mutation and (response.status_code >= 500 or response.status_code == 408):
                    raise ToolError(uncertain)
                return response.status_code, payload
    except httpx.HTTPError:
        raise ToolError(
            uncertain if mutation else "Service unavailable. Check connection."
        ) from None


def _vault_key(grant, *, create=False):
    import win32cred

    target = f"JARVIS/integrations/{grant}"
    if create:
        key = secrets.token_bytes(32)
        win32cred.CredWrite(
            {
                "Type": win32cred.CRED_TYPE_GENERIC,
                "TargetName": target,
                "CredentialBlob": key,
                "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
                "UserName": "JARVIS",
            },
            0,
        )
        return key
    try:
        return win32cred.CredRead(target, win32cred.CRED_TYPE_GENERIC, 0)["CredentialBlob"]
    except Exception:
        raise ToolError("Credential Manager grant missing. Reconnect this capability.") from None


def _forget_key(grant):
    import pywintypes
    import win32cred

    try:
        win32cred.CredDelete(f"JARVIS/integrations/{grant}", win32cred.CRED_TYPE_GENERIC, 0)
    except pywintypes.error as exc:
        if exc.winerror != 1168:
            raise ToolError("Grant disconnected. Credential Manager key cleanup failed.") from None


def _seal(value, key):
    import win32crypt

    return win32crypt.CryptProtectData(
        json.dumps(value).encode(), "JARVIS OAuth", key, None, None, 1
    )


def _unseal(value, key):
    import win32crypt

    try:
        return json.loads(win32crypt.CryptUnprotectData(value, key, None, None, 1)[1])
    except Exception:
        raise ToolError("Credential unavailable in this Windows account. Reconnect.") from None


def _client(capability):
    prefix = "JARVIS_GITHUB_" if capability == "github" else "JARVIS_GOOGLE_"
    client_id = os.environ.get(prefix + "CLIENT_ID")
    secret = os.environ.get(prefix + "CLIENT_SECRET")
    if not client_id or not secret:
        raise ToolError(f"Configure {prefix}CLIENT_ID and {prefix}CLIENT_SECRET before connecting.")
    return {"client_id": client_id, "client_secret": secret}


def _token_endpoint(capability):
    if capability == "github":
        return "https://github.com/login/oauth/access_token"
    return "https://oauth2.googleapis.com/token"


def authorize(capability, run):
    credentials = _client(capability)
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    callback = {}

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            location = urlsplit(self.path)
            params = parse_qs(location.query)
            valid = (
                self.headers.get("Host") == authority
                and location.path == "/callback"
                and params.get("state") == [state]
                and (len(params.get("code", [])) == 1 or "error" in params)
            )
            if valid:
                callback.update(params)
            self.send_response(200 if valid else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(b"Return to JARVIS to view connection status.")

        def setup(self):
            self.request.settimeout(1)
            super().setup()

    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        authority = f"127.0.0.1:{server.server_port}"
        redirect = f"http://{authority}/callback"
        query = dict(
            client_id=credentials["client_id"],
            redirect_uri=redirect,
            state=state,
            code_challenge=challenge,
            code_challenge_method="S256",
            response_type="code",
        )
        if capability == "github":
            endpoint = "https://github.com/login/oauth/authorize"
            query["scope"] = ""
        else:
            endpoint = "https://accounts.google.com/o/oauth2/v2/auth"
            query.update(scope=SCOPES[capability], access_type="offline", prompt="consent")
        run.check()
        os.startfile(endpoint + "?" + urlencode(query))
        server.timeout = 0.25
        while not callback:
            run.check()
            server.handle_request()
    if "error" in callback:
        raise ToolError("Provider authorization declined.")
    status, token = request(
        "POST",
        _token_endpoint(capability),
        run,
        headers={"Accept": "application/json"},
        data={
            **credentials,
            "code": callback["code"][0],
            "redirect_uri": redirect,
            "code_verifier": verifier,
            "grant_type": "authorization_code",
        },
    )
    return _parse_token(status, token, capability)


def _parse_token(status, token, capability, previous=None):
    if (
        status != 200
        or not isinstance(token, dict)
        or not isinstance(token.get("access_token"), str)
    ):
        raise ToolError("Authorization expired or unavailable. Reconnect this capability.")
    scope = SCOPES[capability]
    granted = str(token.get("scope", scope)).replace(",", " ").split()
    if set(granted) != set(scope.split()):
        raise ToolError(
            "Granted scopes differ from the requested capability. Review authorization."
        )
    if str(token.get("token_type", "")).lower() != "bearer" or not token["access_token"]:
        raise ToolError("Provider returned invalid credentials.")
    return {
        "access": token["access_token"],
        "refresh": token.get("refresh_token") or previous,
        "expires": time() + int(token["expires_in"]) if "expires_in" in token else None,
    }


class Grants:
    def __init__(self, db):
        self.db = db
        with db.session() as s:
            s.execute(
                text("""CREATE TABLE IF NOT EXISTS integration_oauth (
                capability TEXT PRIMARY KEY, grant_id TEXT NOT NULL, encrypted BLOB NOT NULL)""")
            )

    def status(self):
        with self.db.session() as s:
            rows = dict(s.execute(text("SELECT capability,grant_id FROM integration_oauth")).all())
        return {cap: rows.get(cap) for cap in SCOPES}

    def connect(self, capability, expected, run):
        grant = uuid4().hex
        key = _vault_key(grant, create=True)
        try:
            token = authorize(capability, run)
            run.check()
            values = {"cap": capability, "id": grant, "blob": _seal(token, key), "old": expected}
            with self.db.session() as s:
                if expected:
                    changed = s.execute(
                        text("""UPDATE integration_oauth SET grant_id=:id,encrypted=:blob
                        WHERE capability=:cap AND grant_id=:old"""),
                        values,
                    )
                else:
                    changed = s.execute(
                        text("""INSERT OR IGNORE INTO integration_oauth
                        (capability,grant_id,encrypted) VALUES (:cap,:id,:blob)"""),
                        values,
                    )
                if changed.rowcount != 1:
                    raise ToolError("Connection changed during review. Try again.")
        except BaseException:
            _forget_key(grant)
            raise
        if expected:
            _forget_key(expected)
        return {"connected": capability, "grant_id": values["id"]}

    def disconnect(self, capability, grant):
        if not self.invalidate(capability, grant):
            raise ToolError("Connection changed or already disconnected.")
        return {"disconnected": capability}

    def invalidate(self, capability, grant):
        with self.db.session() as s:
            result = s.execute(
                text("""DELETE FROM integration_oauth
                WHERE capability=:cap AND grant_id=:id"""),
                {"cap": capability, "id": grant},
            )
            if result.rowcount != 1:
                return False
        _forget_key(grant)
        return True

    def access(self, capability, grant, run):
        with self.db.session() as s:
            raw = s.scalar(
                text("""SELECT encrypted FROM integration_oauth
                WHERE capability=:cap AND grant_id=:id"""),
                {"cap": capability, "id": grant},
            )
        if raw is None:
            raise ToolError("Connection changed or disconnected. Connect this capability.")
        key = _vault_key(grant)
        token = _unseal(raw, key)
        if token["expires"] is None or token["expires"] > time() + 30:
            return token["access"]
        if not token["refresh"]:
            self.invalidate(capability, grant)
            raise ToolError("Authorization expired. Reconnect this capability.")
        status, data = request(
            "POST",
            _token_endpoint(capability),
            run,
            headers={"Accept": "application/json"},
            data={
                **_client(capability),
                "grant_type": "refresh_token",
                "refresh_token": token["refresh"],
            },
        )
        if isinstance(data, dict) and data.get("error") in ("invalid_grant", "bad_refresh_token"):
            self.invalidate(capability, grant)
        fresh = _parse_token(status, data, capability, token["refresh"])
        with self.db.session() as s:
            changed = s.execute(
                text("""UPDATE integration_oauth SET encrypted=:blob
                WHERE capability=:cap AND grant_id=:id AND encrypted=:raw"""),
                {"cap": capability, "id": grant, "raw": raw, "blob": _seal(fresh, key)},
            )
            if changed.rowcount != 1:
                raise ToolError("Connection changed. Request the operation again.")
        return fresh["access"]
