# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Verification suite for Spec 04 (v039): progressive taxation, Saez estimator & rebates."""
from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from engine.fiscal_policy import (
    FiscalPolicyService,
    TaxBracket,
    apportion_rebate_cents,
    compute_progressive_tax_cents,
    estimate_saez_schedule,
    scale_us_federal_2018_brackets,
    validate_fiscal_policy_config,
)
from engine.ledger import Ledger
from engine.migrations import v039_fiscal_policy_state as v039
from engine.semantics import UnsupportedEngineSemantics
from engine.store import Store


def test_progressive_tax_exact_slices_and_no_172pct_bug():
    brackets = (
        TaxBracket(0, 1000),
        TaxBracket(100_000, 2000),
        TaxBracket(300_000, 5000),
    )
    tax, marg = compute_progressive_tax_cents(400_000, brackets)
    # 100_000 * 10% + 200_000 * 20% + 100_000 * 50% = 10_000 + 40_000 + 50_000 = 100_000
    assert tax == 100_000
    assert marg == 5000
    assert 0 <= tax <= 400_000

    # US Federal 2018 scaled
    fed = scale_us_federal_2018_brackets(1.0)
    t_fed, m_fed = compute_progressive_tax_cents(2_000_000, fed)
    expected = (970_000 * 1000) // 10_000 + ((2_000_000 - 970_000) * 1200) // 10_000
    assert t_fed == expected and m_fed == 1200
    assert 0 <= t_fed <= 2_000_000


def test_fiscal_validation_rejections():
    with pytest.raises(UnsupportedEngineSemantics):
        validate_fiscal_policy_config({"regime": "us_federal_2018_scaled"}, engine_semantics_version=29)
    with pytest.raises(UnsupportedEngineSemantics):
        validate_fiscal_policy_config({"rebate_mode": "largest_remainder"}, engine_semantics_version=29)
    with pytest.raises(ValueError, match="unknown fiscal_policy"):
        validate_fiscal_policy_config({"bogus": 1})
    with pytest.raises(ValueError, match="non-empty"):
        validate_fiscal_policy_config({"regime": "fixed_brackets", "brackets": []})
    with pytest.raises(ValueError, match="must be 0"):
        validate_fiscal_policy_config({"regime": "fixed_brackets", "brackets": [{"cutoff_cents": 100, "rate_bps": 1000}]})
    with pytest.raises(ValueError, match="strictly ascending"):
        validate_fiscal_policy_config({
            "regime": "fixed_brackets",
            "brackets": [{"cutoff_cents": 0, "rate_bps": 1000}, {"cutoff_cents": 0, "rate_bps": 2000}],
        })
    with pytest.raises(ValueError, match="<= 10000"):
        validate_fiscal_policy_config({
            "regime": "fixed_brackets",
            "brackets": [{"cutoff_cents": 0, "rate_bps": 10_001}],
        })
    with pytest.raises(ValueError, match="integer"):
        validate_fiscal_policy_config({
            "regime": "fixed_brackets",
            "brackets": [{"cutoff_cents": 0, "rate_bps": True}],
        })


def test_saez_warmup_degeneracy_and_estimation_immutability(tmp_path: Path):
    cutoffs = [0, 100_000, 300_000]
    est_warm = estimate_saez_schedule([(10_000, 1000)] * 5, cutoffs, min_samples=10)
    assert est_warm.status == "warmup_insufficient_samples"
    assert est_warm.instant_elasticity is None

    est_deg = estimate_saez_schedule([(10_000 + i * 1000, 1500) for i in range(12)], cutoffs, min_samples=10)
    assert est_deg.status == "degenerate_tau_std"

    obs = [(50_000 + i * 20_000, 1000 + (i % 4) * 500) for i in range(20)]
    est = estimate_saez_schedule(obs, cutoffs, prev_ema_elasticity=0.25, alpha=0.02, min_samples=10)
    assert est.status == "estimated"
    assert est.instant_elasticity is not None and est.instant_elasticity >= 0.0
    assert abs(est.ema_elasticity - (0.02 * est.instant_elasticity + 0.98 * 0.25)) < 1e-9

    store = Store(str(tmp_path / "fisc.db"))
    try:
        v039.verify(store.conn)
        svc = FiscalPolicyService(store, {"regime": "saez", "saez_ema_alpha": 0.02}, engine_semantics_version=30)
        res = svc.persist_saez_update(10, obs)
        assert len(res["state_sha256"]) == 64
        assert len(res["schedule_sha256"]) == 64
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            store.execute("UPDATE fiscal_tax_schedules SET scale_factor=2.0 WHERE id=?", (res["schedule_id"],))
        with pytest.raises(sqlite3.IntegrityError, match="permanent"):
            store.execute("DELETE FROM fiscal_saez_state WHERE id=?", (res["saez_id"],))
    finally:
        store.close()


