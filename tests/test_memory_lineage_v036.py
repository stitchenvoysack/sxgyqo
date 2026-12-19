# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Tests for Spec 01: memory lineage DAG, rollup entities, last_accessed_tick, cooldown, and Q15 embeddings."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from agents.memory import (
    Memory,
    compute_lineage_depth,
    dot_q15,
    merge_memory_entities,
    normalize_micro_units,
    quantize_q15_unit_vector,
    unpack_q15_vector,
)
from engine.ledger import Ledger
from engine.migrations import registry as migration_registry
from engine.store import Store, open_read_only_connection
from engine.world_state import WorldState


def _make_agent(store: Store, name: str = "Alice") -> int:
    return store.insert(
        "agents", name=name, kind="citizen", age=30, occupation="worker",
        health="healthy", alive=1, retired=0, population_tier="core",
    )


def _sem30_store(tmp_path: Path, name: str = "mem30.db", **memory_overrides):
    cfg = {
        "engine_semantics_version": 30,
        "memory": {
            "fts5_enabled": False,
            "preserve_entities_on_rollup": True,
            "recency_uses_last_accessed": True,
            "lineage_enabled": True,
            **memory_overrides,
        },
    }
    store = Store(str(tmp_path / name))
    store.init_run_meta(name, 42, cfg)
    return store, cfg


def test_entity_merge_and_lineage_depth_helpers():
    assert merge_memory_entities(['["bank:1","self"]', ["firm:2", "bank:1"]]) == [
        "self", "bank:1", "firm:2"
    ]
    assert compute_lineage_depth([]) == 0
    assert compute_lineage_depth([0, 2, 1]) == 3


def test_lineage_dag_and_cross_agent_rejection(tmp_path: Path):
    store, cfg = _sem30_store(tmp_path)
    try:
        a1 = _make_agent(store, "Alice")
        a2 = _make_agent(store, "Bob")
        mem = Memory(store, cfg)
        m1 = mem.observe(a1, 1, "deposited cash", entities=["self", "bank:1"])
        m2 = mem.observe(a1, 1, "bought bread", entities=["firm:2"])
        s1 = mem.observe(
            a1, 1, "daily summary", kind="summary",
            entities=merge_memory_entities([["self", "bank:1"], ["firm:2"]]),
            parent_ids=[m1, m2],
        )
        row = store.query_one("SELECT parent_memory_ids_json, depth, entities_json FROM memories WHERE id=?", (s1,))
        assert json.loads(row["parent_memory_ids_json"]) == sorted([m1, m2])
        assert int(row["depth"]) == 1
        assert json.loads(row["entities_json"]) == ["self", "bank:1", "firm:2"]

        # Weekly summary advances depth to 2.
        mem.weekly_rollup(a1, 7, "weekly recap", entities=["self", "bank:1"], parent_ids=[s1])
        wrow = store.query_one(
            "SELECT parent_memory_ids_json, depth, entities_json FROM memories WHERE agent_id=? AND kind='weekly_summary'",
            (a1,),
        )
        assert json.loads(wrow["parent_memory_ids_json"]) == [s1]
        assert int(wrow["depth"]) == 2
        assert json.loads(wrow["entities_json"]) == ["self", "bank:1"]

        # Cross-agent parent reference must fail closed.
        with pytest.raises(ValueError, match="cross-agent"):
            mem.observe(a2, 2, "illegal link", parent_ids=[m1])
        # Non-existent parent rejected.
        with pytest.raises(ValueError, match="does not exist"):
            mem.observe(a2, 2, "missing link", parent_ids=[999999])
    finally:
        store.close()


