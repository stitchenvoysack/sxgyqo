# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Tests for 30-day mixed scenario tuning, IPO age config, and regional genesis."""
from __future__ import annotations

import asyncio
import random
from pathlib import Path

import pytest

from engine.core import Economy
from engine.firms import Firms
from engine.ledger import Ledger
from engine.store import Store
from run import load_config, open_run, replay_headless
from world.replay_verify import verify_replay


ROOT = Path(__file__).resolve().parents[1]


def test_mixed_openai_local_30d_config_has_tuned_parameters_and_opt_ins() -> None:
    cfg = load_config(str(ROOT / "runs" / "mixed-openai-local-30d.yaml"))

    assert cfg["firms"]["service_sector_prompts"] is True
    assert cfg["firms"]["terminalize_stale_applications"] is True
    assert cfg["beliefs"]["ground_civic_attention_numbers"] is True
    assert cfg["information"]["public_event_details"] is True

    firms = cfg["firms"]
    assert firms["count"] == 6
    assert firms["listed"] == 3
    assert firms["listed_across_regions"] is True
    assert firms["target_headcount"] == 3
    assert firms["default_wage_cents"] == 50_000
    assert firms["wage_price_multiplier"] == 60
    assert firms["opening_capital_per_worker_cents"] == 30_000
    assert firms["initial_capital_range_cents"] == [90_000, 140_000]
    assert firms["ipo_min_age_ticks"] == 10
    assert firms["workforce_recovery_activation_tick"] == 1
    assert firms["workforce_recovery_target_headcount"] == 3
    assert firms["workforce_recovery_operational_activation_tick"] == 1
    assert firms["workforce_recovery_batch_size"] == 2

    assert cfg["behavior"]["institutional_act_every"] == 5
    assert cfg["behavior"]["portfolio_every"] == 3
    assert cfg["behavior"]["career_every"] == 7

    assert cfg["vc"]["fund_cents"] == 1_500_000
    assert cfg["entrepreneurship"]["preseed_raise_cents"] == 100_000
    assert cfg["entrepreneurship"]["preseed_pitch_delay_ticks"] == 5

    assert cfg["population"]["target_total"] == 57
    assert cfg["living_world"]["core_agents"] == 12
    region_pops = {r["key"]: r["population"] for r in cfg["living_world"]["regions"]}
    assert region_pops == {"northstar": 35, "ironvale": 11, "suncoast": 11}
    assert sum(region_pops.values()) == cfg["population"]["target_total"]

    assert cfg["llm"]["decision_policy"] is None


def test_ipo_min_age_ticks_defaults_to_30_and_wires_from_config(tmp_path: Path) -> None:
    store = Store(str(tmp_path / "ipo_age.db"))
    try:
        store.init_run_meta("ipo-age", 42, {"engine_semantics_version": 20})
        ledger = Ledger(store)
        default_firms = Firms(store, ledger, engine_semantics_version=20)
        assert default_firms.ipo_min_age_ticks == 30

        eco_default = Economy(store, {"engine_semantics_version": 20}, random.Random(42), random.Random(42))
        eco_default.ensure_system_accounts()
        chk = ledger.create_account("agent", 1, "checking", opening_cents=500_000, currency_code="USD")
        store.insert("agents", id=1, name="Founder", kind="citizen", checking_account_id=chk)
        firm_id = default_firms.found_firm(0, 1, "Test Co", "tech", opening_capital_cents=200_000)

        q29 = default_firms.ipo_qualification(29, firm_id)
        assert q29["qualified"] is False
        assert "firm needs 30 ticks of operating history" in q29["reasons"]

        q30 = default_firms.ipo_qualification(30, firm_id)
        assert q30["qualified"] is True

        eco = Economy(
            store,
            {"engine_semantics_version": 20, "firms": {"ipo_min_age_ticks": 10}},
            random.Random(42),
            random.Random(42),
        )
        assert eco.firms.ipo_min_age_ticks == 10
        assert eco.firms.ipo_qualification(9, firm_id)["qualified"] is False
        assert "firm needs 10 ticks of operating history" in eco.firms.ipo_qualification(9, firm_id)["reasons"]
        assert eco.firms.ipo_qualification(10, firm_id)["qualified"] is True

        clamped = Firms(store, ledger, engine_semantics_version=20, ipo_min_age_ticks=-5)
        assert clamped.ipo_min_age_ticks == 0
    finally:
        store.close()


def test_genesis_initial_capital_range_validation_and_bounds(tmp_path: Path) -> None:
    cfg = load_config(str(ROOT / "runs" / "mixed-openai-local-30d.yaml"))
    cfg["checkpoint_every"] = 0
    cfg["llm"]["default_route"] = {"provider": "scripted", "model": "scripted"}
    cfg["llm"]["routes"] = {k: {"provider": "scripted", "model": "scripted"} for k in cfg["llm"]["routes"]}

    store, world, _ = open_run(cfg, None, None, data_dir=tmp_path / "valid")
    try:
        # Firms 1..6 come from Genesis._firms(); 7..8 are hospital/insurer.
        for row in store.query(
            "SELECT f.id, a.balance_cents FROM firms f "
            "JOIN accounts a ON a.id=f.account_id WHERE f.id <= 6 ORDER BY f.id"
        ):
            assert 90_000 <= int(row["balance_cents"]) <= 140_000

        # Genesis staffing wages use configured default_wage_cents / wage_price_multiplier.
        for row in store.query(
            "SELECT wage_cents FROM employments WHERE firm_id <= 6 ORDER BY id"
        ):
            assert 50_000 <= int(row["wage_cents"]) <= 900 * 60

        listed_currencies = {
            str(r["currency_code"])
            for r in store.query(
                "SELECT DISTINCT currency_code FROM firms WHERE status='listed'"
            )
        }
        assert listed_currencies == {"NSD", "IVC", "SCD"}

        genesis_currencies = {
            str(r["currency_code"])
            for r in store.query(
                "SELECT DISTINCT currency_code FROM firms WHERE id <= 6"
            )
        }
        assert genesis_currencies == {"NSD", "IVC", "SCD"}
    finally:
        world.close()

    from world.genesis import Genesis

    for idx, bad_range in enumerate(([400_000, 200_000], [-1, 100], [100], [True, 200_000])):
        bad_cfg = load_config(str(ROOT / "runs" / "mixed-openai-local-30d.yaml"))
        bad_cfg["firms"]["initial_capital_range_cents"] = bad_range
        bad_store = Store(str(tmp_path / f"bad_{idx}.db"))
        try:
            bad_store.init_run_meta(f"bad-{idx}", 42, bad_cfg)
            eco = Economy(bad_store, bad_cfg, random.Random(42), random.Random(42))
            with pytest.raises(ValueError, match="initial_capital_range_cents"):
                Genesis(eco, bad_cfg, random.Random(42)).build()
        finally:
            bad_store.close()


