# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Backend API verification for Milestone 3 Living Civilization UI (MW-56)."""
from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from arena.civilization_cli import build_founding_town_config
from engine.actions import ActionExecutor
from engine.ledger import Leg, SYS_EXTERNAL
from server.app import create_app
from world.bootstrap import open_run


def _grant_cash(e, tick: int, agent_id: int, cents: int) -> None:
    acct = e.ledger.agent_checking_id(agent_id)
    assert acct is not None
    cur = str(e.store.scalar("SELECT currency_code FROM accounts WHERE id=?", (acct,), default="NSD") or "NSD")
    ext = e.ledger.ensure_system_account(SYS_EXTERNAL, currency_code=cur)
    e.ledger.post(
        tick, "test_grant",
        [Leg(acct, cents, "m3 grant"), Leg(ext, -cents, "m3 grant offset")],
        memo="m3 api test funding",
    )


def test_living_civilization_overview_biography_and_pulse_endpoints(tmp_path: Path):
    run_dir = tmp_path / "m3_api"
    run_dir.mkdir()
    cfg = build_founding_town_config(models="scripted", model_mode="cohort", citizens=65, seed=4029)
    cfg["checkpoint_every"] = 0
    cfg["external_gateway"]["public_join"]["passport_db_path"] = str(tmp_path / "m3_passports.db")
    store, world, _run_id = open_run(cfg, None, None, data_dir=run_dir)
    try:
        e = world.economy
        ex = ActionExecutor(e)
        e.politics.initialize(0)
        citizens = store.query(
            "SELECT id FROM agents WHERE kind='citizen' AND alive=1 AND age>=18 ORDER BY id LIMIT 3"
        )
        c1, c2 = int(citizens[0]["id"]), int(citizens[1]["id"])
        _grant_cash(e, 0, c1, 800_000)
        _grant_cash(e, 0, c2, 50_000)

        # Populate rich M1 + M2 civilization state: charter city + corridor, LifePlan, trial, article, office + promise.
        charter = ex.execute_action(0, c1, {
            "type": "charter_city", "region_key": "harborview", "name": "Harborview",
            "x": 0.72, "y": 0.58, "specialization": ["trade", "technology"], "request_key": "m3-city-1",
        })
        assert charter["ok"] is True, charter
        corridor = ex.execute_action(0, c1, {
            "type": "build_corridor", "origin_region_id": 1, "destination_region_id": int(charter["region_id"]),
            "request_key": "m3-corr-1",
        })
        assert corridor["ok"] is True, corridor
        assert ex.execute_action(0, c1, {
            "type": "set_life_plan", "career_goal": "governance", "education_target_major": "law",
            "civic_priority": "health", "notes": "Build Harborview and expand hospitals.",
        })["ok"]
        assert ex.execute_action(0, c1, {"type": "run_for_office", "chamber": "house"})["ok"]
        assert ex.execute_action(0, c1, {
            "type": "make_campaign_promise", "target_rule": "healthcare_coverage_bps",
            "direction": "increase", "summary": "Expand public healthcare coverage.",
        })["ok"]

        ev_id = store.log_event(
            0, "dispute_record", {"claimant": c1, "respondent": c2, "amount_cents": 5000},
            phase="EXECUTION", subject_type="agent", subject_id=c1, importance=2.0,
        )
        claim = ex.execute_action(0, c1, {
            "type": "file_claim",
            "claimant": {"party_type": "agent", "party_id": c1, "role": "claimant"},
            "respondent": {"party_type": "agent", "party_id": c2, "role": "respondent"},
            "claim_type": "contract_breach",
            "requested_remedy": {"type": "damages", "amount_cents": 5000},
        })
        assert claim["ok"] is True
        trial = ex.execute_action(0, c1, {
            "type": "conduct_trial", "matter_id": int(claim["matter_id"]),
            "outcome": "claimant", "evidence_event_ids": [ev_id],
            "remedy": {"type": "damages", "amount_cents": 5000},
        })
        assert trial["ok"] is True
        art = ex.execute_action(0, c2, {
            "type": "publish_article",
            "headline": "Harborview Chartered After 5000 Court Judgment",
            "body": "Foundersburg celebrated the Harborview charter while court awarded 5000 in damages.",
            "source_event_ids": [ev_id],
            "beat": "courts",
        })
        assert art["ok"] is True
        store.commit()
        asyncio.run(world.step())

        app = create_app(world)
        client = TestClient(app)

        # /api/run/status exposes semantics_version = 29
        st = client.get("/api/run/status")
        assert st.status_code == 200
        assert st.json()["semantics_version"] == 29

        # 1. Overview endpoint
        ov = client.get("/api/v2/civilization/overview")
        assert ov.status_code == 200, ov.text
        ov_data = ov.json()
        assert ov_data["meta"]["semantics_version"] == 29
        assert ov_data["meta"]["cities_count"] == 2
        assert ov_data["meta"]["corridors_count"] == 1
        assert ov_data["meta"]["ledger_conserved"] is True
        assert ov_data["meta"]["grand_sum_cents"] == 0
        assert len(ov_data["buildings"]) >= 4
        assert len(ov_data["citizens"]) >= 60
        assert [row["tier"] for row in ov_data["model_iq_leaderboard"]] == ["local", "flash", "premium"]
        assert sum(row["citizens_living"] for row in ov_data["model_iq_leaderboard"]) == ov_data["meta"]["living_citizens"]

        # 2. Citizen Life Biography endpoint
        bio = client.get(f"/api/v2/civilization/citizen/{c1}")
        assert bio.status_code == 200, bio.text
        bio_data = bio.json()
        assert bio_data["profile"]["id"] == c1
        assert bio_data["life_plan"]["career_goal"] == "governance"
        assert bio_data["legislator"] is not None
        assert len(bio_data["promises"]) >= 1
        assert len(bio_data["court_matters"]) >= 1
        assert client.get("/api/v2/civilization/citizen/999999").status_code == 404

        # 3. City Pulse endpoint
        pulse = client.get("/api/v2/civilization/pulse")
        assert pulse.status_code == 200, pulse.text
        pulse_data = pulse.json()
        assert any("Harborview Chartered" in a["headline"] for a in pulse_data["articles"])
        assert any(len(t["transcript"]) == 3 for t in pulse_data["trials"])
        assert len(pulse_data["precedents"]) >= 1
        assert len(pulse_data["promises"]) >= 1
    finally:
        world.close()