def test_weekly_rollup_many_sem29_vs_sem30(tmp_path: Path):
    s30, cfg30 = _sem30_store(tmp_path, "r30.db")
    s29 = Store(str(tmp_path / "r29.db"))
    cfg29 = {"engine_semantics_version": 29, "memory": {"fts5_enabled": False}}
    s29.init_run_meta("r29", 42, cfg29)
    try:
        a30 = _make_agent(s30)
        m30 = Memory(s30, cfg30)
        d1 = m30.observe(a30, 1, "sum 1", kind="summary", entities=["bank:5"])
        m30.weekly_rollup_many(7, [(a30, "wk", 2.0, ["bank:5", "self"], [d1])])
        r30 = s30.query_one("SELECT entities_json, depth FROM memories WHERE kind='weekly_summary'")
        assert json.loads(r30["entities_json"]) == ["self", "bank:5"]
        assert int(r30["depth"]) == 1

        a29 = _make_agent(s29)
        m29 = Memory(s29, cfg29)
        d2 = m29.observe(a29, 1, "sum 1", kind="summary", entities=["bank:5"])
        m29.weekly_rollup_many(7, [(a29, "wk", 2.0, ["bank:5", "self"], [d2])])
        r29 = s29.query_one("SELECT entities_json, depth FROM memories WHERE kind='weekly_summary'")
        assert r29["entities_json"] == "[]"
        assert int(r29["depth"]) == 0
    finally:
        s30.close()
        s29.close()


def test_last_accessed_tick_scoring_and_world_state_side_map(tmp_path: Path):
    store, cfg = _sem30_store(tmp_path, "acc.db")
    try:
        aid = _make_agent(store)
        mem = Memory(store, cfg)
        old_id = mem.observe(aid, 1, "important old memory", importance=1.0)
        new_id = mem.observe(aid, 10, "unaccessed newer memory", importance=1.0)
        # Touch the older memory at tick 20.
        store.update("memories", old_id, last_accessed_tick=20)
        store.commit()

        # Cold SQL path under Semantics 30: recently accessed older memory wins!
        res30 = mem.retrieve(aid, 20, k=2, mark_access=False)
        assert [r["id"] for r in res30] == [old_id, new_id]

        # Hydrated WorldState side-map path keeps 6-tuple shape and ranks identically.
        ws = WorldState(store, cfg)
        ws.hydrate(20, cohort_ids=[aid], include_memories=True)
        assert len(ws.recent_memories_by_agent[aid][0]) == 6
        assert ws.memory_last_accessed_by_id[old_id] == 20
        mem_ws = Memory(store, cfg, world_state=ws)
        res_ws = mem_ws.retrieve(aid, 20, k=2, mark_access=False)
        assert [r["id"] for r in res_ws] == [old_id, new_id]

        # Under Semantics 29, creation tick governs (newer wins).
        mem29 = Memory(store, {"engine_semantics_version": 29})
        res29 = mem29.retrieve(aid, 20, k=2, mark_access=False)
        assert [r["id"] for r in res29] == [new_id, old_id]
    finally:
        store.close()


def test_write_throttle_and_deterministic_tie_break(tmp_path: Path):
    store, cfg = _sem30_store(tmp_path, "throttle.db", last_access_write_interval_ticks=5)
    try:
        aid = _make_agent(store)
        mem = Memory(store, cfg)
        m1 = mem.observe(aid, 1, "equal alpha", importance=2.0)
        m2 = mem.observe(aid, 1, "equal beta", importance=2.0)
        # Deterministic tie-break: (-score, -tick, -id) -> higher id first.
        res = mem.retrieve(aid, 1, k=2, mark_access=True)
        assert [r["id"] for r in res] == [m2, m1]
        # Within 4 ticks, throttle skips DB update.
        mem.retrieve(aid, 4, k=2, mark_access=True)
        assert int(store.scalar("SELECT last_accessed_tick FROM memories WHERE id=?", (m1,))) == 1
        # At tick 6 (delta=5), update writes.
        mem.retrieve(aid, 6, k=2, mark_access=True)
        assert int(store.scalar("SELECT last_accessed_tick FROM memories WHERE id=?", (m1,))) == 6
    finally:
        store.close()


