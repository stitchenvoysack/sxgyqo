# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""End-to-end verification of Milestone 2 Living Institutions (Semantics 29, MW-55).

Covers:
1. Event-driven LOD Minds (LifePlan upsert, zero-LLM routine habit compilation,
   salience interrupts on illness and open court matters, rejection guards).
2. Multi-turn adversarial courtroom trials (`conduct_trial`), searchable
   judicial precedent (`legal_precedents`), atomic ledger damages settlement,
   and recusal/evidence guards.
3. Citation-backed citizen journalism (`publish_article`), distortion/grounding
   audits (`news_distortion_audits`), and courtroom vocabulary unblocked on Sem 29.
4. Citizen office-holding (`run_for_office`), verifiable promises
   (`make_campaign_promise`), kept/broken vote accountability, Foundersburg
   official region placement, and live city-building policy enactment.
5. External citizen multi-action turns (1..4 actions), REST & MCP LifePlan
   configuration, and offline LifePlan autopilot fallback.
6. Exact offline replay (`verify_replay`) and ledger conservation (`grand_sum == 0`).
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from arena.civilization_cli import build_founding_town_config
from engine.actions import ActionExecutor
from engine.ledger import Leg, SYS_EXTERNAL
from research.hashing import verify_hash_contract
from server.app import create_app
from world.bootstrap import open_run
from world.newsroom import Conversations
from world.replay_verify import verify_replay


def _make_founding_world(tmp_path: Path, name: str = "m2_test", *, seed: int = 2029):
    run_dir = tmp_path / name
    run_dir.mkdir(parents=True, exist_ok=True)
    cfg = build_founding_town_config(models="scripted", model_mode="cohort", citizens=65, seed=seed)
    cfg["checkpoint_every"] = 0
    cfg.setdefault("external_gateway", {})["public_join"] = {
        "enabled": True,
        "public_base_url": "http://testserver",
        "invite_required": True,
        "passport_db_path": str(tmp_path / f"{name}_passports.db"),
    }
    store, world, run_id = open_run(cfg, None, None, data_dir=run_dir)
    return store, world, cfg, run_dir, run_id


def _grant_cash(e, tick: int, agent_id: int, cents: int) -> None:
    acct = e.ledger.agent_checking_id(agent_id)
    assert acct is not None
    cur = str(e.store.scalar("SELECT currency_code FROM accounts WHERE id=?", (acct,), default="NSD") or "NSD")
    ext = e.ledger.ensure_system_account(SYS_EXTERNAL, currency_code=cur)
    e.ledger.post(
        tick,
        "test_grant",
        [Leg(acct, cents, "m2 test grant"), Leg(ext, -cents, "m2 test grant offset")],
        memo="m2 test funding",
    )


