"""Unit and integration tests for 2FAS Desktop."""

from __future__ import annotations

import base64
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import create_server  # noqa: E402
from twofas_core.google_sync import (  # noqa: E402
    GoogleDriveSync,
    build_auth_url,
    generate_pkce_pair,
)
from twofas_core.totp import (  # noqa: E402
    build_otpauth_uri,
    format_code,
    generate_hotp,
    generate_totp,
    parse_otpauth_uri,
)
from twofas_core.vault import Vault  # noqa: E402

# RFC 4226 / RFC 6238 test secrets
RFC_SECRET_SHA1 = base64.b32encode(b"12345678901234567890").decode("ascii")
RFC_SECRET_SHA256 = base64.b32encode(b"12345678901234567890123456789012").decode("ascii")
RFC_SECRET_SHA512 = base64.b32encode(
    b"1234567890123456789012345678901234567890123456789012345678901234"
).decode("ascii")


class TestTotpAndHotp(unittest.TestCase):
    def test_rfc4226_hotp_vectors(self) -> None:
        expected = [
            "755224",
            "287082",
            "359152",
            "969429",
            "338314",
            "254676",
            "287922",
            "162583",
            "399871",
            "520489",
        ]
        for counter, want in enumerate(expected):
            self.assertEqual(generate_hotp(RFC_SECRET_SHA1, counter, digits=6, algorithm="SHA1"), want)

    def test_rfc6238_totp_vectors_8digits(self) -> None:
        cases = [
            (59, RFC_SECRET_SHA1, "SHA1", "94287082"),
            (59, RFC_SECRET_SHA256, "SHA256", "46119246"),
            (59, RFC_SECRET_SHA512, "SHA512", "90693936"),
            (1111111109, RFC_SECRET_SHA1, "SHA1", "07081804"),
            (1111111109, RFC_SECRET_SHA256, "SHA256", "68084774"),
            (1111111109, RFC_SECRET_SHA512, "SHA512", "25091201"),
            (1234567890, RFC_SECRET_SHA1, "SHA1", "89005924"),
            (2000000000, RFC_SECRET_SHA1, "SHA1", "69279037"),
        ]
        for ts, secret, algo, want in cases:
            code, _, _, _ = generate_totp(secret, period=30, digits=8, algorithm=algo, at_time=ts)
            self.assertEqual(code, want, f"Failed for ts={ts}, algo={algo}")

    def test_format_code(self) -> None:
        self.assertEqual(format_code("123456"), "123 456")
        self.assertEqual(format_code("12345678"), "1234 5678")
        self.assertEqual(format_code("1234567"), "123 4567")

    def test_otpauth_parse_and_build(self) -> None:
        uri = "otpauth://totp/GitHub:alice%40example.com?secret=JBSWY3DPEHPK3PXP&issuer=GitHub&algorithm=SHA256&digits=8&period=60"
        parsed = parse_otpauth_uri(uri)
        self.assertEqual(parsed["name"], "GitHub")
        self.assertEqual(parsed["otp"]["account"], "alice@example.com")
        self.assertEqual(parsed["otp"]["algorithm"], "SHA256")
        self.assertEqual(parsed["otp"]["digits"], 8)
        self.assertEqual(parsed["otp"]["period"], 60)
        rebuilt = build_otpauth_uri(parsed)
        reparsed = parse_otpauth_uri(rebuilt)
        self.assertEqual(reparsed["secret"], parsed["secret"])
        self.assertEqual(reparsed["otp"]["digits"], 8)
        self.assertEqual(reparsed["otp"]["period"], 60)


