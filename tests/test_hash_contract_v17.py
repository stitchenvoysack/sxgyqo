# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Verification tests for Semantics 30, migrations v036-v041, and hash-contract-v17."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from engine.migrations import registry as migration_registry
from engine.migrations.v036_memory_lineage_and_embeddings import verify as v036_verify
from engine.migrations.v037_prompt_dedup_and_cache_telemetry import verify as v037_verify
from engine.migrations.v038_reflexes_and_interrupt_masks import verify as v038_verify
from engine.migrations.v039_fiscal_policy_state import verify as v039_verify
from engine.migrations.v040_call_auction_clears import verify as v040_verify
from engine.migrations.v041_social_trust_and_hot_v2 import verify as v041_verify
from engine.schema import SCHEMA_VERSION
from engine.semantics import (
    CURRENT_ENGINE_SEMANTICS_VERSION,
    EXTERNAL_RESEARCH_SEMANTICS_VERSION,
    SUPPORTED_ENGINE_SEMANTICS,
    is_external_research_semantics,
)
from engine.store import Store
from research.hashing import (
    EXTERNAL_RESEARCH_CONTRACT_PATH,
    HashContractError,
    LIVING_INST_CONTRACT_PATH,
    canonical_hashes,
    contract_row_filter,
    load_hash_contract,
    table_digest,
    verify_hash_contract,
)


def test_semantics30_constants_and_helper():
    assert EXTERNAL_RESEARCH_SEMANTICS_VERSION == 30
    assert CURRENT_ENGINE_SEMANTICS_VERSION == 30
    assert 30 in SUPPORTED_ENGINE_SEMANTICS
    assert is_external_research_semantics(30) is True
    assert is_external_research_semantics(29) is False
    assert is_external_research_semantics({"engine_semantics_version": 30}) is True
    assert is_external_research_semantics({"engine_semantics_version": 29}) is False
    assert is_external_research_semantics(None) is False
    assert is_external_research_semantics({}) is False


def test_fresh_v41_schema_and_hash_contract_v17(tmp_path: Path):
    store = Store(str(tmp_path / "sem30.db"))
    try:
        store.init_run_meta("sem30", 42, {"engine_semantics_version": 30})
        assert SCHEMA_VERSION == 41
        for fn in (v036_verify, v037_verify, v038_verify, v039_verify, v040_verify, v041_verify):
            fn(store.conn)
        verified = verify_hash_contract(store)
        assert verified["contract_id"] == "hash-contract-v17"
        assert {
            "memory_consolidation_state",
            "memory_embeddings",
            "agent_reflex_rules",
            "agent_reflex_state",
            "agent_interrupt_subscriptions",
            "fiscal_tax_schedules",
            "fiscal_saez_state",
            "call_auction_clears",
            "social_trust_edges",
        } <= set(verified["tables"]["authoritative"])
        assert {
            "embedding_cache",
            "prompt_blobs",
            "prompt_blob_refs",
        } <= set(verified["tables"]["excluded"])
        hashes = canonical_hashes(store)
        assert hashes["contract_id"] == "hash-contract-v17"
    finally:
        store.close()


def test_v35_to_v41_upgrade_idempotent_and_v16_compatible(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "sem29.db"
    original = migration_registry._MIGRATIONS
    before_v36 = tuple(m for m in original if m.version <= 35)
    with monkeypatch.context() as old:
        old.setattr(migration_registry, "_MIGRATIONS", before_v36)
        old.setattr("engine.schema.SCHEMA_VERSION", 35)
        old.setattr("engine.store.SCHEMA_VERSION", 35)
        s_old = Store(str(db_path))
        s_old.init_run_meta("sem29", 7, {"engine_semantics_version": 29})
        s_old.execute(
            "INSERT INTO llm_calls(tick, agent_id, role, model, cached, response_json) "
            "VALUES (1, NULL, 'system', 'fake', 1, ?)",
            (json.dumps({"cached_in_tokens": 123, "text": "ok"}),),
        )
        s_old.commit()
        v16_pre = table_digest(s_old, "commons_feed_policies", contract=load_hash_contract(LIVING_INST_CONTRACT_PATH))
        s_old.close()

    # Reopen on v41 binary: migrates cleanly and backfills cached_in_tokens.
    s_new = Store(str(db_path))
    try:
        assert int(s_new.scalar("SELECT schema_version FROM run_meta WHERE id=1")) == 41
        assert int(s_new.scalar("SELECT cached_in_tokens FROM llm_calls LIMIT 1")) == 123
        v16_verified = verify_hash_contract(s_new, load_hash_contract(LIVING_INST_CONTRACT_PATH))
        assert v16_verified["contract_id"] == "hash-contract-v16"
        v16_post = table_digest(s_new, "commons_feed_policies", contract=load_hash_contract(LIVING_INST_CONTRACT_PATH))
        assert v16_post["sha256"] == v16_pre["sha256"]
        assert "NOT (policy_key='hot' AND version=2)" in contract_row_filter(
            "commons_feed_policies", load_hash_contract(LIVING_INST_CONTRACT_PATH)
        )
        assert "36,37,38,39,40,41" in contract_row_filter(
            "schema_migrations", load_hash_contract(LIVING_INST_CONTRACT_PATH)
        )
    finally:
        s_new.close()

    # Reopen again: idempotent (no new migrations applied).
    s_again = Store(str(db_path))
    try:
        assert int(s_again.scalar("SELECT MAX(version) FROM schema_migrations")) == 41
    finally:
        s_again.close()


def test_populated_v36_table_rejected_under_v16_contract(tmp_path: Path):
    store = Store(str(tmp_path / "guard.db"))
    try:
        store.init_run_meta("guard", 1, {"engine_semantics_version": 29})
        store.execute(
            "INSERT INTO fiscal_saez_state("
            "tick, sample_count, tau_std, instant_elasticity, ema_elasticity, "
            "log_z0, estimation_status, observations_json, derived_rates_json, state_sha256"
            ") VALUES (1, 0, 0.0, NULL, 0.25, 0.0, 'warmup_insufficient_samples', '[]', '[]', ?)",
            ("a" * 64,),
        )
        store.commit()
        with pytest.raises(HashContractError, match="hash-contract-v17"):
            verify_hash_contract(store, load_hash_contract(LIVING_INST_CONTRACT_PATH))
        # Also verify immutability trigger on fiscal_saez_state.
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            store.execute("UPDATE fiscal_saez_state SET sample_count=1 WHERE id=1")
        with pytest.raises(sqlite3.IntegrityError, match="permanent"):
            store.execute("DELETE FROM fiscal_saez_state WHERE id=1")
        # Semantics 30 DB must reject v16 contract.
        store.set_meta(config_json=json.dumps({"engine_semantics_version": 30}))
        with pytest.raises(HashContractError, match="Semantics 30 requires hash-contract-v17"):
            verify_hash_contract(store, load_hash_contract(LIVING_INST_CONTRACT_PATH))
        assert load_hash_contract(EXTERNAL_RESEARCH_CONTRACT_PATH)["id"] == "hash-contract-v17"
    finally:
        store.close()