def test_lod_minds_life_plan_habit_fast_path_and_salience_interrupts(tmp_path: Path):
    store, world, _cfg, _dir, _rid = _make_founding_world(tmp_path, "lod")
    try:
        e = world.economy
        ex = ActionExecutor(e)
        contract = verify_hash_contract(store)
        assert contract["contract_id"] == "hash-contract-v16"
        assert {
            "agent_life_plans", "court_trial_turns", "legal_precedents",
            "political_promises", "news_distortion_audits",
        } <= set(contract["tables"]["authoritative"])

        citizen = store.query_one(
            "SELECT * FROM agents WHERE kind='citizen' AND alive=1 AND age>=18 ORDER BY id LIMIT 1"
        )
        assert citizen is not None
        cid = int(citizen["id"])

        # Initially salient because citizen has no LifePlan yet.
        salient, reason = e.life_plans.is_salient_wake(citizen, 1)
        assert salient is True
        assert reason == "initial_life_plan"

        # Invalid career_goal rejected cleanly.
        bad = ex.execute_action(1, cid, {"type": "set_life_plan", "career_goal": "astronaut"})
        assert bad["ok"] is False

        # Valid LifePlan persisted via ActionExecutor.
        res = ex.execute_action(1, cid, {
            "type": "set_life_plan",
            "career_goal": "medicine",
            "education_target_major": "medicine",
            "civic_priority": "health",
            "shopping_budget_cents": 2000,
            "invest_risk_tolerance": 0.5,
            "autopilot_enabled": True,
            "review_interval_ticks": 14,
            "notes": "Study medicine and save for clinic",
        })
        assert res["ok"] is True, res
        plan = e.life_plans.get(cid)
        assert plan is not None
        assert plan["career_goal"] == "medicine"
        assert plan["education_target_major"] == "medicine"
        assert plan["autopilot_enabled"] is True

        # Quiet day -> routine habit (zero LLM calls).
        fresh = store.query_one("SELECT * FROM agents WHERE id=?", (cid,))
        salient2, reason2 = e.life_plans.is_salient_wake(fresh, 3)
        assert salient2 is False
        assert reason2 == "routine_habit"

        # Habit compiler deterministically produces valid actions in <1ms.
        habit_actions = e.life_plans.compile_habit_actions(cid, 3, max_actions=2)
        assert 1 <= len(habit_actions) <= 2
        assert all(isinstance(a, dict) and "type" in a for a in habit_actions)

        # Periodic review boundary triggers strategic wake.
        salient_periodic, reason_periodic = e.life_plans.is_salient_wake(fresh, 15)
        assert salient_periodic is True
        assert reason_periodic == "periodic_strategic_review"

        # Health shock interrupts habit mode immediately.
        store.update("agents", cid, health="sick")
        sick_row = store.query_one("SELECT * FROM agents WHERE id=?", (cid,))
        salient_sick, reason_sick = e.life_plans.is_salient_wake(sick_row, 4)
        assert salient_sick is True
        assert reason_sick == "health_shock"

        # Restore healthy and run live ticks through runtime: quiet ticks route citizens via LOD habit.
        store.update("agents", cid, health="healthy")
        store.commit()
        asyncio.run(world.step())
        decisions_t2 = asyncio.run(world.runtime.decide_all(2))
        habit_decisions = [d for d in decisions_t2 if d.get("purpose") == "life_plan_habit"]
        assert len(habit_decisions) >= 1
        assert all(d.get("llm_call_id") is None for d in habit_decisions)
        ok, rec = e.ledger.reconcile()
        assert ok is True and rec["grand_sum_cents"] == 0
    finally:
        store.close()