def test_consolidation_cooldown_and_noop_returns_true(tmp_path: Path):
    store, cfg = _sem30_store(
        tmp_path, "cool.db",
        consolidation_empty_streak_limit=2,
        consolidation_cooldown_ticks=16,
    )
    try:
        aid = _make_agent(store)
        mem = Memory(store, cfg)
        # Fixing AgentSociety v2 memory_runtime.py:520-521 bug: no-op returns True, zero streak.
        assert mem.record_consolidation_result(aid, 1, had_new_episodes=False, produced_output=False) is True
        assert mem.consolidation_allowed(aid, 2) is True
        assert store.query_one("SELECT * FROM memory_consolidation_state WHERE agent_id=?", (aid,)) is None

        # Two consecutive empty consolidation attempts trigger 16-tick cooldown.
        assert mem.record_consolidation_result(aid, 7, had_new_episodes=True, produced_output=False, max_source_mem_id=10) is False
        assert mem.consolidation_allowed(aid, 8) is True
        assert mem.record_consolidation_result(aid, 14, had_new_episodes=True, produced_output=False, max_source_mem_id=12) is False
        assert mem.consolidation_allowed(aid, 29) is False
        assert mem.consolidation_allowed(aid, 30) is True

        # Successful output resets streak and cooldown.
        assert mem.record_consolidation_result(aid, 30, had_new_episodes=True, produced_output=True, max_source_mem_id=15) is True
        row = store.query_one("SELECT empty_streak, cooldown_until_tick FROM memory_consolidation_state WHERE agent_id=?", (aid,))
        assert int(row["empty_streak"]) == 0
        assert int(row["cooldown_until_tick"]) == 0
    finally:
        store.close()


def test_quantized_embeddings_cache_isolation_and_config_validation(tmp_path: Path):
    # Config validation rejections.
    for bad in (
        {"last_access_write_interval_ticks": True},
        {"embeddings": {"enabled": True, "model_id": "", "dimensions": 32}},
        {"embeddings": {"enabled": False, "dimensions": 10}},
        {"embeddings": {"enabled": False, "hybrid_weights": {"recency": 1, "importance": 1, "relevance": 1}}},
    ):
        s_bad = Store(str(tmp_path / f"bad_{abs(hash(str(bad)))}.db"))
        try:
            with pytest.raises(ValueError):
                Memory(s_bad, {"engine_semantics_version": 30, "memory": bad})
        finally:
            s_bad.close()

    # Zero-range safe normalization.
    assert normalize_micro_units([5, 5, 5]) == [0, 0, 0]
    q = quantize_q15_unit_vector([3.0, 4.0] + [0.0] * 30, 32)
    u = unpack_q15_vector(q, 32)
    assert dot_q15(u, u) > 0

    calls = {"count": 0}

    def fake_encoder(text: str) -> list[float]:
        calls["count"] += 1
        vec = [0.0] * 32
        if "bank" in text or "deposit" in text:
            vec[0] = 1.0
        else:
            vec[1] = 1.0
        return vec

    store, cfg = _sem30_store(
        tmp_path, "emb.db",
        embeddings={
            "enabled": True,
            "model_id": "test-q15-v1",
            "dimensions": 32,
            "hybrid_weights": {"recency": 2000, "importance": 1000, "relevance": 7000},
            "top_k_multiplier": 5,
        },
    )
    try:
        a1 = _make_agent(store, "Alice")
        a2 = _make_agent(store, "Bob")
        mem = Memory(store, cfg, embedding_encoder=fake_encoder)
        m_bank = mem.observe(a1, 1, "bank deposit rumor")
        m_bank_dup = mem.observe(a1, 1, "bank deposit rumor")  # cache hit!
        assert calls["count"] == 1
        m_food = mem.observe(a1, 1, "grocery bread purchase")
        mem.observe(a2, 1, "bob private bank secret")
        # Query hits bank memories before food, never leaks Bob's memory.
        res = mem.retrieve(a1, 2, k=3, query_text="bank inquiry", mark_access=False)
        assert [r["id"] for r in res] == [m_bank_dup, m_bank, m_food]
        assert Ledger(store).reconcile()[0] is True

        # Dimension mismatch rejected.
        with pytest.raises(ValueError, match="dimension mismatch"):
            quantize_q15_unit_vector([1.0, 2.0], 32)
    finally:
        store.close()


