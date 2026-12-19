# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Tests for loop-safe HTTP keep-alive connection pooling in OpenAICompatAdapter."""
from __future__ import annotations

import asyncio

from llm.adapters import OpenAICompatAdapter


def test_openai_compat_adapter_reuses_client_per_loop_and_replaces_when_closed():
    adapter = OpenAICompatAdapter({
        "kind": "openai_compat",
        "base_url": "https://example.invalid/v1",
        "api_key_env": "MISSING_TEST_KEY",
        "auth": "none",
        "timeout_s": 30,
    })

    async def _acquire_twice():
        c1 = adapter._get_client()
        c2 = adapter._get_client()
        assert c1 is c2
        assert not c1.is_closed
        await c1.aclose()
        c3 = adapter._get_client()
        assert c3 is not c1
        assert not c3.is_closed
        return c3

    first_loop_client = asyncio.run(_acquire_twice())

    async def _acquire_on_new_loop():
        c_new = adapter._get_client()
        assert c_new is not first_loop_client
        assert not c_new.is_closed
        # Allow scheduled retirement of the previous loop's client to run.
        await asyncio.sleep(0)
        assert first_loop_client.is_closed
        await adapter.aclose()
        assert c_new.is_closed

    asyncio.run(_acquire_on_new_loop())

    # Synchronous close() also shuts down the pooled client cleanly on teardown.
    async def _open_for_sync_close():
        return adapter._get_client()

    sync_client = asyncio.run(_open_for_sync_close())
    assert not sync_client.is_closed
    adapter.close()
    assert sync_client.is_closed
