# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Tests for Observatory page audit fixes: bank/firm org details, market order names,
and fast, non-empty Season Broadcast projections."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from server.app import create_app
from server.projections.workspaces import (
    build_markets_workspace,
    build_organizations_workspace,
)
from tests.test_pr196_review_regressions import _make_small_founding_world
from world.narrative_director import build_season_broadcast


def test_organizations_workspace_exposes_bank_solvency_loans_trust_and_respects_history(tmp_path: Path):
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9201)
    try:
        bank_row = store.query_one("SELECT id, reserve_account_id, equity_account_id FROM banks ORDER BY id LIMIT 1")
        assert bank_row is not None
        bank_id = int(bank_row["id"])
        citizen_row = store.query_one("SELECT id, checking_account_id FROM agents WHERE kind='citizen' ORDER BY id LIMIT 1")
        assert citizen_row is not None
        firm_row = store.query_one("SELECT id FROM firms ORDER BY id LIMIT 1")
        assert firm_row is not None
        firm_id = int(firm_row["id"])

        # Advance tick to 5 and insert historical-only vs later records.
        store.execute("UPDATE run_meta SET tick=5 WHERE id=1")
        store.insert(
            "loans",
            bank_id=bank_id,
            borrower_type="agent",
            borrower_id=int(citizen_row["id"]),
            principal_cents=50_000,
            outstanding_cents=40_000,
            rate_bps=700,
            term_ticks=30,
            origin_tick=2,
            payment_cents=2_000,
            payment_interval_ticks=30,
            next_due_tick=32,
            missed_payments=0,
            collateral_json="{}",
            purpose="working capital",
            status="active",
        )
        store.insert(
            "loans",
            bank_id=bank_id,
            borrower_type="agent",
            borrower_id=int(citizen_row["id"]),
            principal_cents=80_000,
            outstanding_cents=80_000,
            rate_bps=800,
            term_ticks=30,
            origin_tick=5,
            payment_cents=3_000,
            payment_interval_ticks=30,
            next_due_tick=35,
            missed_payments=0,
            collateral_json="{}",
            purpose="later loan",
            status="active",
        )
        store.execute(
            "INSERT OR REPLACE INTO beliefs (agent_id, key, value, updated_tick) VALUES (?, ?, ?, ?)",
            (int(citizen_row["id"]), f"trust:bank:{bank_id}", 0.72, 5),
        )
        # Insert an equity trade at tick 2 and a later trade at tick 5.
        buy_o1 = store.insert(
            "orders", tick=2, agent_id=int(citizen_row["id"]), firm_id=firm_id,
            side="buy", order_type="limit", qty=5, qty_remaining=0,
            limit_price_cents=1500, seq=1, status="filled",
        )
        sell_o1 = store.insert(
            "orders", tick=2, agent_id=int(citizen_row["id"]), firm_id=firm_id,
            side="sell", order_type="limit", qty=5, qty_remaining=0,
            limit_price_cents=1500, seq=2, status="filled",
        )
        store.insert(
            "trades", tick=2, firm_id=firm_id, buy_order_id=buy_o1, sell_order_id=sell_o1,
            buyer_id=int(citizen_row["id"]), seller_id=int(citizen_row["id"]),
            qty=5, price_cents=1500,
        )
        buy_o2 = store.insert(
            "orders", tick=5, agent_id=int(citizen_row["id"]), firm_id=firm_id,
            side="buy", order_type="limit", qty=2, qty_remaining=2,
            limit_price_cents=2200, seq=3, status="open",
        )
        store.insert(
            "trades", tick=5, firm_id=firm_id, buy_order_id=buy_o2, sell_order_id=sell_o1,
            buyer_id=int(citizen_row["id"]), seller_id=int(citizen_row["id"]),
            qty=2, price_cents=2200,
        )
        store.commit()

        # Current tick (tick 5): full bank solvency + active loans + trust + latest firm trade price.
        cur = build_organizations_workspace(store, as_of_tick=5)
        cur_bank = next(b for b in cur["banks"] if b["id"] == bank_id)
        assert cur_bank["deposits_cents"] is not None
        assert cur_bank["deposit_accounts_count"] >= 1
        assert cur_bank["reserve_ratio_bps"] is not None
        assert cur_bank["loans_count"] == 2
        assert cur_bank["loans_principal_cents"] == 130_000
        assert cur_bank["active_loans_count"] == 2
        assert cur_bank["loans_outstanding_cents"] == 120_000
        assert cur_bank["avg_trust"] is not None
        cur_firm = next(f for f in cur["firms"] if f["id"] == firm_id)
        assert cur_firm["last_trade_price_cents"] == 2200

        # Historical tick (tick 3): masks future loan & future trade, omits current-only active_loans/avg_trust.
        hist = build_organizations_workspace(store, as_of_tick=3)
        hist_bank = next(b for b in hist["banks"] if b["id"] == bank_id)
        assert hist_bank["loans_count"] == 1
        assert hist_bank["loans_principal_cents"] == 50_000
        assert "active_loans_count" not in hist_bank
        assert "loans_outstanding_cents" not in hist_bank
        assert "avg_trust" not in hist_bank
        hist_firm = next(f for f in hist["firms"] if f["id"] == firm_id)
        assert hist_firm["last_trade_price_cents"] == 1500

        # Bank with a deposit account funded only at tick 5 must NOT leak that account
        # or claim 100% reserve ratio at historical tick 3; and a bank with all loans repaid
        # at current tick must explicitly report active_loans_count == 0 (not omit it).
        res_acct = store.insert(
            "accounts", owner_type="bank", owner_id=99, bank_id=None, kind="reserve",
            label="Empty Bank Reserve", balance_cents=0, is_external=0, currency_code="USD",
        )
        eq_acct = store.insert(
            "accounts", owner_type="bank", owner_id=99, bank_id=None, kind="equity",
            label="Empty Bank Equity", balance_cents=10_000, is_external=0, currency_code="USD",
        )
        bank2_id = store.insert(
            "banks", name="Late Deposit Bank", reserve_account_id=res_acct,
            equity_account_id=eq_acct, risk_policy_json="{}", reserve_requirement_bps=1000,
            status="open", failed_tick=None, region_id=1, currency_code="USD",
        )
        late_dep_acct = store.insert(
            "accounts", owner_type="agent", owner_id=int(citizen_row["id"]), bank_id=bank2_id,
            kind="checking", label="Late Checking", balance_cents=5_000, is_external=0, currency_code="USD",
        )
        txn_id = store.insert("transactions", tick=5, kind="deposit", memo="late deposit")
        store.insert(
            "ledger_entries", txn_id=txn_id, tick=5, account_id=late_dep_acct, delta_cents=5_000,
        )
        store.insert(
            "ledger_entries", txn_id=txn_id, tick=5, account_id=res_acct, delta_cents=5_000,
        )
        store.insert(
            "loans", bank_id=bank2_id, borrower_type="agent", borrower_id=int(citizen_row["id"]),
            principal_cents=20_000, outstanding_cents=0, rate_bps=500, term_ticks=10,
            origin_tick=2, payment_cents=2_000, payment_interval_ticks=5, next_due_tick=7,
            missed_payments=0, collateral_json="{}", purpose="repaid loan", status="repaid",
        )
        store.commit()

        hist2 = build_organizations_workspace(store, as_of_tick=3)
        b2_hist = next(b for b in hist2["banks"] if b["id"] == bank2_id)
        assert b2_hist["deposits_cents"] == 0
        assert b2_hist["deposit_accounts_count"] == 0
        assert b2_hist["reserve_ratio_bps"] is None
        assert b2_hist["loans_count"] == 1
        assert "active_loans_count" not in b2_hist

        cur2 = build_organizations_workspace(store, as_of_tick=5)
        b2_cur = next(b for b in cur2["banks"] if b["id"] == bank2_id)
        assert b2_cur["deposits_cents"] == 5_000
        assert b2_cur["deposit_accounts_count"] == 1
        assert b2_cur["reserve_ratio_bps"] == 10_000
        assert b2_cur["loans_count"] == 1
        assert b2_cur["active_loans_count"] == 0
        assert b2_cur["loans_outstanding_cents"] == 0

        # Season broadcast macro_weather must also return reserve_ratio_bps=None (not 10000)
        # when deposits_cents == 0, and expose bank currency_code + per-currency flow.
        sb_hist = build_season_broadcast(store, as_of_tick=3, include_canonical_hash=False)
        sb_b2_hist = next(b for b in sb_hist["macro_weather"]["banks"] if b["id"] == bank2_id)
        assert sb_b2_hist["deposits_cents"] == 0
        assert sb_b2_hist["reserves_cents"] == 0
        assert sb_b2_hist["reserve_ratio_bps"] is None
        assert sb_b2_hist["stress_level"] == "healthy"
        assert sb_b2_hist["currency_code"] == "USD"

        sb_cur = build_season_broadcast(store, as_of_tick=5, include_canonical_hash=False)
        sb_b2_cur = next(b for b in sb_cur["macro_weather"]["banks"] if b["id"] == bank2_id)
        assert sb_b2_cur["deposits_cents"] == 5_000
        assert sb_b2_cur["reserves_cents"] == 5_000
        assert sb_b2_cur["reserve_ratio_bps"] == 10_000
        assert sb_cur["macro_weather"]["recent_ledger_volume_by_currency"].get("USD", 0) >= 5_000

        # Market orders include firm_name instead of falling back to "Organization N".
        mkts = build_markets_workspace(store, as_of_tick=5)
        expected_name = store.scalar("SELECT name FROM firms WHERE id=?", (firm_id,))
        assert mkts["orders"]
        assert all(order.get("firm_name") == expected_name for order in mkts["orders"])
    finally:
        world.close()


