# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Verification suite for Spec 05 (v040): call auction, pre-pricing STP & anti-stuffing cap."""
from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from engine.exchange import Exchange, compute_mm_skew_quotes
from engine.ledger import Ledger
from engine.migrations import v040_call_auction_clears as v040
from engine.semantics import UnsupportedEngineSemantics
from engine.store import Store


def _setup_market(tmp_path: Path, name: str = "ca.db", **ex_kwargs) -> tuple[Store, Ledger, Exchange, int, list[int]]:
    store = Store(str(tmp_path / name))
    ledger = Ledger(store)
    treasury = ledger.system_account("sys:treasury", currency_code="USD")
    agents: list[int] = []
    for i in range(3):
        aid = int(store.execute(
            "INSERT INTO agents(kind, name, age, health, alive) VALUES('citizen', ?, 30, 'healthy', 1)",
            (f"A{i}",),
        ).lastrowid)
        chk = ledger.create_account("agent", aid, "checking", currency_code="USD")
        store.update("agents", aid, checking_account_id=chk)
        ledger.transfer(0, treasury, chk, 100_000, kind="seed")
        agents.append(aid)
    firm_id = int(store.execute(
        "INSERT INTO firms(name, sector, status, currency_code, shares_outstanding, product_json, inventory, founded_tick) "
        "VALUES('Acme', 'tech', 'listed', 'USD', 100, '{\"product\":\"widget\",\"unit_price_cents\":100}', 10, 0)",
    ).lastrowid)
    facct = ledger.create_account("firm", firm_id, "checking", currency_code="USD")
    store.update("firms", firm_id, account_id=facct)
    ex = Exchange(store, ledger, engine_semantics_version=30, **ex_kwargs)
    for aid in agents:
        ex._adjust_shares(firm_id, "agent", aid, 20)
    store.commit()
    return store, ledger, ex, firm_id, agents


def test_call_auction_uniform_price_and_stp_bug_guard(tmp_path: Path):
    store, ledger, ex, fid, (a0, a1, a2) = _setup_market(tmp_path, "stp.db", clearing_mode="call_auction")
    try:
        v040.verify(store.conn)
        # Agent a0 alone places crossing self-trade orders -> MUST produce 0 cleared_qty (no wash clear!).
        ex.place_order(1, a0, fid, "buy", 10, 200)
        ex.place_order(1, a0, fid, "sell", 10, 100)
        assert ex.match_firm(1, fid) == []
        row0 = store.query_one("SELECT * FROM call_auction_clears WHERE tick=1 AND firm_id=?", (fid,))
        assert row0 is not None and row0["status"] == "no_cross"
        assert int(row0["skipped_self_trades"]) >= 1
        ex.expire_session(1)

        # Now add legitimate cross between a1 and a2 at tick 2 alongside a0's wash orders.
        ex.place_order(2, a0, fid, "buy", 10, 200)
        ex.place_order(2, a0, fid, "sell", 10, 100)
        ex.place_order(2, a1, fid, "buy", 5, 160)
        ex.place_order(2, a2, fid, "sell", 5, 140)
        fills = ex.match_firm(2, fid)
        # All fills must be legitimate non-self-trade fills at a single uniform price.
        assert all(f.buyer_id != f.seller_id for f in fills)
        assert len({f.price_cents for f in fills}) == 1
        assert sum(f.qty for f in fills) == 10
        row = store.query_one("SELECT * FROM call_auction_clears WHERE tick=2 AND firm_id=?", (fid,))
        assert row is not None and row["status"] == "cleared"
        assert int(row["skipped_self_trades"]) >= 1
        assert ledger.reconcile()[0] is True

        # Immutability triggers block UPDATE/DELETE.
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            store.execute("UPDATE call_auction_clears SET cleared_qty=99 WHERE id=?", (row["id"],))
        with pytest.raises(sqlite3.IntegrityError, match="permanent"):
            store.execute("DELETE FROM call_auction_clears WHERE id=?", (row["id"],))
    finally:
        store.close()


