# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Verification suite for Spec 05: largest-remainder rationing & read-only supply advisor."""
from __future__ import annotations

from pathlib import Path

import pytest

from engine.firms import Firms
from engine.ledger import Ledger
from engine.production_network import ProductionError, ProductionNetwork
from engine.rationing import allocate_largest_remainder, validate_supply_rationing_config
from engine.semantics import UnsupportedEngineSemantics
from engine.store import Store


def test_allocate_largest_remainder_conservation_and_tiebreak():
    # Prime stock and demands: 7 units across {3: 10, 1: 10, 2: 10} -> [2, 2, 2] + rem 1 to lowest id (1)
    alloc = allocate_largest_remainder(7, {3: 10, 1: 10, 2: 10})
    assert alloc == {1: 3, 2: 2, 3: 2}
    assert sum(alloc.values()) == 7

    # Proportional case: 5 units across {1: 1, 2: 2, 3: 3} (sum=6)
    alloc2 = allocate_largest_remainder(5, {1: 1, 2: 2, 3: 3})
    assert sum(alloc2.values()) == 5
    for k, d in {1: 1, 2: 2, 3: 3}.items():
        assert 0 <= alloc2[k] <= d

    # Zero & oversupply cases
    assert allocate_largest_remainder(0, {1: 5}) == {1: 0}
    assert allocate_largest_remainder(10, {1: 2, 2: 3}) == {1: 2, 2: 3}

    with pytest.raises(UnsupportedEngineSemantics):
        validate_supply_rationing_config({"mode": "proportional_largest_remainder"}, engine_semantics_version=29)


def test_buy_goods_batch_conservation_and_exclusion(tmp_path: Path):
    store = Store(str(tmp_path / "batch.db"))
    try:
        ledger = Ledger(store)
        treasury = ledger.system_account("sys:treasury", currency_code="USD")
        firms = Firms(store, ledger, engine_semantics_version=30)
        a1 = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','A1',30,'healthy',1)").lastrowid)
        a2 = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','A2',30,'healthy',1)").lastrowid)
        a3 = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','A3',30,'healthy',1)").lastrowid)
        for aid, cash in ((a1, 10_000), (a2, 10_000), (a3, 50)):
            chk = ledger.create_account("agent", aid, "checking", currency_code="USD")
            store.update("agents", aid, checking_account_id=chk)
            ledger.transfer(0, treasury, chk, cash, kind="seed")
        fid = int(store.execute(
            "INSERT INTO firms(name,sector,status,currency_code,shares_outstanding,product_json,inventory,founded_tick) "
            "VALUES('Bakery','food','private','USD',100,'{\"product\":\"bread\",\"unit_price_cents\":100}',5,0)"
        ).lastrowid)
        facct = ledger.create_account("firm", fid, "checking", currency_code="USD")
        store.update("firms", fid, account_id=facct)
        store.commit()

        # a1 wants 4, a2 wants 4, a3 can't afford 1 (50 < 100). Stock=5 -> a1 gets 3, a2 gets 2, a3 fails!
        res = firms.buy_goods_batch(1, fid, [(a1, 4), (a2, 4), (a3, 1)])
        assert res[0]["ok"] is True and res[0]["qty"] == 3
        assert res[1]["ok"] is True and res[1]["qty"] == 2
        assert res[2]["ok"] is False and res[2]["reason"] == "insufficient funds"
        assert int(store.scalar("SELECT inventory FROM firms WHERE id=?", (fid,))) == 0
        assert ledger.reconcile()[0] is True
    finally:
        store.close()


def test_buy_goods_batch_duplicate_buyer_respects_total_affordability(tmp_path: Path):
    store = Store(str(tmp_path / "dup_batch.db"))
    try:
        ledger = Ledger(store)
        treasury = ledger.system_account("sys:treasury", currency_code="USD")
        firms = Firms(store, ledger, engine_semantics_version=30)
        a1 = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','A1',30,'healthy',1)").lastrowid)
        chk = ledger.create_account("agent", a1, "checking", currency_code="USD")
        store.update("agents", a1, checking_account_id=chk)
        # Can afford at most 1 unit at 100 cents.
        ledger.transfer(0, treasury, chk, 100, kind="seed")
        fid = int(store.execute(
            "INSERT INTO firms(name,sector,status,currency_code,shares_outstanding,product_json,inventory,founded_tick) "
            "VALUES('Bakery','food','private','USD',100,'{\"product\":\"bread\",\"unit_price_cents\":100}',5,0)"
        ).lastrowid)
        facct = ledger.create_account("firm", fid, "checking", currency_code="USD")
        store.update("firms", fid, account_id=facct)
        store.commit()

        # Duplicate requests [(a1, 1), (a1, 1)] must NOT exceed total affordability or raise LedgerError.
        res = firms.buy_goods_batch(1, fid, [(a1, 1), (a1, 1)])
        assert res[0]["ok"] is True and res[0]["qty"] == 1
        assert res[1]["ok"] is False and res[1]["reason"] == "insufficient funds"
        assert int(store.scalar("SELECT inventory FROM firms WHERE id=?", (fid,))) == 4
        assert ledger.balance(chk) == 0
        assert ledger.reconcile()[0] is True
    finally:
        store.close()