def test_rebate_conservation_and_payroll_only_base(tmp_path: Path):
    payouts, retained = apportion_rebate_cents(1003, [5, 2, 9], "equal_floor_gov_retains")
    assert payouts == {2: 334, 5: 334, 9: 334} and retained == 1
    assert sum(payouts.values()) + retained == 1003

    payouts_lr, retained_lr = apportion_rebate_cents(1003, [5, 2, 9], "largest_remainder")
    assert payouts_lr == {2: 335, 5: 334, 9: 334} and retained_lr == 0
    assert sum(payouts_lr.values()) + retained_lr == 1003

    store = Store(str(tmp_path / "pay.db"))
    try:
        ledger = Ledger(store)
        treasury = ledger.system_account("sys:treasury", currency_code="USD")
        chk = ledger.create_account("agent", 1, "checking", currency_code="USD")
        ledger.transfer(0, treasury, chk, 500_000, kind="loan")
        svc = FiscalPolicyService(
            store,
            {"regime": "fixed_brackets", "brackets": [{"cutoff_cents": 0, "rate_bps": 1000}, {"cutoff_cents": 100_000, "rate_bps": 2500}]},
            engine_semantics_version=30,
        )
        # Loan balance never changes tax on a $500 wage.
        tax, marg = svc.compute_withholding(50_000)
        assert tax == 5_000 and marg == 1000
        assert ledger.reconcile()[0] is True
    finally:
        store.close()


