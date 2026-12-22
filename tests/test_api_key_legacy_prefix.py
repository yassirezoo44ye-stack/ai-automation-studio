"""API keys issued before the Axon → Flow rename start with "axon_".

They are stored by hash, so lookup is unchanged; this proves the prefix gate in
require_api_key() still lets them through to lookup, and that new keys use flow_.
"""
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from starlette.requests import Request

import app.core.api_keys as api_keys


def _request(headers: dict) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "method": "GET", "path": "/", "headers": raw})


class TestLegacyApiKeyPrefix(unittest.IsolatedAsyncioTestCase):
    async def _lookup_called_with(self, headers: dict) -> str | None:
        seen: list[str] = []

        async def fake_lookup(raw: str):
            seen.append(raw)
            return None  # unknown key → 401 "Invalid API key" after the prefix gate

        dep = api_keys.require_api_key()
        with patch.object(api_keys, "lookup_key", fake_lookup):
            with self.assertRaises(HTTPException) as ctx:
                await dep(_request(headers))
        self.assertEqual(ctx.exception.status_code, 401)
        return seen[0] if seen else None

    async def test_new_flow_prefix_reaches_lookup(self):
        self.assertEqual(await self._lookup_called_with({"X-API-Key": "flow_abc"}), "flow_abc")

    async def test_legacy_axon_prefix_reaches_lookup(self):
        self.assertEqual(
            await self._lookup_called_with({"Authorization": "ApiKey axon_abc"}), "axon_abc"
        )

    async def test_other_prefix_rejected_before_lookup(self):
        self.assertIsNone(await self._lookup_called_with({"X-API-Key": "sk_abc"}))

    def test_new_keys_use_flow_prefix(self):
        self.assertEqual(api_keys._PREFIX, "flow_")


class TestMiddlewareKeyValidationAcceptsLegacyPrefix(unittest.IsolatedAsyncioTestCase):
    """api_auth_middleware validates the presented key with validate_api_key();
    keys issued before the rename must still authenticate there, not only in
    require_api_key()."""

    async def _validate(self, headers: dict, *, active: bool = True):
        async def fake_lookup(raw: str):
            return api_keys.ApiKeyRecord(
                key_id="k1", key_hash=api_keys._hash(raw), name="t", scopes=["read"],
                owner_id="u1", organization_id=None, active=active,
            )

        with patch.object(api_keys, "lookup_key", fake_lookup):
            return await api_keys.validate_api_key(api_keys.extract_raw_api_key(_request(headers)))

    async def test_legacy_axon_key_is_accepted(self):
        rec = await self._validate({"X-API-Key": "axon_abc"})
        self.assertEqual(rec.key_id, "k1")

    async def test_new_flow_key_is_accepted(self):
        rec = await self._validate({"Authorization": "ApiKey flow_abc"})
        self.assertEqual(rec.key_id, "k1")

    async def test_revoked_key_is_refused(self):
        with self.assertRaises(HTTPException) as ctx:
            await self._validate({"X-API-Key": "flow_abc"}, active=False)
        self.assertEqual(ctx.exception.status_code, 401)

    async def test_unknown_prefix_is_refused(self):
        with self.assertRaises(HTTPException) as ctx:
            await self._validate({"X-API-Key": "sk_abc"})
        self.assertEqual(ctx.exception.status_code, 401)
