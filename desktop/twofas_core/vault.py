"""Vault persistence and .2fas schema v3/v4 handling."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from .totp import (
    build_otpauth_uri,
    decode_base32_secret,
    format_code,
    generate_hotp,
    generate_totp,
    normalize_secret,
    parse_otpauth_uri,
)

SCHEMA_VERSION = 4
DEFAULT_COLORS = [
    "#ED1C24",
    "#2563EB",
    "#059669",
    "#7C3AED",
    "#D97706",
    "#DB2777",
    "#0891B2",
    "#4F46E5",
]


def get_default_vault_path() -> Path:
    """Return cross-platform vault path (Linux XDG / Windows APPDATA / macOS)."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "2fas-desktop" / "vault.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "2fas-desktop" / "vault.json"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "2fas-desktop" / "vault.json"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _pick_color(name: str) -> str:
    idx = sum(ord(ch) for ch in (name or "A")) % len(DEFAULT_COLORS)
    return DEFAULT_COLORS[idx]


def normalize_service(raw: dict[str, Any], default_order: int = 0) -> dict[str, Any]:
    """Normalize a 2FAS service object (supports schema v1-v4 and manual input)."""
    otp_in = raw.get("otp") if isinstance(raw.get("otp"), dict) else {}

    # Support otpauth:// link passed directly inside raw
    if "otpauthUri" in raw and raw["otpauthUri"]:
        parsed = parse_otpauth_uri(str(raw["otpauthUri"]))
        raw = {**parsed, **{k: v for k, v in raw.items() if k not in ("otpauthUri", "otp")}}
        otp_in = {**parsed["otp"], **otp_in}

    secret_raw = raw.get("secret") or otp_in.get("secret") or ""
    secret = normalize_secret(str(secret_raw))
    decode_base32_secret(secret)

    token_type = str(otp_in.get("tokenType") or raw.get("tokenType") or "TOTP").upper()
    if token_type not in ("TOTP", "HOTP"):
        token_type = "TOTP"

    algorithm = str(otp_in.get("algorithm") or raw.get("algorithm") or "SHA1").upper().replace("-", "")
    if algorithm not in ("SHA1", "SHA256", "SHA512"):
        algorithm = "SHA1"

    try:
        digits = int(otp_in.get("digits") or raw.get("digits") or 6)
    except (TypeError, ValueError):
        digits = 6
    if digits not in (6, 7, 8):
        digits = 6

    try:
        period = int(otp_in.get("period") or raw.get("period") or 30)
    except (TypeError, ValueError):
        period = 30
    if period <= 0:
        period = 30

    try:
        counter = int(otp_in.get("counter") or raw.get("counter") or 0)
    except (TypeError, ValueError):
        counter = 0
    if counter < 0:
        counter = 0

    issuer = str(otp_in.get("issuer") or raw.get("issuer") or raw.get("name") or "").strip()
    account = str(otp_in.get("account") or otp_in.get("label") or raw.get("account") or "").strip()
    name = str(raw.get("name") or issuer or account or "Servicio").strip()

    order_raw = raw.get("order")
    if isinstance(order_raw, dict):
        order_pos = int(order_raw.get("position", default_order) or default_order)
    elif isinstance(order_raw, (int, float)):
        order_pos = int(order_raw)
    else:
        order_pos = default_order

    badge = raw.get("badge") if isinstance(raw.get("badge"), dict) else {}
    color = str(badge.get("color") or raw.get("color") or _pick_color(name))

    service_id = str(raw.get("id") or uuid.uuid4())
    group_id = raw.get("groupId")
    group_id = str(group_id) if group_id else None

    return {
        "id": service_id,
        "name": name,
        "secret": secret,
        "updatedAt": int(raw.get("updatedAt") or _now_ms()),
        "groupId": group_id,
        "badge": {"color": color},
        "order": {"position": order_pos},
        "otp": {
            "account": account,
            "issuer": issuer or name,
            "label": account or name,
            "digits": digits,
            "period": period,
            "algorithm": algorithm,
            "tokenType": token_type,
            "counter": counter,
            "source": str(otp_in.get("source") or "Manual"),
        },
    }