def test_call_auction_market_only_and_batch_threshold_and_circuit_breaker(tmp_path: Path):
    store, ledger, ex, fid, (a0, a1, _a2) = _setup_market(
        tmp_path, "edge.db", clearing_mode="call_auction", call_auction_min_batch_orders=2, circuit_breaker_drop=0.2
    )
    try:
        # Below min batch (1 order)
        ex.place_order(1, a0, fid, "buy", 1, 100)
        assert ex.match_firm(1, fid) == []
        assert store.scalar("SELECT status FROM call_auction_clears WHERE tick=1") == "below_min_batch"
        ex.expire_session(1)

        # Market-only book with no last_price -> no_reference_price
        ex.place_order(2, a0, fid, "buy", 1, None, order_type="market")
        ex.place_order(2, a1, fid, "sell", 1, None, order_type="market")
        assert ex.match_firm(2, fid) == []
        assert store.scalar("SELECT status FROM call_auction_clears WHERE tick=2") == "no_reference_price"
        ex.expire_session(2)

        # Circuit breaker halt
        store.record_metric(2, f"stock:{fid}", 200)
        ex.place_order(3, a0, fid, "buy", 2, 150)
        ex.place_order(3, a1, fid, "sell", 2, 100)
        fills = ex.match_firm(3, fid)
        assert len(fills) == 1
        assert store.scalar("SELECT status FROM call_auction_clears WHERE tick=3") == "halted_circuit_breaker"
        assert store.query_one("SELECT 1 FROM events WHERE kind='circuit_breaker' AND tick=3") is not None
        assert ledger.reconcile()[0] is True
    finally:
        store.close()


def test_mm_guard_and_skew_formula_and_semantics_rejection(tmp_path: Path):
    store = Store(str(tmp_path / "guard.db"))
    try:
        ledger = Ledger(store)
        with pytest.raises(ValueError, match="deferred"):
            Exchange(store, ledger, engine_semantics_version=30, market_maker={"enabled": True})
        with pytest.raises(UnsupportedEngineSemantics):
            Exchange(store, ledger, engine_semantics_version=29, clearing_mode="call_auction")
        with pytest.raises(UnsupportedEngineSemantics):
            Exchange(store, ledger, engine_semantics_version=29, max_open_orders_per_agent_per_firm=2)
    finally:
        store.close()

    q_flat = compute_mm_skew_quotes(1000, 0, spread_bps=400, inv_limit=100, skew_factor=0.5)
    q_long = compute_mm_skew_quotes(1000, 100, spread_bps=400, inv_limit=100, skew_factor=0.5)
    assert q_flat is not None and q_long is not None
    assert q_long[0] < q_flat[0] and q_long[1] < q_flat[1]
    assert compute_mm_skew_quotes(1, 0, spread_bps=1) is None


def test_call_auction_two_sided_stp_maximizes_volume_and_respects_priority(tmp_path: Path):
    store, ledger, ex, fid, (a0, a1, a2) = _setup_market(tmp_path, "stp_maxflow.db", clearing_mode="call_auction")
    try:
        # Two-sided book: buys [a0:1 @ 100, a1:1 @ 100], sells [a2:1 @ 100, a1:1 @ 100].
        # Greedy matching pairs a0 with a2 and strands a1 vs a1 (volume=1);
        # exact STP matching pairs a0->a1 and a1->a2 (volume=2, zero self-trades).
        ex.place_order(1, a0, fid, "buy", 1, 100)
        ex.place_order(1, a1, fid, "buy", 1, 100)
        ex.place_order(1, a2, fid, "sell", 1, 100)
        ex.place_order(1, a1, fid, "sell", 1, 100)
        fills = ex.match_firm(1, fid)
        assert sum(f.qty for f in fills) == 2
        assert all(f.buyer_id != f.seller_id for f in fills)
        assert {(f.buyer_id, f.seller_id) for f in fills} == {(a0, a1), (a1, a2)}
        ex.expire_session(1)

        # Priority preservation: buys [a0 @ 200, a1 @ 150, a2 @ 100] vs sells [a2 @ 100, a1 @ 100].
        # Max volume is 2; top-priority buyers a0 and a1 MUST fill (not a2).
        ex.place_order(2, a0, fid, "buy", 1, 200)
        ex.place_order(2, a1, fid, "buy", 1, 150)
        ex.place_order(2, a2, fid, "buy", 1, 100)
        ex.place_order(2, a2, fid, "sell", 1, 100)
        ex.place_order(2, a1, fid, "sell", 1, 100)
        fills2 = ex.match_firm(2, fid)
        assert sum(f.qty for f in fills2) == 2
        assert all(f.buyer_id != f.seller_id for f in fills2)
        assert {f.buyer_id for f in fills2} == {a0, a1}
        assert ledger.reconcile()[0] is True
    finally:
        store.close()


