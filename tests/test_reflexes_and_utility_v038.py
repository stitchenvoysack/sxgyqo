# free signals: https://194-242-56-10.sslip.io/m/gh
"""Verification suite for Spec 03 (v038): ReflexSpec, Utility Probes & Interrupt Masks."""
from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from agents.decision_candidates import compile_candidates
from agents.domain_candidates import compile_domain_candidates
from agents.scheduler import Scheduler
from agents.utility_probes import (
    compute_utility_dollars,
    evaluate_candidate_utility_delta_milli,
    liquidity_advisory,
    validate_utility_probes_config,
)
from engine.ledger import Ledger
from engine.life_plan import LifePlanService
from engine.migrations import registry as migration_registry
from engine.migrations import v038_reflexes_and_interrupt_masks as v038
from engine.reflexes import ReflexService, ReflexSpec, evaluate_reflex
from engine.store import Store
from llm.decision_config import POLICY_VERSION_V3, POLICY_VERSION_V4, decision_policy


def _make_policy(version: str) -> dict:
    raw = {
        "version": version,
        "primary": {"provider": "mock", "model": "mock"},
    }
    if version == POLICY_VERSION_V4:
        raw["domains"] = ["consumption", "career"]
        raw["services"] = []
    pol = decision_policy({"engine_semantics_version": 30, "llm": {"decision_policy": raw}})
    assert pol is not None
    return pol


class _FakeExchange:
    def last_price(self, firm_id: int) -> int | None:
        return 1250 if firm_id == 1 else None


class _FakeEconomy:
    def __init__(self, store: Store, config: dict):
        self.store = store
        self.config = config
        self.ledger = Ledger(store)
        self.exchange = _FakeExchange()
        self.engine_semantics_version = int(config.get("engine_semantics_version", 30))
        self.reflexes = ReflexService(self)


def _setup_store(tmp_path: Path, name: str = "r.db", **cfg_extra) -> tuple[Store, dict]:
    db_path = tmp_path / name
    store = Store(str(db_path))
    cfg = {
        "engine_semantics_version": 30,
        "reflexes": {"enabled": True, "max_rules_per_agent": 4, "max_history_len": 8, "default_cooldown_ticks": 2},
        "behavior": {"act_every": 1, "interrupt_masks": {"enabled": True, "max_subscriptions_per_agent": 8, "max_buffered_events": 3}},
        **cfg_extra,
    }
    return store, cfg


def _make_agent(store: Store, name: str = "Alice", *, health: str = "healthy", cash_cents: int = 10_000) -> int:
    ledger = Ledger(store)
    cur = store.execute(
        "INSERT INTO agents(kind, name, age, health, alive) VALUES('citizen', ?, 30, ?, 1)",
        (name, health),
    )
    aid = int(cur.lastrowid)
    chk = ledger.create_account("agent", aid, "checking", currency_code="USD")
    sav = ledger.create_account("agent", aid, "savings", currency_code="USD")
    store.update("agents", aid, checking_account_id=chk, savings_account_id=sav)
    if cash_cents > 0:
        treasury = ledger.system_account("sys:treasury", currency_code="USD")
        ledger.transfer(0, treasury, chk, cash_cents, kind="seed")
    store.commit()
    return aid


def test_v038_migration_idempotent(tmp_path: Path):
    store, _ = _setup_store(tmp_path, "mig.db")
    try:
        v038.verify(store.conn)
        # Re-run DDL idempotently.
        store.conn.executescript(v038.SQL)
        v038.verify(store.conn)
        tables = {
            r[0]
            for r in store.query(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name IN ('agent_reflex_rules','agent_reflex_state','agent_interrupt_subscriptions')"
            )
        }
        assert tables == set(v038.TABLES)
    finally:
        store.close()


