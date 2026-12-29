#!/usr/bin/env python3
"""2FAS Desktop — Cross-platform 2FA authenticator for Linux and Windows.

Zero external dependencies: pure Python 3 stdlib backend + modern local web UI
launched in a standalone desktop window (Chromium / Chrome / Edge --app mode).
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from twofas_core.google_sync import GoogleDriveSync
from twofas_core.totp import parse_otpauth_uri
from twofas_core.vault import Vault

APP_VERSION = "1.0.1"
GITHUB_REPO = "cpm2608/twofas-suite"
GITHUB_RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"


def _parse_semver(tag: str) -> tuple[int, ...]:
    clean = (tag or "").strip().lstrip("vV")
    parts: list[int] = []
    for p in clean.split("."):
        num = ""
        for ch in p:
            if ch.isdigit():
                num += ch
            else:
                break
        parts.append(int(num) if num else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def check_github_update() -> dict[str, Any]:
    req = urllib.request.Request(
        GITHUB_RELEASES_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"2FAS-Suite-Desktop/{APP_VERSION}",
        },
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    latest_tag = str(data.get("tag_name") or "").strip()
    has_update = _parse_semver(latest_tag) > _parse_semver(APP_VERSION)
    assets = [
        {
            "name": a.get("name", ""),
            "url": a.get("browser_download_url", ""),
            "size": a.get("size", 0),
        }
        for a in (data.get("assets") or [])
    ]
    return {
        "currentVersion": APP_VERSION,
        "latestVersion": latest_tag.lstrip("vV") or APP_VERSION,
        "latestTag": latest_tag,
        "hasUpdate": has_update,
        "releaseUrl": data.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases",
        "assets": assets,
        "repo": GITHUB_REPO,
    }

APP_DIR = Path(__file__).resolve().parent
WEB_DIR = APP_DIR / "web"

CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)


def copy_to_system_clipboard(text: str) -> bool:
    """Copy text using native OS clipboard commands as a reliable fallback."""
    candidates: list[list[str]] = []
    if sys.platform == "win32":
        candidates.append(["clip"])
    elif sys.platform == "darwin":
        candidates.append(["pbcopy"])
    else:
        if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
            candidates.append(["wl-copy"])
        if shutil.which("xclip"):
            candidates.append(["xclip", "-selection", "clipboard"])
        if shutil.which("xsel"):
            candidates.append(["xsel", "--clipboard", "--input"])

    for cmd in candidates:
        try:
            proc = subprocess.run(
                cmd,
                input=text.encode("utf-8"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=False,
            )
            if proc.returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


class TwoFASRequestHandler(BaseHTTPRequestHandler):
    """HTTP request handler serving static UI assets and the authenticated JSON API."""

    vault: Vault
    google_sync: GoogleDriveSync
    session_token: str
    lock: threading.Lock

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep stdout clean in desktop mode
        pass

    def _send_security_headers(self) -> None:
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP_HEADER)

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, status: int, message: str) -> None:
        self._send_json(status, {"error": message})

    def _check_auth(self) -> bool:
        token = self.headers.get("X-Session-Token", "")
        if not token or not secrets.compare_digest(token, self.session_token):
            self._send_error_json(HTTPStatus.UNAUTHORIZED, "Token de sesión inválido")
            return False
        return True

    def _read_json_body(self) -> dict[str, Any]:
        length_str = self.headers.get("Content-Length", "0")
        try:
            length = int(length_str)
        except ValueError as exc:
            raise ValueError("Content-Length inválido") from exc
        if length <= 0:
            return {}
        if length > 20 * 1024 * 1024:
            raise ValueError("Archivo demasiado grande (máximo 20 MB)")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("El cuerpo JSON debe ser un objeto")
        return data

    def _serve_static(self, rel_path: str) -> None:
        if rel_path in ("", "/"):
            file_path = WEB_DIR / "index.html"
            if not file_path.exists():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            html = file_path.read_text(encoding="utf-8")
            html = html.replace("__SESSION_TOKEN__", self.session_token)
            body = html.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._send_security_headers()
            self.end_headers()
            self.wfile.write(body)
            return

        # Prevent path traversal
        clean = rel_path.lstrip("/")
        candidate = (WEB_DIR / clean).resolve()
        try:
            candidate.relative_to(WEB_DIR.resolve())
        except ValueError:
            self.send_error(HTTPStatus.FORBIDDEN)
            return

        if not candidate.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        mime, _ = mimetypes.guess_type(str(candidate))
        content = candidate.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{mime or 'application/octet-stream'}")
        self.send_header("Content-Length", str(len(content)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        if not self._check_auth():
            return

        with self.lock:
            if path == "/api/state":
                services = self.vault.list_services_with_codes()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "services": services,
                        "groups": self.vault.groups,
                        "settings": self.vault.settings,
                        "vaultPath": str(self.vault.path),
                        "serverTime": time.time(),
                        "platform": sys.platform,
                        "version": APP_VERSION,
                        "repo": GITHUB_REPO,
                    },
                )
                return

            if path == "/api/export":
                qs = parse_qs(parsed.query)
                include_settings = qs.get("includeSettings", ["0"])[0] == "1"
                self._send_json(HTTPStatus.OK, self.vault.to_export_dict(include_settings=include_settings))
                return

            if path == "/api/google/status":
                self._send_json(HTTPStatus.OK, self.google_sync.public_status())
                return

            if path == "/api/check-update":
                try:
                    info = check_github_update()
                    self._send_json(HTTPStatus.OK, info)
                except (urllib.error.URLError, json.JSONDecodeError, OSError) as exc:
                    self._send_error_json(HTTPStatus.BAD_GATEWAY, f"No se pudo comprobar actualizaciones: {exc}")
                return

            if path == "/api/health":
                self._send_json(HTTPStatus.OK, {"ok": True, "version": APP_VERSION})
                return

        self._send_error_json(HTTPStatus.NOT_FOUND, "Ruta no encontrada")

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if not path.startswith("/api/"):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if not self._check_auth():
            return

        try:
            body = self._read_json_body()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
            return

        with self.lock:
            try:
                if path == "/api/services":
                    svc = self.vault.add_service(body)
                    self._send_json(HTTPStatus.CREATED, {"id": svc["id"], "service": svc})
                    return

                if path == "/api/parse-otpauth":
                    uri = str(body.get("uri") or "")
                    parsed_svc = parse_otpauth_uri(uri)
                    self._send_json(HTTPStatus.OK, parsed_svc)
                    return

                if path.startswith("/api/services/") and path.endswith("/increment"):
                    service_id = path.split("/")[3]
                    svc = self.vault.increment_hotp(service_id)
                    self._send_json(HTTPStatus.OK, {"id": svc["id"], "counter": svc["otp"]["counter"]})
                    return

                if path == "/api/groups":
                    group = self.vault.add_group(str(body.get("name") or ""))
                    self._send_json(HTTPStatus.CREATED, group)
                    return

                if path == "/api/import":
                    payload = body.get("data")
                    replace = bool(body.get("replace", False))
                    if not isinstance(payload, dict):
                        self._send_error_json(HTTPStatus.BAD_REQUEST, "Falta el objeto 'data' para importar")
                        return
                    stats = self.vault.import_twofas_data(payload, replace=replace)
                    self._send_json(HTTPStatus.OK, stats)
                    return

                if path == "/api/settings":
                    settings = self.vault.update_settings(body)
                    self._send_json(HTTPStatus.OK, settings)
                    return

                if path == "/api/clipboard":
                    text = str(body.get("text") or "")
                    ok = copy_to_system_clipboard(text)
                    self._send_json(HTTPStatus.OK, {"ok": ok})
                    return

                if path == "/api/clear":
                    self.vault.clear_all()
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path == "/api/google/config":
                    status = self.google_sync.configure(
                        client_id=str(body.get("clientId") or ""),
                        client_secret=str(body.get("clientSecret") or ""),
                        scope_mode=str(body.get("scopeMode") or "appdata"),
                    )
                    self._send_json(HTTPStatus.OK, status)
                    return

                if path == "/api/google/login":
                    open_browser = bool(body.get("openBrowser", True))
                    res = self.google_sync.start_browser_login(open_browser=open_browser)
                    self._send_json(HTTPStatus.OK, res)
                    return

                if path == "/api/google/logout":
                    status = self.google_sync.logout()
                    self._send_json(HTTPStatus.OK, status)
                    return

                if path == "/api/google/push":
                    export_dict = self.vault.to_export_dict(include_settings=False)
                    res = self.google_sync.push_backup(export_dict)
                    self._send_json(HTTPStatus.OK, res)
                    return

                if path == "/api/google/pull":
                    replace = bool(body.get("replace", False))
                    payload, meta = self.google_sync.pull_backup()
                    stats = self.vault.import_twofas_data(payload, replace=replace)
                    self._send_json(HTTPStatus.OK, {**meta, **stats})
                    return
            except KeyError as exc:
                self._send_error_json(HTTPStatus.NOT_FOUND, str(exc))
                return
            except RuntimeError as exc:
                self._send_error_json(HTTPStatus.BAD_GATEWAY, str(exc))
                return
            except ValueError as exc:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
                return

        self._send_error_json(HTTPStatus.NOT_FOUND, "Ruta no encontrada")

    def do_PUT(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if not path.startswith("/api/"):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if not self._check_auth():
            return

        try:
            body = self._read_json_body()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
            return

        with self.lock:
            try:
                if path.startswith("/api/services/"):
                    service_id = path.split("/")[3]
                    svc = self.vault.update_service(service_id, body)
                    self._send_json(HTTPStatus.OK, {"id": svc["id"], "service": svc})
                    return
            except KeyError as exc:
                self._send_error_json(HTTPStatus.NOT_FOUND, str(exc))
                return
            except ValueError as exc:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
                return

        self._send_error_json(HTTPStatus.NOT_FOUND, "Ruta no encontrada")

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if not path.startswith("/api/"):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if not self._check_auth():
            return

        with self.lock:
            try:
                if path.startswith("/api/services/"):
                    service_id = path.split("/")[3]
                    self.vault.delete_service(service_id)
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path.startswith("/api/groups/"):
                    group_id = path.split("/")[3]
                    self.vault.delete_group(group_id)
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return
            except KeyError as exc:
                self._send_error_json(HTTPStatus.NOT_FOUND, str(exc))
                return

        self._send_error_json(HTTPStatus.NOT_FOUND, "Ruta no encontrada")


def _find_app_browser() -> str | None:
    """Find a Chromium-based browser capable of --app standalone window mode."""
    if sys.platform == "win32":
        candidates = [
            "msedge",
            "chrome",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        ]
    elif sys.platform == "darwin":
        candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
    else:
        candidates = [
            "chromium",
            "chromium-browser",
            "google-chrome",
            "brave-browser",
            "microsoft-edge",
        ]

    for candidate in candidates:
        if os.path.isabs(candidate):
            if os.path.exists(candidate):
                return candidate
        else:
            found = shutil.which(candidate)
            if found:
                return found
    return None


def launch_desktop_window(url: str) -> subprocess.Popen[bytes] | None:
    """Open the local app in a dedicated frameless-style browser app window."""
    browser = _find_app_browser()
    if browser:
        args = [
            browser,
            f"--app={url}",
            "--window-size=480,760",
            "--class=2FAS-Desktop",
            "--disable-features=TranslateUI",
        ]
        try:
            kwargs: dict[str, Any] = {
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
            }
            if sys.platform == "win32":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            return subprocess.Popen(args, **kwargs)
        except OSError:
            pass

    webbrowser.open(url)
    return None


def create_server(
    port: int = 0,
    vault_path: Path | None = None,
    sync_config_path: Path | None = None,
) -> tuple[ThreadingHTTPServer, str, str]:
    vault = Vault(path=vault_path)
    if sync_config_path is None and vault_path is not None:
        sync_config_path = vault_path.parent / "google_sync.json"
    google_sync = GoogleDriveSync(config_path=sync_config_path)
    token = secrets.token_urlsafe(32)

    class BoundHandler(TwoFASRequestHandler):
        pass

    BoundHandler.vault = vault
    BoundHandler.google_sync = google_sync
    BoundHandler.session_token = token
    BoundHandler.lock = threading.Lock()

    server = ThreadingHTTPServer(("127.0.0.1", port), BoundHandler)
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}"
    return server, url, token


def main() -> int:
    parser = argparse.ArgumentParser(description="2FAS Desktop para Linux y Windows")
    parser.add_argument("--port", type=int, default=0, help="Puerto local (0 = automático)")
    parser.add_argument("--vault", type=str, default=None, help="Ruta personalizada para vault.json")
    parser.add_argument("--no-browser", action="store_true", help="No abrir la ventana automáticamente")
    args = parser.parse_args()

    vault_path = Path(args.vault) if args.vault else None
    server, url, _ = create_server(port=args.port, vault_path=vault_path)

    print(f"2FAS Desktop ejecutándose en {url}")
    print(f"Bóveda: {vault_path or Vault().path}")
    print("Presiona Ctrl+C para cerrar.")

    if not args.no_browser:
        threading.Timer(0.25, lambda: launch_desktop_window(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nCerrando 2FAS Desktop...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
