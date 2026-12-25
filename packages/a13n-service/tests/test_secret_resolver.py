import unittest

from a13n_service.resources.egress_credentials.schemas import CredentialCreate, CredentialRotation
from pydantic import ValidationError


class CredentialInputs(unittest.TestCase):
    def test_exclusive_sources(self):
        for schema, attrs in [
            (CredentialCreate, dict(name="test", allowed_hosts=["api.github.com"])),
            (CredentialRotation, {}),
        ]:
            for invalid in (
                {},
                {"value": "x", "secret_ref": "alias"},
                {"secret_ref": "../escape"},
                {"value": ""},
                {"value": None},
            ):
                with self.assertRaises(ValidationError):
                    schema(**attrs, **invalid)
            self.assertEqual(schema(**attrs, secret_ref="reader").secret_ref, "reader")
            self.assertNotIn("sensitive", repr(schema(**attrs, value="sensitive")))


class SecretResolution(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from base64 import b64encode
        from secrets import token_bytes

        from a13n_service.infra.crypto import KeyRing
        from a13n_service.resources.egress_credentials.resolver import Target
        from a13n_service.resources.egress_credentials.tables import CredentialRow
        from pydantic import SecretStr

        self.keys = KeyRing(active_key_id="key", keys={"key": SecretStr(b64encode(token_bytes(32)).decode())})
        self.target = Target("org_a", "ws_a", "ecred_a", ("api.github.com",))
        self.row = CredentialRow(
            organization_id="org_a", workspace_id="ws_a", id="ecred_a", allowed_hosts=["api.github.com"]
        )

    async def test_inline_unchanged(self):
        from a13n_service.resources.egress_credentials.resolver import SecretResolver, protect_source

        stored = protect_source(self.keys, self.row, CredentialRotation(value="inline-check"), None)
        self.assertNotIn("inline-check", str(stored))
        resolver = SecretResolver(self.keys)
        self.assertEqual((await resolver.resolve(self.target, stored)).get_secret_value(), "inline-check")
        self.assertIsNone(resolver.registry)

    async def test_no_value_cache_or_fallback(self):
        from unittest.mock import AsyncMock, Mock

        from a13n_service.infra.secret_backends import SecretUnavailable
        from a13n_service.resources.egress_credentials.resolver import SecretResolver, protect_source
        from pydantic import SecretStr

        registry = Mock()
        registry.resolve = AsyncMock(
            side_effect=[SecretStr("first"), SecretStr("second"), SecretStr("invalid\n"), TimeoutError("secret")]
        )
        stored = protect_source(self.keys, self.row, CredentialRotation(secret_ref="approved"), registry)
        registry.validate.assert_called_once_with("approved", "org_a", "ws_a", ("api.github.com",))
        self.assertNotIn("approved", str(stored))
        registry.resolve.assert_not_called()
        resolver = SecretResolver(self.keys)
        resolver.registry = registry
        for expected in ("first", "second"):
            self.assertEqual((await resolver.resolve(self.target, stored)).get_secret_value(), expected)
        for _ in range(2):
            with self.assertRaises(SecretUnavailable) as exc:
                await resolver.resolve(self.target, stored)
            self.assertNotIn("invalid", str(exc.exception))

    async def test_project_pin(self):
        from unittest.mock import AsyncMock, Mock

        from a13n_service.infra.secret_backends import SecretUnavailable
        from a13n_service.resources.egress_credentials.resolver import SecretResolver, protect_source
        from pydantic import SecretStr

        registry = Mock()
        registry.project_id.return_value = "22222222-2222-4222-8222-222222222222"
        registry.resolve = AsyncMock(return_value=SecretStr("delivery"))
        secret_id = "11111111-1111-4111-8111-111111111111"
        stored = protect_source(self.keys, self.row, CredentialRotation(secret_ref=secret_id), registry)
        self.assertNotIn(secret_id, str(stored))
        resolver = SecretResolver(self.keys)
        resolver.registry = registry
        self.assertEqual((await resolver.resolve(self.target, stored)).get_secret_value(), "delivery")
        registry.project_id.return_value = "33333333-3333-4333-8333-333333333333"
        with self.assertRaises(SecretUnavailable):
            await resolver.resolve(self.target, stored)
        registry.resolve.assert_awaited_once()

    async def test_no_accidental_downgrade(self):
        from a13n_service.infra.errors import ServiceError
        from a13n_service.resources.egress_credentials.resolver import protect_source

        self.row.value = {"external_v1": {}}
        with self.assertRaises(ServiceError):
            protect_source(self.keys, self.row, CredentialRotation(value="replacement"), None)

    async def test_denied_binding(self):
        from unittest.mock import Mock

        from a13n_service.infra.errors import ServiceError
        from a13n_service.infra.secret_backends import SecretUnavailable
        from a13n_service.resources.egress_credentials.resolver import protect_source

        registry = Mock()
        registry.validate.side_effect = SecretUnavailable("denied")
        with self.assertRaises(ServiceError):
            protect_source(self.keys, self.row, CredentialRotation(secret_ref="reader"), registry)
        registry.resolve.assert_not_called()
