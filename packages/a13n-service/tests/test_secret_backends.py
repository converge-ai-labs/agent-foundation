"""Offline egress backend contract tests; never invoke a real CLI or network."""

import asyncio
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch

import httpx2
from a13n_service.infra.secret_backends import BackendRegistry, SecretUnavailable
from pydantic import SecretStr

SECRET_ID = "12345678-1234-4123-8123-123456789abc"
PROJECT_ID = "abcdef01-1234-4123-8123-123456789abc"
SCOPE = ("deploy", "org_a", "ws_a", ("api.example.org", "cdn.example.org"))


class BackendTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config = Path(directory.name) / "registry.json"
        self.token = Path(directory.name) / "token"
        self.backend = {"type": "bitwarden", "secret_id": SECRET_ID, "token_file": str(self.token)}
        self.entry = {
            "organization_id": "org_a",
            "workspace_id": "ws_a",
            "purpose": "egress",
            "allowed_hosts": list(SCOPE[3]),
            "backend": self.backend,
        }

    def project(self, **changes) -> BackendRegistry:
        project = {
            "organization_id": "org_a",
            "workspace_id": "ws_a",
            "project_id": PROJECT_ID,
            "token_file": str(self.token),
            "allowed_hosts": list(SCOPE[3]),
            **changes,
        }
        self.token.write_text("fake-token")
        self.config.write_text(json.dumps({"projects": [project]}))
        return BackendRegistry.from_file(str(self.config))

    @staticmethod
    def process(data):
        return Mock(returncode=0, communicate=AsyncMock(return_value=(json.dumps(data).encode(), b"")))

    async def test_project_discovery(self) -> None:
        registry = self.project(host_rules={SECRET_ID: ["API.example.org."]})
        self.assertEqual(registry.project_id("org_a", "ws_a"), PROJECT_ID)
        row = {"projectId": PROJECT_ID, "id": SECRET_ID, "key": "test", "value": "private", "note": "hidden"}
        with patch("asyncio.create_subprocess_exec", return_value=self.process([row])) as spawn:
            for tenant in (("org_b", "ws_a"), ("org_a", "ws_b")):
                self.assertIsNone(registry.project_id(*tenant))
                with self.assertRaises(SecretUnavailable):
                    await registry.list_secrets(*tenant)
            spawn.assert_not_called()
            self.assertEqual(
                await registry.list_secrets("org_a", "ws_a"),
                [{"id": SECRET_ID, "name": "test", "allowed_hosts": ["api.example.org"]}],
            )
            self.assertEqual(spawn.call_args.args, ("bws", "secret", "list", PROJECT_ID))

    def load(self) -> BackendRegistry:
        self.config.write_text(json.dumps({"aliases": {"deploy": self.entry}}))
        return BackendRegistry.from_file(str(self.config))

    async def test_scope_checked_before_backend_access(self) -> None:
        registry = self.load()
        registry.validate(*SCOPE)
        registry.validate(*SCOPE[:3], tuple(reversed(SCOPE[3])))
        with patch("asyncio.create_subprocess_exec") as spawn:
            for args in (
                ("unknown", *SCOPE[1:]),
                ("deploy", "other", *SCOPE[2:]),
                ("deploy", "org_a", "other", SCOPE[3]),
                (*SCOPE[:3], ()),
                (*SCOPE[:3], SCOPE[3][:1]),
                (*SCOPE[:3], (*SCOPE[3], "extra.example.org")),
            ):
                with self.assertRaises(SecretUnavailable):
                    registry.validate(*args)
                with self.assertRaises(SecretUnavailable):
                    await registry.resolve(*args)
            spawn.assert_not_called()

    def test_invalid_configuration(self) -> None:
        for obj, key, value in (
            (self.entry, "purpose", "login"),
            (self.entry, "allowed_hosts", ["*.example.org"]),
            (self.entry, "allowed_hosts", ["127.0.0.1"]),
            (self.backend, "token_file", "relative"),
            (self.backend, "token", "inline"),
            (self.backend, "secret_id", "--help"),
            (self.backend, "type", "shell"),
        ):
            with self.subTest(key=key), patch.dict(obj, {key: value}), self.assertRaises(SecretUnavailable):
                self.load()
        for invalid in ("not JSON", '{"aliases":{},"aliases":{}}'):
            self.config.write_text(invalid)
            with self.assertRaises(SecretUnavailable):
                BackendRegistry.from_file(str(self.config))

    async def test_bitwarden_exact_get_and_rotation(self) -> None:
        registry = self.load()
        output = json.dumps({"id": SECRET_ID, "value": "fake-value"}).encode()
        process = Mock(returncode=0, communicate=AsyncMock(return_value=(output, b"")))
        with patch("asyncio.create_subprocess_exec", return_value=process) as spawn:
            for token in ("fake-one", "fake-two"):
                self.token.write_text(token + "\n")
                result = await registry.resolve(*SCOPE)
                self.assertIsInstance(result, SecretStr)
                self.assertEqual(result.get_secret_value(), "fake-value")
                self.assertEqual(spawn.call_args.args, ("bws", "secret", "get", SECRET_ID))
                env = spawn.call_args.kwargs["env"]
                self.assertEqual(env["BWS_ACCESS_TOKEN"], token)
                self.assertLessEqual(set(env), {"BWS_ACCESS_TOKEN", "HOME", "PATH"})

    async def test_bitwarden_sanitizes_errors(self) -> None:
        registry = self.load()
        with self.assertRaises(SecretUnavailable):
            await registry.resolve(*SCOPE)
        self.token.write_text("fake-token")
        for status, output in (
            (1, b"fake-token"),
            (0, b"broken"),
            (0, b'{"id":"wrong","value":"fake-token"}'),
            (0, json.dumps({"id": SECRET_ID, "value": "bad\nvalue"}).encode()),
        ):
            process = Mock(returncode=status, communicate=AsyncMock(return_value=(output, b"fake-token")))
            with (
                patch("asyncio.create_subprocess_exec", return_value=process),
                self.assertRaises(SecretUnavailable) as err,
            ):
                await registry.resolve(*SCOPE)
            self.assertIsNone(err.exception.__context__)
            self.assertEqual(str(err.exception), "Secret unavailable")

    async def test_cancellation_reaps_bws(self) -> None:
        self.token.write_text("fake-token")
        process = Mock(returncode=None, communicate=AsyncMock(side_effect=asyncio.CancelledError), wait=AsyncMock())
        with patch("asyncio.create_subprocess_exec", return_value=process), self.assertRaises(asyncio.CancelledError):
            await self.load().resolve(*SCOPE)
        process.kill.assert_called_once()
        process.wait.assert_awaited_once()

    def vault(self) -> None:
        self.backend.pop("secret_id")
        self.backend.update(
            type="vault_kv2", address="https://vault.example.org:8200", mount="kv", path="apps/demo", field="key"
        )
        self.token.write_text("fake-token\n")

    def test_vault_rejects_unsafe_routes(self) -> None:
        self.vault()
        for key, value in (
            ("address", "http://vault.example.org"),
            ("address", "https://user@vault.example.org"),
            ("address", "https://vault.example.org?debug"),
            ("mount", ".."),
            ("path", "a/../b"),
            ("path", "a/%2fb"),
            ("path", "//other.example.org"),
        ):
            with (
                self.subTest(value=value),
                patch.dict(self.backend, {key: value}),
                self.assertRaises(SecretUnavailable),
            ):
                self.load()

    async def test_vault_kv2(self) -> None:
        self.vault()
        registry = self.load()
        client = httpx2.AsyncClient
        requests = []

        def handle(request: httpx2.Request) -> httpx2.Response:
            requests.append(request)
            return httpx2.Response(status, headers={"location": "https://elsewhere.example.org"}, json=body)

        def factory(**kwargs):
            return client(transport=httpx2.MockTransport(handle), **kwargs)

        with patch.object(httpx2, "AsyncClient", side_effect=factory) as create:
            status = 200
            body = {"data": {"data": {"key": "fake-value"}}}
            result = await registry.resolve(*SCOPE)
            self.assertEqual(result.get_secret_value(), "fake-value")
            self.assertIs(create.call_args.kwargs["trust_env"], False)
            self.assertIs(create.call_args.kwargs["follow_redirects"], False)
            self.assertEqual(str(requests[0].url), "https://vault.example.org:8200/v1/kv/data/apps/demo")
            self.assertEqual(requests[0].headers["X-Vault-Token"], "fake-token")
            valid = body
            for status, body in ((302, valid), (403, valid), (200, {}), (200, {"data": {"data": {"key": 42}}})):
                with self.subTest(status=status, body=body), self.assertRaises(SecretUnavailable) as err:
                    await registry.resolve(*SCOPE)
                self.assertIsNone(err.exception.__context__)
            self.assertEqual(len(requests), 5)

    async def test_custom_backend_failure_is_opaque(self) -> None:
        self.backend.clear()
        self.backend["type"] = "custom"
        self.config.write_text(json.dumps({"aliases": {"deploy": self.entry}}))
        provider = AsyncMock()
        provider.resolve.side_effect = RuntimeError("sensitive detail")
        registry = BackendRegistry.from_file(str(self.config), factories={"custom": lambda options: provider})
        with self.assertRaises(SecretUnavailable) as err:
            await registry.resolve(*SCOPE)
        provider.resolve.assert_awaited_once()
        self.assertIsNone(err.exception.__context__)
        self.assertNotIn("sensitive", str(err.exception))

    def test_untrusted_config_permissions(self) -> None:
        self.load()
        self.config.chmod(0o666)
        with self.assertRaises(SecretUnavailable):
            BackendRegistry.from_file(str(self.config))