def test_fiscal_rebate_persists_last_tick_across_government_restart(tmp_path: Path):
    from engine.government import Government, SYS_GOV

    store = Store(str(tmp_path / "rebate_restart.db"))
    try:
        ledger = Ledger(store)
        treasury = ledger.system_account("sys:treasury", currency_code="USD")
        gov_acct = ledger.system_account(SYS_GOV, currency_code="USD")
        ledger.transfer(0, treasury, gov_acct, 50_000, kind="seed")

        aid = int(store.execute(
            "INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','Alice',30,'healthy',1)"
        ).lastrowid)
        chk = ledger.create_account("agent", aid, "checking", currency_code="USD")
        store.update("agents", aid, checking_account_id=chk)

        fid = int(store.execute(
            "INSERT INTO firms(name,sector,status,currency_code,shares_outstanding,product_json,inventory,founded_tick) "
            "VALUES('Mill','mfg','private','USD',10,'{\"product\":\"flour\",\"unit_price_cents\":100}',0,0)"
        ).lastrowid)
        facct = ledger.create_account("firm", fid, "checking", currency_code="USD")
        store.update("firms", fid, account_id=facct)
        ledger.transfer(0, treasury, facct, 50_000, kind="seed")

        emp_id = int(store.execute(
            "INSERT INTO employments(firm_id,agent_id,title,wage_cents,start_tick,status,pay_interval_ticks,next_pay_tick) "
            "VALUES(?,?,'worker',10000,0,'active',7,7)",
            (fid, aid),
        ).lastrowid)
        claim_id = int(store.execute(
            "INSERT INTO wage_claims(employment_id,employee_id,firm_id,currency_code,payable_account_id,denominator,remainder_numerator,accrued_cents,paid_cents,written_off_cents,opened_tick) "
            "VALUES(?,?,?,'USD',?,1,0,10000,10000,0,1)",
            (emp_id, aid, fid, facct),
        ).lastrowid)
        holder_id = int(store.execute(
            "INSERT INTO wage_claim_holders(claim_id,owner_type,owner_id,receivable_account_id,started_tick) "
            "VALUES(?,'agent',?,?,1)",
            (claim_id, aid, chk),
        ).lastrowid)
        txn1 = ledger.transfer(3, facct, gov_acct, 1000, kind="payroll_tax")
        store.execute(
            "INSERT INTO wage_settlements(tick,claim_id,holder_id,kind,gross_cents,tax_cents,transaction_id) "
            "VALUES(3,?,?,'payment',10000,1000,?)",
            (claim_id, holder_id, txn1),
        )
        store.commit()

        cfg = {"rebate_mode": "largest_remainder"}
        gov1 = Government(store, ledger, {"enabled": True}, engine_semantics_version=30, fiscal_policy_cfg=cfg)
        gov1._pay_fiscal_rebates(7)
        assert ledger.balance(chk) == 1000
        # Calling again at the same tick is a no-op.
        gov1._pay_fiscal_rebates(7)
        assert ledger.balance(chk) == 1000

        # Reconstructing Government (e.g. after checkpoint resume) MUST NOT re-pay tick 3 payroll tax!
        gov2 = Government(store, ledger, {"enabled": True}, engine_semantics_version=30, fiscal_policy_cfg=cfg)
        assert gov2._last_rebate_tick == 7
        gov2._pay_fiscal_rebates(14)
        assert ledger.balance(chk) == 1000

        # Only NEW payroll tax after tick 7 is rebated at tick 21.
        txn2 = ledger.transfer(18, facct, gov_acct, 500, kind="payroll_tax")
        store.execute(
            "INSERT INTO wage_settlements(tick,claim_id,holder_id,kind,gross_cents,tax_cents,transaction_id) "
            "VALUES(18,?,?,'payment',5000,500,?)",
            (claim_id, holder_id, txn2),
        )
        store.commit()
        gov2._pay_fiscal_rebates(21)
        assert ledger.balance(chk) == 1500
        assert ledger.reconcile()[0] is True
    finally:
        store.close()


def test_constitutional_revision_applies_and_restores_fiscal_parameters(tmp_path: Path):
    from engine.government import Government
    from engine.packs.constitutional_rules import ConstitutionalSandbox

    store = Store(str(tmp_path / "const_fiscal.db"))
    try:
        ledger = Ledger(store)
        gov = Government(
            store,
            ledger,
            {"enabled": True},
            engine_semantics_version=30,
            fiscal_policy_cfg={"regime": "us_federal_2018_scaled", "us_fed_scale_factor": 1.0, "saez_ema_alpha": 0.02},
        )

        class _Eco:
            def __init__(self, g):
                self.gov = g
                self.ledger = ledger
                self.config = {"fiscal_policy": dict(g.fiscal_policy.cfg)}

        eco = _Eco(gov)
        sandbox = ConstitutionalSandbox()
        assert sandbox.current_value(store, "fiscal_policy.us_fed_scale_factor", economy=eco) == pytest.approx(1.0)
        assert sandbox.current_value(store, "fiscal_policy.saez_ema_alpha", economy=eco) == pytest.approx(0.02)

        before_tax, _ = gov.fiscal_policy.compute_withholding(2_000_000)
        sandbox.record_enacted_revisions(
            store,
            tick=1,
            bill_id=None,
            policy_changes={"fiscal_policy.us_fed_scale_factor": 2.0, "fiscal_policy.saez_ema_alpha": 0.05},
            effective_lag_ticks=1,
            action_type="test_enactment",
            actor_id=None,
            economy=eco,
        )
        activated = sandbox.apply_due_revisions(store, tick=2, economy=eco, ledger=ledger)
        assert len(activated) == 2
        assert gov.fiscal_policy.cfg["us_fed_scale_factor"] == pytest.approx(2.0)
        assert gov.fiscal_policy.cfg["saez_ema_alpha"] == pytest.approx(0.05)
        after_tax, _ = gov.fiscal_policy.compute_withholding(2_000_000)
        assert after_tax != before_tax

        # Simulate resume: fresh Government restores active constitutional fiscal values via sync_active_revisions.
        gov_resumed = Government(
            store,
            ledger,
            {"enabled": True},
            engine_semantics_version=30,
            fiscal_policy_cfg={"regime": "us_federal_2018_scaled", "us_fed_scale_factor": 1.0, "saez_ema_alpha": 0.02},
        )
        eco_resumed = _Eco(gov_resumed)
        sandbox.sync_active_revisions(store, eco_resumed)
        assert gov_resumed.fiscal_policy.cfg["us_fed_scale_factor"] == pytest.approx(2.0)
        assert gov_resumed.fiscal_policy.cfg["saez_ema_alpha"] == pytest.approx(0.05)
        resumed_tax, _ = gov_resumed.fiscal_policy.compute_withholding(2_000_000)
        assert resumed_tax == after_tax
    finally:
        store.close()