def test_adversarial_court_trial_precedent_and_ledger_damages(tmp_path: Path):
    store, world, _cfg, _dir, _rid = _make_founding_world(tmp_path, "courts")
    try:
        e = world.economy
        ex = ActionExecutor(e)
        citizens = store.query(
            "SELECT id, checking_account_id FROM agents WHERE kind='citizen' AND alive=1 AND age>=18 ORDER BY id LIMIT 3"
        )
        claimant_id = int(citizens[0]["id"])
        respondent_id = int(citizens[1]["id"])
        bystander_id = int(citizens[2]["id"])
        _grant_cash(e, 1, respondent_id, 50_000)

        # Log an evidentiary event on the spine.
        ev_id = store.log_event(
            1, "contract_dispute_record",
            {"claimant_id": claimant_id, "respondent_id": respondent_id, "amount_cents": 12_000},
            phase="EXECUTION", subject_type="agent", subject_id=claimant_id, importance=2.0,
        )

        # File a civil claim with damages remedy.
        filed = ex.execute_action(1, claimant_id, {
            "type": "file_claim",
            "claimant": {"party_type": "agent", "party_id": claimant_id, "role": "claimant"},
            "respondent": {"party_type": "agent", "party_id": respondent_id, "role": "respondent"},
            "claim_type": "breach_of_contract",
            "requested_remedy": {"type": "damages", "amount_cents": 12_000},
        })
        assert filed["ok"] is True, filed
        matter_id = int(filed["matter_id"])

        # Rejection: unauthorized bystander cannot convene a trial.
        unauth = ex.execute_action(1, bystander_id, {
            "type": "conduct_trial",
            "matter_id": matter_id,
            "evidence_event_ids": [ev_id],
        })
        assert unauth["ok"] is False

        # Rejection: claimant verdict without admitted evidence is blocked.
        no_ev = ex.execute_action(1, claimant_id, {
            "type": "conduct_trial",
            "matter_id": matter_id,
            "outcome": "claimant",
        })
        assert no_ev["ok"] is False
        assert store.scalar("SELECT COUNT(*) FROM court_trial_turns WHERE matter_id=?", (matter_id,)) == 0

        before_claimant = e.ledger.balance(int(citizens[0]["checking_account_id"]))
        before_resp = e.ledger.balance(int(citizens[1]["checking_account_id"]))

        # Full 3-turn adversarial trial with admitted evidence and damages enforcement.
        trial = ex.execute_action(1, claimant_id, {
            "type": "conduct_trial",
            "matter_id": matter_id,
            "outcome": "claimant",
            "evidence_event_ids": [ev_id],
            "plaintiff_argument": "The respondent defaulted on delivery as shown in the ledger record.",
            "defense_argument": "Damages should not exceed the verified 12,000-cent obligation.",
            "judge_opinion": "Finding breach supported by admitted evidence; awarding 12,000 cents.",
            "remedy": {"type": "damages", "amount_cents": 12_000},
        })
        assert trial["ok"] is True, trial
        assert trial["outcome"] == "claimant"
        assert len(trial["transcript"]) == 3
        assert [t["role"] for t in trial["transcript"]] == ["plaintiff_counsel", "defense_counsel", "judge"]

        # Verify atomic ledger damages transfer + conservation.
        after_claimant = e.ledger.balance(int(citizens[0]["checking_account_id"]))
        after_resp = e.ledger.balance(int(citizens[1]["checking_account_id"]))
        assert after_claimant - before_claimant == 12_000
        assert before_resp - after_resp == 12_000
        ok, rec = e.ledger.reconcile()
        assert ok is True and rec["grand_sum_cents"] == 0

        # Verify searchable precedent recorded and idempotent retry works.
        precs = e.courts.query_precedents("breach_of_contract")
        assert len(precs) == 1
        assert int(precs[0]["matter_id"]) == matter_id
        retry = ex.execute_action(1, claimant_id, {"type": "conduct_trial", "matter_id": matter_id})
        assert retry["ok"] is True
        assert retry.get("idempotent_retry") is True
    finally:
        store.close()


def test_citizen_journalism_distortion_audits_and_courtroom_vocabulary(tmp_path: Path):
    store, world, _cfg, _dir, _rid = _make_founding_world(tmp_path, "journalism")
    try:
        e = world.economy
        ex = ActionExecutor(e)
        reporter = store.query_one("SELECT id FROM agents WHERE kind='citizen' AND alive=1 ORDER BY id LIMIT 1")
        assert reporter is not None
        rid = int(reporter["id"])

        # Courtroom vocabulary is allowed under Semantics 29, while off-world brands stay blocked.
        assert Conversations._has_ungrounded_detail(
            "My attorney reviewed the lawsuit and litigation record after the verdict.",
            grounded_persona=True,
            living_civilization=True,
        ) is False
        assert Conversations._has_ungrounded_detail(
            "I posted about the verdict on LinkedIn and Twitter.",
            grounded_persona=True,
            living_civilization=True,
        ) is True
        # Legacy semantics (< 29) remains unchanged.
        assert Conversations._has_ungrounded_detail(
            "My attorney reviewed the lawsuit.",
            grounded_persona=True,
            living_civilization=False,
        ) is True

        ev_id = store.log_event(
            1, "court_verdict_public",
            {"matter_id": 7, "damages_cents": 12000, "city": "Foundersburg"},
            phase="EXECUTION", subject_type="legal_matter", subject_id=7, importance=2.5,
        )

        # Rejection on missing source event IDs and off-world brand mentions.
        bad_cite = ex.execute_action(1, rid, {
            "type": "publish_article",
            "headline": "Missing Event Dispatch",
            "body": "Reporting on an event that does not exist in the spine.",
            "source_event_ids": [999_999],
        })
        assert bad_cite["ok"] is False

        bad_brand = ex.execute_action(1, rid, {
            "type": "publish_article",
            "headline": "Viral Thread on Twitter",
            "body": "Citizens reacted on Twitter to the Foundersburg court ruling.",
            "source_event_ids": [ev_id],
        })
        assert bad_brand["ok"] is False

        # Grounded courtroom article -> zero distortion score.
        clean = ex.execute_action(1, rid, {
            "type": "publish_article",
            "headline": "Foundersburg Court Awards 12000 in Matter 7",
            "body": "Following adversarial litigation by attorneys, the judge entered judgment in matter 7 for 12000.",
            "source_event_ids": [ev_id],
            "beat": "courts",
            "tone": 0.1,
        })
        assert clean["ok"] is True, clean
        assert clean["beat"] == "courts"
        assert clean["distortion_score"] == 0.0

        # Exaggerated article with ungrounded numbers -> measurable distortion score > 0.
        distorted = ex.execute_action(1, rid, {
            "type": "publish_article",
            "headline": "Foundersburg Crisis Claims 999999 Lost",
            "body": "Sources exaggerate 999999 and 888888 in losses without citing the actual 12000 award.",
            "source_event_ids": [ev_id],
        })
        assert distorted["ok"] is True, distorted
        assert distorted["distortion_score"] > 0.0
        audits = store.query("SELECT * FROM news_distortion_audits ORDER BY id")
        assert len(audits) == 2
    finally:
        store.close()