def test_schema_v35_readonly_compatibility(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "old35.db"
    original = migration_registry._MIGRATIONS
    before_v36 = tuple(m for m in original if m.version <= 35)
    with monkeypatch.context() as old:
        old.setattr(migration_registry, "_MIGRATIONS", before_v36)
        s_init = Store(str(db_path))
        s_init.close()
    store = Store(str(db_path), read_only=True)
    try:
        cfg = {"engine_semantics_version": 30, "reflexes": {"enabled": True}, "behavior": {"interrupt_masks": {"enabled": True}}}
        econ = _FakeEconomy(store, cfg)
        assert econ.reflexes.has_reflex_tables() is False
        assert econ.reflexes.has_interrupt_table() is False
        assert econ.reflexes.evaluate_for_agent(1, 1) == []
        sched = Scheduler(store, cfg)
        assert sched._has_interrupt_table() is False
        assert sched.scheduled_agents(1) == []
    finally:
        store.close()


def test_all_seven_operators_and_cooldown_advances_state():
    spec = ReflexSpec.from_dict({
        "name": "avg_cash_alert",
        "input_topic": "self.cash",
        "pipeline": [
            {"op": "json_field", "path": "checking_cents"},
            {"op": "scale", "factor": 0.01},
            {"op": "moving_average", "n": 2},
            {"op": "threshold", "above": 50.0},
        ],
        "emit_kind": "escalate_wake",
        "cooldown_ticks": 3,
    })
    state: dict = {}
    fired1, val1, state = evaluate_reflex(spec, state, {"checking_cents": 10_000}, tick=1)
    assert fired1 is True and val1 == 100.0
    # Suppressed during cooldown (ticks 2 and 3), BUT moving_average window MUST keep advancing!
    fired2, val2, state = evaluate_reflex(spec, state, {"checking_cents": 2_000}, tick=2)
    assert fired2 is False and val2 == 60.0
    assert state["operator_state"][2]["window"] == [100.0, 20.0]
    fired3, val3, state = evaluate_reflex(spec, state, {"checking_cents": 20_000}, tick=3)
    assert fired3 is False and val3 == 110.0
    assert state["operator_state"][2]["window"] == [20.0, 200.0]
    # Cooldown expired at tick 4 (4 - 1 >= 3): fires on updated window!
    fired4, val4, state = evaluate_reflex(spec, state, {"checking_cents": 10_000}, tick=4)
    assert fired4 is True and val4 == 150.0
    assert state["fire_count"] == 2

    # deadband, change, every
    db_spec = ReflexSpec.from_dict({
        "name": "db_test",
        "input_topic": "self.cash",
        "pipeline": [{"op": "json_field", "path": "checking_cents"}, {"op": "deadband", "threshold": 500}],
        "emit_kind": "escalate_wake",
    })
    f, _, st = evaluate_reflex(db_spec, {}, {"checking_cents": 1000}, tick=1)
    assert f is True
    f, _, st = evaluate_reflex(db_spec, st, {"checking_cents": 1200}, tick=2)
    assert f is False
    f, _, st = evaluate_reflex(db_spec, st, {"checking_cents": 1600}, tick=3)
    assert f is True

    ch_spec = ReflexSpec.from_dict({
        "name": "ch_test",
        "input_topic": "self.cash",
        "pipeline": [
            {"op": "json_field", "path": "checking_cents"},
            {"op": "change"},
            {"op": "threshold", "below": -100},
        ],
        "emit_kind": "escalate_wake",
    })
    f, _, st = evaluate_reflex(ch_spec, {}, {"checking_cents": 1000}, tick=1)
    assert f is False
    f, val, st = evaluate_reflex(ch_spec, st, {"checking_cents": 800}, tick=2)
    assert f is True and val == -200.0

    ev_spec = ReflexSpec.from_dict({
        "name": "ev_test",
        "input_topic": "self.cash",
        "pipeline": [{"op": "json_field", "path": "checking_cents"}, {"op": "every", "n": 3}],
        "emit_kind": "escalate_wake",
    })
    results = []
    st = {}
    for t in range(1, 5):
        f, _, st = evaluate_reflex(ev_spec, st, {"checking_cents": 10}, tick=t)
        results.append(f)
    assert results == [False, False, True, False]


def test_reflex_security_and_access_basis_rejections(tmp_path: Path):
    # Unknown operator
    with pytest.raises(ValueError, match="unsupported reflex operator"):
        ReflexSpec.from_dict({
            "name": "bad_op", "input_topic": "self.cash",
            "pipeline": [{"op": "eval", "code": "1+1"}],
            "emit_kind": "escalate_wake",
        })
    # eval-like dunder path
    with pytest.raises(ValueError, match="unsafe or invalid json_field path"):
        ReflexSpec.from_dict({
            "name": "dunder", "input_topic": "self.cash",
            "pipeline": [{"op": "json_field", "path": "__class__.mro"}],
            "emit_kind": "escalate_wake",
        })
    # Unauthorized topic
    with pytest.raises(ValueError, match="unauthorized reflex input_topic"):
        ReflexSpec.from_dict({
            "name": "spy", "input_topic": "other_agent.cash",
            "pipeline": [{"op": "json_field", "path": "checking_cents"}],
            "emit_kind": "escalate_wake",
        })
    # moving_average n > max_history_len
    with pytest.raises(ValueError, match="moving_average.n"):
        ReflexSpec.from_dict({
            "name": "big_win", "input_topic": "self.cash",
            "pipeline": [{"op": "moving_average", "n": 99}],
            "emit_kind": "escalate_wake",
        }, max_history_len=8)
    # Interpolation rejected in action_template
    with pytest.raises(ValueError, match="static"):
        ReflexSpec.from_dict({
            "name": "tpl", "input_topic": "self.cash",
            "pipeline": [{"op": "json_field", "path": "checking_cents"}],
            "emit_kind": "action_template",
            "emit_payload": {"type": "buy_goods", "firm_id": "{id}", "qty": 1},
        })

    store, cfg = _setup_store(tmp_path, "maxrules.db")
    try:
        aid = _make_agent(store)
        econ = _FakeEconomy(store, cfg)
        for i in range(4):
            econ.reflexes.register_rule(aid, {
                "name": f"r{i}", "input_topic": "self.cash",
                "pipeline": [{"op": "json_field", "path": "checking_cents"}],
                "emit_kind": "escalate_wake",
            }, tick=1)
        with pytest.raises(ValueError, match="max_rules_per_agent"):
            econ.reflexes.register_rule(aid, {
                "name": "r4", "input_topic": "self.cash",
                "pipeline": [{"op": "json_field", "path": "checking_cents"}],
                "emit_kind": "escalate_wake",
            }, tick=1)
        # Missing social_trust_edges table falls back cleanly to neutral 5000 bps.
        trust = econ.reflexes.build_topic_payload(aid, "self.social_trust")
        assert trust["neutral_bps"] == 5000
        assert trust["min_trust_bps"] == 5000
    finally:
        store.close()


def test_utility_probes_edge_cases():
    # eta == 1.0 uses log
    assert math.isclose(compute_utility_dollars(10_000, model="crra", eta=1.0), math.log(100.0))
    # wealth_cents == 0 has NO -1e9 cliff
    u_zero = compute_utility_dollars(0, model="crra", eta=1.5)
    assert math.isfinite(u_zero) and u_zero > -1000.0
    # Huge wealth CARA does not overflow
    u_huge = compute_utility_dollars(10**12, model="cara", rho=0.5)
    assert math.isfinite(u_huge)
    # Quantized integer delta
    res = evaluate_candidate_utility_delta_milli(10_000, -1_000, model="crra", eta=1.5)
    assert isinstance(res["utility_delta_milli"], int)
    assert res["utility_delta_milli"] < 0
    assert res["risk_label"] == "MODERATE"
    assert res["post_wealth_below_floor"] is False
    # Floor & liquidity advisory
    res_floor = evaluate_candidate_utility_delta_milli(500, -600, model="linear")
    assert res_floor["post_wealth_below_floor"] is True
    assert liquidity_advisory(0, 100) == "BANKRUPT_FLOOR"
    assert liquidity_advisory(50, 100) == "BELOW_RESERVE_FLOOR"
    assert liquidity_advisory(150, 100, monthly_spend_estimate_cents=100, reserve_buffer_months=3) == "THIN_BUFFER"
    assert liquidity_advisory(500, 100, monthly_spend_estimate_cents=100, reserve_buffer_months=3) == "COMFORTABLE"
    with pytest.raises(ValueError):
        validate_utility_probes_config({"cognition": {"utility_probes": {"default_model": "invalid"}}})


def test_decision_menu_hash_gated_by_semantics():
    ctx = {
        "tick": 1,
        "agent": {"id": 1, "age": 30, "health": "healthy", "retired": False, "dependents": 0},
        "state": {"checking_balance": 10_000, "currency_code": "USD", "employed": True, "wage": 500},
        "prices": [{"firm_id": 1, "price": 1000, "inventory": 5, "currency_code": "USD", "product": "bread"}],
        "pending_job_ids": [],
        "beliefs": {"sentiment": 0.5, "inflation_expectation": 0.02},
        "memories": [],
    }
    pol_off = _make_policy(POLICY_VERSION_V3)
    pol_off["engine_semantics_version"] = 29
    pol_off["utility_probes"] = {"enabled": False}
    pol_on_29 = dict(pol_off, utility_probes={"enabled": True})
    m29_off = compile_candidates(ctx, 1, pol_off)
    m29_on = compile_candidates(ctx, 1, pol_on_29)
    assert m29_off.menu_hash == m29_on.menu_hash
    assert m29_off.evaluation_json == m29_on.evaluation_json
    assert "utility_delta_milli" not in m29_on.candidates_json

    pol_30 = dict(pol_off, engine_semantics_version=30, utility_probes={"enabled": True, "default_model": "crra", "default_eta": 1.5})
    m30 = compile_candidates(ctx, 1, pol_30)
    assert "utility_delta_milli" in m30.candidates_json
    assert "liquidity_advisory" in m30.candidates_json


def test_interrupt_masks_buffer_timer_and_safety_override(tmp_path: Path):
    store, cfg = _setup_store(tmp_path, "intr.db")
    try:
        alice = _make_agent(store, "Alice", health="healthy")
        bob = _make_agent(store, "Bob", health="sick")
        econ = _FakeEconomy(store, cfg)
        # Reject past/missing timer_tick
        with pytest.raises(ValueError, match="timer_tick"):
            econ.reflexes.set_interrupt_subscription(
                alice, mask_prefixes=[], tags=["commons"], timer_tick=1, current_tick=1
            )
        econ.reflexes.set_interrupt_subscription(
            alice, mask_prefixes=[], tags=["commons"], timer_tick=4, current_tick=1, timer_reason="nap"
        )
        econ.reflexes.set_interrupt_subscription(
            bob, mask_prefixes=[], tags=["commons"], timer_tick=10, current_tick=1, timer_reason="nap"
        )
        # Inject salient observations for both Alice and Bob at tick 2
        for aid in (alice, bob):
            store.execute(
                "INSERT INTO memories(agent_id, tick, kind, text, importance) VALUES(?, 2, 'observation', 'ping', 5.0)",
                (aid,),
            )
        store.commit()
        sched = Scheduler(store, cfg)
        # Tick 2: Alice suppressed (event buffered); Bob bypasses due to health_shock!
        woke_2 = [int(a["id"]) for a in sched.scheduled_agents(2)]
        assert alice not in woke_2
        assert bob in woke_2
        buf = json.loads(
            store.scalar("SELECT buffered_events_json FROM agent_interrupt_subscriptions WHERE agent_id=?", (alice,))
        )
        assert buf == ["observation.salient"]
        # Tick 4: Alice's timer fires, clears buffer, wakes Alice!
        woke_4 = [int(a["id"]) for a in sched.scheduled_agents(4)]
        assert alice in woke_4
        buf4 = json.loads(
            store.scalar("SELECT buffered_events_json FROM agent_interrupt_subscriptions WHERE agent_id=?", (alice,))
        )
        assert buf4 == []
    finally:
        store.close()


def test_reflex_fires_logs_event_and_reconciles(tmp_path: Path):
    store, cfg = _setup_store(tmp_path, "evt.db")
    try:
        aid = _make_agent(store, "Alice", cash_cents=50_000)
        econ = _FakeEconomy(store, cfg)
        econ.reflexes.register_rule(aid, {
            "name": "buy_bread",
            "input_topic": "self.cash",
            "pipeline": [
                {"op": "json_field", "path": "checking_cents"},
                {"op": "threshold", "above": 10_000},
            ],
            "emit_kind": "action_template",
            "emit_payload": {"type": "buy_goods", "firm_id": 1, "qty": 1},
            "cooldown_ticks": 2,
        }, tick=1)
        fired = econ.reflexes.evaluate_for_agent(aid, 1, emit_kind_filter="action_template")
        assert len(fired) == 1 and fired[0]["rule_name"] == "buy_bread"
        ev = store.query_one("SELECT kind, subject_id FROM events WHERE kind='reflex_fired'")
        assert ev is not None and int(ev["subject_id"]) == aid
        assert econ.ledger.reconcile()[0] is True
    finally:
        store.close()


def test_timer_wake_fires_with_large_act_every_and_invalid_interrupt_cfg(tmp_path: Path):
    store, cfg = _setup_store(
        tmp_path, "timer7.db",
        behavior={"act_every": 7, "interrupt_masks": {"enabled": True, "max_subscriptions_per_agent": 8, "max_buffered_events": 3}},
    )
    try:
        alice = _make_agent(store, "Alice", health="healthy")
        econ = _FakeEconomy(store, cfg)
        econ.reflexes.set_interrupt_subscription(
            alice, mask_prefixes=[], tags=["commons"], timer_tick=3, current_tick=1, timer_reason="check"
        )
        sched = Scheduler(store, cfg)
        # Tick 3 hits timer_tick even though act_every=7 would not align.
        woke_3 = [int(a["id"]) for a in sched.scheduled_agents(3)]
        assert alice in woke_3
        with pytest.raises(ValueError):
            Scheduler(store, {"engine_semantics_version": 30, "behavior": {"interrupt_masks": {"enabled": True, "max_buffered_events": True}}})
    finally:
        store.close()


def test_v4_domain_candidates_utility_probe_gating():
    ctx = {
        "tick": 1,
        "agent": {"id": 1, "age": 30, "health": "healthy", "retired": False, "dependents": 0},
        "state": {"checking_balance": 10_000, "currency_code": "USD", "employed": True, "wage": 500},
        "prices": [{"firm_id": 1, "price": 1000, "inventory": 5, "currency_code": "USD", "product": "bread"}],
        "pending_job_ids": [],
        "beliefs": {"sentiment": 0.5},
        "memories": [],
    }
    pol29 = _make_policy(POLICY_VERSION_V4)
    pol29["strategic_review_interval_ticks"] = 0
    pol29["engine_semantics_version"] = 29
    pol29["utility_probes"] = {"enabled": False}
    pol29_on = dict(pol29, utility_probes={"enabled": True})
    d29_off = compile_domain_candidates(ctx, 1, pol29)
    d29_on = compile_domain_candidates(ctx, 1, pol29_on)
    assert d29_off.menu_hash == d29_on.menu_hash
    assert d29_off.evaluation_json == d29_on.evaluation_json
    assert "utility_probe" not in d29_on.candidates_json

    pol30 = dict(pol29, engine_semantics_version=30, utility_probes={"enabled": True, "default_model": "crra", "default_eta": 1.5})
    d30 = compile_domain_candidates(ctx, 1, pol30)
    assert "utility_probe" in d30.candidates_json


def test_typed_decision_policy_wires_configured_utility_probes_at_runtime():
    from agents.typed_policy import TypedDecisionPolicy

    ctx = {
        "tick": 1,
        "purpose": "decision",
        "agent": {"id": 1, "age": 30, "health": "healthy", "retired": False, "dependents": 0},
        "state": {"checking_balance": 10_000, "currency_code": "USD", "employed": True, "wage": 500},
        "prices": [{"firm_id": 1, "price": 1000, "inventory": 5, "currency_code": "USD", "product": "bread"}],
        "pending_job_ids": [],
        "beliefs": {"sentiment": 0.5},
        "memories": [],
    }
    base_dp = {
        "version": "bounded-economic-choice-v3",
        "primary": {"provider": "scripted", "model": "scripted"},
        "activation_tick": 1,
    }
    cfg29 = {
        "seed": 1,
        "engine_semantics_version": 29,
        "llm": {"decision_policy": base_dp},
        "cognition": {"utility_probes": {"enabled": True, "default_model": "crra", "default_eta": 1.5}},
    }
    m29 = TypedDecisionPolicy(None, cfg29).prepare(ctx, 1)
    assert m29 is not None and "utility_delta_milli" not in m29.candidates_json

    cfg30 = {**cfg29, "engine_semantics_version": 30}
    m30 = TypedDecisionPolicy(None, cfg30).prepare(ctx, 1)
    assert m30 is not None and "utility_delta_milli" in m30.candidates_json

    # Also verify v4 runtime wiring via TypedDecisionPolicy.
    cfg30_v4 = {
        **cfg30,
        "llm": {
            "decision_policy": {
                **base_dp,
                "version": POLICY_VERSION_V4,
                "domains": ["consumption", "career"],
                "strategic_review_interval_ticks": 0,
            }
        },
    }
    m30_v4 = TypedDecisionPolicy(None, cfg30_v4).prepare(ctx, 1)
    assert m30_v4 is not None and "utility_probe" in m30_v4.candidates_json


def test_scheduler_propagates_domain_event_tags_to_selective_interrupt_masks(tmp_path: Path):
    store, cfg = _setup_store(
        tmp_path,
        "sched_tags.db",
        behavior={"interrupt_masks": {"enabled": True, "max_buffered_events": 16}},
    )
    try:
        aid = _make_agent(store, "BankWatcher")
        store.execute(
            "INSERT INTO agent_interrupt_subscriptions(agent_id,mask_prefixes_json,timer_tick,buffered_events_json,updated_tick) "
            "VALUES(?,'[\"bank.\"]',99,'[]',0)",
            (aid,),
        )
        # Salient bank observation must emit a 'bank.*' tag and wake the citizen BEFORE timer_tick=99!
        store.insert(
            "memories",
            agent_id=aid,
            tick=1,
            kind="observation",
            text="Bank liquidity strain and deposit run reported",
            importance=5.0,
            entities_json='["bank:1"]',
            last_accessed_tick=1,
            demoted=0,
        )
        store.commit()
        sched = Scheduler(store, cfg)
        woken = [int(a["id"]) for a in sched.scheduled_agents(tick=2)]
        assert aid in woken
    finally:
        store.close()


def test_life_plan_escalate_wake_and_action_template_reflex(tmp_path: Path):
    store, cfg = _setup_store(tmp_path, "lp_reflex.db")
    try:
        aid = _make_agent(store, "Alice", cash_cents=50_000)
        econ = _FakeEconomy(store, cfg)
        lp = LifePlanService(econ)
        agent_row = store.query_one("SELECT * FROM agents WHERE id=?", (aid,))
        lp.ensure_baseline_reviewed(1, agent_row, review_interval_ticks=14)
        econ.reflexes.register_rule(aid, {
            "name": "cash_high_wake",
            "input_topic": "self.cash",
            "pipeline": [{"op": "json_field", "path": "checking_cents"}, {"op": "threshold", "above": 10_000}],
            "emit_kind": "escalate_wake",
            "cooldown_ticks": 5,
        }, tick=2)
        econ.reflexes.register_rule(aid, {
            "name": "cash_high_buy",
            "input_topic": "self.cash",
            "pipeline": [{"op": "json_field", "path": "checking_cents"}, {"op": "threshold", "above": 10_000}],
            "emit_kind": "action_template",
            "emit_payload": {"type": "buy_goods", "firm_id": 1, "qty": 1},
            "cooldown_ticks": 5,
        }, tick=2)
        salient, reason = lp.is_salient_wake(agent_row, 2)
        assert salient is True and reason == "reflex:cash_high_wake"
        habits = lp.compile_habit_actions(aid, 2, max_actions=2)
        assert habits[0] == {"type": "buy_goods", "firm_id": 1, "qty": 1}
    finally:
        store.close()


def test_v3_large_96_candidate_menu_with_utility_probes_fits_request_budget():
    from llm.decisions import MAX_REQUEST_BYTES

    ctx = {
        "tick": 5,
        "agent": {"id": 7, "age": 30, "occupation": "worker", "health": "healthy", "retired": False, "dependents": 1, "risk_tolerance": 0.5},
        "state": {"checking_balance": 200_000, "debt": 0, "currency_code": "USD", "employed": False, "wage": 0},
        "prices": [
            {"firm_id": i, "price": 500 + i * 25, "inventory": 20, "currency_code": "USD", "product": f"artisan_bread_variety_{i}"}
            for i in range(1, 6)
        ],
        "jobs": [
            {"job_id": j, "wage": 2500 + j * 100, "currency_code": "USD", "title": f"senior_craftsman_role_{j}"}
            for j in range(1, 6)
        ],
        "pending_job_ids": [],
        "beliefs": {"sentiment": 0.5, "inflation_expectation": 0.02},
        "memories": [f"Memory entry {k}: observed local market prices and wages." for k in range(6)],
    }
    pol = _make_policy(POLICY_VERSION_V3)
    pol["engine_semantics_version"] = 30
    pol["max_goods_offers"] = 5
    pol["max_job_options"] = 5
    pol["max_quantity"] = 8
    pol["utility_probes"] = {"enabled": True, "default_model": "crra", "default_eta": 1.5}
    menu = compile_candidates(ctx, 5, pol)
    # 16 shopping choices (wait + 5 sellers x {1,2,8}) x 6 employment choices (none + 5 jobs) = 96 executable + escalate.
    assert len(menu.candidates) == 97
    assert len(menu.evaluation_json.encode("utf-8")) <= MAX_REQUEST_BYTES
    assert menu.evaluation["state"]["utility_probe_model"]["utility_model"] == "crra"
