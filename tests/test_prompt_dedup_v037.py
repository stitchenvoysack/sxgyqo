"""Tests for Spec 02: prompt blob dedup, cached_in_tokens, LLM_STATS, sort_keys, and AIMD."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from agents.prompt_slices import render_cognition_and_civic_user_slices
from engine.ledger import Ledger
from engine.store import Store
from llm.budget import PriorityProviderGate, validate_adaptive_concurrency_config
from llm.gateway import build_llm_stats, compute_cache_hit_rate, write_llm_stats_json
from llm.replay_store import _logical_replay_call, inflate_prompt_refs, store_prompt_blob
from llm.transport import ReplayReferenceError


def test_prompt_blob_dedup_round_trip_and_corruption_guards(tmp_path: Path):
    store = Store(str(tmp_path / "blobs.db"))
    try:
        store.init_run_meta("blobs", 1, {"engine_semantics_version": 30})
        short_text = "too short to dedup"
        long_text = "S" * 120
        assert store_prompt_blob(store.conn, short_text, min_chunk_length=50) == short_text
        ref1 = store_prompt_blob(store.conn, long_text, min_chunk_length=50)
        ref2 = store_prompt_blob(store.conn, long_text, min_chunk_length=50)
        assert ref1 == ref2
        assert isinstance(ref1, dict) and len(ref1["_ref"]) == 64
        assert int(store.scalar("SELECT COUNT(*) FROM prompt_blobs")) == 1

        inline_req = json.dumps({"system": long_text, "user": "hi"}, ensure_ascii=False, separators=(",", ":"))
        dedup_req = json.dumps({"system": ref1, "user": "hi"}, ensure_ascii=False, separators=(",", ":"))
        assert inflate_prompt_refs(store.conn, dedup_req, has_blob_table=True) == inline_req

        # Logical replay digest parity between inline and deduplicated rows.
        row_inline = {
            "id": 1, "created_at": "t1", "cached_in_tokens": 0,
            "tick": 1, "model": "m", "request_json": inline_req, "response_json": '{"text":"ok"}',
        }
        row_dedup = {
            "id": 2, "created_at": "t2", "cached_in_tokens": 99,
            "tick": 1, "model": "m", "request_json": dedup_req, "response_json": '{"text":"ok"}',
        }
        assert _logical_replay_call(row_inline, conn=store.conn) == _logical_replay_call(row_dedup, conn=store.conn)

        # Missing blob raises ReplayReferenceError.
        bad_req = json.dumps({"system": {"_ref": "0" * 64}, "user": "hi"})
        with pytest.raises(ReplayReferenceError, match="missing prompt_blob"):
            inflate_prompt_refs(store.conn, bad_req, has_blob_table=True)

        # Corrupted blob content raises ReplayReferenceError.
        store.execute("UPDATE prompt_blobs SET content='TAMPERED' WHERE sha256=?", (ref1["_ref"],))
        with pytest.raises(ReplayReferenceError, match="corrupt prompt_blob"):
            inflate_prompt_refs(store.conn, dedup_req, has_blob_table=True)
        assert Ledger(store).reconcile()[0] is True
    finally:
        store.close()


def test_cache_hit_rate_clamping_and_llm_stats_buckets(tmp_path: Path):
    assert compute_cache_hit_rate(0, 0) == 0.0
    assert compute_cache_hit_rate(150, 100) == 1.0
    assert compute_cache_hit_rate(25, 100) == pytest.approx(0.25)

    store = Store(str(tmp_path / "stats.db"))
    try:
        store.init_run_meta("stats", 1, {"engine_semantics_version": 30})
        rows = [
            ("citizen", "m1", "decision", 100, 20, 60, 0.01),
            ("helper", "m1", "commons_selection", 50, 10, 25, 0.005),
            ("oracle", "m2", "oracle", 80, 30, 0, 0.02),
            ("report", "m2", "report_narrative", 40, 15, 10, 0.004),
        ]
        for role, model, purpose, in_t, out_t, c_t, cost in rows:
            store.insert(
                "llm_calls", tick=1, agent_id=None, role=role, provider="fake",
                model=model, purpose=purpose, cache_key=f"k-{purpose}",
                request_json="{}", response_json=json.dumps({"cached_in_tokens": c_t}),
                in_tokens=in_t, out_tokens=out_t, cached=1 if c_t else 0,
                cached_in_tokens=c_t, cost_usd=cost, latency_ms=10,
            )
        store.commit()
        stats = build_llm_stats(store.conn)
        assert stats["buckets"]["agent_side"]["calls"] == 1
        assert stats["buckets"]["helper_side"]["calls"] == 1
        assert stats["buckets"]["oracle_side"]["calls"] == 1
        assert stats["buckets"]["report_side"]["calls"] == 1
        assert stats["totals"]["in_tokens"] == 270
        assert stats["totals"]["cached_in_tokens"] == 95
        assert stats["totals"]["cache_hit_rate"] == pytest.approx(95 / 270)

        out_path = write_llm_stats_json(store.conn, tmp_path / "out", "LLM_STATS.json")
        assert out_path.is_file()
        with pytest.raises(ValueError, match="stats_filename"):
            write_llm_stats_json(store.conn, tmp_path / "out", "../evil.json")
    finally:
        store.close()


def test_prompt_slices_sort_keys_gating():
    from agents.prompt_slices import (
        LIVING_CIVILIZATION_ACTIONS_SUFFIX,
        LIVING_CIVILIZATION_S30_ACTIONS_SUFFIX,
        assemble_domain_system_prompt,
    )

    ctx_a = {"compute_plan": {"b": 1, "a": 2}}
    ctx_b = {"compute_plan": {"a": 2, "b": 1}}
    assert render_cognition_and_civic_user_slices(ctx_a, sort_keys=True) == render_cognition_and_civic_user_slices(ctx_b, sort_keys=True)
    assert render_cognition_and_civic_user_slices(ctx_a, sort_keys=False) != render_cognition_and_civic_user_slices(ctx_b, sort_keys=False)

    # Semantics 29 MUST preserve historical system prompt verbatim (no S30 enum hint leakage).
    sys29 = assemble_domain_system_prompt({}, semantics_version=29, config={}, grounding_active=False)
    sys30 = assemble_domain_system_prompt({}, semantics_version=30, config={}, grounding_active=False)
    assert LIVING_CIVILIZATION_ACTIONS_SUFFIX in sys29
    assert "put free-text aspirations in notes" not in sys29
    assert LIVING_CIVILIZATION_S30_ACTIONS_SUFFIX in sys30
    assert "put free-text aspirations in notes" in sys30


def test_replay_preserves_referenced_prompt_blobs_in_destination(tmp_path: Path):
    from llm.gateway import Gateway, LLMRequest

    src_path = tmp_path / "src_dedup.db"
    rep_path = tmp_path / "rep_dedup.db"
    cfg_src = {
        "engine_semantics_version": 30,
        "llm": {
            "default_route": {"provider": "mock", "model": "mock-1"},
            "prompt_dedup": {"enabled": True, "min_chunk_length": 40},
        },
    }
    src = Store(str(src_path))
    src.init_run_meta("src-dedup", 1, cfg_src)
    gw_src = Gateway(src, cfg_src)
    long_sys = "S" * 120
    long_usr = "U" * 120
    req = LLMRequest(tick=1, role="citizen", purpose="decision", system=long_sys, user=long_usr)
    asyncio.run(gw_src.complete(req))
    src.commit()
    gw_src.close()
    src.close()

    cfg_rep = {
        **cfg_src,
        "replay": True,
        "replay_source_path": str(src_path),
    }
    rep = Store(str(rep_path))
    rep.init_run_meta("rep-dedup", 1, cfg_rep)
    gw_rep = Gateway(rep, cfg_rep)
    try:
        asyncio.run(gw_rep.complete(req))
        rep.commit()
        row = rep.query_one("SELECT request_json FROM llm_calls ORDER BY id DESC LIMIT 1")
        assert row is not None
        assert '"_ref"' in str(row["request_json"])
        # Replayed output DB MUST contain the referenced prompt_blobs and inflate cleanly!
        inflated = json.loads(inflate_prompt_refs(rep.conn, str(row["request_json"]), has_blob_table=True))
        assert inflated["system"] == long_sys
        assert inflated["user"] == long_usr
        assert int(rep.scalar("SELECT COUNT(*) FROM prompt_blobs")) == 2
        assert int(rep.scalar("SELECT COUNT(*) FROM prompt_blob_refs")) == 2
    finally:
        gw_rep.close()
        rep.close()


def test_adaptive_semaphore_aimd_and_validation():
    with pytest.raises(ValueError):
        validate_adaptive_concurrency_config({"enabled": True, "max_limit": None})
    with pytest.raises(ValueError):
        validate_adaptive_concurrency_config({"enabled": True, "min_limit": 10, "max_limit": 5})

    gate = PriorityProviderGate(
        10,
        adaptive_cfg={
            "enabled": True, "initial": 10, "min_limit": 2, "max_limit": 32,
            "overload_ratio_threshold": 0.10, "slow_latency_ms": 500,
            "backoff_factor": 0.7, "ramp_cap": 16, "cooldown_rounds": 2,
        },
    )
    # One clean round of 16 -> ramp +1 (10 -> 11).
    for _ in range(16):
        gate.record_outcome(latency_ms=50, overloaded=False)
    assert gate.capacity == 11
    # Next clean round -> ramp +2 (11 -> 13).
    for _ in range(16):
        gate.record_outcome(latency_ms=50, overloaded=False)
    assert gate.capacity == 13
    # Overloaded round -> backoff 0.7x (int(13 * 0.7) = 9) + 2-round cooldown.
    for i in range(16):
        gate.record_outcome(latency_ms=50, overloaded=(i < 4))
    assert gate.capacity == 9
    # Two cooldown rounds keep capacity steady at 9.
    for _ in range(32):
        gate.record_outcome(latency_ms=50, overloaded=False)
    assert gate.capacity == 9
    # Next clean round ramps again (+1 -> 10).
    for _ in range(16):
        gate.record_outcome(latency_ms=50, overloaded=False)
    assert gate.capacity == 10

    async def _exercise_release():
        await gate.acquire(1)
        await gate.release(latency_ms=10, overloaded=False)

    asyncio.run(_exercise_release())


def test_adaptive_gate_release_dispatches_queued_waiter_below_round_size():
    gate = PriorityProviderGate(
        1,
        adaptive_cfg={
            "enabled": True,
            "initial": 1,
            "min_limit": 1,
            "max_limit": 4,
            "overload_ratio_threshold": 0.10,
            "slow_latency_ms": 500,
            "backoff_factor": 0.7,
            "ramp_cap": 4,
            "cooldown_rounds": 1,
        },
    )

    async def _run():
        await gate.acquire(1)
        waiter = asyncio.create_task(gate.acquire(1))
        await asyncio.sleep(0)
        assert gate.active == 1 and gate.queued == 1
        # Releasing with latency_ms before reaching round_size=16 MUST still wake the queued waiter!
        await gate.release(latency_ms=25.0, overloaded=False)
        await asyncio.wait_for(waiter, timeout=1.0)
        assert gate.active == 1 and gate.queued == 0
        await gate.release(latency_ms=25.0, overloaded=False)
        assert gate.active == 0 and gate.queued == 0

    asyncio.run(_run())


def test_gateway_live_release_feeds_adaptive_gate_metrics(tmp_path: Path):
    import time

    from llm.adapters import AdapterHTTPError, AdapterResult
    from llm.gateway import Gateway, LLMRequest, _RouteAttemptFailed

    store = Store(str(tmp_path / "gw_aimd.db"))
    try:
        cfg = {
            "engine_semantics_version": 30,
            "llm": {
                "default_route": {"provider": "openrouter", "model": "test/model"},
                "providers": {
                    "openrouter": {
                        "kind": "openai_compat",
                        "base_url": "http://127.0.0.1:9",
                        "auth": "none",
                        "concurrency": 4,
                    }
                },
                "max_in_flight": 4,
                "provider_retries": 0,
                "rate_limit_backoff_s": [0.01],
                "adaptive_concurrency": {
                    "enabled": True,
                    "initial": 4,
                    "min_limit": 1,
                    "max_limit": 8,
                    "overload_ratio_threshold": 0.10,
                    "slow_latency_ms": 5000,
                    "backoff_factor": 0.5,
                    "ramp_cap": 4,
                    "cooldown_rounds": 1,
                },
            },
        }
        store.init_run_meta("gw-aimd", 1, cfg)
        gw = Gateway(store, cfg)
        recorded: list[tuple[float | None, bool]] = []
        gate = gw.provider_gates["openrouter"]
        orig_release = gate.release

        async def _spy_release(*, latency_ms=None, overloaded=False):
            recorded.append((latency_ms, overloaded))
            await orig_release(latency_ms=latency_ms, overloaded=overloaded)

        gate.release = _spy_release  # type: ignore[method-assign]

        async def _fake_ok(*args, **kwargs):
            return AdapterResult(
                text='{"reasoning":"ok","actions":[{"type":"do_nothing"}]}',
                in_tokens=5,
                out_tokens=3,
                raw={"fake": True},
            )

        gw.adapters["openrouter"].complete = _fake_ok  # type: ignore[method-assign]

        async def _run():
            req = LLMRequest(tick=1, role="citizen", purpose="decision", system="sys", user="usr-1")
            await gw.complete(req)
            assert len(recorded) == 1
            assert recorded[0][0] is not None and recorded[0][0] >= 0.0
            assert recorded[0][1] is False

            # Exercise overloaded path through _call_live_target as well.
            global_recorded: list[tuple[float | None, bool]] = []
            orig_g_release = gw.global_gate.release

            async def _spy_global(*, latency_ms=None, overloaded=False):
                global_recorded.append((latency_ms, overloaded))
                await orig_g_release(latency_ms=latency_ms, overloaded=overloaded)

            gw.global_gate.release = _spy_global  # type: ignore[method-assign]

            async def _fail_429(*args, **kwargs):
                raise AdapterHTTPError(429, "openrouter", "rate limited")

            gw.adapters["openrouter"].complete = _fail_429  # type: ignore[method-assign]
            plan = gw.route_plan(req)
            with pytest.raises(_RouteAttemptFailed) as exc_info:
                await gw._call_live_target(
                    plan,
                    plan.targets[0],
                    req,
                    [{"role": "user", "content": "x"}],
                    0.0,
                    "",
                    time.monotonic() + 30.0,
                )
            assert isinstance(exc_info.value.error, AdapterHTTPError)
            assert len(global_recorded) == 1
            assert global_recorded[0][0] is not None and global_recorded[0][1] is True
            assert recorded[-1][0] is not None and recorded[-1][1] is True

        asyncio.run(_run())
        gw.close()
    finally:
        store.close()


def test_prompt_dedup_preserves_inline_oracle_envelopes(tmp_path: Path):
    from llm.gateway import Gateway, LLMRequest

    db_path = tmp_path / "oracle_inline.db"
    cfg = {
        "engine_semantics_version": 30,
        "llm": {
            "default_route": {"provider": "mock", "model": "mock-1"},
            "prompt_dedup": {"enabled": True, "min_chunk_length": 40},
        },
    }
    store = Store(str(db_path))
    store.init_run_meta("oracle-inline", 1, cfg)
    gw = Gateway(store, cfg)
    try:
        long_sys = "O" * 120
        long_usr = json.dumps({"tick": 1, "world": {"inflation": 0.02}, "pad": "P" * 100}, separators=(",", ":"))
        for purpose in ("oracle_plan", "oracle"):
            req = LLMRequest(tick=1, role="oracle", purpose=purpose, system=long_sys, user=long_usr)
            asyncio.run(gw.complete(req))
        cit_req = LLMRequest(tick=1, role="citizen", purpose="decision", system=long_sys, user=long_usr)
        asyncio.run(gw.complete(cit_req))
        store.commit()

        oracle_rows = store.query("SELECT purpose, request_json FROM llm_calls WHERE role='oracle' ORDER BY id")
        assert len(oracle_rows) == 2
        for row in oracle_rows:
            doc = json.loads(row["request_json"])
            assert isinstance(doc["system"], str) and doc["system"] == long_sys
            assert isinstance(doc["user"], str) and doc["user"] == long_usr
            assert '"_ref"' not in row["request_json"]

        cit_row = store.query_one("SELECT request_json FROM llm_calls WHERE role='citizen' LIMIT 1")
        assert cit_row is not None and '"_ref"' in str(cit_row["request_json"])
    finally:
        gw.close()
        store.close()