def test_observe_many_captures_embeddings_for_8_and_10_tuples(tmp_path: Path):
    def fake_encoder(text: str) -> list[float]:
        vec = [0.0] * 32
        vec[0 if "bank" in text else 1] = 1.0
        return vec

    store, cfg = _sem30_store(
        tmp_path,
        "emb_many.db",
        embeddings={
            "enabled": True,
            "model_id": "test-q15-v1",
            "dimensions": 32,
            "hybrid_weights": {"recency": 2000, "importance": 1000, "relevance": 7000},
            "top_k_multiplier": 5,
        },
    )
    try:
        aid = _make_agent(store, "Alice")
        mem = Memory(store, cfg, embedding_encoder=fake_encoder)
        # 8-tuple legacy batch
        mem.observe_many([
            (aid, 1, "observation", "bank wire arrived", 1.0, "[]", 1, 0),
            (aid, 1, "observation", "bought apples", 1.0, "[]", 1, 0),
        ])
        # 10-tuple lineage batch
        mem.observe_many([
            (aid, 2, "summary", "bank weekly summary", 1.5, '["bank:1"]', 2, 0, "[]", 1),
        ])
        assert int(store.scalar("SELECT COUNT(*) FROM memory_embeddings")) == 3
        res = mem.retrieve(aid, 3, k=3, query_text="bank transfer", mark_access=False)
        assert "bank" in res[0]["text"]
        assert "bank" in res[1]["text"]
    finally:
        store.close()


def test_runtime_embeddings_deterministic_hash_encoder_and_fail_closed(tmp_path: Path):
    # Unsupported model_id with enabled=True and no injected encoder MUST fail closed.
    s_bad, cfg_bad = _sem30_store(
        tmp_path,
        "emb_unsupported.db",
        embeddings={"enabled": True, "model_id": "external-unwired-v1", "dimensions": 32},
    )
    try:
        with pytest.raises(ValueError, match="requires an explicit embedding_encoder"):
            Memory(s_bad, cfg_bad)
    finally:
        s_bad.close()

    # Built-in deterministic-hash-q15 auto-binds without external injection and works end-to-end.
    store, cfg = _sem30_store(
        tmp_path,
        "emb_builtin.db",
        embeddings={
            "enabled": True,
            "model_id": "deterministic-hash-q15",
            "dimensions": 32,
            "hybrid_weights": {"recency": 1000, "importance": 1000, "relevance": 8000},
            "top_k_multiplier": 5,
        },
    )
    try:
        aid = _make_agent(store, "Alice")
        mem = Memory(store, cfg)
        assert mem.embedding_encoder is not None
        mem.observe(aid, 1, "deposited savings at national bank vault")
        mem.observe(aid, 1, "bought fresh sourdough bread at corner bakery")
        assert int(store.scalar("SELECT COUNT(*) FROM memory_embeddings")) == 2
        res = mem.retrieve(aid, 2, k=2, query_text="national bank vault savings", mark_access=False)
        assert "bank" in res[0]["text"]
    finally:
        store.close()