class _FakeNetEconomy:
    def __init__(self, store: Store):
        self.store = store
        self.ledger = Ledger(store)
        self.firms = Firms(store, self.ledger, engine_semantics_version=30)
        self.engine_semantics_version = 30


def test_supply_chain_advisor_diamond_dag_and_cycle_rejection(tmp_path: Path):
    store = Store(str(tmp_path / "dag.db"))
    try:
        # Diamond DAG: final (1) needs 2*A (2) + 1*B (3); A needs 1*raw (4); B needs 3*raw (4)
        for fid, name in ((1, "Final"), (2, "A"), (3, "B"), (4, "Raw")):
            store.execute(
                "INSERT INTO firms(id,name,sector,status,currency_code,shares_outstanding,product_json,inventory,founded_tick,region_id) "
                "VALUES(?,?, 'mfg', 'private', 'USD', 10, '{\"product\":\"x\",\"unit_price_cents\":10,\"output_per_worker\":1}', 0, 0, NULL)",
                (fid, name),
            )
        store.execute("INSERT INTO production_sites(firm_id,product_key,opening_inventory,resource_units) VALUES(1,'final',0,NULL)")
        store.execute("INSERT INTO production_sites(firm_id,product_key,opening_inventory,resource_units) VALUES(2,'a',0,NULL)")
        store.execute("INSERT INTO production_sites(firm_id,product_key,opening_inventory,resource_units) VALUES(3,'b',0,NULL)")
        store.execute("INSERT INTO production_sites(firm_id,product_key,opening_inventory,resource_units) VALUES(4,'raw',0,100)")
        store.execute("INSERT INTO production_recipe_inputs(firm_id,product_key,units_per_output) VALUES(1,'a',2)")
        store.execute("INSERT INTO production_recipe_inputs(firm_id,product_key,units_per_output) VALUES(1,'b',1)")
        store.execute("INSERT INTO production_recipe_inputs(firm_id,product_key,units_per_output) VALUES(2,'raw',1)")
        store.execute("INSERT INTO production_recipe_inputs(firm_id,product_key,units_per_output) VALUES(3,'raw',3)")
        store.commit()

        # Make region_id match (SQL NULL = NULL is false in SQLite!)
        store.execute("INSERT OR IGNORE INTO regions(id,name,currency_code) VALUES(1,'North','USD')")
        store.execute("UPDATE firms SET region_id=1")
        store.commit()

        pn = ProductionNetwork(_FakeNetEconomy(store), {"sites": []})
        plan = pn.balance_chain(1, 2)
        # 2 final -> 4 A + 2 B -> (4*1 + 2*3) = 10 Raw
        assert plan["required_units_by_firm"] == {1: 2, 2: 4, 3: 2, 4: 10}
        assert pn.max_batches(4, 1) == 100
        assert pn.limiting_input(4, 1) == "resource_reserve"

        # Inject a cycle: Raw (4) requires Final (1)
        store.execute("INSERT INTO production_recipe_inputs(firm_id,product_key,units_per_output) VALUES(4,'final',1)")
        store.commit()
        with pytest.raises(ProductionError, match="circular production chain"):
            pn.balance_chain(1, 1)
    finally:
        store.close()