def normalize_group(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(raw.get("id") or uuid.uuid4()),
        "name": str(raw.get("name") or "General").strip() or "General",
        "isExpanded": bool(raw.get("isExpanded", True)),
    }


class Vault:
    """Manages 2FAS Desktop services, groups, and persistence."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else get_default_vault_path()
        self.services: list[dict[str, Any]] = []
        self.groups: list[dict[str, Any]] = []
        self.settings: dict[str, Any] = {
            "theme": "dark",
            "hideCodesByDefault": False,
            "showNextCode": True,
        }
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return

        groups_raw = data.get("groups") or []
        self.groups = [normalize_group(g) for g in groups_raw if isinstance(g, dict)]

        services_raw = data.get("services") or []
        self.services = []
        for idx, s in enumerate(services_raw):
            if not isinstance(s, dict):
                continue
            try:
                self.services.append(normalize_service(s, default_order=idx))
            except ValueError:
                continue

        if isinstance(data.get("settings"), dict):
            self.settings.update(data["settings"])

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = self.to_export_dict(include_settings=True)
        content = json.dumps(payload, indent=2, ensure_ascii=False)

        # Atomic write
        fd, tmp_name = tempfile.mkstemp(prefix=".vault-", suffix=".tmp", dir=str(self.path.parent))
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

    def to_export_dict(self, include_settings: bool = False) -> dict[str, Any]:
        """Serialize vault into a 2FAS-compatible schema v4 dict."""
        data: dict[str, Any] = {
            "schemaVersion": SCHEMA_VERSION,
            "appVersionCode": 5000019,
            "appVersionName": "5.4.0",
            "appOrigin": "desktop",
            "groups": self.groups,
            "services": sorted(self.services, key=lambda s: s.get("order", {}).get("position", 0)),
        }
        if include_settings:
            data["settings"] = self.settings
        return data

    def list_services_with_codes(self, at_time: float | None = None) -> list[dict[str, Any]]:
        """Return all services with freshly generated live OTP codes."""
        result: list[dict[str, Any]] = []
        now = time.time() if at_time is None else float(at_time)
        ordered = sorted(self.services, key=lambda s: (s.get("order", {}).get("position", 0), s.get("name", "").lower()))

        for svc in ordered:
            otp = svc.get("otp") or {}
            token_type = otp.get("tokenType", "TOTP")
            digits = int(otp.get("digits", 6))
            period = int(otp.get("period", 30))
            algorithm = otp.get("algorithm", "SHA1")
            counter = int(otp.get("counter", 0))

            try:
                if token_type == "HOTP":
                    code = generate_hotp(svc["secret"], counter=counter, digits=digits, algorithm=algorithm)
                    remaining = 0
                    next_code = ""
                else:
                    code, remaining, period, next_code = generate_totp(
                        svc["secret"],
                        period=period,
                        digits=digits,
                        algorithm=algorithm,
                        at_time=now,
                    )
            except ValueError:
                code, remaining, next_code = "ERROR", 0, ""

            result.append(
                {
                    "id": svc["id"],
                    "name": svc["name"],
                    "account": otp.get("account", ""),
                    "issuer": otp.get("issuer", svc["name"]),
                    "groupId": svc.get("groupId"),
                    "color": (svc.get("badge") or {}).get("color", "#ED1C24"),
                    "tokenType": token_type,
                    "digits": digits,
                    "period": period,
                    "algorithm": algorithm,
                    "counter": counter,
                    "code": code,
                    "formattedCode": format_code(code) if code != "ERROR" else "ERROR",
                    "remaining": remaining,
                    "nextCode": next_code,
                    "nextFormattedCode": format_code(next_code) if next_code else "",
                    "updatedAt": svc.get("updatedAt", 0),
                    "order": (svc.get("order") or {}).get("position", 0),
                    "otpauthUri": build_otpauth_uri(svc),
                }
            )
        return result

    def add_service(self, data: dict[str, Any]) -> dict[str, Any]:
        svc = normalize_service(data, default_order=len(self.services))
        self.services.append(svc)
        self.save()
        return svc

    def update_service(self, service_id: str, data: dict[str, Any]) -> dict[str, Any]:
        for idx, existing in enumerate(self.services):
            if existing["id"] == service_id:
                merged_otp = {**(existing.get("otp") or {}), **(data.get("otp") or {})}
                for key in ("account", "issuer", "digits", "period", "algorithm", "tokenType", "counter"):
                    if key in data:
                        merged_otp[key] = data[key]
                merged = {
                    **existing,
                    **{k: v for k, v in data.items() if k not in ("otp", "id")},
                    "id": existing["id"],
                    "otp": merged_otp,
                    "updatedAt": _now_ms(),
                }
                if "secret" not in data or not str(data.get("secret", "")).strip():
                    merged["secret"] = existing["secret"]
                if "color" in data and data["color"]:
                    merged["badge"] = {"color": str(data["color"])}
                updated = normalize_service(merged, default_order=existing.get("order", {}).get("position", idx))
                self.services[idx] = updated
                self.save()
                return updated
        raise KeyError(f"Servicio no encontrado: {service_id}")

    def increment_hotp(self, service_id: str) -> dict[str, Any]:
        for idx, existing in enumerate(self.services):
            if existing["id"] == service_id:
                otp = existing.setdefault("otp", {})
                otp["counter"] = int(otp.get("counter", 0)) + 1
                existing["updatedAt"] = _now_ms()
                self.save()
                return existing
        raise KeyError(f"Servicio no encontrado: {service_id}")

    def delete_service(self, service_id: str) -> None:
        before = len(self.services)
        self.services = [s for s in self.services if s["id"] != service_id]
        if len(self.services) == before:
            raise KeyError(f"Servicio no encontrado: {service_id}")
        self.save()

    def add_group(self, name: str) -> dict[str, Any]:
        clean = (name or "").strip()
        if not clean:
            raise ValueError("El nombre del grupo no puede estar vacío")
        group = {"id": str(uuid.uuid4()), "name": clean, "isExpanded": True}
        self.groups.append(group)
        self.save()
        return group

    def delete_group(self, group_id: str) -> None:
        self.groups = [g for g in self.groups if g["id"] != group_id]
        for svc in self.services:
            if svc.get("groupId") == group_id:
                svc["groupId"] = None
        self.save()

    def import_twofas_data(self, payload: dict[str, Any], replace: bool = False) -> dict[str, int]:
        """Import services and groups from a decrypted .2fas JSON object."""
        if replace:
            self.services = []
            self.groups = []

        existing_group_ids = {g["id"] for g in self.groups}
        groups_added = 0
        for g_raw in payload.get("groups") or []:
            if not isinstance(g_raw, dict):
                continue
            g = normalize_group(g_raw)
            if g["id"] not in existing_group_ids:
                self.groups.append(g)
                existing_group_ids.add(g["id"])
                groups_added += 1

        existing_sigs = {
            (s["secret"], (s.get("otp") or {}).get("account", ""), s.get("name", ""))
            for s in self.services
        }

        services_in = payload.get("services")
        if services_in is None:
            raise ValueError("El archivo no contiene una lista de 'services'")
        if not isinstance(services_in, list):
            raise ValueError("El campo 'services' debe ser una lista")

        added = 0
        skipped = 0
        for idx, s_raw in enumerate(services_in):
            if not isinstance(s_raw, dict):
                skipped += 1
                continue
            try:
                svc = normalize_service(s_raw, default_order=len(self.services) + idx)
            except ValueError:
                skipped += 1
                continue
            sig = (svc["secret"], (svc.get("otp") or {}).get("account", ""), svc.get("name", ""))
            if sig in existing_sigs:
                skipped += 1
                continue
            self.services.append(svc)
            existing_sigs.add(sig)
            added += 1

        self.save()
        return {"added": added, "skipped": skipped, "groupsAdded": groups_added}

    def update_settings(self, new_settings: dict[str, Any]) -> dict[str, Any]:
        allowed = {"theme", "hideCodesByDefault", "showNextCode"}
        for key in allowed:
            if key in new_settings:
                self.settings[key] = new_settings[key]
        self.save()
        return dict(self.settings)

    def clear_all(self) -> None:
        self.services = []
        self.groups = []
        self.save()