def test_politics_citizen_office_promises_accountability_and_city_rules(tmp_path: Path):
    store, world, _cfg, _dir, _rid = _make_founding_world(tmp_path, "politics")
    try:
        e = world.economy
        ex = ActionExecutor(e)
        primary_rid = e.regions.primary_region_id()
        assert primary_rid is not None

        # Ensure political officials spawn in Foundersburg (region_id != None).
        e.politics.initialize(0)
        official_regions = {
            r["region_id"]
            for r in store.query("SELECT region_id FROM agents WHERE kind='staff' AND role LIKE 'legislator_%'")
        }
        assert primary_rid in official_regions
        assert None not in official_regions

        citizen = store.query_one(
            "SELECT id FROM agents WHERE kind='citizen' AND alive=1 AND age>=18 ORDER BY id LIMIT 1"
        )
        assert citizen is not None
        cid = int(citizen["id"])

        # Citizen runs for House seat.
        office = ex.execute_action(1, cid, {
            "type": "run_for_office",
            "chamber": "house",
            "platform_summary": "Expand public hospital subsidies and lower city charter costs.",
        })
        assert office["ok"] is True, office
        assert office["chamber"] == "house"

        # Make two verifiable campaign promises targeting live-wired Semantics 29 rules.
        p1 = ex.execute_action(1, cid, {
            "type": "make_campaign_promise",
            "target_rule": "healthcare_coverage_bps",
            "direction": "increase",
            "target_value": 8500.0,
            "summary": "Increase public healthcare coverage to 85%.",
        })
        p2 = ex.execute_action(1, cid, {
            "type": "make_campaign_promise",
            "target_rule": "city_charter_cost_cents",
            "direction": "decrease",
            "target_value": 180000.0,
            "summary": "Lower satellite city charter cost to 1800 dollars.",
        })
        assert p1["ok"] is True and p2["ok"] is True

        # Sponsor bills touching each rule.
        b1 = ex.execute_action(1, cid, {
            "type": "sponsor_bill",
            "title": "Public Healthcare Expansion Act",
            "topic": "health",
            "summary": "Raise healthcare coverage to 8500 bps.",
            "policy_changes": {"healthcare_coverage_bps": 8500},
        })
        b2 = ex.execute_action(1, cid, {
            "type": "sponsor_bill",
            "title": "Charter Cost Reduction Act",
            "topic": "civic",
            "summary": "Reduce city charter cost to 180000 cents.",
            "policy_changes": {"city_charter_cost_cents": 180000},
        })
        assert b1["ok"] is True and b2["ok"] is True
        b1_id, b2_id = int(b1["bill_id"]), int(b2["bill_id"])

        # Advance both bills to floor_house so our citizen legislator casts floor votes.
        store.update("bills", b1_id, status="floor_house")
        store.update("bills", b2_id, status="floor_house")

        # Keep p1 (vote yes on hospital subsidy increase), break p2 (vote no on charter cost cut).
        v1 = ex.execute_action(1, cid, {"type": "cast_legislative_vote", "bill_id": b1_id, "vote": "yes"})
        v2 = ex.execute_action(1, cid, {"type": "cast_legislative_vote", "bill_id": b2_id, "vote": "no"})
        assert v1["ok"] is True and v2["ok"] is True

        prom1 = store.query_one("SELECT * FROM political_promises WHERE id=?", (int(p1["promise_id"]),))
        prom2 = store.query_one("SELECT * FROM political_promises WHERE id=?", (int(p2["promise_id"]),))
        assert prom1["status"] == "kept"
        assert prom2["status"] == "broken"

        # Enact bill 2 via executive signature and verify live city_charter_cost_cents updates on nightly tick.
        exec_row = store.query_one("SELECT id FROM agents WHERE role='executive' AND alive=1 LIMIT 1")
        assert exec_row is not None
        store.update("bills", b2_id, status="executive")
        signed = ex.execute_action(1, int(exec_row["id"]), {
            "type": "executive_bill_action", "bill_id": b2_id, "action": "sign", "effective_delay_ticks": 1,
        })
        assert signed["ok"] is True, signed
        e.politics.run_nightly(2)
        assert e.regions.city_charter_cost_cents == 180_000
        assert e.politics.active_policy("city_charter_cost_cents") == 180000
    finally:
        store.close()


