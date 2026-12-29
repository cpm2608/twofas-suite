"""Pure-Python RFC 4226 (HOTP) and RFC 6238 (TOTP) implementation + otpauth:// parser."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import struct
import time
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

SUPPORTED_ALGORITHMS = {
    "SHA1": hashlib.sha1,
    "SHA256": hashlib.sha256,
    "SHA512": hashlib.sha512,
}

BASE32_CLEAN_RE = re.compile(r"[^A-Z2-7]")


def normalize_secret(secret: str) -> str:
    """Strip spaces, hyphens, and padding, uppercase Base32 secret."""
    if not isinstance(secret, str):
        raise ValueError("Secret must be a string")
    cleaned = BASE32_CLEAN_RE.sub("", secret.upper())
    if not cleaned:
        raise ValueError("El secreto Base32 no puede estar vacío")
    return cleaned


def decode_base32_secret(secret: str) -> bytes:
    """Decode a Base32 secret even if unpadded or formatted with spaces."""
    cleaned = normalize_secret(secret)
    padding = (-len(cleaned)) % 8
    padded = cleaned + ("=" * padding)
    try:
        return base64.b32decode(padded, casefold=True)
    except Exception as exc:
        raise ValueError(f"Secreto Base32 inválido: {exc}") from exc


def _resolve_algorithm(algorithm: str | None) -> tuple[str, Any]:
    name = (algorithm or "SHA1").upper().replace("-", "")
    if name not in SUPPORTED_ALGORITHMS:
        raise ValueError(f"Algoritmo no soportado: {algorithm}")
    return name, SUPPORTED_ALGORITHMS[name]


def generate_hotp(
    secret: str,
    counter: int,
    digits: int = 6,
    algorithm: str = "SHA1",
) -> str:
    """Generate an HOTP code per RFC 4226."""
    if digits < 6 or digits > 8:
        raise ValueError("El número de dígitos debe estar entre 6 y 8")
    if counter < 0:
        raise ValueError("El contador HOTP no puede ser negativo")

    key = decode_base32_secret(secret)
    _, hash_fn = _resolve_algorithm(algorithm)

    counter_bytes = struct.pack(">Q", int(counter))
    digest = hmac.new(key, counter_bytes, hash_fn).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(code_int % (10**digits)).zfill(digits)


def generate_totp(
    secret: str,
    period: int = 30,
    digits: int = 6,
    algorithm: str = "SHA1",
    at_time: float | None = None,
) -> tuple[str, int, int, str]:
    """Generate a TOTP code per RFC 6238.

    Returns (current_code, remaining_seconds, period, next_code).
    """
    period = int(period or 30)
    if period <= 0:
        raise ValueError("El periodo debe ser mayor que 0")

    now = time.time() if at_time is None else float(at_time)
    counter = int(now // period)
    remaining = period - int(now % period)
    if remaining == 0:
        remaining = period

    code = generate_hotp(secret, counter=counter, digits=digits, algorithm=algorithm)
    next_code = generate_hotp(secret, counter=counter + 1, digits=digits, algorithm=algorithm)
    return code, remaining, period, next_code


def format_code(code: str) -> str:
    """Format code with a middle space for readability (e.g. '123 456')."""
    if len(code) == 6:
        return f"{code[:3]} {code[3:]}"
    if len(code) == 8:
        return f"{code[:4]} {code[4:]}"
    if len(code) == 7:
        return f"{code[:3]} {code[3:]}"
    return code


def parse_otpauth_uri(uri: str) -> dict[str, Any]:
    """Parse an otpauth://totp/... or otpauth://hotp/... URI into a 2FAS service dict."""
    raw = (uri or "").strip()
    parsed = urlparse(raw)
    if parsed.scheme.lower() != "otpauth":
        raise ValueError("La URI debe comenzar con otpauth://")

    token_type = parsed.netloc.upper()
    if token_type not in ("TOTP", "HOTP"):
        raise ValueError(f"Tipo de token no soportado: {token_type}")

    label = unquote(parsed.path.lstrip("/"))
    if ":" in label:
        issuer_from_label, account = [part.strip() for part in label.split(":", 1)]
    else:
        issuer_from_label, account = "", label.strip()

    params = parse_qs(parsed.query)
    secret_vals = params.get("secret")
    if not secret_vals or not secret_vals[0].strip():
        raise ValueError("La URI otpauth:// no contiene el parámetro 'secret'")

    secret = normalize_secret(secret_vals[0])
    # Validate secret decodes cleanly
    decode_base32_secret(secret)

    issuer = (params.get("issuer", [issuer_from_label])[0] or issuer_from_label).strip()
    name = issuer or account or "Servicio"

    algorithm_raw = params.get("algorithm", ["SHA1"])[0]
    algorithm, _ = _resolve_algorithm(algorithm_raw)

    try:
        digits = int(params.get("digits", ["6"])[0])
    except ValueError as exc:
        raise ValueError("El parámetro 'digits' debe ser numérico") from exc
    if digits not in (6, 7, 8):
        raise ValueError("El parámetro 'digits' debe ser 6, 7 u 8")

    try:
        period = int(params.get("period", ["30"])[0])
    except ValueError as exc:
        raise ValueError("El parámetro 'period' debe ser numérico") from exc
    if period <= 0:
        raise ValueError("El parámetro 'period' debe ser positivo")

    try:
        counter = int(params.get("counter", ["0"])[0])
    except ValueError as exc:
        raise ValueError("El parámetro 'counter' debe ser numérico") from exc
    if counter < 0:
        raise ValueError("El parámetro 'counter' no puede ser negativo")

    return {
        "name": name,
        "secret": secret,
        "otp": {
            "account": account,
            "issuer": issuer or name,
            "digits": digits,
            "period": period,
            "algorithm": algorithm,
            "tokenType": token_type,
            "counter": counter,
            "source": "Link",
        },
    }


def build_otpauth_uri(service: dict[str, Any]) -> str:
    """Build a standard otpauth:// URI from a 2FAS service dict."""
    otp = service.get("otp") or {}
    token_type = (otp.get("tokenType") or "TOTP").lower()
    issuer = (otp.get("issuer") or service.get("name") or "").strip()
    account = (otp.get("account") or otp.get("label") or "").strip()

    if issuer and account:
        label = f"{quote(issuer)}:{quote(account)}"
    else:
        label = quote(issuer or account or service.get("name") or "Servicio")

    secret = normalize_secret(service.get("secret", ""))
    algorithm = (otp.get("algorithm") or "SHA1").upper()
    digits = int(otp.get("digits") or 6)
    period = int(otp.get("period") or 30)
    counter = int(otp.get("counter") or 0)

    query_parts = [f"secret={secret}"]
    if issuer:
        query_parts.append(f"issuer={quote(issuer)}")
    if algorithm != "SHA1":
        query_parts.append(f"algorithm={algorithm}")
    if digits != 6:
        query_parts.append(f"digits={digits}")
    if token_type == "totp" and period != 30:
        query_parts.append(f"period={period}")
    if token_type == "hotp":
        query_parts.append(f"counter={counter}")

    return f"otpauth://{token_type}/{label}?{'&'.join(query_parts)}"