def test_supply_advisor_capital_constraint_and_sem29_context_gating(tmp_path: Path):
    store = Store(str(tmp_path / "cap_gate.db"))
    try:
        ledger = Ledger(store)
        treasury = ledger.system_account("sys:treasury", currency_code="USD")
        owner = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','Owner',30,'healthy',1)").lastrowid)
        store.execute("INSERT OR IGNORE INTO regions(id,name,currency_code) VALUES(1,'North','USD')")
        fid = int(store.execute(
            "INSERT INTO firms(name,sector,status,currency_code,shares_outstanding,product_json,inventory,founded_tick,region_id) "
            "VALUES('Weavery','mfg','private','USD',100,'{\"product\":\"cloth\",\"unit_price_cents\":100,\"output_per_worker\":5}',0,0,1)"
        ).lastrowid)
        facct = ledger.create_account("firm", fid, "checking", currency_code="USD")
        store.update("firms", fid, account_id=facct)
        ledger.transfer(0, treasury, facct, 50_000, kind="seed")
        sup_id = int(store.execute(
            "INSERT INTO firms(name,sector,status,currency_code,shares_outstanding,product_json,inventory,founded_tick,region_id) "
            "VALUES('YarnCo','mfg','private','USD',100,'{\"product\":\"yarn\",\"unit_price_cents\":10,\"output_per_worker\":5}',100,0,1)"
        ).lastrowid)
        sup_acct = ledger.create_account("firm", sup_id, "checking", currency_code="USD")
        store.update("firms", sup_id, account_id=sup_acct)
        store.execute(
            "INSERT INTO production_sites(firm_id,product_key,opening_inventory,resource_units) VALUES(?,'yarn',100,NULL)",
            (sup_id,),
        )
        store.execute(
            "INSERT INTO production_sites(firm_id,product_key,opening_inventory,resource_units,capital_product_key,machine_daily_units,machine_lifetime_units) "
            "VALUES(?,'cloth',0,NULL,'loom',4,10)",
            (fid,),
        )
        store.execute("INSERT INTO production_recipe_inputs(firm_id,product_key,units_per_output) VALUES(?,'yarn',1)", (fid,))
        txn = ledger.transfer(0, facct, sup_acct, 1000, kind="supplier_purchase")
        store.execute(
            "INSERT INTO supplier_orders(tick,buyer_firm_id,supplier_firm_id,actor_id,request_key,product_key,quantity,unit_price_cents,currency_code,buyer_account_id,supplier_account_id,status,transaction_id) "
            "VALUES(0,?,?,?,'k-yarn','yarn',100,10,'USD',?,?,'fulfilled',?)",
            (fid, sup_id, owner, facct, sup_acct, txn),
        )
        store.commit()

        class _Ctrl:
            def controls(self, a, f):
                return a == owner and f == fid

        class _Eco(_FakeNetEconomy):
            def __init__(self, s, sem_ver):
                super().__init__(s)
                self.engine_semantics_version = sem_ver
                self.business_control = _Ctrl()

        # Zero usable machines -> capital_capacity == 0 MUST bottleneck despite 100 units of yarn!
        pn30 = ProductionNetwork(_Eco(store, 30), {"sites": []})
        assert pn30.max_batches(fid, 1) == 0
        assert pn30.limiting_input(fid, 1) == "capital_capacity"

        # Install 1 machine (daily=4, lifetime=10) -> capital_capacity == 4.
        loom_txn = ledger.transfer(0, facct, sup_acct, 100, kind="supplier_purchase")
        loom_order = int(store.execute(
            "INSERT INTO supplier_orders(tick,buyer_firm_id,supplier_firm_id,actor_id,request_key,product_key,quantity,unit_price_cents,currency_code,buyer_account_id,supplier_account_id,status,transaction_id) "
            "VALUES(0,?,?,?,'k-loom','loom',1,100,'USD',?,?,'fulfilled',?)",
            (fid, sup_id, owner, facct, sup_acct, loom_txn),
        ).lastrowid)
        store.execute(
            "INSERT INTO production_capital(firm_id,actor_id,request_key,installed_tick,order_id) VALUES(?,?,'cap-1',0,?)",
            (fid, owner, loom_order),
        )
        store.commit()
        assert pn30.max_batches(fid, 1) == 4
        assert pn30.limiting_input(fid, 1) == "capital_capacity"

        # decision_context MUST omit 'bottleneck' under Semantics 29 and include it under Semantics 30.
        ctx30 = pn30.decision_context(owner, 1)
        assert ctx30 is not None and "bottleneck" in ctx30["sites"][0]
        assert ctx30["sites"][0]["bottleneck"]["max_batches"] == 4

        pn29 = ProductionNetwork(_Eco(store, 29), {"sites": []})
        ctx29 = pn29.decision_context(owner, 1)
        assert ctx29 is not None and "bottleneck" not in ctx29["sites"][0]
    finally:
        store.close()