def test_rebate_watermark_recovers_after_savepoint_rollback_and_saez_uses_marginal_rates(tmp_path: Path):
    from engine.government import Government, SYS_GOV

    store = Store(str(tmp_path / "rebate_rollback_saez.db"))
    try:
        ledger = Ledger(store)
        treasury = ledger.system_account("sys:treasury", currency_code="USD")
        gov_acct = ledger.system_account(SYS_GOV, currency_code="USD")
        ledger.transfer(0, treasury, gov_acct, 50_000, kind="seed")

        aid = int(store.execute(
            "INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','Alice',30,'healthy',1)"
        ).lastrowid)
        chk = ledger.create_account("agent", aid, "checking", currency_code="USD")
        store.update("agents", aid, checking_account_id=chk)
        fid = int(store.execute(
            "INSERT INTO firms(name,sector,status,currency_code,shares_outstanding,product_json,inventory,founded_tick) "
            "VALUES('Mill','mfg','private','USD',10,'{\"product\":\"flour\",\"unit_price_cents\":100}',0,0)"
        ).lastrowid)
        facct = ledger.create_account("firm", fid, "checking", currency_code="USD")
        store.update("firms", fid, account_id=facct)
        ledger.transfer(0, treasury, facct, 50_000, kind="seed")
        emp_id = int(store.execute(
            "INSERT INTO employments(firm_id,agent_id,title,wage_cents,start_tick,status,pay_interval_ticks,next_pay_tick) "
            "VALUES(?,?,'worker',10000,0,'active',7,7)",
            (fid, aid),
        ).lastrowid)
        claim_id = int(store.execute(
            "INSERT INTO wage_claims(employment_id,employee_id,firm_id,currency_code,payable_account_id,denominator,remainder_numerator,accrued_cents,paid_cents,written_off_cents,opened_tick) "
            "VALUES(?,?,?,'USD',?,1,0,10000,10000,0,1)",
            (emp_id, aid, fid, facct),
        ).lastrowid)
        holder_id = int(store.execute(
            "INSERT INTO wage_claim_holders(claim_id,owner_type,owner_id,receivable_account_id,started_tick) "
            "VALUES(?,'agent',?,?,1)",
            (claim_id, aid, chk),
        ).lastrowid)
        txn1 = ledger.transfer(3, facct, gov_acct, 1000, kind="payroll_tax")
        store.execute(
            "INSERT INTO wage_settlements(tick,claim_id,holder_id,kind,gross_cents,tax_cents,transaction_id) "
            "VALUES(3,?,?,'payment',10000,1000,?)",
            (claim_id, holder_id, txn1),
        )
        store.commit()

        gov = Government(
            store,
            ledger,
            {"enabled": True, "benefit_interval_ticks": 7},
            engine_semantics_version=30,
            fiscal_policy_cfg={"regime": "saez", "rebate_mode": "largest_remainder"},
        )
        # Simulate failed NIGHT_CLOSE savepoint rolling back a rebate payout on the SAME Government instance.
        with pytest.raises(RuntimeError, match="boom"):
            with store.savepoint("night_close_fail"):
                gov._pay_fiscal_rebates(7)
                assert ledger.balance(chk) == 1000
                raise RuntimeError("boom")
        assert ledger.balance(chk) == 0
        assert gov._last_rebate_tick == 0
        # Retrying tick 7 on the same Government instance MUST pay the unpaid 1000-cent rebate!
        gov._pay_fiscal_rebates(7)
        assert ledger.balance(chk) == 1000
        assert gov._last_rebate_tick == 7

        # Saez estimator MUST receive marginal rates (not average tax/gross ratios):
        # 12 wages all inside the 1200-bps bracket have varying average rates but constant marginal=1200 -> degenerate_tau_std!
        for i in range(12):
            gross = 1_100_000 + i * 50_000
            tax, marg = gov.fiscal_policy.compute_withholding(gross)
            assert marg == 1200
            store.log_event(
                8,
                "wage_paid",
                {"wage_cents": gross, "tax_cents": tax, "marginal_tax_bps": marg},
                phase="NIGHT_CLOSE",
            )
        store.commit()
        obs = gov._saez_observations(limit=50)
        assert len(obs) == 12
        assert all(marg == 1200 for _, marg in obs)
        res = gov.fiscal_policy.persist_saez_update(14, obs)
        assert res["estimate"].status == "degenerate_tau_std"
        assert ledger.reconcile()[0] is True
    finally:
        store.close()