class TestVaultAndApi(unittest.TestCase):
    def test_vault_import_dedup_and_persist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault_path = Path(tmp) / "vault.json"
            v = Vault(path=vault_path)
            backup = {
                "schemaVersion": 4,
                "groups": [{"id": "g1", "name": "Trabajo", "isExpanded": True}],
                "services": [
                    {
                        "name": "GitHub",
                        "secret": "jbsw y3dp ehpk 3pxp",
                        "groupId": "g1",
                        "otp": {
                            "account": "dev@corp.com",
                            "issuer": "GitHub",
                            "digits": 6,
                            "period": 30,
                            "algorithm": "SHA1",
                            "tokenType": "TOTP",
                        },
                    }
                ],
            }
            stats1 = v.import_twofas_data(backup)
            self.assertEqual(stats1["added"], 1)
            self.assertEqual(stats1["groupsAdded"], 1)

            stats2 = v.import_twofas_data(backup)
            self.assertEqual(stats2["added"], 0)
            self.assertEqual(stats2["skipped"], 1)

            # Reload from disk
            v2 = Vault(path=vault_path)
            listed = v2.list_services_with_codes(at_time=1700000000)
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["name"], "GitHub")
            self.assertEqual(len(listed[0]["code"]), 6)

    def test_http_api_auth_and_crud(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault_path = Path(tmp) / "vault.json"
            server, url, token = create_server(port=0, vault_path=vault_path)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                # Unauthorized without token
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(f"{url}/api/state")
                self.assertEqual(ctx.exception.code, 401)

                headers = {
                    "X-Session-Token": token,
                    "Content-Type": "application/json",
                }

                # Create HOTP service
                req = Request(
                    f"{url}/api/services",
                    data=json.dumps(
                        {
                            "name": "TestHOTP",
                            "secret": RFC_SECRET_SHA1,
                            "otp": {"tokenType": "HOTP", "counter": 0, "digits": 6},
                        }
                    ).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urlopen(req) as resp:
                    self.assertEqual(resp.status, 201)
                    created = json.loads(resp.read().decode("utf-8"))
                    svc_id = created["id"]

                # Read state and check RFC 4226 counter=0 code
                with urlopen(Request(f"{url}/api/state", headers=headers)) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(len(data["services"]), 1)
                    self.assertEqual(data["services"][0]["code"], "755224")

                # Increment HOTP counter -> counter=1 code
                with urlopen(
                    Request(f"{url}/api/services/{svc_id}/increment", data=b"{}", headers=headers, method="POST")
                ) as resp:
                    self.assertEqual(resp.status, 200)

                with urlopen(Request(f"{url}/api/state", headers=headers)) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(data["services"][0]["code"], "287082")

                # Check index.html injects token
                with urlopen(f"{url}/") as resp:
                    html = resp.read().decode("utf-8")
                    self.assertIn(token, html)
                    self.assertNotIn("__SESSION_TOKEN__", html)
            finally:
                server.shutdown()
                server.server_close()


class TestGoogleSync(unittest.TestCase):
    def test_pkce_and_auth_url(self) -> None:
        verifier, challenge = generate_pkce_pair()
        self.assertGreaterEqual(len(verifier), 43)
        self.assertNotIn("=", challenge)

        url = build_auth_url(
            client_id="123-abc.apps.googleusercontent.com",
            redirect_uri="http://127.0.0.1:54321/oauth/callback",
            state="xyzstate",
            code_challenge=challenge,
            scope_mode="appdata",
        )
        self.assertIn("accounts.google.com/o/oauth2/v2/auth", url)
        self.assertIn("code_challenge_method=S256", url)
        self.assertIn("drive.appdata", url)
        self.assertIn("access_type=offline", url)

    def test_google_sync_config_and_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "google_sync.json"
            gs = GoogleDriveSync(config_path=cfg_path)
            st = gs.configure("my-client-id.apps.googleusercontent.com", "super-secret", "file")
            self.assertEqual(st["clientId"], "my-client-id.apps.googleusercontent.com")
            self.assertTrue(st["hasClientSecret"])
            self.assertNotIn("super-secret", json.dumps(st))
            self.assertEqual(st["scopeMode"], "file")

            gs2 = GoogleDriveSync(config_path=cfg_path)
            self.assertEqual(gs2.public_status()["clientId"], "my-client-id.apps.googleusercontent.com")
            gs2.logout()
            self.assertFalse(gs2.public_status()["connected"])


if __name__ == "__main__":
    unittest.main()
