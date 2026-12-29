"""Google OAuth 2.0 (RFC 8252 loopback + PKCE) and Google Drive sync using stdlib only.

Note: Always opens the user's system default browser for login (never an embedded webview).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
USERINFO_ENDPOINT = "https://openidconnect.googleapis.com/v1/userinfo"
DRIVE_FILES_ENDPOINT = "https://www.googleapis.com/drive/v3/files"
DRIVE_UPLOAD_ENDPOINT = "https://www.googleapis.com/upload/drive/v3/files"

BACKUP_FILENAME = "2fas-desktop-vault.2fas"

SCOPE_MODES = {
    "appdata": "https://www.googleapis.com/auth/drive.appdata",
    "file": "https://www.googleapis.com/auth/drive.file",
}


def get_default_sync_path() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "2fas-desktop" / "google_sync.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "2fas-desktop" / "google_sync.json"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "2fas-desktop" / "google_sync.json"


def generate_pkce_pair() -> tuple[str, str]:
    """Generate RFC 7636 PKCE (code_verifier, code_challenge S256)."""
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_auth_url(
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    scope_mode: str = "appdata",
) -> str:
    """Build Google OAuth 2.0 authorization URL with PKCE and offline access."""
    drive_scope = SCOPE_MODES.get(scope_mode, SCOPE_MODES["appdata"])
    scopes = f"openid email {drive_scope}"
    params = {
        "client_id": client_id.strip(),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": scopes,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "consent select_account",
    }
    return f"{AUTH_ENDPOINT}?{urllib.parse.urlencode(params)}"


def _http_json(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    timeout: int = 20,
) -> tuple[int, dict[str, Any]]:
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            err_json = json.loads(body)
            msg = (
                err_json.get("error_description")
                or (err_json.get("error", {}).get("message") if isinstance(err_json.get("error"), dict) else err_json.get("error"))
                or body
            )
        except json.JSONDecodeError:
            msg = body or str(exc)
        raise RuntimeError(f"Google API ({exc.code}): {msg}") from exc


def _build_multipart_related(metadata: dict[str, Any], payload_bytes: bytes, boundary: str) -> bytes:
    meta_bytes = json.dumps(metadata).encode("utf-8")
    parts = [
        f"--{boundary}\r\n".encode("ascii"),
        b"Content-Type: application/json; charset=UTF-8\r\n\r\n",
        meta_bytes,
        b"\r\n",
        f"--{boundary}\r\n".encode("ascii"),
        b"Content-Type: application/json; charset=UTF-8\r\n\r\n",
        payload_bytes,
        b"\r\n",
        f"--{boundary}--\r\n".encode("ascii"),
    ]
    return b"".join(parts)


class GoogleDriveSync:
    """Manages Google OAuth 2.0 system-browser login and Drive backup sync."""

    def __init__(self, config_path: Path | None = None) -> None:
        self.path = Path(config_path) if config_path else get_default_sync_path()
        self.data: dict[str, Any] = {
            "clientId": "",
            "clientSecret": "",
            "scopeMode": "appdata",
            "email": "",
            "accessToken": "",
            "refreshToken": "",
            "expiresAt": 0,
            "lastSyncAt": 0,
            "lastFileId": "",
            "lastModifiedTime": "",
        }
        self._login_lock = threading.Lock()
        self._login_status: dict[str, Any] = {
            "inProgress": False,
            "error": "",
            "completedAt": 0,
        }
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self.data.update(loaded)
        except (OSError, json.JSONDecodeError):
            pass

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        content = json.dumps(self.data, indent=2, ensure_ascii=False)
        fd, tmp_name = tempfile.mkstemp(prefix=".gsync-", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
            if os.name != "nt":
                try:
                    os.chmod(tmp_name, 0o600)
                except OSError:
                    pass
            os.replace(tmp_name, self.path)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass

    def public_status(self) -> dict[str, Any]:
        """Return safe status without exposing raw access/refresh tokens to the UI."""
        connected = bool(self.data.get("refreshToken") or self.data.get("accessToken"))
        return {
            "connected": connected,
            "email": self.data.get("email", ""),
            "clientId": self.data.get("clientId", ""),
            "hasClientSecret": bool(self.data.get("clientSecret")),
            "scopeMode": self.data.get("scopeMode", "appdata"),
            "lastSyncAt": self.data.get("lastSyncAt", 0),
            "lastFileId": self.data.get("lastFileId", ""),
            "lastModifiedTime": self.data.get("lastModifiedTime", ""),
            "loginInProgress": self._login_status.get("inProgress", False),
            "loginError": self._login_status.get("error", ""),
            "configPath": str(self.path),
        }

    def configure(self, client_id: str, client_secret: str = "", scope_mode: str = "appdata") -> dict[str, Any]:
        clean_id = (client_id or "").strip()
        if not clean_id:
            raise ValueError("El Client ID de Google OAuth no puede estar vacío")
        if scope_mode not in SCOPE_MODES:
            scope_mode = "appdata"
        self.data["clientId"] = clean_id
        if client_secret != "":
            self.data["clientSecret"] = client_secret.strip()
        self.data["scopeMode"] = scope_mode
        self.save()
        return self.public_status()

    def logout(self) -> dict[str, Any]:
        self.data["accessToken"] = ""
        self.data["refreshToken"] = ""
        self.data["expiresAt"] = 0
        self.data["email"] = ""
        self.data["lastFileId"] = ""
        self.data["lastModifiedTime"] = ""
        self._login_status = {"inProgress": False, "error": "", "completedAt": 0}
        self.save()
        return self.public_status()

    def start_browser_login(self, open_browser: bool = True, timeout_seconds: int = 180) -> dict[str, Any]:
        """Start RFC 8252 loopback OAuth flow in the system default browser."""
        client_id = (self.data.get("clientId") or "").strip()
        if not client_id:
            raise ValueError("Configura primero tu Google OAuth Client ID")

        if self._login_status.get("inProgress"):
            return {"started": True, "message": "Ya hay un inicio de sesión en curso en tu navegador."}

        scope_mode = self.data.get("scopeMode", "appdata")
        client_secret = self.data.get("clientSecret", "")
        state = secrets.token_urlsafe(24)
        verifier, challenge = generate_pkce_pair()

        result_holder: dict[str, Any] = {}

        class CallbackHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                pass

            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path != "/oauth/callback":
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return

                qs = urllib.parse.parse_qs(parsed.query)
                error = qs.get("error", [""])[0]
                recv_state = qs.get("state", [""])[0]
                code = qs.get("code", [""])[0]

                if error:
                    result_holder["error"] = f"Google devolvió un error: {error}"
                    html = (
                        "<!doctype html><html lang='es'><head><meta charset='utf-8'><title>2FAS Desktop</title></head>"
                        "<body style='font-family:sans-serif;text-align:center;padding:60px;background:#0E1015;color:#F2F4F8'>"
                        "<h2 style='color:#ED1C24'>No se pudo iniciar sesión</h2>"
                        f"<p>{error}</p><p>Puedes cerrar esta pestaña.</p></body></html>"
                    )
                    status = HTTPStatus.BAD_REQUEST
                elif not recv_state or not secrets.compare_digest(recv_state, state):
                    result_holder["error"] = "El parámetro state no coincide (posible CSRF)."
                    html = (
                        "<!doctype html><html lang='es'><head><meta charset='utf-8'><title>2FAS Desktop</title></head>"
                        "<body style='font-family:sans-serif;text-align:center;padding:60px;background:#0E1015;color:#F2F4F8'>"
                        "<h2 style='color:#ED1C24'>Error de validación</h2>"
                        "<p>Puedes cerrar esta pestaña e intentar de nuevo.</p></body></html>"
                    )
                    status = HTTPStatus.BAD_REQUEST
                elif not code:
                    result_holder["error"] = "No se recibió el código de autorización."
                    html = (
                        "<!doctype html><html lang='es'><head><meta charset='utf-8'><title>2FAS Desktop</title></head>"
                        "<body style='font-family:sans-serif;text-align:center;padding:60px;background:#0E1015;color:#F2F4F8'>"
                        "<h2 style='color:#ED1C24'>Falta el código</h2>"
                        "<p>Puedes cerrar esta pestaña.</p></body></html>"
                    )
                    status = HTTPStatus.BAD_REQUEST
                else:
                    result_holder["code"] = code
                    html = (
                        "<!doctype html><html lang='es'><head><meta charset='utf-8'><title>2FAS Desktop</title></head>"
                        "<body style='font-family:sans-serif;text-align:center;padding:60px;background:#0E1015;color:#F2F4F8'>"
                        "<h2 style='color:#10B981'>✓ Sesión iniciada en Google</h2>"
                        "<p>Ya puedes cerrar esta pestaña y volver a <strong>2FAS Desktop</strong>.</p></body></html>"
                    )
                    status = HTTPStatus.OK

                body = html.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        callback_server = HTTPServer(("127.0.0.1", 0), CallbackHandler)
        callback_server.timeout = 1.0
        cb_port = callback_server.server_address[1]
        redirect_uri = f"http://127.0.0.1:{cb_port}/oauth/callback"
        auth_url = build_auth_url(
            client_id=client_id,
            redirect_uri=redirect_uri,
            state=state,
            code_challenge=challenge,
            scope_mode=scope_mode,
        )

        self._login_status = {"inProgress": True, "error": "", "completedAt": 0}

        def worker() -> None:
            deadline = time.time() + timeout_seconds
            try:
                while time.time() < deadline and not result_holder:
                    callback_server.handle_request()
                if not result_holder:
                    raise RuntimeError("Tiempo de espera agotado esperando el inicio de sesión en el navegador.")
                if "error" in result_holder:
                    raise RuntimeError(result_holder["error"])
                code = result_holder["code"]
                tokens = self._exchange_code(
                    client_id=client_id,
                    client_secret=client_secret,
                    code=code,
                    redirect_uri=redirect_uri,
                    code_verifier=verifier,
                )
                self._store_tokens(tokens)
                self._fetch_userinfo()
                self._login_status = {"inProgress": False, "error": "", "completedAt": int(time.time())}
            except Exception as exc:
                self._login_status = {"inProgress": False, "error": str(exc), "completedAt": int(time.time())}
            finally:
                callback_server.server_close()

        threading.Thread(target=worker, daemon=True).start()

        if open_browser:
            webbrowser.open(auth_url, new=2)

        return {"started": True, "authUrl": auth_url, "redirectUri": redirect_uri}

    def _exchange_code(
        self,
        client_id: str,
        client_secret: str,
        code: str,
        redirect_uri: str,
        code_verifier: str,
    ) -> dict[str, Any]:
        payload = {
            "client_id": client_id,
            "code": code,
            "code_verifier": code_verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
        if client_secret:
            payload["client_secret"] = client_secret
        encoded = urllib.parse.urlencode(payload).encode("utf-8")
        _, data = _http_json(
            TOKEN_ENDPOINT,
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data=encoded,
        )
        return data

    def _store_tokens(self, tokens: dict[str, Any]) -> None:
        if tokens.get("access_token"):
            self.data["accessToken"] = tokens["access_token"]
        if tokens.get("refresh_token"):
            self.data["refreshToken"] = tokens["refresh_token"]
        expires_in = int(tokens.get("expires_in") or 3600)
        self.data["expiresAt"] = int(time.time()) + expires_in
        self.save()

    def _ensure_access_token(self) -> str:
        now = time.time()
        token = self.data.get("accessToken", "")
        expires_at = float(self.data.get("expiresAt") or 0)
        if token and expires_at - 60 > now:
            return token

        refresh_token = self.data.get("refreshToken", "")
        client_id = self.data.get("clientId", "")
        if not refresh_token or not client_id:
            raise RuntimeError("No has iniciado sesión con Google. Haz clic en 'Iniciar sesión con Google'.")

        payload = {
            "client_id": client_id,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
        if self.data.get("clientSecret"):
            payload["client_secret"] = self.data["clientSecret"]

        encoded = urllib.parse.urlencode(payload).encode("utf-8")
        _, data = _http_json(
            TOKEN_ENDPOINT,
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data=encoded,
        )
        self._store_tokens(data)
        return self.data["accessToken"]

    def _fetch_userinfo(self) -> None:
        try:
            token = self._ensure_access_token()
            _, info = _http_json(
                USERINFO_ENDPOINT,
                headers={"Authorization": f"Bearer {token}"},
            )
            if info.get("email"):
                self.data["email"] = info["email"]
                self.save()
        except Exception:
            pass

    def _find_remote_backup(self, token: str) -> dict[str, Any] | None:
        scope_mode = self.data.get("scopeMode", "appdata")
        spaces = "appDataFolder" if scope_mode == "appdata" else "drive"
        query = f"name = '{BACKUP_FILENAME}' and trashed = false"
        params = {
            "spaces": spaces,
            "q": query,
            "fields": "files(id, name, modifiedTime, size)",
            "orderBy": "modifiedTime desc",
            "pageSize": "5",
        }
        url = f"{DRIVE_FILES_ENDPOINT}?{urllib.parse.urlencode(params)}"
        _, data = _http_json(url, headers={"Authorization": f"Bearer {token}"})
        files = data.get("files") or []
        return files[0] if files else None

    def push_backup(self, export_dict: dict[str, Any]) -> dict[str, Any]:
        """Upload or update the .2fas backup file in Google Drive."""
        token = self._ensure_access_token()
        existing = self._find_remote_backup(token)
        payload_bytes = json.dumps(export_dict, indent=2, ensure_ascii=False).encode("utf-8")
        boundary = f"2fas_{secrets.token_hex(12)}"

        if existing:
            file_id = existing["id"]
            metadata = {"name": BACKUP_FILENAME, "mimeType": "application/json"}
            body = _build_multipart_related(metadata, payload_bytes, boundary)
            url = f"{DRIVE_UPLOAD_ENDPOINT}/{urllib.parse.quote(file_id)}?uploadType=multipart&fields=id,name,modifiedTime"
            _, res = _http_json(
                url,
                method="PATCH",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": f"multipart/related; boundary={boundary}",
                },
                data=body,
            )
        else:
            scope_mode = self.data.get("scopeMode", "appdata")
            metadata: dict[str, Any] = {"name": BACKUP_FILENAME, "mimeType": "application/json"}
            if scope_mode == "appdata":
                metadata["parents"] = ["appDataFolder"]
            body = _build_multipart_related(metadata, payload_bytes, boundary)
            url = f"{DRIVE_UPLOAD_ENDPOINT}?uploadType=multipart&fields=id,name,modifiedTime"
            _, res = _http_json(
                url,
                method="POST",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": f"multipart/related; boundary={boundary}",
                },
                data=body,
            )

        self.data["lastSyncAt"] = int(time.time())
        self.data["lastFileId"] = res.get("id", "")
        self.data["lastModifiedTime"] = res.get("modifiedTime", "")
        self.save()
        return {
            "ok": True,
            "fileId": res.get("id", ""),
            "modifiedTime": res.get("modifiedTime", ""),
            "lastSyncAt": self.data["lastSyncAt"],
        }

    def pull_backup(self) -> tuple[dict[str, Any], dict[str, Any]]:
        """Download the latest .2fas backup file from Google Drive."""
        token = self._ensure_access_token()
        remote = self._find_remote_backup(token)
        if not remote:
            raise RuntimeError(
                f"No se encontró '{BACKUP_FILENAME}' en tu Google Drive. Sube primero tu respaldo desde esta app."
            )
        file_id = remote["id"]
        url = f"{DRIVE_FILES_ENDPOINT}/{urllib.parse.quote(file_id)}?alt=media"
        _, payload = _http_json(url, headers={"Authorization": f"Bearer {token}"})

        self.data["lastSyncAt"] = int(time.time())
        self.data["lastFileId"] = file_id
        self.data["lastModifiedTime"] = remote.get("modifiedTime", "")
        self.save()
        return payload, {
            "fileId": file_id,
            "name": remote.get("name", BACKUP_FILENAME),
            "modifiedTime": remote.get("modifiedTime", ""),
            "lastSyncAt": self.data["lastSyncAt"],
        }