def test_rebate_does_not_omit_same_tick_payroll_and_replay_event_pointer_registered(tmp_path: Path):
    from engine.government import Government, SYS_GOV
    from world.replay_verify import EVENT_REFERENCE_COLUMNS

    assert ("fiscal_tax_schedules", "created_event_id") in EVENT_REFERENCE_COLUMNS

    store = Store(str(tmp_path / "rebate_same_tick.db"))
    try:
        ledger = Ledger(store)
        treasury = ledger.system_account("sys:treasury", currency_code="USD")
        gov_acct = ledger.system_account(SYS_GOV, currency_code="USD")
        ledger.transfer(0, treasury, gov_acct, 50_000, kind="seed")

        aid = int(store.execute(
            "INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','Alice',30,'healthy',1)"
        ).lastrowid)
        chk = ledger.create_account("agent", aid, "checking", currency_code="USD")
        store.update("agents", aid, checking_account_id=chk)
        fid = int(store.execute(
            "INSERT INTO firms(name,sector,status,currency_code,shares_outstanding,product_json,inventory,founded_tick) "
            "VALUES('Mill','mfg','private','USD',10,'{\"product\":\"flour\",\"unit_price_cents\":100}',0,0)"
        ).lastrowid)
        facct = ledger.create_account("firm", fid, "checking", currency_code="USD")
        store.update("firms", fid, account_id=facct)
        ledger.transfer(0, treasury, facct, 50_000, kind="seed")
        emp_id = int(store.execute(
            "INSERT INTO employments(firm_id,agent_id,title,wage_cents,start_tick,status,pay_interval_ticks,next_pay_tick) "
            "VALUES(?,?,'worker',10000,0,'active',7,7)",
            (fid, aid),
        ).lastrowid)
        claim_id = int(store.execute(
            "INSERT INTO wage_claims(employment_id,employee_id,firm_id,currency_code,payable_account_id,denominator,remainder_numerator,accrued_cents,paid_cents,written_off_cents,opened_tick) "
            "VALUES(?,?,?,'USD',?,1,0,10000,10000,0,1)",
            (emp_id, aid, fid, facct),
        ).lastrowid)
        holder_id = int(store.execute(
            "INSERT INTO wage_claim_holders(claim_id,owner_type,owner_id,receivable_account_id,started_tick) "
            "VALUES(?,'agent',?,?,1)",
            (claim_id, aid, chk),
        ).lastrowid)

        # Tick 6 tax settled before tick 7 rebate.
        txn1 = ledger.transfer(6, facct, gov_acct, 1000, kind="payroll_tax")
        store.execute(
            "INSERT INTO wage_settlements(tick,claim_id,holder_id,kind,gross_cents,tax_cents,transaction_id) "
            "VALUES(6,?,?,'payment',10000,1000,?)",
            (claim_id, holder_id, txn1),
        )
        store.commit()

        gov = Government(
            store,
            ledger,
            {"enabled": True, "benefit_interval_ticks": 7},
            engine_semantics_version=30,
            fiscal_policy_cfg={"rebate_mode": "largest_remainder"},
        )
        # Rebate runs at tick 7 BEFORE tick 7 payroll runs later in the same NIGHT_CLOSE!
        gov._pay_fiscal_rebates(7)
        assert ledger.balance(chk) == 1000

        # Payroll now settles at tick 7 AFTER the tick 7 rebate ran.
        txn2 = ledger.transfer(7, facct, gov_acct, 500, kind="payroll_tax")
        store.execute(
            "INSERT INTO wage_settlements(tick,claim_id,holder_id,kind,gross_cents,tax_cents,transaction_id) "
            "VALUES(7,?,?,'payment',5000,500,?)",
            (claim_id, holder_id, txn2),
        )
        store.commit()

        # Tick 14 rebate MUST include the late tick-7 payroll settlement (500 cents), never omit it!
        gov._pay_fiscal_rebates(14)
        assert ledger.balance(chk) == 1500
        assert ledger.reconcile()[0] is True
    finally:
        store.close()