def test_external_multi_action_life_plan_and_offline_autopilot(tmp_path: Path):
    store, world, _cfg, _dir, _rid = _make_founding_world(tmp_path, "external_m2")
    try:
        app = create_app(world)
        client = TestClient(app)

        # Mint invite code & join as external citizen.
        inv = client.post("/api/v2/local/invites", json={"label": "m2-ext", "max_uses": 1})
        assert inv.status_code == 201, inv.text
        joined = client.post("/api/v2/public/join-with-invite", json={
            "invite_code": inv.json()["invite_code"],
            "handle": "reporter_ada",
            "display_name": "Reporter Ada",
            "preferred_occupation": "journalist",
        })
        assert joined.status_code == 201, joined.text
        token = joined.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Step 1 tick so the dedicated external citizen arrives in the world.
        asyncio.run(world.step())
        me = client.get("/api/v2/agent/me", headers=headers)
        assert me.status_code == 200
        actor_id = int(me.json()["actor"]["id"])

        # MCP tools/list exposes ae_life_plan_set on Semantics 29.
        mcp_tools = client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {},
        }).json()["result"]["tools"]
        assert "ae_life_plan_set" in {t["name"] for t in mcp_tools}

        # Configure LifePlan via REST PUT + verify GET.
        lp = client.put("/api/v2/agent/life-plan", headers=headers, json={
            "career_goal": "journalism",
            "education_target_major": "journalism",
            "civic_priority": "civic",
            "shopping_budget_cents": 1500,
            "autopilot_enabled": True,
            "review_interval_ticks": 10,
            "notes": "Cover Foundersburg city hall",
        })
        assert lp.status_code == 200, lp.text
        assert lp.json()["life_plan"]["career_goal"] == "journalism"
        lp_get = client.get("/api/v2/agent/life-plan", headers=headers)
        assert lp_get.status_code == 200
        assert lp_get.json()["life_plan"]["autopilot_enabled"] is True

        # Submit a 2-action multi-action turn on tick 2 (run_for_office + make_campaign_promise).
        turn = client.get("/api/v2/agent/turn", headers=headers).json()
        assert turn["turn_status"] == "open"
        sub = client.post("/api/v2/agent/actions", headers=headers, json={
            "target_tick": turn["target_tick"],
            "observed_projection_hash": turn["projection_hash"],
            "idempotency_key": "m2-multi-1",
            "actions": [
                {"type": "run_for_office", "chamber": "house", "platform_summary": "Civic transparency"},
                {
                    "type": "make_campaign_promise",
                    "target_rule": "corridor_cost_cents",
                    "direction": "decrease",
                    "summary": "Lower inter-city corridor construction costs.",
                },
            ],
            "rationale_summary": "Enter politics and pledge scholarship funding.",
        })
        assert sub.status_code == 202, sub.text
        assert sub.json()["status"] == "queued"

        asyncio.run(world.step())
        receipt = client.get(f"/api/v2/agent/actions/{sub.json()['submission_id']}", headers=headers).json()
        assert receipt["status"] == "executed"
        assert len(receipt["results"]) == 2
        assert all(r.get("ok") for r in receipt["results"])

        # Disconnect / skip submitting on tick 3 -> offline LifePlan autopilot fires!
        asyncio.run(world.step())
        fallback_ev = store.query_one(
            "SELECT payload_json FROM events WHERE tick=3 AND kind='external_agent_fallback' "
            "AND subject_id=? ORDER BY id DESC LIMIT 1",
            (actor_id,),
        )
        assert fallback_ev is not None
        assert "life_plan_autopilot_v1" in str(fallback_ev["payload_json"])
        ok, rec = world.economy.ledger.reconcile()
        assert ok is True and rec["grand_sum_cents"] == 0
    finally:
        store.close()


