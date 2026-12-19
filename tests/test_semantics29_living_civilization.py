"""End-to-end Milestone 1 tests for Semantics 29 (Living Civilization v1).

Covers:
- Semantics 29 boundary & frozen Semantics 1-28 replay metadata + hash-contract-v16
- 8 typed urban building templates + automatic concentric street-grid ring expansion
- Hospital + medical-credential staffing causal coupling to illness/mortality hazard
- Dynamic post-genesis university founding (`found_university`) & scholarships (`fund_scholarship`)
- Multi-city growth (`charter_city`) & inter-city trade/migration corridors (`build_corridor`)
- External citizen parity (urban/university/city/legal actions) & invite-code onboarding
- Founding Town 75-citizen profile, CLI model presets (`scripted`/`local`/`mixed`), and exact replay
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from agents.citizen_actions import citizen_world_action_types
from arena.civilization_cli import build_founding_town_config, summarize_world_state
from engine.actions import ActionExecutor
from engine.ledger import Leg, SYS_EXTERNAL
from engine.legacy_replay import (
    FROZEN_PRE_CIV_BOUNDARY,
    is_frozen_pre_civilization_semantics,
    legacy_replay_metadata,
)
from engine.semantics import (
    CURRENT_ENGINE_SEMANTICS_VERSION,
    FROZEN_LEGACY_MAX_SEMANTICS_VERSION,
    LIVING_CIVILIZATION_SEMANTICS_VERSION,
    SUPPORTED_ENGINE_SEMANTICS,
    is_living_civilization,
)
from engine.store import Store
from research.hashing import HashContractError, verify_hash_contract
from server.app import create_app
from world.bootstrap import open_run
from world.replay_verify import verify_replay


def _grant_cash(economy, tick: int, account_id: int, cents: int) -> None:
    currency = str(
        economy.store.scalar("SELECT currency_code FROM accounts WHERE id=?", (account_id,), default="NSD")
        or "NSD"
    )
    ext = economy.ledger.ensure_system_account(SYS_EXTERNAL, currency_code=currency)
    economy.ledger.post(
        tick,
        "test_endowment",
        [Leg(account_id, cents, "test endowment"), Leg(ext, -cents, "test offset")],
        memo="test grant",
    )


@pytest.fixture()
def founding_world(tmp_path: Path):
    cfg = build_founding_town_config("runs/founding-town.yaml", citizens=64, models="scripted")
    cfg["checkpoint_every"] = 0
    cfg["external_gateway"]["public_join"]["passport_db_path"] = str(tmp_path / "passports.db")
    store, world, run_id = open_run(cfg, None, None, data_dir=tmp_path)
    try:
        yield store, world, cfg, run_id
    finally:
        world.close()


def test_semantics29_constants_legacy_boundary_and_hash_contract(founding_world):
    store, world, cfg, _ = founding_world
    assert LIVING_CIVILIZATION_SEMANTICS_VERSION == 29
    assert FROZEN_LEGACY_MAX_SEMANTICS_VERSION == 28
    assert CURRENT_ENGINE_SEMANTICS_VERSION >= LIVING_CIVILIZATION_SEMANTICS_VERSION
    assert LIVING_CIVILIZATION_SEMANTICS_VERSION in SUPPORTED_ENGINE_SEMANTICS
    assert is_living_civilization(cfg) is True
    assert is_living_civilization(28) is False
    assert is_frozen_pre_civilization_semantics({"engine_semantics_version": 28}) is True
    assert is_frozen_pre_civilization_semantics(cfg) is False
    assert FROZEN_PRE_CIV_BOUNDARY == "legacy/semantics-1-28"

    meta = legacy_replay_metadata(cfg)
    assert meta["boundary"] == "living-civilization-v1"
    assert meta["frozen_replay_only"] is False
    assert meta["engine_semantics_version"] == 29

    contract = verify_hash_contract(store)
    assert contract["contract_id"] == "hash-contract-v16"
    assert {"city_charters", "city_corridors", "education_scholarships"} <= set(
        contract["tables"]["authoritative"]
    )
    assert "external_invite_codes" in set(contract["tables"]["excluded"])


def test_typed_urban_buildings_dynamic_ring_expansion_and_rejections(founding_world):
    store, world, _cfg, _ = founding_world
    e = world.economy
    ex = ActionExecutor(e)

    # Ring 0 starts with 12 street-grid parcels (5 commercial, 4 residential, 3 civic).
    region_id = e.regions.primary_region_id()
    assert region_id is not None
    ring0 = store.query("SELECT * FROM urban_parcels WHERE region_id=? ORDER BY id", (region_id,))
    assert len(ring0) == 12
    assert {r["zone_key"] for r in ring0} == {"commercial", "residential", "civic"}

    # Pick 3 active firms with living founders in the founding city.
    firms = store.query(
        "SELECT f.* FROM firms f JOIN agents a ON a.id=f.founder_agent_id "
        "WHERE f.region_id=? AND f.status IN ('private','listed') AND a.alive=1 "
        "ORDER BY f.id LIMIT 4",
        (region_id,),
    )
    assert len(firms) >= 4
    for f in firms:
        _grant_cash(e, 1, int(f["account_id"]), 500_000)

    civic_parcels = [r for r in ring0 if r["zone_key"] == "civic"]
    res_parcels = [r for r in ring0 if r["zone_key"] == "residential"]
    comm_parcels = [r for r in ring0 if r["zone_key"] == "commercial"]

    # Wrong zone must be rejected without touching ledger.
    bad = ex.execute_action(
        1,
        int(firms[0]["founder_agent_id"]),
        {
            "type": "construct_building",
            "firm_id": int(firms[0]["id"]),
            "parcel_id": int(comm_parcels[0]["id"]),
            "template_key": "housing",
            "request_key": "bad-zone-1",
        },
    )
    assert not bad["ok"]

    # Build a civic hospital (firm 0), civic university (firm 1), residential housing (firm 2).
    # Claiming 2 of 3 civic parcels leaves 1 vacant civic parcel (<= 2), triggering Ring 1 auto-expansion!
    r_hosp = ex.execute_action(
        1,
        int(firms[0]["founder_agent_id"]),
        {
            "type": "construct_building",
            "firm_id": int(firms[0]["id"]),
            "parcel_id": int(civic_parcels[0]["id"]),
            "template_key": "hospital",
            "request_key": "build-hosp-1",
        },
    )
    assert r_hosp["ok"], r_hosp
    assert r_hosp["template_key"] == "hospital"
    assert r_hosp["cost_cents"] == 120_000

    # Idempotent retry returns the exact same project.
    r_hosp_retry = ex.execute_action(
        1,
        int(firms[0]["founder_agent_id"]),
        {
            "type": "construct_building",
            "firm_id": int(firms[0]["id"]),
            "parcel_id": int(civic_parcels[0]["id"]),
            "template_key": "hospital",
            "request_key": "build-hosp-1",
        },
    )
    assert r_hosp_retry["ok"] and r_hosp_retry["idempotent_retry"] is True
    assert r_hosp_retry["project_id"] == r_hosp["project_id"]

    # Auto-expansion already triggered because vacant civic dropped to 2 (<= MIN_VACANT_PER_ZONE).
    ring1_parcels = store.query(
        "SELECT * FROM urban_parcels WHERE region_id=? AND parcel_key LIKE '%:ring:1:%'",
        (region_id,),
    )
    assert len(ring1_parcels) == 8
    assert store.scalar("SELECT COUNT(*) FROM events WHERE kind='urban_ring_expanded'") >= 1

    # Ring 1 parcels carry scarcity pricing (+10% over Ring 0).
    ring1_res = [r for r in ring1_parcels if r["zone_key"] == "residential"][0]
    r_housing = ex.execute_action(
        1,
        int(firms[2]["founder_agent_id"]),
        {
            "type": "construct_building",
            "firm_id": int(firms[2]["id"]),
            "parcel_id": int(ring1_res["id"]),
            "template_key": "housing",
            "request_key": "build-housing-r1",
        },
    )
    assert r_housing["ok"], r_housing
    assert r_housing["cost_cents"] == 66_000  # 60,000 * 1.10

    # Build a civic university on Ring 0 civic parcel 1.
    r_univ = ex.execute_action(
        1,
        int(firms[1]["founder_agent_id"]),
        {
            "type": "construct_building",
            "firm_id": int(firms[1]["id"]),
            "parcel_id": int(civic_parcels[1]["id"]),
            "template_key": "university",
            "request_key": "build-univ-1",
        },
    )
    assert r_univ["ok"], r_univ

    # Finalize after 5 ticks -> all 3 buildings complete with real building_type metadata.
    e.urban.finalize(6)
    building_types = {
        json.loads(str(r["metadata_json"] or "{}")).get("building_type")
        for r in store.query(
            "SELECT metadata_json FROM places WHERE owner_type='firm' AND owner_id IN (?,?,?) AND active=1",
            (int(firms[0]["id"]), int(firms[1]["id"]), int(firms[2]["id"])),
        )
    }
    assert {"hospital", "university", "residential_housing"} <= building_types
    ok, diag = e.ledger.reconcile()
    assert ok, diag


def test_dynamic_university_scholarships_and_hospital_mortality_coupling(founding_world):
    store, world, _cfg, _ = founding_world
    e = world.economy
    ex = ActionExecutor(e)
    region_id = e.regions.primary_region_id()
    assert region_id is not None

    # Select a non-health firm to found a dynamic Medicine university at tick 2.
    firm = store.query_one(
        "SELECT f.* FROM firms f JOIN agents a ON a.id=f.founder_agent_id "
        "WHERE f.region_id=? AND f.sector NOT IN ('health','insurance') "
        "AND f.status IN ('private','listed') AND a.alive=1 ORDER BY f.id LIMIT 1",
        (region_id,),
    )
    assert firm is not None
    founder_id = int(firm["founder_agent_id"])

    # Invalid required_minutes not divisible by session_minutes is rejected.
    bad_uni = ex.execute_action(
        2,
        founder_id,
        {
            "type": "found_university",
            "firm_id": int(firm["id"]),
            "major": "medicine",
            "school_key": "foundersburg-med",
            "seats": 10,
            "fee_per_session_cents": 2_000,
            "session_minutes": 60,
            "required_minutes": 100,
            "duration_ticks": 60,
            "request_key": "med-bad",
        },
    )
    assert not bad_uni["ok"]

    uni = ex.execute_action(
        2,
        founder_id,
        {
            "type": "found_university",
            "firm_id": int(firm["id"]),
            "major": "medicine",
            "school_key": "foundersburg-med",
            "seats": 10,
            "fee_per_session_cents": 2_000,
            "session_minutes": 60,
            "required_minutes": 120,
            "duration_ticks": 60,
            "request_key": "med-ok",
        },
    )
    assert uni["ok"], uni
    assert uni["curriculum_key"] == "major_medicine"
    program_id = int(uni["program_id"])

    # Endow a scholarship covering full tuition (2 sessions * 2,000 = 4,000 cents).
    donor = store.query_one(
        "SELECT id, checking_account_id FROM agents WHERE alive=1 AND kind='citizen' AND id<>? ORDER BY id LIMIT 1",
        (founder_id,),
    )
    assert donor is not None
    _grant_cash(e, 2, int(donor["checking_account_id"]), 100_000)

    sch = ex.execute_action(
        2,
        int(donor["id"]),
        {
            "type": "fund_scholarship",
            "program_id": program_id,
            "grant_per_student_cents": 4_000,
            "total_endowment_cents": 20_000,
            "request_key": "sch-1",
        },
    )
    assert sch["ok"], sch
    assert sch["remaining_cents"] == 20_000

    # Pick a student and drain their checking to $0 to prove scholarship unlocks enrollment!
    student = store.query_one(
        "SELECT id, checking_account_id FROM agents "
        "WHERE alive=1 AND kind='citizen' AND age>=18 AND region_id=? AND id NOT IN (?,?) ORDER BY id LIMIT 1",
        (region_id, founder_id, int(donor["id"])),
    )
    assert student is not None
    student_acct = int(student["checking_account_id"])
    cur_bal = e.ledger.balance(student_acct)
    if cur_bal > 0:
        ext = e.ledger.ensure_system_account(SYS_EXTERNAL, currency_code="NSD")
        e.ledger.transfer(2, student_acct, ext, cur_bal, kind="test_drain")
    assert e.ledger.balance(student_acct) == 0

    enr = ex.execute_action(
        2,
        int(student["id"]),
        {
            "type": "enroll_education",
            "student_id": int(student["id"]),
            "program_id": program_id,
            "request_key": "enr-sch-1",
        },
    )
    assert enr["ok"], enr
    assert enr["scholarship_cents"] == 4_000
    assert store.scalar("SELECT remaining_cents FROM education_scholarships WHERE id=?", (sch["scholarship_id"],)) == 16_000

    # Education invariants and ledger reconciliation must stay 100% green!
    e.education.check_invariants()
    ok, diag = e.ledger.reconcile()
    assert ok, diag

    # Verify hospital-mortality coupling: mark 4 patients sick, compare unstaffed vs MD-staffed hospital care!
    patients = store.query(
        "SELECT id FROM agents WHERE alive=1 AND kind='citizen' AND region_id=? ORDER BY id DESC LIMIT 4",
        (region_id,),
    )
    for p in patients:
        store.update("agents", int(p["id"]), health="sick", sick_since_tick=2)
    hosp_firm = store.query_one(
        "SELECT id FROM firms WHERE sector='health' AND status<>'bankrupt' AND region_id=? LIMIT 1",
        (region_id,),
    )
    assert hosp_firm is not None
    # Remove any genesis staff first to measure unstaffed baseline.
    store.execute("UPDATE employments SET status='ended', end_tick=2 WHERE firm_id=?", (int(hosp_firm["id"]),))
    care_unstaffed = e.lifecycle._regional_healthcare_protection(region_id)
    assert care_unstaffed <= 0.10

    # Award major:medicine credential to a healthy citizen and employ them at the hospital!
    doctor = store.query_one(
        "SELECT id FROM agents WHERE alive=1 AND kind='citizen' AND health='healthy' AND region_id=? LIMIT 1",
        (region_id,),
    )
    assert doctor is not None
    curr_id = int(store.scalar("SELECT id FROM education_curricula WHERE curriculum_key='major_medicine'"))
    # Create an active hospital employment for our doctor + record their MD credential.
    job_id = e.labor.post_job(2, int(hosp_firm["id"]), "doctor", 25_000)
    app_id = e.labor.apply_job(2, int(doctor["id"]), job_id)
    assert e.labor.hire(2, app_id)
    store.insert(
        "education_credentials",
        enrollment_id=int(enr["enrollment_id"]),
        student_id=int(doctor["id"]),
        curriculum_id=curr_id,
        awarded_tick=2,
    )
    care_staffed = e.lifecycle._regional_healthcare_protection(region_id)
    assert care_staffed >= 0.99, f"expected full care coverage with MD doctor, got {care_staffed}"


def test_charter_new_city_and_build_corridor_multi_city_growth(founding_world):
    store, world, _cfg, _ = founding_world
    e = world.economy
    ex = ActionExecutor(e)
    origin_id = e.regions.primary_region_id()
    assert origin_id is not None
    assert len(e.regions.region_state()) == 1

    pioneer = store.query_one(
        "SELECT id, checking_account_id FROM agents WHERE alive=1 AND kind='citizen' ORDER BY id LIMIT 1"
    )
    assert pioneer is not None
    pioneer_id = int(pioneer["id"])
    _grant_cash(e, 1, int(pioneer["checking_account_id"]), 1_000_000)

    # Too close to Foundersburg (0.30, 0.45) must fail closed.
    too_close = ex.execute_action(
        1,
        pioneer_id,
        {
            "type": "charter_city",
            "region_key": "too_close",
            "name": "Too Close Town",
            "x": 0.31,
            "y": 0.45,
            "specialization": ["manufacturing"],
            "request_key": "charter-close",
        },
    )
    assert not too_close["ok"]

    # Charter a new satellite city Harborview at (0.72, 0.32)!
    chartered = ex.execute_action(
        1,
        pioneer_id,
        {
            "type": "charter_city",
            "region_key": "harborview",
            "name": "Harborview",
            "x": 0.72,
            "y": 0.32,
            "specialization": ["manufacturing", "logistics"],
            "request_key": "charter-harborview",
        },
    )
    assert chartered["ok"], chartered
    new_city_id = int(chartered["region_id"])
    assert new_city_id != origin_id
    assert chartered["parcels_created"] == 12
    assert len(e.regions.region_state()) == 2

    # Idempotent retry returns the same chartered city without double-charging.
    retry = ex.execute_action(
        1,
        pioneer_id,
        {
            "type": "charter_city",
            "region_key": "harborview",
            "name": "Harborview",
            "x": 0.72,
            "y": 0.32,
            "specialization": ["manufacturing", "logistics"],
            "request_key": "charter-harborview",
        },
    )
    assert retry["ok"] and retry["idempotent_retry"] is True
    assert retry["region_id"] == new_city_id

    # Build a trade & transit corridor connecting Foundersburg <-> Harborview!
    corridor = ex.execute_action(
        2,
        pioneer_id,
        {
            "type": "build_corridor",
            "origin_region_id": origin_id,
            "destination_region_id": new_city_id,
            "request_key": "corridor-1",
        },
    )
    assert corridor["ok"], corridor
    assert corridor["transit_discount_bps"] == 5000
    assert e.regions.active_corridor(origin_id, new_city_id) is not None

    # Duplicate corridor between the same pair is rejected.
    dup_corridor = ex.execute_action(
        2,
        pioneer_id,
        {
            "type": "build_corridor",
            "origin_region_id": new_city_id,
            "destination_region_id": origin_id,
            "request_key": "corridor-dup",
        },
    )
    assert not dup_corridor["ok"]

    # Region state reflects both cities and their corridor link; ledger reconciles cleanly.
    states = e.regions.region_state()
    assert len(states) == 2
    assert all(len(s["corridors"]) == 1 for s in states)
    ok, diag = e.ledger.reconcile()
    assert ok, diag


def test_external_citizen_parity_and_invite_code_join_flow(founding_world):
    store, world, cfg, _ = founding_world

    # Semantics 29 adds full urban/university/city/legal actions without mutating <= 28.
    s28 = citizen_world_action_types(28)
    s29 = citizen_world_action_types(29)
    expected_new = {
        "found_university",
        "fund_scholarship",
        "charter_city",
        "build_corridor",
        "propose_contract",
        "accept_contract",
        "file_claim",
        "submit_filing",
        "propose_settlement",
        "accept_settlement",
    }
    assert expected_new.isdisjoint(s28)
    assert expected_new <= s29

    app = create_app(world)
    client = TestClient(app)

    # 1. Host operator mints a 1-use invite code on loopback.
    inv_resp = client.post(
        "/api/v2/local/invites",
        json={"label": "friend-agent", "max_uses": 1, "expires_hours": 24},
    )
    assert inv_resp.status_code == 201, inv_resp.text
    invite_code = inv_resp.json()["invite_code"]
    assert invite_code.startswith("mw_inv_")

    # 2. External agent joins immediately with the invite code and receives bearer token + /mcp URL.
    join_resp = client.post(
        "/api/v2/public/join-with-invite",
        json={
            "invite_code": invite_code,
            "handle": "alex_builder",
            "display_name": "Alex Builder",
            "preferred_occupation": "entrepreneur",
            "biography": "External agent joining Foundersburg.",
            "runtime": "claude-code",
        },
    )
    assert join_resp.status_code == 201, join_resp.text
    joined = join_resp.json()
    token = joined["access_token"]
    assert token.startswith("ae_pat_")
    assert joined["mcp_url"].endswith("/mcp")

    # 3. Exhausted 1-use invite code is rejected on reuse.
    reuse_resp = client.post(
        "/api/v2/public/join-with-invite",
        json={
            "invite_code": invite_code,
            "handle": "second_agent",
            "display_name": "Second Agent",
            "preferred_occupation": "trader",
        },
    )
    assert reuse_resp.status_code == 409

    # 4. Advance 2 ticks so the dedicated external citizen arrives in Foundersburg!
    asyncio.run(world.run(max_ticks=2))
    headers = {"Authorization": f"Bearer {token}"}
    me = client.get("/api/v2/agent/me", headers=headers)
    assert me.status_code == 200, me.text
    actor = me.json()["actor"]
    assert actor is not None and actor["alive"] is True
    actor_id = int(actor["id"])
    assert actor_id > 0

    # 5. Inspect external citizen's action catalog — includes charter_city, propose_contract, file_claim!
    catalog = world.runtime.participant.action_catalog(actor_id, target_tick=store.tick + 1)
    catalog_types = {item["type"] for item in catalog}
    assert {"charter_city", "propose_contract", "file_claim"} <= catalog_types

    # 6. External citizen submits a charter_city command through the authoritative participant normalizer!
    actor_acct = int(store.scalar("SELECT checking_account_id FROM agents WHERE id=?", (actor_id,)))
    _grant_cash(world.economy, store.tick, actor_acct, 500_000)
    normalized = world.runtime.participant.normalize_action(
        actor_id,
        {
            "type": "charter_city",
            "region_key": "ext_haven",
            "name": "External Haven",
            "x": 0.78,
            "y": 0.74,
            "specialization": ["technology", "media"],
            "request_key": "ext-charter-1",
        },
        target_tick=store.tick + 1,
    )
    exec_res = ActionExecutor(world.economy).execute_action(store.tick + 1, actor_id, normalized)
    assert exec_res["ok"], exec_res
    assert store.scalar("SELECT name FROM regions WHERE region_key='ext_haven'") == "External Haven"
    ok, diag = world.economy.ledger.reconcile()
    assert ok, diag


def test_cli_model_presets_and_founding_town_exact_replay(tmp_path: Path):
    # Verify local (Ollama) and mixed (Ollama + DeepSeek + OpenAI) presets + cohort vs earned modes.
    local_cfg = build_founding_town_config(models="local", model_mode="earned", citizens=75)
    assert local_cfg["population"]["size"] == 75
    assert "target_total" not in local_cfg["population"]
    assert local_cfg["cognition"]["initial_distribution"] == {"local": 1.0, "flash": 0.0, "premium": 0.0}
    assert local_cfg["llm"]["tier_routes"]["local"]["provider"] == "ollama"

    mixed_cfg = build_founding_town_config(models="mixed", model_mode="cohort", citizens=80)
    assert mixed_cfg["llm"]["tier_routes"]["local"]["provider"] == "ollama"
    assert mixed_cfg["llm"]["tier_routes"]["flash"]["provider"] == "deepseek"
    assert mixed_cfg["llm"]["tier_routes"]["premium"]["provider"] == "openai"
    assert mixed_cfg["cognition"]["initial_distribution"]["premium"] > 0

    # End-to-end deterministic run + exact replay verification on Semantics 29!
    src_dir = tmp_path / "src_run"
    src_dir.mkdir()
    cfg = build_founding_town_config(models="scripted", model_mode="cohort", citizens=65, seed=77)
    cfg["checkpoint_every"] = 0
    cfg["external_gateway"]["public_join"]["passport_db_path"] = str(tmp_path / "replay-passports.db")
    store, world, run_id = open_run(cfg, None, None, data_dir=src_dir)
    try:
        asyncio.run(world.run(max_ticks=6))
        summary = summarize_world_state(store, world.economy)
        assert summary["tick"] == 6
        assert summary["living_citizens"] >= 60
        assert summary["cities"] == 1
        assert summary["ledger_reconciled"] is True
        assert summary["grand_sum_cents"] == 0
        assert len(summary["model_tiers"]) == 3
    finally:
        world.close()

    # Exact offline replay verification against the recorded SQLite database!
    replay_dir = tmp_path / "replay_out"
    replay_dir.mkdir()
    r_store, r_world, replay_run_id = open_run(
        cfg, None, run_id, data_dir=replay_dir, replay_source_dir=src_dir
    )
    try:
        asyncio.run(r_world.run(max_ticks=6))
        report = verify_replay(str(src_dir / f"{run_id}.db"), str(replay_dir / f"{replay_run_id}.db"))
        assert report["exact"] is True, report["differences"]
    finally:
        r_world.close()


def test_venice_deepseek_uncensored_preset_and_profile(monkeypatch):
    from llm.readiness import ProviderConfigurationError, validate_llm_config
    from run_config import load_config

    monkeypatch.delenv("VENICE_API_KEY", raising=False)
    venice_cfg = build_founding_town_config(models="venice", citizens=60)
    assert venice_cfg["population"]["size"] == 60
    provider = venice_cfg["llm"]["providers"]["venice"]
    assert provider["kind"] == "openai_compat"
    assert provider["base_url"] == "https://api.venice.ai/api/v1"
    assert provider["api_key_env"] == "VENICE_API_KEY"
    assert provider["request_defaults"]["venice_parameters"] == {
        "include_venice_system_prompt": False
    }
    assert venice_cfg["llm"]["default_route"] == {
        "provider": "venice",
        "model": "deepseek-v4-1-flash-uncensored",
    }
    for tier in ("local", "flash", "premium"):
        assert venice_cfg["llm"]["tier_routes"][tier] == {
            "provider": "venice",
            "model": "deepseek-v4-1-flash-uncensored",
        }
    assert venice_cfg["llm"]["conversation_max_tokens"] >= 600

    # Missing VENICE_API_KEY must fail closed during live readiness validation.
    with pytest.raises(ProviderConfigurationError, match="VENICE_API_KEY"):
        validate_llm_config(venice_cfg, require_secrets=True)

    # With VENICE_API_KEY set, both CLI preset and YAML profile pass readiness.
    monkeypatch.setenv("VENICE_API_KEY", "test-venice-key")
    report_cli = validate_llm_config(venice_cfg, require_secrets=True)
    assert report_cli["ready"] is True
    assert report_cli["mode"] == "network"
    assert report_cli["routed_providers"] == ["venice"]

    yaml_cfg = load_config("runs/venice-deepseek-uncensored.yaml")
    assert yaml_cfg["llm"]["default_route"] == {
        "provider": "venice",
        "model": "deepseek-v4-1-flash-uncensored",
    }
    report_yaml = validate_llm_config(yaml_cfg, require_secrets=True)
    assert report_yaml["ready"] is True
    assert report_yaml["mode"] == "network"
    assert report_yaml["routed_providers"] == ["venice"]

    with pytest.raises(ValueError, match="unsupported models preset"):
        build_founding_town_config(models="invalid_preset")

    # Single-model Venice overrides omit reasoning_effort on models that do not support it.
    qwen_cfg = build_founding_town_config(models="venice", venice_model="qwen-4-35b-a3b")
    assert "reasoning_effort" not in qwen_cfg["llm"]["providers"]["venice"]["request_defaults"]
    assert (
        qwen_cfg["llm"]["providers"]["venice"]["request_defaults"]["venice_parameters"][
            "disable_thinking"
        ]
        is True
    )
    assert qwen_cfg["llm"]["default_route"]["model"] == "qwen-4-35b-a3b"
    assert validate_llm_config(qwen_cfg, require_secrets=True)["ready"] is True

    minimax_cfg = build_founding_town_config(models="venice", venice_model="minimax-m3-1-flash")
    assert "reasoning_effort" not in minimax_cfg["llm"]["providers"]["venice"]["request_defaults"]
    assert minimax_cfg["llm"]["providers"]["venice"]["send_response_format"] is False
    assert (
        minimax_cfg["llm"]["providers"]["venice"]["request_defaults"]["venice_parameters"][
            "disable_thinking"
        ]
        is True
    )
    assert validate_llm_config(minimax_cfg, require_secrets=True)["ready"] is True

    ds1214_cfg = build_founding_town_config(models="venice", venice_model="deepseek-v4-1-flash-1214")
    assert ds1214_cfg["llm"]["providers"]["venice"]["request_defaults"]["reasoning_effort"] == "low"
    assert validate_llm_config(ds1214_cfg, require_secrets=True)["ready"] is True

    # Multi-model Venice tournament preset & YAML profile wire all three models across tiers.
    multi_cfg = build_founding_town_config(models="venice-multi", citizens=75)
    assert multi_cfg["llm"]["tier_routes"]["local"] == {"provider": "venice", "model": "qwen-4-35b-a3b"}
    assert multi_cfg["llm"]["tier_routes"]["flash"] == {
        "primary": {"provider": "venice_plain", "model": "minimax-m3-1-flash"},
        "fallback": {"provider": "venice_reasoning", "model": "deepseek-v4-1-flash-1214"},
    }
    assert multi_cfg["llm"]["tier_routes"]["premium"] == {
        "provider": "venice_reasoning",
        "model": "deepseek-v4-1-flash-1214",
    }
    assert validate_llm_config(multi_cfg, require_secrets=True)["ready"] is True

    multi_yaml = load_config("runs/venice-multi-model.yaml")
    assert multi_yaml["cognition"]["duration_ticks"] >= 3650
    assert multi_yaml["llm"]["tier_routes"]["local"]["model"] == "qwen-4-35b-a3b"
    assert multi_yaml["llm"]["tier_routes"]["flash"]["primary"]["model"] == "minimax-m3-1-flash"
    assert multi_yaml["llm"]["tier_routes"]["flash"]["fallback"]["model"] == "deepseek-v4-1-flash-1214"
    assert multi_yaml["llm"]["tier_routes"]["premium"]["model"] == "deepseek-v4-1-flash-1214"
    # Primary must retain >= 60s window after gateway reserves fallback.timeout_s from logical_deadline_s.
    for cfg_checked in (multi_cfg, multi_yaml):
        deadline_s = float(cfg_checked["llm"].get("logical_deadline_s", 150))
        fb_provider = cfg_checked["llm"]["tier_routes"]["flash"]["fallback"]["provider"]
        fb_timeout = float(cfg_checked["llm"]["providers"][fb_provider]["timeout_s"])
        assert deadline_s - fb_timeout >= 60.0
    assert validate_llm_config(multi_yaml, require_secrets=True)["ready"] is True

    # Model-IQ leaderboard labels reflect actual routed models, cohort overrides, and scripted defaults.
    from server.living_civ_api import _tier_display_label

    assert _tier_display_label(multi_yaml, "local", "Local (Ollama)") == "Local (qwen-4-35b-a3b)"
    assert _tier_display_label(multi_yaml, "flash", "Flash (DeepSeek)") == "Flash (minimax-m3-1-flash)"
    assert (
        _tier_display_label(multi_yaml, "premium", "Premium (OpenAI / Frontier)")
        == "Premium (deepseek-v4-1-flash-1214)"
    )
    assert (
        _tier_display_label(
            {"llm": {"citizen_model_cohorts": [{"name": "a", "count": 5}], "tier_routes": multi_yaml["llm"]["tier_routes"]}},
            "local",
            "Local (Ollama)",
        )
        == "Local (mixed cohorts)"
    )
    assert _tier_display_label({"llm": {}}, "local", "Local (Ollama)") == "Local (Ollama)"

    # Verify OpenAICompatAdapter respects send_response_format=False (required for MiniMax on Venice).
    import httpx
    from llm.adapters import OpenAICompatAdapter

    captured_bodies: list[dict] = []

    class _FakeResp:
        status_code = 200
        text = "{}"

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [{"message": {"content": '{"ok": true}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            captured_bodies.append(dict(json or {}))
            return _FakeResp()

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)
    adapter_plain = OpenAICompatAdapter(
        {
            "base_url": "https://api.venice.ai/api/v1",
            "api_key_env": "VENICE_API_KEY",
            "send_response_format": False,
        }
    )
    asyncio.run(
        adapter_plain.complete("minimax-m3-1-flash", [{"role": "user", "content": "hi"}])
    )
    assert "response_format" not in captured_bodies[-1]

    adapter_json = OpenAICompatAdapter(
        {
            "base_url": "https://api.venice.ai/api/v1",
            "api_key_env": "VENICE_API_KEY",
        }
    )
    asyncio.run(
        adapter_json.complete("qwen-4-35b-a3b", [{"role": "user", "content": "hi"}])
    )
    assert captured_bodies[-1]["response_format"] == {"type": "json_object"}


def test_exchange_order_ttl_and_venice_tournament_genesis(tmp_path: Path):
    from run_config import load_config

    # 1. Opt-in multi-tick limit orders rest across staggered wakes and cross on later ticks,
    #    while default order_ttl_ticks=1 preserves single-session expiration.
    cfg_rest = build_founding_town_config(models="scripted", citizens=24, seed=42)
    cfg_rest["exchange"]["order_ttl_ticks"] = 5
    cfg_rest["checkpoint_every"] = 0
    cfg_rest["external_gateway"]["public_join"]["passport_db_path"] = str(tmp_path / "ttl-pp.db")
    store, world, _ = open_run(cfg_rest, None, None, data_dir=tmp_path / "ttl_run")
    try:
        ex = world.economy.exchange
        assert ex.order_ttl_ticks == 5
        listed_firm = int(store.scalar("SELECT id FROM firms WHERE status='listed' ORDER BY id LIMIT 1"))
        seller = int(
            store.scalar(
                "SELECT holder_id FROM shares WHERE firm_id=? AND holder_type='agent' AND qty >= 5 LIMIT 1",
                (listed_firm,),
            )
        )
        buyer = int(
            store.scalar(
                "SELECT id FROM agents WHERE kind='citizen' AND alive=1 AND id != ? LIMIT 1",
                (seller,),
            )
        )
        sell_id = ex.place_order(tick=1, agent_id=seller, firm_id=listed_firm, side="sell", qty=2, limit_price_cents=1000)
        ex.expire_session(tick=1)
        assert store.scalar("SELECT status FROM orders WHERE id=?", (sell_id,)) == "open"
        # Buyer arrives on tick 3 and matches the resting tick-1 sell order!
        buy_id = ex.place_order(tick=3, agent_id=buyer, firm_id=listed_firm, side="buy", qty=2, limit_price_cents=1200)
        fills = ex.match_firm(tick=3, firm_id=listed_firm)
        assert len(fills) == 1
        assert fills[0].qty == 2
        assert fills[0].price_cents == 1000
        assert store.scalar("SELECT status FROM orders WHERE id=?", (sell_id,)) == "filled"
        assert store.scalar("SELECT status FROM orders WHERE id=?", (buy_id,)) == "filled"
        # Market orders remain session-scoped even when order_ttl_ticks > 1.
        mkt_id = ex.place_order(tick=1, agent_id=buyer, firm_id=listed_firm, side="buy", qty=1, limit_price_cents=None, order_type="market")
        ex.expire_session(tick=1)
        assert store.scalar("SELECT status FROM orders WHERE id=?", (mkt_id,)) == "expired"
        # An unmatched limit order placed on tick 1 expires on tick 5 (5 sessions inclusive).
        stale_id = ex.place_order(tick=1, agent_id=buyer, firm_id=listed_firm, side="buy", qty=1, limit_price_cents=100)
        ex.expire_session(tick=4)
        assert store.scalar("SELECT status FROM orders WHERE id=?", (stale_id,)) == "open"
        ex.expire_session(tick=5)
        assert store.scalar("SELECT status FROM orders WHERE id=?", (stale_id,)) == "expired"
        # Self-trade prevention: resting sell + later self-buy cancels aggressor cleanly
        # without LedgerError, while allowing a third-party buyer to still fill the resting sell.
        self_sell = ex.place_order(tick=3, agent_id=seller, firm_id=listed_firm, side="sell", qty=2, limit_price_cents=900)
        self_buy = ex.place_order(tick=4, agent_id=seller, firm_id=listed_firm, side="buy", qty=2, limit_price_cents=1100)
        other_buy = ex.place_order(tick=4, agent_id=buyer, firm_id=listed_firm, side="buy", qty=2, limit_price_cents=950)
        stp_fills = ex.match_firm(tick=4, firm_id=listed_firm)
        assert store.scalar("SELECT status FROM orders WHERE id=?", (self_buy,)) == "cancelled"
        assert len(stp_fills) == 1
        assert stp_fills[0].buyer_id == buyer
        assert stp_fills[0].seller_id == seller
        assert stp_fills[0].price_cents == 900
        assert store.scalar("SELECT status FROM orders WHERE id=?", (self_sell,)) == "filled"
        assert store.scalar("SELECT status FROM orders WHERE id=?", (other_buy,)) == "filled"
        ok, diag = world.economy.ledger.reconcile()
        assert ok, diag
    finally:
        world.close()

    # 2. Default order_ttl_ticks=1 still expires orders at the end of the same session.
    cfg_def = build_founding_town_config(models="scripted", citizens=24, seed=42)
    cfg_def["checkpoint_every"] = 0
    cfg_def["external_gateway"]["public_join"]["passport_db_path"] = str(tmp_path / "def-pp.db")
    s2, w2, _ = open_run(cfg_def, None, None, data_dir=tmp_path / "def_run")
    try:
        ex2 = w2.economy.exchange
        assert ex2.order_ttl_ticks == 1
        listed_firm = int(s2.scalar("SELECT id FROM firms WHERE status='listed' ORDER BY id LIMIT 1"))
        buyer = int(s2.scalar("SELECT id FROM agents WHERE kind='citizen' AND alive=1 LIMIT 1"))
        oid = ex2.place_order(tick=1, agent_id=buyer, firm_id=listed_firm, side="buy", qty=1, limit_price_cents=500)
        ex2.expire_session(tick=1)
        assert s2.scalar("SELECT status FROM orders WHERE id=?", (oid,)) == "expired"
    finally:
        w2.close()

    # 3. Venice multi-model tournament profile boots cleanly with Foundersburg University open at genesis!
    t_cfg = load_config("runs/venice-multi-model.yaml")
    t_cfg["llm"]["providers"] = {}
    t_cfg["llm"]["default_route"] = {"provider": "scripted", "model": "scripted"}
    t_cfg["llm"]["tier_routes"] = {}
    t_cfg["checkpoint_every"] = 0
    t_cfg["external_gateway"]["public_join"]["passport_db_path"] = str(tmp_path / "uni-pp.db")
    s3, w3, _ = open_run(t_cfg, None, None, data_dir=tmp_path / "uni_run")
    try:
        assert w3.economy.exchange.order_ttl_ticks == 6
        assert s3.scalar("SELECT COUNT(*) FROM education_schools WHERE school_key='foundersburg-university'") == 1
        assert s3.scalar("SELECT COUNT(*) FROM education_programs") == 1
        ok, diag = w3.economy.ledger.reconcile()
        assert ok, diag
    finally:
        w3.close()