def test_call_auction_proportional_largest_remainder_at_marginal_price(tmp_path: Path):
    store, ledger, ex, fid, (a0, a1, a2) = _setup_market(
        tmp_path,
        "ca_prop.db",
        clearing_mode="call_auction",
        supply_rationing_mode="proportional_largest_remainder",
    )
    try:
        # Two equally priced 10-unit buys at 100 against one 10-unit sell at 100 -> 5 each!
        ex.place_order(1, a0, fid, "buy", 10, 100)
        ex.place_order(1, a1, fid, "buy", 10, 100)
        ex.place_order(1, a2, fid, "sell", 10, 100)
        fills = ex.match_firm(1, fid)
        by_buyer: dict[int, int] = {}
        for f in fills:
            by_buyer[f.buyer_id] = by_buyer.get(f.buyer_id, 0) + f.qty
        assert by_buyer == {a0: 5, a1: 5}
        ex.expire_session(1)

        # Inframarginal priority + marginal proportional split:
        # a0 bids 120 for 4 (inframarginal -> full 4); a1 & a2 bid 100 for 10 each against sell of 10 by a0?
        # Use a0 selling 10? No, add a 4th agent a3 as seller so STP doesn't block anyone.
        treasury = ledger.system_account("sys:treasury", currency_code="USD")
        a3 = int(store.execute(
            "INSERT INTO agents(kind, name, age, health, alive) VALUES('citizen', 'A3', 30, 'healthy', 1)"
        ).lastrowid)
        chk3 = ledger.create_account("agent", a3, "checking", currency_code="USD")
        store.update("agents", a3, checking_account_id=chk3)
        ledger.transfer(0, treasury, chk3, 100_000, kind="seed")
        ex._adjust_shares(fid, "agent", a3, 20)
        store.commit()

        ex.place_order(2, a0, fid, "buy", 4, 120)
        ex.place_order(2, a1, fid, "buy", 10, 100)
        ex.place_order(2, a2, fid, "buy", 10, 100)
        ex.place_order(2, a3, fid, "sell", 10, 100)
        fills2 = ex.match_firm(2, fid)
        by_buyer2: dict[int, int] = {}
        for f in fills2:
            by_buyer2[f.buyer_id] = by_buyer2.get(f.buyer_id, 0) + f.qty
        assert by_buyer2 == {a0: 4, a1: 3, a2: 3}
        assert ledger.reconcile()[0] is True
    finally:
        store.close()


def test_call_auction_estate_release_mid_batch_skips_cancelled_order_and_registers_replay_pointer(tmp_path: Path):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from world.replay_verify import EVENT_REFERENCE_COLUMNS

    assert ("call_auction_clears", "created_event_id") in EVENT_REFERENCE_COLUMNS

    store, ledger, ex, fid, (buyer1, buyer2, estate_seller) = _setup_market(
        tmp_path, "estate_mid.db", clearing_mode="call_auction",
    )
    try:
        # Simulate an estate security sell of 20 shares where settling the first 10-share fill
        # satisfies the estate's remaining claim, releases the remaining 10 shares, and cancels
        # the estate's open sell order before the second planned fill executes.
        released = {"done": False}
        sell_ord_id = ex.place_order(1, estate_seller, fid, "sell", 20, 100)
        ex.place_order(1, buyer1, fid, "buy", 10, 100)
        ex.place_order(1, buyer2, fid, "buy", 10, 100)

        class _FakeEstateCases:
            def _batch(self):
                return nullcontext()

        class _FakeEstateSecurities:
            enabled = True

            def __init__(self):
                self.e = SimpleNamespace(estate_cases=_FakeEstateCases())

            def valid_order(self, order, tick=None):
                if int(order["id"]) == sell_ord_id and released["done"]:
                    return False
                return True

            def sale_account(self, order):
                return ledger.agent_checking_id(int(order["agent_id"]))

            def authorization(self, order_id):
                return None

            def record_sale(self, tick, trade_id, sell, transaction_id, buyer_acct):
                if int(sell["id"]) == sell_ord_id:
                    if released["done"]:
                        raise RuntimeError("estate sale lacks current representative authority")
                    # First fill settles claim -> release remaining 10 shares and cancel open estate order.
                    released["done"] = True
                    ex._adjust_shares(fid, "agent", estate_seller, -10)
                    store.execute("UPDATE orders SET status='cancelled' WHERE id=?", (sell_ord_id,))

        ex.estate_securities = _FakeEstateSecurities()
        fills = ex.match_firm(1, fid)
        # Only the first 10-share fill settled; the second planned fill was cleanly skipped without raising.
        assert len(fills) == 1
        assert fills[0].qty == 10
        row = store.query_one("SELECT cleared_qty, fill_count, status FROM call_auction_clears WHERE tick=1 AND firm_id=?", (fid,))
        assert row is not None
        assert int(row["cleared_qty"]) == 10
        assert int(row["fill_count"]) == 1
        assert row["status"] == "cleared"
        assert ledger.reconcile()[0] is True
    finally:
        store.close()