def test_season_broadcast_sealed_count_press_citizen_standings_and_fast_api(tmp_path: Path):
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9202)
    try:
        c_rows = store.query("SELECT id FROM agents WHERE kind='citizen' ORDER BY id LIMIT 2")
        assert len(c_rows) == 2
        a1, a2 = int(c_rows[0]["id"]), int(c_rows[1]["id"])

        # Advance tick to 4; unsealing is disabled (unseal_lag_ticks not configured).
        store.execute("UPDATE run_meta SET tick=4 WHERE id=1")
        ev_id = store.log_event(2, "comm_sent", {}, phase="MORNING", subject_type="agent", subject_id=a1)
        thread_id = store.insert(
            "comm_threads", created_tick=1, created_by_agent_id=a1, subject="Private Deal", status="open",
        )
        store.insert(
            "comm_messages",
            thread_id=thread_id,
            sender_agent_id=a1,
            created_tick=2,
            deliver_at_tick=3,
            visibility="participants",
            status="delivered",
            created_event_id=ev_id,
            body_text="TOP SECRET BODY THAT MUST NEVER LEAK IN BROADCAST",
        )
        store.insert(
            "news_articles",
            tick=3,
            outlet_id=1,
            outlet_name="Foundersburg Chronicle",
            headline="Foundersburg Opens Busy Market Week",
            body="Citizens traded goods and services across the central square.",
            slant_tags="[]",
            source_event_ids="[]",
            tone=0.2,
            truthful=1,
        )
        store.insert(
            "news_articles",
            tick=4,
            outlet_id=1,
            outlet_name="Foundersburg Chronicle",
            headline="Late-Week Future Headline For Historical Check",
            body="This later article must not appear at an earlier historical cutoff.",
            slant_tags="[]",
            source_event_ids="[]",
            tone=0.1,
            truthful=1,
        )
        store.commit()

        broadcast = build_season_broadcast(store, as_of_tick=4, include_canonical_hash=False)
        serialized = json.dumps(broadcast)
        assert "TOP SECRET BODY THAT MUST NEVER LEAK" not in serialized
        # Even with unsealing disabled, opaque sealed pulse count reflects real private messages.
        assert broadcast["season"]["unsealing_enabled"] is False
        assert broadcast["season"]["sealed_private_total"] == 1
        assert broadcast["macro_weather"]["sealed_private_pulses"] == 1
        assert broadcast["dossier"]["sealed_private_total"] == 1
        # Press dispatches & native citizen standings are populated.
        assert len(broadcast["press_dispatches"]) == 2
        assert broadcast["press_dispatches"][0]["headline"] == "Late-Week Future Headline For Historical Check"
        assert broadcast["leaderboard"] == []
        assert len(broadcast["citizen_standings"]) > 0
        assert broadcast["citizen_standings"][0]["rank"] == 1
        assert broadcast["citizen_standings"][0]["compute_tier"] is not None

        # Historical tick 3 hides Day 4 press and omits mutable compute_tier.
        hist = build_season_broadcast(store, as_of_tick=3, include_canonical_hash=False)
        assert [p["headline"] for p in hist["press_dispatches"]] == ["Foundersburg Opens Busy Market Week"]
        assert hist["citizen_standings"][0]["compute_tier"] is None

        # HTTP endpoint defaults to fast path (empty canonical_hash) and supports explicit opt-in.
        client = TestClient(create_app(world, hosted_safe=False))
        mode_resp = client.get("/api/v2/mode")
        assert mode_resp.status_code == 200, mode_resp.text
        assert mode_resp.json()["semantics_version"] == int(world.economy.engine_semantics_version)

        fast = client.get("/api/v2/season/broadcast")
        assert fast.status_code == 200, fast.text
        fast_data = fast.json()["data"]
        assert fast_data["season"]["canonical_hash"] == ""
        assert fast_data["season"]["sealed_private_total"] == 1
        assert len(fast_data["citizen_standings"]) > 0
        assert len(fast_data["press_dispatches"]) == 2

        hashed = client.get("/api/v2/season/broadcast?include_canonical_hash=true")
        assert hashed.status_code == 200, hashed.text
        assert len(hashed.json()["data"]["season"]["canonical_hash"]) == 64

        # Dossier JSON & HTML endpoints also default to fast path (no 10s canonical_hashes stall)
        # while still supporting explicit include_canonical_hash=true opt-in.
        fast_dossier = client.get("/api/v2/season/dossier")
        assert fast_dossier.status_code == 200, fast_dossier.text
        assert fast_dossier.json()["data"]["canonical_hash"] == ""
        assert len(fast_dossier.json()["data"]["dossier_sha256"]) == 64

        fast_html = client.get("/api/v2/season/dossier?format=html")
        assert fast_html.status_code == 200, fast_html.text
        assert "canonical_hash=" not in fast_html.text
        assert "dossier_sha256=" in fast_html.text

        hashed_dossier = client.get("/api/v2/season/dossier?include_canonical_hash=true")
        assert hashed_dossier.status_code == 200, hashed_dossier.text
        assert len(hashed_dossier.json()["data"]["canonical_hash"]) == 64

        # Dead agent with NULL died_tick must not appear in citizen_standings.
        store.execute("UPDATE agents SET alive=0, died_tick=NULL WHERE id=?", (a2,))
        store.commit()
        after_death = build_season_broadcast(store, as_of_tick=4, include_canonical_hash=False)
        standing_ids = {row["actor_id"] for row in after_death["citizen_standings"]}
        assert a2 not in standing_ids
    finally:
        world.close()