def test_constitutional_fiscal_rollback_does_not_leak_in_memory_values(tmp_path: Path):
    from engine.government import Government
    from engine.packs.constitutional_rules import ConstitutionalSandbox

    store = Store(str(tmp_path / "const_fiscal_rollback.db"))
    try:
        ledger = Ledger(store)
        gov = Government(
            store,
            ledger,
            {"enabled": True},
            engine_semantics_version=30,
            fiscal_policy_cfg={"regime": "us_federal_2018_scaled", "us_fed_scale_factor": 1.0, "saez_ema_alpha": 0.02},
        )

        class _Eco:
            def __init__(self, g):
                self.gov = g
                self.ledger = ledger
                self.config = {"fiscal_policy": dict(g.fiscal_policy.cfg)}

        eco = _Eco(gov)
        sandbox = ConstitutionalSandbox()
        base_tax, _ = gov.fiscal_policy.compute_withholding(2_000_000)

        sandbox.record_enacted_revisions(
            store,
            tick=1,
            bill_id=None,
            policy_changes={"fiscal_policy.us_fed_scale_factor": 2.0, "fiscal_policy.saez_ema_alpha": 0.05},
            effective_lag_ticks=1,
            action_type="test_enactment",
            actor_id=None,
            economy=eco,
        )
        store.commit()

        # Simulate a NIGHT_CLOSE savepoint rolling back AFTER apply_due_revisions mutated fp.cfg.
        with pytest.raises(RuntimeError, match="night_close_abort"):
            with store.savepoint("night_close_abort"):
                sandbox.apply_due_revisions(store, tick=2, economy=eco, ledger=ledger)
                raise RuntimeError("night_close_abort")

        # SQLite rolled back the activation, so durable reads MUST return base values (1.0 / 0.02),
        # never the rolled-back 2.0 / 0.05!
        assert sandbox.current_value(store, "fiscal_policy.us_fed_scale_factor", economy=eco) == pytest.approx(1.0)
        assert sandbox.current_value(store, "fiscal_policy.saez_ema_alpha", economy=eco) == pytest.approx(0.02)
        after_rollback_tax, _ = gov.fiscal_policy.compute_withholding(2_000_000)
        assert after_rollback_tax == base_tax

        # Saez update on a subsequent retry must also use base alpha=0.02 and scale=1.0.
        obs = [(50_000 + i * 20_000, 1000 + (i % 4) * 500) for i in range(20)]
        res = gov.fiscal_policy.persist_saez_update(2, obs)
        sched_row = store.query_one("SELECT scale_factor FROM fiscal_tax_schedules WHERE id=?", (res["schedule_id"],))
        assert sched_row is not None and float(sched_row["scale_factor"]) == pytest.approx(1.0)
        expected_ema = 0.02 * float(res["estimate"].instant_elasticity) + 0.98 * 0.25
        assert res["estimate"].ema_elasticity == pytest.approx(expected_ema)
    finally:
        store.close()