def test_genesis_listed_across_regions_false_preserves_legacy_order(tmp_path: Path) -> None:
    cfg_default = load_config(str(ROOT / "runs" / "flagship-unsealing.yaml"))
    cfg_default["checkpoint_every"] = 0
    cfg_explicit_false = load_config(str(ROOT / "runs" / "flagship-unsealing.yaml"))
    cfg_explicit_false["checkpoint_every"] = 0
    cfg_explicit_false["firms"]["listed_across_regions"] = False

    s1, w1, _ = open_run(cfg_default, None, None, data_dir=tmp_path / "d1")
    s2, w2, _ = open_run(cfg_explicit_false, None, None, data_dir=tmp_path / "d2")
    try:
        rows1 = [dict(r) for r in s1.query("SELECT id, name, status, region_id, currency_code FROM firms ORDER BY id")]
        rows2 = [dict(r) for r in s2.query("SELECT id, name, status, region_id, currency_code FROM firms ORDER BY id")]
        assert rows1 == rows2
    finally:
        w1.close()
        w2.close()


def test_mixed_30d_tuned_scripted_simulation_reconciles_and_replays(tmp_path: Path) -> None:
    cfg = load_config(str(ROOT / "runs" / "mixed-openai-local-30d.yaml"))
    cfg["checkpoint_every"] = 0
    cfg["llm"]["default_route"] = {"provider": "scripted", "model": "scripted"}
    cfg["llm"]["routes"] = {k: {"provider": "scripted", "model": "scripted"} for k in cfg["llm"]["routes"]}

    store, world, _ = open_run(cfg, None, None, data_dir=tmp_path)
    source_path = Path(store.path)
    source_run_id = str(store.get_meta()["run_id"])
    try:
        for _ in range(30):
            asyncio.run(world.step())

        ok, diag = world.economy.ledger.reconcile()
        assert ok is True, diag
        assert diag["grand_sum_cents"] == 0

        # Broad multi-region equity participation, trading, and early IPO activity.
        listed_currencies = {
            str(r["currency_code"])
            for r in store.query(
                "SELECT DISTINCT currency_code FROM firms WHERE status='listed'"
            )
        }
        assert listed_currencies == {"NSD", "IVC", "SCD"}
        buy_orders = int(store.scalar("SELECT COUNT(*) FROM orders WHERE side='buy'", default=0) or 0)
        sell_orders = int(store.scalar("SELECT COUNT(*) FROM orders WHERE side='sell'", default=0) or 0)
        trades = int(store.scalar("SELECT COUNT(*) FROM trades", default=0) or 0)
        ipo_offerings = int(store.scalar("SELECT COUNT(*) FROM ipo_offerings", default=0) or 0)
        ipo_bids = int(store.scalar("SELECT COUNT(*) FROM ipo_bids", default=0) or 0)
        assert buy_orders > 0
        assert sell_orders > 0
        assert trades > 0
        assert ipo_offerings > 0
        assert ipo_bids > 0

        # Credit officer actively underwrites working-capital demand and disburses loans.
        loan_apps = int(store.scalar("SELECT COUNT(*) FROM loan_applications", default=0) or 0)
        approved_apps = int(store.scalar(
            "SELECT COUNT(*) FROM loan_applications WHERE status='approved'", default=0) or 0)
        loans_count = int(store.scalar("SELECT COUNT(*) FROM loans", default=0) or 0)
        assert loan_apps > 0
        assert approved_apps > 0
        assert loans_count > 0

        # Active hiring, firm solvency, and much lower unemployment than the 38.2% baseline.
        active_hires = int(store.scalar(
            "SELECT COUNT(*) FROM employments WHERE status='active'", default=0) or 0)
        wage_missed = int(store.scalar(
            "SELECT COUNT(*) FROM events WHERE kind='wage_missed'", default=0) or 0)
        unemployment = float(store.metric_latest("unemployment", 1.0) or 1.0)
        assert active_hires >= 15
        assert wage_missed == 0
        assert unemployment < 0.20
    finally:
        world.close()

    replay_store, replay_world, _ = open_run({}, None, source_run_id, data_dir=tmp_path)
    try:
        asyncio.run(replay_headless(replay_world, 30))
        proof = verify_replay(source_path, replay_store.path)
        assert proof["exact"] is True, proof["differences"]
        assert proof["differences"] == []
        assert proof["source_hash"] == proof["replay_hash"]
    finally:
        replay_world.close()