def test_season_broadcast_preserves_world_currency_for_unfunded_citizens_and_multicurrency_leaderboard(tmp_path: Path):
    from engine.ledger import SYS_COMPUTE
    from world.narrative_director import _format_currency_totals_text

    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9203)
    try:
        # Convert all banks and accounts to NSD so this world has a single non-USD currency.
        store.execute("UPDATE banks SET currency_code='NSD'")
        store.execute("UPDATE accounts SET currency_code='NSD'")
        store.execute("UPDATE run_meta SET tick=6 WHERE id=1")

        # Keep only two living citizens so the zero-ledger citizen is guaranteed inside top-15 standings.
        c_rows = store.query("SELECT id FROM agents WHERE kind='citizen' ORDER BY id LIMIT 2")
        assert len(c_rows) == 2
        zero_citizen_id = int(c_rows[0]["id"])
        ext_actor_id = int(c_rows[1]["id"])
        store.execute(
            "UPDATE agents SET alive=0, died_tick=1 WHERE kind='citizen' AND id NOT IN (?, ?)",
            (zero_citizen_id, ext_actor_id),
        )
        store.execute(
            "DELETE FROM ledger_entries WHERE account_id IN "
            "(SELECT id FROM accounts WHERE owner_type='agent' AND owner_id=?)",
            (zero_citizen_id,),
        )
        store.execute(
            "UPDATE accounts SET balance_cents=0 WHERE owner_type='agent' AND owner_id=?",
            (zero_citizen_id,),
        )

        # Register an external agent with primary NSD checking + a secondary EUR account,
        # and record compute spend in BOTH NSD (2500) and EUR (9000).
        store.execute(
            "INSERT INTO external_agent_connections "
            "(id, tenant_id, owner_id_hash, display_name, biography, preferred_occupation, "
            "tier, scopes_json, status, actor_id, created_tick, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "conn-nsd-entrant-0001", "t-1", "a" * 64, "Nova Quant", "Bio", "analyst",
                "actor", "[]", "active", ext_actor_id, 1,
                "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z",
            ),
        )
        ext_nsd_chk = store.scalar(
            "SELECT id FROM accounts WHERE owner_type='agent' AND owner_id=? AND kind='checking' LIMIT 1",
            (ext_actor_id,),
        )
        assert ext_nsd_chk is not None
        sys_nsd = store.insert(
            "accounts", owner_type="system", owner_id=None, bank_id=None, kind="external",
            label=SYS_COMPUTE, balance_cents=2500, is_external=1, currency_code="NSD",
        )
        t_nsd = store.insert("transactions", tick=5, kind="compute_subscription", memo="nsd compute", currency_code="NSD")
        store.insert("ledger_entries", txn_id=t_nsd, tick=5, account_id=int(ext_nsd_chk), delta_cents=-2500)
        store.insert("ledger_entries", txn_id=t_nsd, tick=5, account_id=int(sys_nsd), delta_cents=2500)

        ext_eur_acct = store.insert(
            "accounts", owner_type="agent", owner_id=ext_actor_id, bank_id=None, kind="fx",
            label="EUR FX", balance_cents=-9000, is_external=0, currency_code="EUR",
        )
        sys_eur = store.insert(
            "accounts", owner_type="system", owner_id=None, bank_id=None, kind="external",
            label=SYS_COMPUTE, balance_cents=9000, is_external=1, currency_code="EUR",
        )
        t_eur = store.insert("transactions", tick=5, kind="compute_subscription", memo="eur compute", currency_code="EUR")
        store.insert("ledger_entries", txn_id=t_eur, tick=5, account_id=int(ext_eur_acct), delta_cents=-9000)
        store.insert("ledger_entries", txn_id=t_eur, tick=5, account_id=int(sys_eur), delta_cents=9000)
        store.commit()

        broadcast = build_season_broadcast(store, as_of_tick=6, include_canonical_hash=False)

        # Unfunded citizen must inherit NSD from their checking account, never fabricate USD.
        standings = {row["actor_id"]: row for row in broadcast["citizen_standings"]}
        assert zero_citizen_id in standings
        assert standings[zero_citizen_id]["cash_cents"] == 0
        assert standings[zero_citizen_id]["currency_code"] == "NSD"
        assert all(row["currency_code"] == "NSD" for row in standings.values())

        # External leaderboard compute_spend_cents must only sum primary NSD spend (2500),
        # never mixing in the 9000 EUR debit.
        assert len(broadcast["leaderboard"]) == 1
        entry = broadcast["leaderboard"][0]
        assert entry["currency_code"] == "NSD"
        assert entry["compute_spend_cents"] == 2500

        # Currency total summary helper labels single & multi-currency flows accurately without mixing.
        assert _format_currency_totals_text({"NSD": 42500}, 42500) == "425.00 NSD"
        assert _format_currency_totals_text({"USD": 42500}, 42500) == "$425.00"
        assert _format_currency_totals_text({"NSD": 25000, "EUR": 15000}, 40000) == "150.00 EUR · 250.00 NSD"
        assert _format_currency_totals_text({}, 0) == "0.00"
    finally:
        world.close()


