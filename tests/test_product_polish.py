# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Tests for product polish features: stratified cohorts, retry-failed recovery,
gameplay balance config overrides, and enriched Living Civilization + comms APIs.
"""
from __future__ import annotations

import json
import statistics

import pytest
from fastapi.testclient import TestClient

from engine.cognition import CognitionEconomy
from server.app import create_app
from tests.test_pr196_review_regressions import _make_small_founding_world


def test_stratify_cohorts_equalizes_wealth_and_preserves_legacy_default(tmp_path):
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9101)
    try:
        # Give each citizen a sharply skewed checking balance so naive hash order is unbalanced.
        citizens = store.query(
            "SELECT id, kind, role, occupation, checking_account_id FROM agents WHERE kind='citizen' ORDER BY id"
        )
        for idx, row in enumerate(citizens):
            acct_id = int(row["checking_account_id"])
            store.execute("UPDATE accounts SET balance_cents=? WHERE id=?", ((idx + 1) * 10_000, acct_id))
        store.commit()

        legacy = CognitionEconomy(
            store, world.economy.ledger,
            {"enabled": True, "initial_distribution": {"local": 0.5, "flash": 0.35, "premium": 0.15}},
            engine_semantics_version=world.economy.engine_semantics_version,
            seed=9101,
        )
        assert legacy.stratify_cohorts is False
        legacy_a = legacy._exact_initial_tiers(citizens)
        legacy_b = legacy._exact_initial_tiers(citizens)
        assert legacy_a == legacy_b

        strat = CognitionEconomy(
            store, world.economy.ledger,
            {
                "enabled": True,
                "stratify_cohorts": True,
                "initial_distribution": {"local": 0.5, "flash": 0.35, "premium": 0.15},
            },
            engine_semantics_version=world.economy.engine_semantics_version,
            seed=9101,
        )
        assert strat.stratify_cohorts is True
        strat_tiers = strat._exact_initial_tiers(citizens)
        assert set(strat_tiers) == {int(r["id"]) for r in citizens}

        # Exact counts match legacy distribution.
        for tier in ("local", "flash", "premium"):
            assert sum(1 for t in strat_tiers.values() if t == tier) == sum(
                1 for t in legacy_a.values() if t == tier
            )

        # Stratified mean starting wealth across cohorts stays tightly balanced.
        bal_by_id = {
            int(r["id"]): int(
                store.scalar("SELECT balance_cents FROM accounts WHERE id=?", (int(r["checking_account_id"]),))
            )
            for r in citizens
        }
        means = {}
        for tier in ("local", "flash", "premium"):
            vals = [bal_by_id[aid] for aid, t in strat_tiers.items() if t == tier]
            if vals:
                means[tier] = statistics.mean(vals)
        overall_mean = statistics.mean(bal_by_id.values())
        for tier, m in means.items():
            assert abs(m - overall_mean) / overall_mean < 0.25, (tier, m, overall_mean)
    finally:
        world.close()


def test_clear_failed_active_tick_calls_only_touches_uncommitted_invalid_rows(tmp_path):
    from llm.budget import Governor

    store, world, cfg, _ = _make_small_founding_world(tmp_path, seed=9102)
    try:
        committed_tick = int(store.tick)
        # Reject committed or past ticks unconditionally.
        with pytest.raises(ValueError, match="uncommitted active_tick"):
            world.gateway.clear_failed_active_tick_calls(committed_tick)

        active_tick = committed_tick + 1
        good_id = store.insert(
            "llm_calls", tick=active_tick, agent_id=1, role="citizen",
            provider="venice", model="qwen-4-35b-a3b", purpose="decision",
            cache_key="k-good", request_json="{}",
            response_json=json.dumps({"text": '{"reasoning":"ok","actions":[{"type":"do_nothing"}]}'}),
            in_tokens=10, out_tokens=10, cached=0, cost_usd=0.002, latency_ms=50,
            created_at="2026-12-20T00:00:00+00:00",
        )
        bad_id = store.insert(
            "llm_calls", tick=active_tick, agent_id=2, role="citizen",
            provider="venice_plain", model="minimax-m3-1-flash", purpose="decision",
            cache_key="k-bad", request_json="{}",
            response_json=json.dumps({"text": "not json at all {{{truncated"}),
            in_tokens=10, out_tokens=10, cached=0, cost_usd=0.005, latency_ms=50,
            created_at="2026-12-20T00:00:01+00:00",
        )
        store.commit()
        spend_before = float(store.scalar("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_calls", default=0.0))

        cleared = world.gateway.clear_failed_active_tick_calls(active_tick)
        assert cleared == 1
        # Second call is idempotent and does not double-invalidate already-invalidated rows.
        assert world.gateway.clear_failed_active_tick_calls(active_tick) == 0

        # Good row stays reusable; failed row is non-destructively re-keyed so durable lookup skips it.
        good_lookup = world.gateway._durable_lookup("k-good")
        assert good_lookup is not None and good_lookup.call_id == good_id and good_lookup.ok
        assert world.gateway._durable_lookup("k-bad") is None
        bad_row = store.query_one("SELECT cache_key, cost_usd FROM llm_calls WHERE id=?", (bad_id,))
        assert bad_row is not None
        assert str(bad_row["cache_key"]) == f"invalidated:{bad_id}:k-bad"
        assert float(bad_row["cost_usd"]) == pytest.approx(0.005)

        # Governor durable spend accounting stays exact, including across restarts.
        spend_after = float(store.scalar("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_calls", default=0.0))
        assert spend_after == pytest.approx(spend_before)
        restarted_governor = Governor(store, cfg.get("budget", {}))
        assert restarted_governor.total_spend() == pytest.approx(spend_before)

        # Hosted mode must hide /api/run/retry-failed.
        hosted_client = TestClient(create_app(world, hosted_safe=True))
        assert hosted_client.post("/api/run/retry-failed").status_code == 404
    finally:
        world.close()


def test_enriched_living_civ_and_comms_api_and_hosted_fail_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("VENICE_API_KEY", "sk-super-secret-value-must-never-leak")
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9103)
    try:
        # Insert a sample conversation & direct message so comms payloads are populated.
        conv_id = store.insert(
            "conversations", tick=int(store.tick), participant_ids=json.dumps([1, 2]),
            topic="Market Prices & Wages",
        )
        store.insert(
            "messages", conv_id=conv_id, tick=int(store.tick), agent_id=1, seq=0,
            text="Food inventory feels tight today — we should watch prices.",
        )
        store.insert(
            "messages", conv_id=conv_id, tick=int(store.tick), agent_id=2, seq=1,
            text="Agreed, let us review payroll before closing.",
        )
        store.commit()

        hosted_client = TestClient(create_app(world, hosted_safe=True))
        assert hosted_client.get("/api/v2/civilization/overview").status_code == 404
        assert hosted_client.get("/api/v2/civilization/pulse").status_code == 404
        assert hosted_client.get("/api/v2/civilization/citizen/1").status_code == 404

        local_client = TestClient(create_app(world, hosted_safe=False))
        ov_resp = local_client.get("/api/v2/civilization/overview")
        assert ov_resp.status_code == 200, ov_resp.text
        ov = ov_resp.json()
        assert "sk-super-secret-value-must-never-leak" not in ov_resp.text
        assert "routed_models" in ov["meta"]
        assert "presets" in ov["meta"] and len(ov["meta"]["presets"]) >= 3
        assert "active_conversations" in ov and len(ov["active_conversations"]) >= 1
        assert ov["active_conversations"][0]["topic"] == "Market Prices & Wages"
        assert "activity_state" in ov["citizens"][0]
        assert "occupant_count" in ov["buildings"][0]
        assert "display_name" in ov["buildings"][0]

        pulse_resp = local_client.get("/api/v2/civilization/pulse")
        assert pulse_resp.status_code == 200, pulse_resp.text
        pulse = pulse_resp.json()
        assert "communications" in pulse and len(pulse["communications"]) >= 1

        bio_resp = local_client.get("/api/v2/civilization/citizen/1")
        assert bio_resp.status_code == 200, bio_resp.text
        bio = bio_resp.json()
        assert "recent_conversations" in bio and len(bio["recent_conversations"]) >= 1
    finally:
        world.close()


def test_sector_output_per_worker_override_keeps_prng_and_applies_food_cap(tmp_path):
    import copy
    from run_config import load_config
    from world.bootstrap import open_run

    cfg = copy.deepcopy(load_config("runs/founding-town.yaml"))
    cfg["seed"] = 9104
    cfg["population"]["size"] = 32
    cfg["checkpoint_every"] = 0
    cfg["external_gateway"]["public_join"]["passport_db_path"] = str(tmp_path / "passports.db")
    cfg.setdefault("firms", {})["sector_output_per_worker"] = {"food": 9}
    store, world, _run_id = open_run(cfg, None, None, data_dir=tmp_path)
    try:
        food_firms = store.query("SELECT id, name, product_json FROM firms WHERE sector='food'")
        assert food_firms, "expected at least one food firm"
        for ff in food_firms:
            prod = json.loads(ff["product_json"])
            assert int(prod["output_per_worker"]) == 9
    finally:
        world.close()


def test_overview_exposes_construction_progress_fields(tmp_path):
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9105)
    try:
        region_id = int(store.scalar("SELECT id FROM regions ORDER BY id LIMIT 1"))
        agent_id = int(store.scalar("SELECT id FROM agents WHERE kind='citizen' ORDER BY id LIMIT 1"))
        firm_id = int(store.scalar("SELECT id FROM firms ORDER BY id LIMIT 1"))
        # Advance run_meta tick so progress ratio is strictly between 0.08 and 0.95.
        store.execute("UPDATE run_meta SET tick=10 WHERE id=1")
        parcel_id = store.insert(
            "urban_parcels",
            parcel_key="ring1-test-parcel",
            region_id=region_id,
            x=12.0,
            y=8.0,
            zone_key="commercial",
            blocked=0,
            owner_firm_id=firm_id,
            created_tick=0,
        )
        project_id = store.insert(
            "urban_construction_projects",
            actor_agent_id=agent_id,
            firm_id=firm_id,
            parcel_id=parcel_id,
            template_key="office",
            status="building",
            requested_tick=5,
            completion_tick=15,
            cost_cents=50_000,
            currency_code="USD",
            capacity=12,
        )
        store.commit()

        client = TestClient(create_app(world, hosted_safe=False))
        resp = client.get("/api/v2/civilization/overview")
        assert resp.status_code == 200, resp.text
        buildings = resp.json()["buildings"]
        match = [b for b in buildings if b["id"] == f"project:{project_id}"]
        assert len(match) == 1
        proj = match[0]
        assert proj["status"] == "building"
        assert proj["requested_tick"] == 5
        assert proj["completion_tick"] == 15
        assert proj["construction_progress"] == pytest.approx(0.5)
    finally:
        world.close()


def test_clear_failed_calls_preserves_attempts_fk_repaired_calls_and_spend(tmp_path):
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9106)
    try:
        active_tick = int(store.tick) + 1
        # 1) Repaired call: initial invalid_json attempt followed by a successful repair attempt.
        repaired_id = store.insert(
            "llm_calls", tick=active_tick, agent_id=1, role="citizen",
            provider="venice", model="qwen-4-35b-a3b", purpose="decision",
            cache_key="k-repaired", request_json="{}",
            response_json=json.dumps({"text": '{"reasoning":"repaired","actions":[{"type":"do_nothing"}]}'}),
            in_tokens=10, out_tokens=10, cached=0, cost_usd=0.001, latency_ms=50,
            created_at="2026-12-20T00:00:00+00:00",
        )
        store.insert(
            "llm_attempts", llm_call_id=repaired_id, tick=active_tick, agent_id=1,
            role="citizen", purpose="decision", assigned_tier="local",
            route_reason="tier", route_index=0, provider="venice", model="qwen-4-35b-a3b",
            outcome="invalid_json", error_type="ContractError",
        )
        store.insert(
            "llm_attempts", llm_call_id=repaired_id, tick=active_tick, agent_id=1,
            role="citizen", purpose="decision", assigned_tier="local",
            route_reason="tier", route_index=0, provider="venice", model="qwen-4-35b-a3b",
            outcome="success",
        )
        # 2) Truly failed call with a linked invalid_json attempt (FK reference to llm_calls).
        failed_id = store.insert(
            "llm_calls", tick=active_tick, agent_id=2, role="citizen",
            provider="venice", model="qwen-4-35b-a3b", purpose="decision",
            cache_key="k-failed-fk", request_json="{}",
            response_json=json.dumps({"text": "truncated {{{ not json"}),
            in_tokens=10, out_tokens=10, cached=0, cost_usd=0.003, latency_ms=50,
            created_at="2026-12-20T00:00:01+00:00",
        )
        failed_attempt_id = store.insert(
            "llm_attempts", llm_call_id=failed_id, tick=active_tick, agent_id=2,
            role="citizen", purpose="decision", assigned_tier="local",
            route_reason="tier", route_index=0, provider="venice", model="qwen-4-35b-a3b",
            outcome="invalid_json", error_type="ContractError",
        )
        store.commit()

        cleared = world.gateway.clear_failed_active_tick_calls(active_tick)
        assert cleared == 1
        # Repaired call stays intact and reusable.
        repaired_lookup = world.gateway._durable_lookup("k-repaired")
        assert repaired_lookup is not None and repaired_lookup.call_id == repaired_id
        # Failed call is non-destructively invalidated for reuse while keeping its row & FK link intact.
        assert world.gateway._durable_lookup("k-failed-fk") is None
        attempt_row = store.query_one("SELECT llm_call_id, outcome FROM llm_attempts WHERE id=?", (failed_attempt_id,))
        assert attempt_row is not None
        assert int(attempt_row["llm_call_id"]) == failed_id
        assert attempt_row["outcome"] == "invalid_json"
        failed_row = store.query_one("SELECT cache_key, cost_usd FROM llm_calls WHERE id=?", (failed_id,))
        assert failed_row is not None
        assert str(failed_row["cache_key"]) == f"invalidated:{failed_id}:k-failed-fk"
        assert float(failed_row["cost_usd"]) == pytest.approx(0.003)
    finally:
        world.close()


def test_sector_output_per_worker_clamps_zero_and_negative_to_one(tmp_path):
    import copy
    from run_config import load_config
    from world.bootstrap import open_run

    for raw_val in (0, -5):
        sub = tmp_path / f"clamp_{raw_val}"
        sub.mkdir()
        cfg = copy.deepcopy(load_config("runs/founding-town.yaml"))
        cfg["seed"] = 9107
        cfg["population"]["size"] = 32
        cfg["checkpoint_every"] = 0
        cfg["external_gateway"]["public_join"]["passport_db_path"] = str(sub / "passports.db")
        cfg.setdefault("firms", {})["sector_output_per_worker"] = {"food": raw_val}
        store, world, _run_id = open_run(cfg, None, None, data_dir=sub)
        try:
            food_firms = store.query("SELECT product_json FROM firms WHERE sector='food'")
            assert food_firms
            for ff in food_firms:
                assert int(json.loads(ff["product_json"])["output_per_worker"]) == 1
        finally:
            world.close()


def test_citizen_bio_exact_participant_filter_and_bankrupt_firm_region(tmp_path):
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9108)
    try:
        # Citizen 1 has an older message; citizens 10 & 12 have 12 newer messages.
        # Substring LIKE '%1%' would fill LIMIT 10 with collisions and hide citizen 1's message.
        old_conv = store.insert(
            "conversations", tick=1, participant_ids=json.dumps([1, 2]),
            topic="Early Citizen 1 Exchange",
        )
        store.insert(
            "messages", conv_id=old_conv, tick=1, agent_id=2, seq=0,
            text="Hello Citizen 1, checking in.",
        )
        noise_conv = store.insert(
            "conversations", tick=5, participant_ids=json.dumps([10, 12]),
            topic="Unrelated 10-12 Chatter",
        )
        for seq in range(12):
            store.insert(
                "messages", conv_id=noise_conv, tick=5 + seq, agent_id=10, seq=seq,
                text=f"Noise message {seq}",
            )

        # Add a second region and a bankrupt firm located in that second region.
        second_region_id = store.insert(
            "regions", region_key="eastport", name="Eastport", currency_code="NSD",
            population_target=20, specialization_json="[]",
            x=0.7, y=0.5, legal_ruleset="northstar-us-inspired-1.0", created_tick=0,
        )
        bankrupt_fid = store.scalar("SELECT id FROM firms ORDER BY id DESC LIMIT 1")
        assert bankrupt_fid is not None
        store.execute(
            "UPDATE firms SET status='bankrupt', region_id=? WHERE id=?",
            (int(second_region_id), int(bankrupt_fid)),
        )
        store.execute(
            "UPDATE places SET active=0 WHERE owner_type='firm' AND owner_id=?",
            (int(bankrupt_fid),),
        )
        store.commit()

        client = TestClient(create_app(world, hosted_safe=False))
        bio_resp = client.get("/api/v2/civilization/citizen/1")
        assert bio_resp.status_code == 200, bio_resp.text
        topics = [c["topic"] for c in bio_resp.json()["recent_conversations"]]
        assert "Early Citizen 1 Exchange" in topics
        assert "Unrelated 10-12 Chatter" not in topics

        ov_resp = client.get("/api/v2/civilization/overview")
        assert ov_resp.status_code == 200, ov_resp.text
        bk_buildings = [b for b in ov_resp.json()["buildings"] if b["id"] == f"bankrupt:{int(bankrupt_fid)}"]
        assert len(bk_buildings) == 1
        assert bk_buildings[0]["region_id"] == int(second_region_id)
    finally:
        world.close()


def test_retry_failed_preserves_pause_reason_and_calls_when_start_admission_fails(tmp_path):
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9109)
    try:
        world.config.setdefault("participant_mode", {})["enabled"] = True
        world.runtime.participant.enabled = True
        world.last_pause_reason = "budget_exhausted"
        client = TestClient(create_app(world, hosted_safe=False))
        citizen_id = int(store.scalar("SELECT id FROM agents WHERE kind='citizen' AND alive=1 ORDER BY id LIMIT 1"))
        # Take participant control at the completed-day boundary so continuous start raises HTTP 409.
        take_resp = client.post(
            "/api/participant/control",
            json={"agent_id": citizen_id, "expected_tick": int(store.tick)},
        )
        assert take_resp.status_code in (200, 201), take_resp.text

        active_tick = int(store.tick) + 1
        store.execute("UPDATE run_meta SET active_tick=? WHERE id=1", (active_tick,))
        bad_id = store.insert(
            "llm_calls", tick=active_tick, agent_id=2, role="citizen",
            provider="venice", model="qwen-4-35b-a3b", purpose="decision",
            cache_key="k-refused-check", request_json="{}",
            response_json=json.dumps({"text": "broken {{{ json"}),
            in_tokens=10, out_tokens=10, cached=0, cost_usd=0.001, latency_ms=50,
            created_at="2026-12-20T00:00:01+00:00",
        )
        store.commit()

        # Missing or invalid X-CSRF-Token must be rejected with 403 before mutating anything.
        assert client.post("/api/run/retry-failed").status_code == 403
        assert client.post("/api/run/retry-failed", headers={"X-CSRF-Token": "wrong-token"}).status_code == 403
        assert world.last_pause_reason == "budget_exhausted"
        assert store.scalar("SELECT cache_key FROM llm_calls WHERE id=?", (bad_id,)) == "k-refused-check"

        csrf_token = client.get("/api/v2/operator/session").json()["csrf_token"]
        assert csrf_token
        retry_resp = client.post("/api/run/retry-failed", headers={"X-CSRF-Token": csrf_token})
        assert retry_resp.status_code == 409
        assert world.last_pause_reason == "budget_exhausted"
        # Failed call must NOT be mutated when start admission is refused.
        assert store.scalar("SELECT cache_key FROM llm_calls WHERE id=?", (bad_id,)) == "k-refused-check"

        # Served tick limit reached: must return limit_reached with 0 cleared calls and no mutation.
        store.execute("UPDATE run_meta SET active_tick=NULL WHERE id=1")
        world.runtime.participant.release(int(store.tick), running=False)
        store.execute("UPDATE run_meta SET active_tick=? WHERE id=1", (active_tick,))
        store.commit()
        limit_client = TestClient(create_app(world, served_ticks=0, hosted_safe=False))
        limit_csrf = limit_client.get("/api/v2/operator/session").json()["csrf_token"]
        limit_resp = limit_client.post("/api/run/retry-failed", headers={"X-CSRF-Token": limit_csrf})
        assert limit_resp.status_code == 200, limit_resp.text
        limit_body = limit_resp.json()
        assert limit_body["status"] == "limit_reached"
        assert limit_body["cleared_failed_calls"] == 0
        assert store.scalar("SELECT cache_key FROM llm_calls WHERE id=?", (bad_id,)) == "k-refused-check"
    finally:
        world.close()


def test_living_civ_api_enforces_communication_policy_and_truth_audit(tmp_path):
    from operator_workspace import OperatorWorkspace

    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9110)
    workspace = OperatorWorkspace(tmp_path / "operator-audit.db")
    try:
        store.execute("UPDATE run_meta SET tick=5 WHERE id=1")
        tick = 5
        citizens = [
            int(r["id"])
            for r in store.query("SELECT id FROM agents WHERE kind='citizen' ORDER BY id LIMIT 3")
        ]
        sender_id, recipient_id, third_id = citizens[0], citizens[1], citizens[2]
        ev_id = store.log_event(tick, "test_comm_seed", {}, importance=0.1)

        # 1) Private participant-only delivered DM (must be hidden without audited truth=true).
        priv_thread = store.insert(
            "comm_threads", created_tick=3, created_by_agent_id=sender_id,
            subject="PRIVATE-MERGER-SUBJECT", status="open", root_event_id=ev_id,
        )
        priv_msg = store.insert(
            "comm_messages", thread_id=priv_thread, sender_agent_id=sender_id,
            created_tick=3, deliver_at_tick=4, visibility="participants",
            body_text="SECRET-MERGER-BODY-DO-NOT-LEAK", created_event_id=ev_id, status="delivered",
        )
        priv_aud = store.insert(
            "comm_audiences", message_id=priv_msg, audience_key=f"agent:{recipient_id}",
            audience_kind="agent", audience_agent_id=recipient_id,
            resolved_tick=4, resolution_status="delivered", resolved_recipient_count=1,
        )
        priv_mem = store.insert(
            "memories", agent_id=recipient_id, tick=4, kind="communication",
            text="SECRET-MERGER-BODY-DO-NOT-LEAK", importance=1.0,
        )
        store.insert(
            "comm_deliveries", dedupe_key="a" * 64, message_id=priv_msg, audience_id=priv_aud,
            recipient_agent_id=recipient_id, delivery_tick=4, grant_basis="direct_delivery",
            memory_id=priv_mem, delivery_status="delivered",
        )

        # 2) Queued undelivered private message (deliver_at_tick > tick).
        queued_thread = store.insert(
            "comm_threads", created_tick=5, created_by_agent_id=sender_id,
            subject="QUEUED-FUTURE-SUBJECT", status="open", root_event_id=ev_id,
        )
        queued_msg = store.insert(
            "comm_messages", thread_id=queued_thread, sender_agent_id=sender_id,
            created_tick=5, deliver_at_tick=6, visibility="participants",
            body_text="QUEUED-PRIVATE-BODY-DO-NOT-LEAK", created_event_id=ev_id, status="queued",
        )
        store.insert(
            "comm_audiences", message_id=queued_msg, audience_key=f"agent:{third_id}",
            audience_kind="agent", audience_agent_id=third_id,
            resolved_tick=None, resolution_status="queued", resolved_recipient_count=0,
        )

        # 3) Publicly published message (authorized for ordinary observer via PUBLIC_RELEASE).
        pub_thread = store.insert(
            "comm_threads", created_tick=4, created_by_agent_id=sender_id,
            subject="PUBLIC-TOWN-NOTICE", status="open", root_event_id=ev_id,
        )
        pub_msg = store.insert(
            "comm_messages", thread_id=pub_thread, sender_agent_id=sender_id,
            created_tick=4, deliver_at_tick=5, visibility="public",
            body_text="PUBLIC-TOWN-ANNOUNCEMENT-BODY", created_event_id=ev_id,
            publication_event_id=ev_id, status="published",
        )
        store.insert(
            "comm_audiences", message_id=pub_msg, audience_key="public",
            audience_kind="public", resolved_tick=5, resolution_status="published",
            resolved_recipient_count=1,
        )
        store.commit()

        app = create_app(world, hosted_safe=False, operator_workspace=workspace)
        client = TestClient(app)

        # Default (truth=false): only publicly published comm_messages appear; private & queued are denied.
        ov_resp = client.get("/api/v2/civilization/overview")
        assert ov_resp.status_code == 200, ov_resp.text
        for secret in (
            "PRIVATE-MERGER-SUBJECT",
            "SECRET-MERGER-BODY-DO-NOT-LEAK",
            "QUEUED-FUTURE-SUBJECT",
            "QUEUED-PRIVATE-BODY-DO-NOT-LEAK",
        ):
            assert secret not in ov_resp.text
        ov = ov_resp.json()
        assert ov["meta"]["total_direct_messages"] == 1
        dm_items = [c for c in ov["active_conversations"] if c["source"] == "direct_message"]
        assert [c["id"] for c in dm_items] == [f"dm:{pub_msg}"]
        assert dm_items[0]["access_basis"] == "public_release"

        pulse_resp = client.get("/api/v2/civilization/pulse")
        assert pulse_resp.status_code == 200, pulse_resp.text
        assert "SECRET-MERGER-BODY-DO-NOT-LEAK" not in pulse_resp.text
        assert "QUEUED-PRIVATE-BODY-DO-NOT-LEAK" not in pulse_resp.text
        assert "PUBLIC-TOWN-ANNOUNCEMENT-BODY" in pulse_resp.text

        bio_resp = client.get(f"/api/v2/civilization/citizen/{sender_id}")
        assert bio_resp.status_code == 200, bio_resp.text
        assert "SECRET-MERGER-BODY-DO-NOT-LEAK" not in bio_resp.text
        assert "QUEUED-PRIVATE-BODY-DO-NOT-LEAK" not in bio_resp.text
        assert "PUBLIC-TOWN-ANNOUNCEMENT-BODY" in bio_resp.text
        assert workspace.conn.execute("SELECT COUNT(*) FROM operator_audit").fetchone()[0] == 0

        # Explicit audited operator truth (truth=true): discloses private messages and persists audit rows.
        truth_ov = client.get(
            "/api/v2/civilization/overview",
            params={"truth": "true"},
            headers={"X-Operator-Id": "auditor-alice"},
        )
        assert truth_ov.status_code == 200, truth_ov.text
        assert "SECRET-MERGER-BODY-DO-NOT-LEAK" in truth_ov.text
        audit_rows = workspace.conn.execute(
            "SELECT owner_id, action, outcome FROM operator_audit ORDER BY id"
        ).fetchall()
        assert len(audit_rows) >= 2
        assert all(
            r["owner_id"] == "auditor-alice" and r["outcome"] == "allowed"
            for r in audit_rows
        )

        # Fail closed when operator_workspace is unavailable for truth=true.
        app.state.operator_workspace = None
        denied_resp = client.get("/api/v2/civilization/overview", params={"truth": "true"})
        assert denied_resp.status_code == 403
    finally:
        workspace.close()
        world.close()


def test_venice_profiles_override_political_model_election_intervals():
    from arena.civilization_cli import build_founding_town_config
    from run_config import load_config

    for profile in ("runs/venice-multi-model.yaml", "runs/venice-deepseek-uncensored.yaml"):
        cfg = load_config(profile)
        assert cfg["political_model"]["house_election_interval_ticks"] == 30
        assert cfg["political_model"]["executive_election_interval_ticks"] == 60
        assert "politics" not in cfg

    # CLI launch with venice-multi must preserve reduced token limits and provider concurrency.
    cli_cfg = build_founding_town_config(
        config_path="runs/venice-multi-model.yaml", models="venice-multi"
    )
    direct_cfg = load_config("runs/venice-multi-model.yaml")
    assert cli_cfg["llm"]["decision_max_tokens"] == direct_cfg["llm"]["decision_max_tokens"]
    assert cli_cfg["llm"]["conversation_max_tokens"] == direct_cfg["llm"]["conversation_max_tokens"]
    for pname in ("venice", "venice_plain", "venice_reasoning"):
        assert cli_cfg["llm"]["providers"][pname]["concurrency"] == direct_cfg["llm"]["providers"][pname]["concurrency"]


def test_replay_reconciles_invalidated_call_spend_stats_and_ignores_retry_event(tmp_path):
    import asyncio
    from llm.gateway import Gateway, LLMRequest
    from llm.replay_store import compute_replay_execution_stats
    from world.replay_verify import IGNORED_EVENT_KINDS

    assert "llm_retry_cleared" in IGNORED_EVENT_KINDS

    src_store, src_world, cfg, _ = _make_small_founding_world(tmp_path / "src", seed=9111)
    replay_gw = None
    try:
        tick = int(src_store.tick) + 1
        req1 = LLMRequest(
            tick=tick, agent_id=1, role="citizen", purpose="decision",
            system="sys", user="usr-1",
        )
        req2 = LLMRequest(
            tick=tick, agent_id=2, role="citizen", purpose="decision",
            system="sys", user="usr-2",
        )
        key1 = src_world.gateway._cache_key(req1, "scripted", "scripted")
        key2 = src_world.gateway._cache_key(req2, "scripted", "scripted")
        # 1) Earlier valid call ($0.10) on the same tick before any failure.
        src_store.insert(
            "llm_calls", tick=tick, agent_id=1, role="citizen",
            provider="scripted", model="scripted", purpose="decision",
            cache_key=key1, request_json=json.dumps({"system": "sys", "user": "usr-1"}),
            response_json=json.dumps({"text": '{"reasoning":"first","actions":[{"type":"do_nothing"}]}'}),
            in_tokens=100, out_tokens=20, cached=0, cost_usd=0.10, latency_ms=30,
            created_at="2026-12-20T00:00:00+00:00",
        )
        # 2) Paid failed call ($0.60) on the same uncommitted tick, invalidated non-destructively.
        bad_id = src_store.insert(
            "llm_calls", tick=tick, agent_id=2, role="citizen",
            provider="scripted", model="scripted", purpose="decision",
            cache_key=key2, request_json=json.dumps({"system": "sys", "user": "usr-2"}),
            response_json=json.dumps({"text": "broken {{{ not json"}),
            in_tokens=100, out_tokens=20, cached=0, cost_usd=0.60, latency_ms=40,
            created_at="2026-12-20T00:00:01+00:00",
        )
        src_store.commit()
        assert src_world.gateway.clear_failed_active_tick_calls(tick) == 1
        assert src_store.scalar("SELECT cache_key FROM llm_calls WHERE id=?", (bad_id,)) == f"invalidated:{bad_id}:{key2}"

        # 3) Subsequent valid retried call ($0.05) on the same tick with key2.
        src_store.insert(
            "llm_calls", tick=tick, agent_id=2, role="citizen",
            provider="scripted", model="scripted", purpose="decision",
            cache_key=key2, request_json=json.dumps({"system": "sys", "user": "usr-2"}),
            response_json=json.dumps({"text": '{"reasoning":"retried","actions":[{"type":"do_nothing"}]}'}),
            in_tokens=100, out_tokens=30, cached=0, cost_usd=0.05, latency_ms=35,
            created_at="2026-12-20T00:00:02+00:00",
        )
        src_store.execute("UPDATE run_meta SET tick=? WHERE id=1", (tick,))
        src_store.commit()
        src_db_path = src_store.path
    finally:
        src_world.close()

    # Open a replay gateway with $1.00 world budget (0.10 + 0.60 = 0.70 crosses 0.65 level 1 threshold).
    dst_store, dst_world, _dst_cfg, _ = _make_small_founding_world(tmp_path / "dst", seed=9111)
    replay_cfg = {
        **cfg,
        "replay": True,
        "replay_source_path": str(src_db_path),
        "budget": {**(cfg.get("budget") or {}), "cap_usd": 1.0, "oracle_reserve_usd": 0.0, "report_reserve_usd": 0.0},
    }
    replay_gw = Gateway(dst_store, replay_cfg)
    try:
        # 1) Restore retry-boundary accounting before MORNING cohort scheduling.
        replay_gw.sync_replay_retry_boundary(tick)
        # Boundary accounts id=1 ($0.10) then id=2 ($0.60) in exact source order ($0.70 -> level 1).
        assert replay_gw.governor.total_spend() == pytest.approx(0.70)
        deg_events = [
            json.loads(r["payload_json"])
            for r in dst_store.query("SELECT payload_json FROM events WHERE kind='budget_degradation' ORDER BY id")
        ]
        assert deg_events and deg_events[0]["world_fraction"] == pytest.approx(0.7)

        # 2) Replay requests arrive OUT OF ORDER (req2 before req1) — accounting stays exact & once-only!
        res2 = asyncio.run(replay_gw.complete(req2))
        assert res2.ok is True and res2.parsed["reasoning"] == "retried"
        assert replay_gw.governor.total_spend() == pytest.approx(0.75)

        res1 = asyncio.run(replay_gw.complete(req1))
        assert res1.ok is True and res1.parsed["reasoning"] == "first"
        # Prelogged call 1 is reused without double-charging Governor spend or duplicating rows.
        assert replay_gw.governor.total_spend() == pytest.approx(0.75)

        # Replay consumption stats account for every non-operational source row once.
        stats = compute_replay_execution_stats(replay_gw)
        assert stats["missing_source_calls"] == 0
        assert stats["all_nonoperational_calls_consumed_once"] is True
        # Replay DB llm_calls preserves exact source-call chronological ordering.
        keys = [str(r["cache_key"]) for r in dst_store.query("SELECT cache_key FROM llm_calls ORDER BY id")]
        assert keys == [key1, f"invalidated:{bad_id}:{key2}", key2]
    finally:
        if replay_gw is not None:
            replay_gw.close()
        dst_world.close()


def test_replay_retry_boundary_respects_phase_isolation(tmp_path):
    """An invalidated EVENING failure must not alter MORNING cadence/level during replay."""
    import asyncio
    from llm.gateway import Gateway, LLMRequest
    from llm.replay_store import compute_replay_execution_stats

    src_store, src_world, cfg, _ = _make_small_founding_world(tmp_path / "src_phase", seed=9112)
    try:
        tick = int(src_store.tick) + 1
        morning_req = LLMRequest(
            tick=tick, agent_id=1, role="citizen", purpose="decision",
            system="sys", user="morning-usr",
        )
        evening_req = LLMRequest(
            tick=tick, agent_id=1, role="citizen", purpose="conversation",
            system="sys", user="evening-usr",
        )
        k_morning = src_world.gateway._cache_key(morning_req, "scripted", "scripted")
        k_evening = src_world.gateway._cache_key(evening_req, "scripted", "scripted")

        # 1) MORNING succeeds at $0.10 (cadence 1 / level 0 on a $1.00 budget).
        src_store.insert(
            "llm_calls", tick=tick, agent_id=1, role="citizen",
            provider="scripted", model="scripted", purpose="decision",
            cache_key=k_morning, request_json=json.dumps({"system": "sys", "user": "morning-usr"}),
            response_json=json.dumps({"text": '{"reasoning":"ok","actions":[{"type":"do_nothing"}]}'}),
            in_tokens=50, out_tokens=20, cached=0, cost_usd=0.10, latency_ms=20,
            created_at="2026-12-20T00:00:00+00:00",
        )
        # 2) EVENING fails at $0.71 (would push level to 2 if charged during MORNING!).
        bad_ev_id = src_store.insert(
            "llm_calls", tick=tick, agent_id=1, role="citizen",
            provider="scripted", model="scripted", purpose="conversation",
            cache_key=k_evening, request_json=json.dumps({"system": "sys", "user": "evening-usr"}),
            response_json=json.dumps({"text": "broken evening {{{ json"}),
            in_tokens=50, out_tokens=20, cached=0, cost_usd=0.71, latency_ms=25,
            created_at="2026-12-20T00:00:01+00:00",
        )
        src_store.commit()
        assert src_world.gateway.clear_failed_active_tick_calls(tick) == 1
        # 3) EVENING retry succeeds at $0.05.
        src_store.insert(
            "llm_calls", tick=tick, agent_id=1, role="citizen",
            provider="scripted", model="scripted", purpose="conversation",
            cache_key=k_evening, request_json=json.dumps({"system": "sys", "user": "evening-usr"}),
            response_json=json.dumps({"text": '{"utterance":"hello","done":true}'}),
            in_tokens=50, out_tokens=20, cached=0, cost_usd=0.05, latency_ms=25,
            created_at="2026-12-20T00:00:02+00:00",
        )
        src_store.execute("UPDATE run_meta SET tick=? WHERE id=1", (tick,))
        src_store.commit()
        src_db_path = src_store.path
    finally:
        src_world.close()

    dst_store, dst_world, _dst_cfg, _ = _make_small_founding_world(tmp_path / "dst_phase", seed=9112)
    replay_cfg = {
        **cfg,
        "replay": True,
        "replay_source_path": str(src_db_path),
        "budget": {**(cfg.get("budget") or {}), "cap_usd": 1.0, "oracle_reserve_usd": 0.0, "report_reserve_usd": 0.0},
    }
    replay_gw = Gateway(dst_store, replay_cfg)
    try:
        # Entering MORNING must NOT charge the later EVENING invalidated failure!
        replay_gw.sync_replay_retry_boundary(tick, phase="MORNING")
        assert replay_gw.governor.total_spend() == pytest.approx(0.0)
        assert replay_gw.governor.level() == 0

        res_m = asyncio.run(replay_gw.complete(morning_req))
        assert res_m.ok is True
        assert replay_gw.governor.total_spend() == pytest.approx(0.10)
        assert replay_gw.governor.level() == 0

        # Entering EVENING restores the $0.71 invalidated evening failure ($0.10 + $0.71 = $0.81 -> level 2).
        replay_gw.sync_replay_retry_boundary(tick, phase="EVENING")
        assert replay_gw.governor.total_spend() == pytest.approx(0.81)
        assert replay_gw.governor.level() == 2

        res_e = asyncio.run(replay_gw.complete(evening_req))
        assert res_e.ok is True
        assert replay_gw.governor.total_spend() == pytest.approx(0.86)
        stats = compute_replay_execution_stats(replay_gw)
        assert stats["missing_source_calls"] == 0
        assert stats["all_nonoperational_calls_consumed_once"] is True
        keys = [str(r["cache_key"]) for r in dst_store.query("SELECT cache_key FROM llm_calls ORDER BY id")]
        assert keys == [k_morning, f"invalidated:{bad_ev_id}:{k_evening}", k_evening]
    finally:
        replay_gw.close()
        dst_world.close()


def test_living_civ_prompt_context_excludes_operational_recovery_events(tmp_path):
    from agents.prompts import _OPERATIONAL_EVENT_KINDS
    from world.replay_verify import IGNORED_EVENT_KINDS

    assert IGNORED_EVENT_KINDS <= _OPERATIONAL_EVENT_KINDS
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9113)
    try:
        citizen = store.query_one("SELECT * FROM agents WHERE kind='citizen' ORDER BY id LIMIT 1")
        assert citizen is not None
        tick = int(store.tick) + 1
        # Insert real simulation event followed by operational control-plane markers.
        real_ev_id = store.log_event(tick, "goods_sale", {"qty": 1}, importance=1.0)
        store.log_event(tick, "provider_pause", {"reason": "timeout"}, importance=2.0)
        store.log_event(tick, "llm_retry_cleared", {"active_tick": tick, "cleared_count": 1}, importance=2.0)
        store.commit()

        ctx = world.runtime.ctx._living_civilization_context(citizen, tick)
        recent = ctx["press"]["recent_source_events"]
        kinds = {e["kind"] for e in recent}
        ids = {e["event_id"] for e in recent}
        assert "llm_retry_cleared" not in kinds
        assert "provider_pause" not in kinds
        assert real_ev_id in ids
    finally:
        world.close()


def test_replay_settled_frontier_includes_concurrent_sibling_after_failure(tmp_path):
    import asyncio
    from llm.gateway import Gateway
    from llm.replay_store import compute_replay_execution_stats
    from llm.router import LLMRequest

    src_store, src_world, cfg, _ = _make_small_founding_world(tmp_path / "src_sibling", seed=9114)
    try:
        tick = int(src_store.tick) + 1
        req_fail = LLMRequest(
            tick=tick, agent_id=1, role="citizen", purpose="decision",
            system="sys", user="citizen-1-usr",
        )
        req_sibling = LLMRequest(
            tick=tick, agent_id=2, role="citizen", purpose="decision",
            system="sys", user="citizen-2-sibling-usr",
        )
        k_fail = src_world.gateway._cache_key(req_fail, "scripted", "scripted")
        k_sibling = src_world.gateway._cache_key(req_sibling, "scripted", "scripted")
        # 1) Concurrent MORNING calls finish in order: $0.71 failure, then $0.10 sibling success.
        bad_id = src_store.insert(
            "llm_calls", tick=tick, agent_id=1, role="citizen",
            provider="scripted", model="scripted", purpose="decision",
            cache_key=k_fail, request_json=json.dumps({"system": "sys", "user": "citizen-1-usr"}),
            response_json=json.dumps({"text": "broken morning {{{ json"}),
            in_tokens=50, out_tokens=20, cached=0, cost_usd=0.71, latency_ms=20,
            created_at="2026-12-20T00:00:00+00:00",
        )
        sib_id = src_store.insert(
            "llm_calls", tick=tick, agent_id=2, role="citizen",
            provider="scripted", model="scripted", purpose="decision",
            cache_key=k_sibling, request_json=json.dumps({"system": "sys", "user": "citizen-2-sibling-usr"}),
            response_json=json.dumps({"text": '{"reasoning":"sibling ok","actions":[{"type":"do_nothing"}]}'}),
            in_tokens=50, out_tokens=20, cached=0, cost_usd=0.10, latency_ms=25,
            created_at="2026-12-20T00:00:01+00:00",
        )
        src_store.commit()
        assert src_world.gateway.clear_failed_active_tick_calls(tick) == 1
        # Verify settled_max_call_id recorded the sibling success id (> bad_id).
        ev = src_store.query_one("SELECT payload_json FROM events WHERE kind='llm_retry_cleared' ORDER BY id DESC LIMIT 1")
        assert ev is not None
        assert json.loads(ev["payload_json"])["settled_max_call_id"] == sib_id

        # 2) Retried citizen 1 succeeds at $0.05.
        src_store.insert(
            "llm_calls", tick=tick, agent_id=1, role="citizen",
            provider="scripted", model="scripted", purpose="decision",
            cache_key=k_fail, request_json=json.dumps({"system": "sys", "user": "citizen-1-usr"}),
            response_json=json.dumps({"text": '{"reasoning":"retried ok","actions":[{"type":"do_nothing"}]}'}),
            in_tokens=50, out_tokens=20, cached=0, cost_usd=0.05, latency_ms=25,
            created_at="2026-12-20T00:00:02+00:00",
        )
        src_store.execute("UPDATE run_meta SET tick=? WHERE id=1", (tick,))
        src_store.commit()
        src_db_path = src_store.path
    finally:
        src_world.close()

    dst_store, dst_world, _dst_cfg, _ = _make_small_founding_world(tmp_path / "dst_sibling", seed=9114)
    replay_cfg = {
        **cfg,
        "replay": True,
        "replay_source_path": str(src_db_path),
        "budget": {**(cfg.get("budget") or {}), "cap_usd": 1.0, "oracle_reserve_usd": 0.0, "report_reserve_usd": 0.0},
    }
    replay_gw = Gateway(dst_store, replay_cfg)
    try:
        # Entering MORNING must restore BOTH the $0.71 failure AND the later $0.10 sibling
        # before cohort selection ($0.81 -> level 2), without double-logging sibling on consume.
        replay_gw.sync_replay_retry_boundary(tick, phase="MORNING")
        assert replay_gw.governor.total_spend() == pytest.approx(0.81)
        assert replay_gw.governor.level() == 2

        res_sib = asyncio.run(replay_gw.complete(req_sibling))
        assert res_sib.ok is True
        assert replay_gw.governor.total_spend() == pytest.approx(0.81)

        res_retried = asyncio.run(replay_gw.complete(req_fail))
        assert res_retried.ok is True
        assert replay_gw.governor.total_spend() == pytest.approx(0.86)

        stats = compute_replay_execution_stats(replay_gw)
        assert stats["missing_source_calls"] == 0
        assert stats["all_nonoperational_calls_consumed_once"] is True
        keys = [str(r["cache_key"]) for r in dst_store.query("SELECT cache_key FROM llm_calls ORDER BY id")]
        assert keys == [f"invalidated:{bad_id}:{k_fail}", k_sibling, k_fail]
    finally:
        replay_gw.close()
        dst_world.close()

    # Also verify a sibling success skipped by higher retry cadence is still attested once.
    dst_skip_store, dst_skip_world, _dst_skip_cfg, _ = _make_small_founding_world(tmp_path / "dst_sibling_skip", seed=9114)
    replay_skip_gw = Gateway(dst_skip_store, replay_cfg)
    try:
        replay_skip_gw.sync_replay_retry_boundary(tick, phase="MORNING")
        assert replay_skip_gw.governor.total_spend() == pytest.approx(0.81)
        assert replay_skip_gw.governor.level() == 2
        # Citizen 2 (req_sibling) is skipped on retry; only citizen 1 (req_fail) runs.
        res_only_retried = asyncio.run(replay_skip_gw.complete(req_fail))
        assert res_only_retried.ok is True
        assert replay_skip_gw.governor.total_spend() == pytest.approx(0.86)
        skip_stats = compute_replay_execution_stats(replay_skip_gw)
        assert skip_stats["missing_source_calls"] == 0
        assert skip_stats["all_nonoperational_calls_consumed_once"] is True
    finally:
        replay_skip_gw.close()
        dst_skip_world.close()


def test_historical_citizen_standings_retains_later_promoted_staff(tmp_path):
    from world.narrative_director import _build_citizen_standings

    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9115)
    try:
        initial_standings = _build_citizen_standings(store, as_of_tick=0, committed_tick=0, reconciled=True)
        assert initial_standings
        cid = int(initial_standings[0]["actor_id"])
        existing_staff = store.query_one(
            "SELECT agency_id, region_id, place_id FROM agency_staff ORDER BY id LIMIT 1"
        )
        assert existing_staff is not None
        agency_id = int(existing_staff["agency_id"])
        region_id = int(existing_staff["region_id"])
        place_id = int(existing_staff["place_id"])
        # Promote the #1 citizen to permit_clerk staff on Day 5 using the canonical promotion contract.
        store.execute("UPDATE run_meta SET tick=5 WHERE id=1")
        store.execute("UPDATE agents SET kind='staff' WHERE id=?", (cid,))
        store.insert(
            "agency_staff",
            agent_id=cid,
            agency_id=agency_id,
            region_id=region_id,
            place_id=place_id,
            role_key="permit_clerk",
            effective_tick=5,
            created_tick=5,
        )
        store.log_event(
            5,
            "agency_staff_succeeded",
            {
                "role_key": "permit_clerk",
                "region_id": region_id,
                "place_id": place_id,
                "semantic_receipt": {
                    "actor": {"type": "agency", "id": agency_id},
                    "verb": "reassigned",
                    "object": {"type": "agent", "id": cid},
                    "outcome": "active",
                },
            },
            phase="NIGHT_CLOSE",
            subject_type="agent",
            subject_id=cid,
        )
        store.commit()

        day0_ids = [row["actor_id"] for row in _build_citizen_standings(store, as_of_tick=0, committed_tick=5, reconciled=True)]
        day5_ids = [row["actor_id"] for row in _build_citizen_standings(store, as_of_tick=5, committed_tick=5, reconciled=True)]
        assert cid in day0_ids
        assert cid not in day5_ids
    finally:
        world.close()


def test_replay_newsroom_zero_invalidation_pause_does_not_precharge_morning(tmp_path):
    import asyncio
    from llm.gateway import Gateway
    from llm.replay_store import compute_replay_execution_stats
    from llm.router import LLMRequest

    src_store, src_world, cfg, _ = _make_small_founding_world(tmp_path / "src_newsroom_pause", seed=9116)
    try:
        tick = int(src_store.tick) + 1
        req_morning = LLMRequest(
            tick=tick, agent_id=1, role="citizen", purpose="decision",
            system="sys", user="morning-only-usr",
        )
        k_morning = src_world.gateway._cache_key(req_morning, "scripted", "scripted")
        # 1) MORNING succeeded at $0.81; then NEWSROOM paused on transport error with 0 newsroom rows.
        src_store.insert(
            "llm_calls", tick=tick, agent_id=1, role="citizen",
            provider="scripted", model="scripted", purpose="decision",
            cache_key=k_morning, request_json=json.dumps({"system": "sys", "user": "morning-only-usr"}),
            response_json=json.dumps({"text": '{"reasoning":"ok","actions":[{"type":"do_nothing"}]}'}),
            in_tokens=50, out_tokens=20, cached=0, cost_usd=0.81, latency_ms=20,
            created_at="2026-12-20T00:00:00+00:00",
        )
        src_store.set_meta(active_tick=tick, next_phase="NEWSROOM", phase="NEWSROOM")
        src_store.commit()
        assert src_world.gateway.clear_failed_active_tick_calls(tick) == 0
        ev = src_store.query_one("SELECT payload_json FROM events WHERE kind='llm_retry_cleared' ORDER BY id DESC LIMIT 1")
        assert ev is not None
        assert json.loads(ev["payload_json"])["resume_phase"] == "NEWSROOM"
        src_store.execute("UPDATE run_meta SET tick=?, active_tick=NULL, next_phase='NIGHT_CLOSE' WHERE id=1", (tick,))
        src_store.commit()
        src_db_path = src_store.path
    finally:
        src_world.close()

    dst_store, dst_world, _dst_cfg, _ = _make_small_founding_world(tmp_path / "dst_newsroom_pause", seed=9116)
    replay_cfg = {
        **cfg,
        "replay": True,
        "replay_source_path": str(src_db_path),
        "budget": {**(cfg.get("budget") or {}), "cap_usd": 1.0, "oracle_reserve_usd": 0.0, "report_reserve_usd": 0.0},
    }
    replay_gw = Gateway(dst_store, replay_cfg)
    try:
        # Entering MORNING must NOT pre-charge the completed morning call from a NEWSROOM retry.
        replay_gw.sync_replay_retry_boundary(tick, phase="MORNING")
        assert replay_gw.governor.total_spend() == pytest.approx(0.0)
        assert replay_gw.governor.level() == 0

        res = asyncio.run(replay_gw.complete(req_morning))
        assert res.ok is True
        assert replay_gw.governor.total_spend() == pytest.approx(0.81)

        replay_gw.sync_replay_retry_boundary(tick, phase="NEWSROOM")
        assert replay_gw.governor.total_spend() == pytest.approx(0.81)
        stats = compute_replay_execution_stats(replay_gw)
        assert stats["missing_source_calls"] == 0
        assert stats["all_nonoperational_calls_consumed_once"] is True
    finally:
        replay_gw.close()
        dst_world.close()


def test_replay_checkpoint_origin_excludes_inherited_calls_from_retry_restoration(tmp_path):
    import asyncio
    import shutil
    from engine.store import Store
    from llm.gateway import Gateway
    from llm.router import LLMRequest

    # 1) Create an origin checkpoint DB with $0.75 of already-committed llm_calls.
    origin_store, origin_world, cfg, _ = _make_small_founding_world(tmp_path / "origin_cp", seed=9117)
    try:
        t0 = int(origin_store.tick)
        origin_store.insert(
            "llm_calls", tick=t0, agent_id=1, role="citizen",
            provider="scripted", model="scripted", purpose="decision",
            cache_key="k-inherited-0", request_json=json.dumps({"system": "sys", "user": "t0-usr"}),
            response_json=json.dumps({"text": '{"reasoning":"ok","actions":[{"type":"do_nothing"}]}'}),
            in_tokens=50, out_tokens=20, cached=0, cost_usd=0.75, latency_ms=20,
            created_at="2026-12-20T00:00:00+00:00",
        )
        origin_store.commit()
        origin_db_path = origin_store.path
    finally:
        origin_world.close()

    # 2) Copy origin checkpoint into a recorded source DB and a replay destination DB
    #    (mirroring open_continuation), then add a retried tick 1 ($0.10 failed + $0.05 ok) to source.
    src_db_path = tmp_path / "src_cont.db"
    dst_db_path = tmp_path / "dst_cont.db"
    shutil.copy2(origin_db_path, src_db_path)
    shutil.copy2(origin_db_path, dst_db_path)

    src_store = Store(str(src_db_path), create=False)
    src_gw = Gateway(src_store, {**cfg, "replay": False})
    try:
        tick = int(src_store.tick) + 1
        req_next = LLMRequest(
            tick=tick, agent_id=1, role="citizen", purpose="decision",
            system="sys", user="t1-usr",
        )
        k_next = src_gw._cache_key(req_next, "scripted", "scripted")
        src_store.insert(
            "llm_calls", tick=tick, agent_id=1, role="citizen",
            provider="scripted", model="scripted", purpose="decision",
            cache_key=k_next, request_json=json.dumps({"system": "sys", "user": "t1-usr"}),
            response_json=json.dumps({"text": "broken t1 {{{ json"}),
            in_tokens=50, out_tokens=20, cached=0, cost_usd=0.10, latency_ms=20,
            created_at="2026-12-20T00:01:00+00:00",
        )
        src_store.set_meta(active_tick=tick, next_phase="MORNING", phase="MORNING")
        src_store.commit()
        assert src_gw.clear_failed_active_tick_calls(tick) == 1
        src_store.insert(
            "llm_calls", tick=tick, agent_id=1, role="citizen",
            provider="scripted", model="scripted", purpose="decision",
            cache_key=k_next, request_json=json.dumps({"system": "sys", "user": "t1-usr"}),
            response_json=json.dumps({"text": '{"reasoning":"ok","actions":[{"type":"do_nothing"}]}'}),
            in_tokens=50, out_tokens=20, cached=0, cost_usd=0.05, latency_ms=20,
            created_at="2026-12-20T00:01:01+00:00",
        )
        src_store.execute("UPDATE run_meta SET tick=?, active_tick=NULL WHERE id=1", (tick,))
        src_store.commit()
    finally:
        src_gw.close()
        src_store.close()

    dst_store = Store(str(dst_db_path), create=False)
    replay_cfg = {
        **cfg,
        "replay": True,
        "replay_source_path": str(src_db_path),
        "budget": {**(cfg.get("budget") or {}), "cap_usd": 2.0, "oracle_reserve_usd": 0.0, "report_reserve_usd": 0.0},
    }
    replay_gw = Gateway(dst_store, replay_cfg)
    try:
        # Inherited $0.75 must NOT be re-logged or double-charged at the tick 1 MORNING boundary.
        assert replay_gw.governor.total_spend() == pytest.approx(0.75)
        replay_gw.sync_replay_retry_boundary(tick, phase="MORNING")
        assert replay_gw.governor.total_spend() == pytest.approx(0.85)
        res = asyncio.run(replay_gw.complete(req_next))
        assert res.ok is True
        assert replay_gw.governor.total_spend() == pytest.approx(0.90)
        assert dst_store.scalar("SELECT COUNT(*) FROM llm_calls") == 3
    finally:
        replay_gw.close()
        dst_store.close()


def test_citizen_standings_stay_empty_when_only_staff_or_institutions_remain(tmp_path):
    from world.narrative_director import _build_citizen_standings

    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9118)
    try:
        # Mark every citizen deceased while leaving institutional/staff agents alive.
        store.execute("UPDATE agents SET alive=0, died_tick=0 WHERE kind='citizen'")
        store.commit()
        assert int(store.scalar("SELECT COUNT(*) FROM agents WHERE alive=1 AND kind!='citizen'") or 0) > 0
        standings = _build_citizen_standings(store, as_of_tick=0, committed_tick=0, reconciled=True)
        assert standings == []
    finally:
        world.close()