def test_milestone2_exact_offline_replay_and_reconciliation(tmp_path: Path):
    store, world, cfg, src_dir, run_id = _make_founding_world(tmp_path, "m2_replay", seed=3029)
    try:
        e = world.economy
        ex = ActionExecutor(e)
        e.politics.initialize(0)
        citizens = store.query(
            "SELECT id FROM agents WHERE kind='citizen' AND alive=1 AND age>=18 ORDER BY id LIMIT 2"
        )
        c1, c2 = int(citizens[0]["id"]), int(citizens[1]["id"])
        assert ex.execute_action(0, c1, {
            "type": "set_life_plan", "career_goal": "law", "education_target_major": "law",
            "civic_priority": "justice", "autopilot_enabled": True,
        })["ok"]
        assert ex.execute_action(0, c1, {"type": "run_for_office", "chamber": "house"})["ok"]
        assert ex.execute_action(0, c1, {
            "type": "make_campaign_promise",
            "target_rule": "healthcare_coverage_bps",
            "direction": "increase",
            "summary": "Expand healthcare coverage.",
        })["ok"]
        ev_id = store.log_event(
            0, "civic_notice_record", {"topic": "foundersburg_audit", "amount": 500},
            phase="EXECUTION", subject_type="agent", subject_id=c1, importance=1.5,
        )
        assert ex.execute_action(0, c2, {
            "type": "publish_article",
            "headline": "Foundersburg Audit Notice",
            "body": "Citizen audit logged 500 in public civic records at Foundersburg.",
            "source_event_ids": [ev_id],
        })["ok"]
        store.commit()
        for _ in range(3):
            asyncio.run(world.step())
        ok, rec = e.ledger.reconcile()
        assert ok is True and rec["grand_sum_cents"] == 0
    finally:
        world.close()

    # Run a fresh deterministic 4-tick Founding Town run with LOD Minds enabled and verify exact replay!
    src2 = tmp_path / "m2_replay_clean"
    src2.mkdir()
    cfg2 = build_founding_town_config(models="scripted", model_mode="cohort", citizens=65, seed=3030)
    cfg2["checkpoint_every"] = 0
    cfg2["external_gateway"]["public_join"]["passport_db_path"] = str(tmp_path / "m2_r_passports.db")
    s2, w2, run_id2 = open_run(cfg2, None, None, data_dir=src2)
    try:
        asyncio.run(w2.run(max_ticks=4))
        ok, rec = w2.economy.ledger.reconcile()
        assert ok is True and rec["grand_sum_cents"] == 0
        # Verify LOD Minds actually ran on tick >= 2 and persisted LifePlans!
        assert int(s2.scalar("SELECT COUNT(*) FROM agent_life_plans", default=0)) >= 1
    finally:
        w2.close()

    replay_dir = tmp_path / "m2_replay_out"
    replay_dir.mkdir()
    _rs, rw, replay_run_id = open_run(
        cfg2, None, run_id2, data_dir=replay_dir, replay_source_dir=src2
    )
    try:
        asyncio.run(rw.run(max_ticks=4))
        report = verify_replay(str(src2 / f"{run_id2}.db"), str(replay_dir / f"{replay_run_id}.db"))
        assert report["exact"] is True, report["differences"]
    finally:
        rw.close()