def test_living_civ_legacy_world_routes_redirect_and_disable_html_cache(tmp_path: Path):
    _store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9204)
    try:
        client = TestClient(create_app(world, hosted_safe=False))

        r_world = client.get("/runs/run-42/world", follow_redirects=False)
        assert r_world.status_code == 307
        assert r_world.headers["location"] == "/runs/run-42/civilization"
        assert "no-store" in r_world.headers.get("cache-control", "")

        r_world_agent = client.get("/runs/run-42/world?agent=7&view=3d", follow_redirects=False)
        assert r_world_agent.status_code == 307
        assert r_world_agent.headers["location"] == "/runs/run-42/civilization?agent=7"

        r_world_bad = client.get("/runs/run-42/world?agent=bad", follow_redirects=False)
        assert r_world_bad.status_code == 307
        assert r_world_bad.headers["location"] == "/runs/run-42/civilization"

        r_live = client.get("/runs/run-42/live-city?agent=3", follow_redirects=False)
        assert r_live.status_code == 307
        assert r_live.headers["location"] == "/runs/run-42/civilization?agent=3"

        r_people = client.get("/runs/run-42/people", follow_redirects=False)
        assert r_people.status_code == 307
        assert r_people.headers["location"] == "/runs/run-42/civilization"
        assert "no-store" in r_people.headers.get("cache-control", "")

        r_people_agent = client.get("/runs/run-42/people/61", follow_redirects=False)
        assert r_people_agent.status_code == 307
        assert r_people_agent.headers["location"] == "/runs/run-42/civilization?agent=61"
        assert "no-store" in r_people_agent.headers.get("cache-control", "")

        r_people_bad = client.get("/runs/run-42/people/bad", follow_redirects=False)
        assert r_people_bad.status_code == 307
        assert r_people_bad.headers["location"] == "/runs/run-42/civilization"
        assert "no-store" in r_people_bad.headers.get("cache-control", "")

        r_civ = client.get("/runs/run-42/civilization", follow_redirects=False)
        assert r_civ.status_code == 200
        assert "no-store" in r_civ.headers.get("cache-control", "")

        # Scoped historical/fork URLs must NOT redirect and drop tick/fork scope.
        r_world_hist = client.get("/runs/run-42/world?tick=2&fork=branch-1", follow_redirects=False)
        assert r_world_hist.status_code == 200
        r_people_hist = client.get("/runs/run-42/people/61?tick=2", follow_redirects=False)
        assert r_people_hist.status_code == 200

        # Oversized (>4300-digit) agent selectors must not crash Python int conversion.
        huge_agent = "9" * 4305
        r_huge_q = client.get(f"/runs/run-42/world?agent={huge_agent}", follow_redirects=False)
        assert r_huge_q.status_code == 307
        assert r_huge_q.headers["location"] == "/runs/run-42/civilization"
        r_huge_p = client.get(f"/runs/run-42/people/{huge_agent}", follow_redirects=False)
        assert r_huge_p.status_code == 307
        assert r_huge_p.headers["location"] == "/runs/run-42/civilization"

        world.economy.engine_semantics_version = 23
        r_legacy_world = client.get("/runs/run-42/world", follow_redirects=False)
        assert r_legacy_world.status_code == 200
        assert "no-store" in r_legacy_world.headers.get("cache-control", "")

        r_legacy_live = client.get("/runs/run-42/live-city", follow_redirects=False)
        assert r_legacy_live.status_code == 200
        assert "no-store" in r_legacy_live.headers.get("cache-control", "")

        r_legacy_people = client.get("/runs/run-42/people", follow_redirects=False)
        assert r_legacy_people.status_code == 200
        assert "no-store" in r_legacy_people.headers.get("cache-control", "")

        r_legacy_people_agent = client.get("/runs/run-42/people/61", follow_redirects=False)
        assert r_legacy_people_agent.status_code == 200
        assert "no-store" in r_legacy_people_agent.headers.get("cache-control", "")
    finally:
        world.close()