def test_schema_v35_readonly_compatibility(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "old35.db"
    original = migration_registry._MIGRATIONS
    before_v36 = tuple(m for m in original if m.version <= 35)
    with monkeypatch.context() as old:
        old.setattr(migration_registry, "_MIGRATIONS", before_v36)
        old.setattr("engine.schema.SCHEMA_VERSION", 35)
        old.setattr("engine.store.SCHEMA_VERSION", 35)
        s_old = Store(str(db_path))
        s_old.init_run_meta("old35", 1, {"engine_semantics_version": 29})
        aid = _make_agent(s_old)
        s_old.insert(
            "memories", agent_id=aid, tick=1, kind="observation",
            text="legacy obs", importance=1.0, entities_json="[]",
            last_accessed_tick=1, demoted=0,
        )
        s_old.commit()
        s_old.close()

    conn = open_read_only_connection(str(db_path))
    try:
        conn.row_factory = sqlite3.Row

        class _RO:
            read_only = True
            def query(self, sql, params=()): return conn.execute(sql, params).fetchall()
            def query_one(self, sql, params=()): return conn.execute(sql, params).fetchone()
            def query_tuples(self, sql, params=()): return conn.execute(sql, params).fetchall()

        mem = Memory(_RO(), {"engine_semantics_version": 29})
        got = mem.retrieve(aid, 5, k=5, mark_access=False)
        assert len(got) == 1
        assert got[0]["text"] == "legacy obs"
    finally:
        conn.close()


def test_weekly_rollup_prompt_omits_lineage_metadata_and_readonly_custom_encoder_allowed(tmp_path: Path):
    import asyncio
    from types import SimpleNamespace
    from agents.runtime import AgentRuntime

    for sem_ver in (29, 30):
        store = Store(str(tmp_path / f"wk_{sem_ver}.db"))
        cfg = {
            "engine_semantics_version": sem_ver,
            "memory": {
                "fts5_enabled": False,
                "weekly_rollup_every": 7,
                "lineage_enabled": True,
                "preserve_entities_on_rollup": True,
            },
            "llm": {"memory_max_tokens": 120},
        }
        store.init_run_meta(f"wk-{sem_ver}", 7, cfg)
        try:
            aid = _make_agent(store, "Alice")
            mem = Memory(store, cfg)
            d1 = mem.observe(aid, 1, "day one summary", kind="summary", importance=2.0, entities=["bank:1"])
            store.commit()

            captured_reqs = []

            class _FakeGW:
                async def complete(self, req, schema_hint=None):
                    captured_reqs.append(req)
                    return SimpleNamespace(parsed={"summary": "weekly synthesis", "importance": 2.5})

            rt = object.__new__(AgentRuntime)
            rt.store = store
            rt.config = cfg
            rt.mem = mem
            rt.gw = _FakeGW()
            rt.e = SimpleNamespace(engine_semantics_version=sem_ver, config=cfg, store=store)

            asyncio.run(rt.compress_memories(7))
            assert len(captured_reqs) == 1
            weekly_items = captured_reqs[0].context["weekly_summaries"]
            assert len(weekly_items) == 1
            assert set(weekly_items[0].keys()) == {"tick", "text", "importance"}
            assert "id" not in captured_reqs[0].user
            assert "entities_json" not in captured_reqs[0].user

            wrow = store.query_one(
                "SELECT parent_memory_ids_json, depth, entities_json FROM memories WHERE agent_id=? AND kind='weekly_summary'",
                (aid,),
            )
            assert wrow is not None
            if sem_ver == 30:
                assert json.loads(wrow["parent_memory_ids_json"]) == [d1]
                assert int(wrow["depth"]) == 1
                assert json.loads(wrow["entities_json"]) == ["bank:1"]
            else:
                assert int(wrow["depth"]) == 0
                assert wrow["entities_json"] == "[]"
        finally:
            store.close()

    # Read-only stores with custom embedding model_id must not fail construction without an encoder.
    ro_path = tmp_path / "ro_custom_emb.db"
    init_s = Store(str(ro_path))
    init_s.close()
    ro_s = Store(str(ro_path), read_only=True)
    try:
        mem_ro = Memory(
            ro_s,
            {
                "engine_semantics_version": 30,
                "memory": {"embeddings": {"enabled": True, "model_id": "custom-offline-model", "dimensions": 32}},
            },
        )
        assert mem_ro.embedding_encoder is None
    finally:
        ro_s.close()