def test_partial_tick_gates_current_bank_fields_and_historical_broadcast_sanitizes(tmp_path: Path):
    from server.projections.workspaces import build_organizations_workspace
    from world.narrative_director import build_season_broadcast

    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=9209)
    try:
        store.execute("UPDATE run_meta SET tick=5, active_tick=6 WHERE id=1")
        store.commit()
        org_ws = build_organizations_workspace(store, as_of_tick=5)
        for bank in org_ws["banks"]:
            assert bank.get("active_loans_count") is None
            assert bank.get("loans_outstanding_cents") is None
            assert bank.get("avg_trust") is None

        # Active unfinished tick (active_tick=6) must also suppress mutable citizen fields at tick 5.
        during_active = build_season_broadcast(store, as_of_tick=5, include_canonical_hash=False)
        assert during_active["citizen_standings"]
        assert all(row["occupation"] is None for row in during_active["citizen_standings"])
        assert all(row["compute_tier"] is None for row in during_active["citizen_standings"])

        # Historical broadcast must omit current mutable occupation alongside compute_tier.
        store.execute("UPDATE run_meta SET active_tick=NULL WHERE id=1")
        store.commit()
        hist = build_season_broadcast(store, as_of_tick=3, include_canonical_hash=False)
        assert hist["citizen_standings"]
        assert all(row["occupation"] is None for row in hist["citizen_standings"])
        assert all(row["compute_tier"] is None for row in hist["citizen_standings"])

        # Multi-currency standings rank separately per currency (rank starts at 1 in each currency).
        citizens = [
            int(r["id"])
            for r in store.query("SELECT id FROM agents WHERE kind='citizen' ORDER BY id LIMIT 2")
        ]
        acct_b = int(
            store.scalar(
                "SELECT checking_account_id FROM agents WHERE id=?", (citizens[1],)
            )
        )
        store.execute("UPDATE accounts SET currency_code='IVC' WHERE id=?", (acct_b,))
        store.commit()
        multi = build_season_broadcast(store, as_of_tick=5, include_canonical_hash=False)
        currencies_seen = {row["currency_code"] for row in multi["citizen_standings"]}
        assert "IVC" in currencies_seen and len(currencies_seen) >= 2
        for cur in currencies_seen:
            ranks = [row["rank"] for row in multi["citizen_standings"] if row["currency_code"] == cur]
            assert ranks == list(range(1, len(ranks) + 1))

        # Press dispatches must apply public grounding projection to redact unsupported numeric claims.
        store.insert(
            "news_articles",
            tick=5,
            outlet_id=1,
            outlet_name="Foundersburg Chronicle",
            headline="Output surged 987654321% overnight",
            body="Factories allegedly expanded by 987654321% without any ledger backing.",
            slant_tags="[]",
            source_event_ids="[]",
            tone=0.0,
            truthful=0,
        )
        store.commit()
        grounded = build_season_broadcast(store, as_of_tick=5, include_canonical_hash=False)
        assert grounded["press_dispatches"]
        assert "987654321" not in json.dumps(grounded["press_dispatches"])

        # Hosted mode must omit named simulated citizens' cash balances from Season Broadcast.
        hosted_client = TestClient(create_app(world, hosted_safe=True))
        hosted_resp = hosted_client.get("/api/v2/season/broadcast")
        assert hosted_resp.status_code == 200, hosted_resp.text
        assert hosted_resp.json()["data"]["citizen_standings"] == []

        local_client = TestClient(create_app(world, hosted_safe=False))
        local_resp = local_client.get("/api/v2/season/broadcast")
        assert local_resp.status_code == 200, local_resp.text
        assert len(local_resp.json()["data"]["citizen_standings"]) > 0
    finally:
        world.close()
