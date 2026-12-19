# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Stock exchange: a deterministic limit-order book with price-time priority.

The engine NEVER sets a price (PRD R4). Prices emerge only from orders agents
place. Matching is fully deterministic (sorted by price then submission seq), so
replay reproduces trades exactly. Cash settles through the ledger; shares move on
the cap table.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Optional

from .ledger import Ledger, Leg
from .store import Store
from .semantics import (
    FIRM_FINANCE_SEMANTICS_VERSION,
    UnsupportedEngineSemantics,
    is_external_research_semantics,
)

SUPPORTED_CLEARING_MODES = frozenset({"continuous", "call_auction"})


def compute_mm_skew_quotes(
    mid_price_cents: int,
    inventory: int,
    *,
    spread_bps: int = 400,
    inv_limit: int = 200,
    skew_factor: float = 0.5,
    min_price_cents: int = 1,
) -> tuple[int, int] | None:
    """Pure MM inventory-skew quote helper (unwired to live trading).

    Returns ``(bid_cents, ask_cents)`` or ``None`` if the spread collapses.
    """
    if mid_price_cents <= 0 or inv_limit <= 0:
        return None
    inv_ratio = max(-1.0, min(1.0, float(inventory) / float(inv_limit)))
    spread = float(spread_bps) / 10_000.0
    skew = inv_ratio * float(skew_factor) * spread
    bid = max(int(min_price_cents), int(round(mid_price_cents * (1.0 - spread / 2.0 - skew))))
    ask = int(round(mid_price_cents * (1.0 + spread / 2.0 - skew)))
    if bid >= ask:
        return None
    return bid, ask


def _validate_market_maker_config(raw: dict | None) -> dict:
    cfg = raw or {}
    if not isinstance(cfg, dict):
        raise ValueError("exchange.market_maker must be a mapping")
    if bool(cfg.get("enabled", False)):
        raise ValueError(
            "live synthetic market_maker is deferred until non-agent holder_type and "
            "is_external=1 exclusion are implemented; keep market_maker.enabled=false"
        )
    spread_bps = cfg.get("spread_bps", 400)
    if isinstance(spread_bps, bool) or not isinstance(spread_bps, int) or not (1 <= spread_bps <= 5000):
        raise ValueError("exchange.market_maker.spread_bps must be an integer in [1, 5000]")
    inv_limit = cfg.get("inv_limit", 200)
    if isinstance(inv_limit, bool) or not isinstance(inv_limit, int) or inv_limit < 1:
        raise ValueError("exchange.market_maker.inv_limit must be an integer >= 1")
    skew_factor = cfg.get("skew_factor", 0.5)
    import math
    if isinstance(skew_factor, bool) or not isinstance(skew_factor, (int, float)) or not math.isfinite(float(skew_factor)) or not (0.0 <= float(skew_factor) <= 2.0):
        raise ValueError("exchange.market_maker.skew_factor must be a finite number in [0.0, 2.0]")
    return {
        "enabled": False,
        "spread_bps": spread_bps,
        "inv_limit": inv_limit,
        "skew_factor": float(skew_factor),
        "account_isolation_mode": "deferred_external_only",
    }

MARKET_PRICE = None  # market orders carry NULL limit_price_cents


@dataclass
class Fill:
    firm_id: int
    buyer_id: int
    seller_id: int
    qty: int
    price_cents: int


class Exchange:
    def __init__(self, store: Store, ledger: Ledger,
                 circuit_breaker_drop: Optional[float] = None, *,
                 engine_semantics_version: int = 2,
                 order_ttl_ticks: int = 1,
                 clearing_mode: str = "continuous",
                 max_open_orders_per_agent_per_firm: int = 0,
                 call_auction_min_batch_orders: int = 2,
                 market_maker: dict | None = None,
                 supply_rationing_mode: str = "sequential"):
        self.store = store
        self.ledger = ledger
        self.estate_securities = None
        self.engine_semantics_version = engine_semantics_version
        # Optional circuit breaker (TECH-SPEC §9): halt a symbol for the rest of
        # the session once it falls this fraction below the previous close.
        self.circuit_breaker_drop = circuit_breaker_drop
        # Default 1-tick session expiration preserves exact historical v1/v2 replay.
        # Configs may opt into multi-tick resting limit orders via exchange.order_ttl_ticks.
        self.order_ttl_ticks = max(1, int(order_ttl_ticks))
        mode = str(clearing_mode or "continuous").strip()
        if mode not in SUPPORTED_CLEARING_MODES:
            raise ValueError(f"unsupported exchange.clearing_mode: {mode!r}")
        if isinstance(max_open_orders_per_agent_per_firm, bool) or not isinstance(max_open_orders_per_agent_per_firm, int) or max_open_orders_per_agent_per_firm < 0:
            raise ValueError("exchange.max_open_orders_per_agent_per_firm must be an integer >= 0")
        if isinstance(call_auction_min_batch_orders, bool) or not isinstance(call_auction_min_batch_orders, int) or call_auction_min_batch_orders < 2:
            raise ValueError("exchange.call_auction_min_batch_orders must be an integer >= 2")
        self.market_maker = _validate_market_maker_config(market_maker)
        if (mode == "call_auction" or max_open_orders_per_agent_per_firm > 0) and not is_external_research_semantics(engine_semantics_version):
            raise UnsupportedEngineSemantics(
                "exchange.clearing_mode='call_auction' and max_open_orders_per_agent_per_firm require engine_semantics_version >= 30"
            )
        self.clearing_mode = mode
        self.max_open_orders_per_agent_per_firm = max_open_orders_per_agent_per_firm
        self.call_auction_min_batch_orders = call_auction_min_batch_orders
        self.supply_rationing_mode = str(supply_rationing_mode or "sequential")

    # ── cap table helpers ────────────────────────────────────────────────────
    def shares_held(self, firm_id: int, holder_type: str, holder_id: int) -> int:
        v = self.store.scalar(
            "SELECT qty FROM shares WHERE firm_id=? AND holder_type=? AND holder_id=?",
            (firm_id, holder_type, holder_id))
        return int(v) if v is not None else 0

    def _adjust_shares(self, firm_id: int, holder_type: str, holder_id: int, delta: int) -> None:
        row = self.store.query_one(
            "SELECT id, qty FROM shares WHERE firm_id=? AND holder_type=? AND holder_id=?",
            (firm_id, holder_type, holder_id))
        if row:
            new_qty = int(row["qty"]) + delta
            if new_qty == 0:
                self.store.execute("DELETE FROM shares WHERE id=?", (row["id"],))
            else:
                self.store.execute("UPDATE shares SET qty=? WHERE id=?", (new_qty, row["id"]))
        elif delta != 0:
            self.store.insert("shares", firm_id=firm_id, holder_type=holder_type,
                              holder_id=holder_id, qty=delta)

    def last_price(self, firm_id: int) -> Optional[int]:
        v = self.store.scalar(
            "SELECT price_cents FROM trades WHERE firm_id=? ORDER BY id DESC LIMIT 1", (firm_id,))
        if v is not None:
            return int(v)
        v = self.store.scalar("SELECT value FROM metrics WHERE name=? ORDER BY tick DESC LIMIT 1",
                              (f"stock:{firm_id}",))
        return int(v) if v is not None else None

    # ── order placement (called by the executor) ─────────────────────────────
    def place_order(self, tick: int, agent_id: int, firm_id: int, side: str,
                    qty: int, limit_price_cents: Optional[int], order_type: str = "limit") -> int:
        seq = int(self.store.scalar("SELECT COALESCE(MAX(seq),0)+1 FROM orders", default=1))
        return self.store.insert(
            "orders", tick=tick, agent_id=agent_id, firm_id=firm_id, side=side,
            order_type=order_type, qty=qty, qty_remaining=qty,
            limit_price_cents=limit_price_cents, seq=seq, status="open")

    # ── matching (MARKET phase) ──────────────────────────────────────────────
    def match_firm(self, tick: int, firm_id: int) -> list[Fill]:
        """Match the open book for one firm. Returns the fills produced."""
        if (
            self.clearing_mode == "call_auction"
            and is_external_research_semantics(self.engine_semantics_version)
        ):
            return self.match_firm_call_auction(tick, firm_id)
        fills: list[Fill] = []
        if (self.engine_semantics_version >= FIRM_FINANCE_SEMANTICS_VERSION
                and self.store.scalar("SELECT status FROM firms WHERE id=?", (firm_id,)) != "listed"):
            return fills
        prev_close = self.last_price(firm_id)   # breaker reference: previous close
        firm_currency = str(self.store.scalar(
            "SELECT currency_code FROM firms WHERE id=?", (firm_id,), default="USD") or "USD")
        while True:
            buys = self.store.query(
                "SELECT * FROM orders WHERE firm_id=? AND side='buy' AND status IN ('open','partial') "
                "AND qty_remaining > 0", (firm_id,))
            sells = self.store.query(
                "SELECT * FROM orders WHERE firm_id=? AND side='sell' AND status IN ('open','partial') "
                "AND qty_remaining > 0", (firm_id,))
            if not buys or not sells:
                break

            # Price-time priority. Market orders sort most aggressive.
            def buy_key(o):
                price = o["limit_price_cents"]
                return (-(price if price is not None else 10**15), o["seq"])

            def sell_key(o):
                price = o["limit_price_cents"]
                return ((price if price is not None else 0), o["seq"])

            best_buy = sorted(buys, key=buy_key)[0]
            best_sell = sorted(sells, key=sell_key)[0]
            if self.estate_securities is not None and self.estate_securities.enabled:
                invalid = [order for order in (best_buy, best_sell) if not self.estate_securities.valid_order(order, tick)]
                if invalid:
                    for order in invalid:
                        self._cancel_order(order["id"])
                    continue

            bp = best_buy["limit_price_cents"]
            sp = best_sell["limit_price_cents"]
            # Do the two orders cross?
            crosses = (bp is None or sp is None or bp >= sp)
            if not crosses:
                break

            # Trade price = the resting (earlier) order's limit; market orders take
            # the counterparty's price. Two market orders may use a prior close,
            # but the engine never invents an initial reference price.
            if best_buy["seq"] < best_sell["seq"]:
                resting, aggressor = best_buy, best_sell
            else:
                resting, aggressor = best_sell, best_buy
            price = resting["limit_price_cents"]
            if price is None:
                price = aggressor["limit_price_cents"]
            if price is None:
                price = self.last_price(firm_id)
            if price is None:
                # No agent has expressed a price yet. Leave both orders on the book
                # for a priced counterparty; expire_session closes them later.
                break
            price = int(price)
            if price <= 0:
                # cannot trade at non-positive price; drop the offending market order
                self._expire_order(best_sell["id"] if sp is None else best_buy["id"])
                continue

            fill_qty = min(int(best_buy["qty_remaining"]), int(best_sell["qty_remaining"]))
            buyer_id = int(best_buy["agent_id"])
            seller_id = int(best_sell["agent_id"])

            # Re-validate resources at match time (limit orders may rest across ticks).
            seller_shares = self.shares_held(firm_id, "agent", seller_id)
            if seller_shares < fill_qty:
                fill_qty = seller_shares
            buyer_acct = self.ledger.agent_checking_id(buyer_id)
            if buyer_acct is None:
                self._cancel_order(best_buy["id"]); continue
            seller_acct = (self.estate_securities.sale_account(best_sell)
                if self.estate_securities is not None and self.estate_securities.enabled
                else self.ledger.agent_checking_id(seller_id))
            if seller_acct is None:
                self._cancel_order(best_sell["id"]); continue
            if buyer_id == seller_id or buyer_acct == seller_acct:
                # Self-trade prevention (STP): cancel the aggressor (newer) order
                # so an agent cannot wash-trade against their own resting order.
                self._cancel_order(aggressor["id"]); continue
            buyer_currency = str(self.store.scalar(
                "SELECT currency_code FROM accounts WHERE id=?", (buyer_acct,),
                default="") or "")
            seller_currency = str(self.store.scalar(
                "SELECT currency_code FROM accounts WHERE id=?", (seller_acct,),
                default="") or "") if seller_acct is not None else ""
            currency_mismatch = False
            if buyer_currency != firm_currency:
                self._cancel_order(best_buy["id"])
                currency_mismatch = True
            if seller_currency != firm_currency:
                self._cancel_order(best_sell["id"])
                currency_mismatch = True
            if currency_mismatch:
                continue
            affordable = self.ledger.balance(buyer_acct) // price
            if affordable < fill_qty:
                fill_qty = max(0, affordable)

            if fill_qty <= 0:
                # Whichever side can't perform gets cancelled so the loop can progress.
                if seller_shares <= 0:
                    self._cancel_order(best_sell["id"])
                else:
                    self._cancel_order(best_buy["id"])
                continue

            self._settle(tick, firm_id, best_buy, best_sell, buyer_id, seller_id, fill_qty, price)
            fills.append(Fill(firm_id, buyer_id, seller_id, fill_qty, price))

            # Circuit breaker: a fill at/below the halt threshold stops the
            # symbol for the remainder of the session (unmatched orders simply
            # expire at session close).
            if (self.circuit_breaker_drop and prev_close
                    and price <= prev_close * (1.0 - self.circuit_breaker_drop)):
                self.store.log_event(tick, "circuit_breaker", {
                    "firm_id": firm_id, "halt_price_cents": price,
                    "prev_close_cents": prev_close,
                    "drop": round(1.0 - price / prev_close, 4)}, phase="MARKET",
                    subject_type="firm", subject_id=firm_id, importance=3.5)
                break

        return fills

    def _record_call_auction_clear(
        self,
        *,
        tick: int,
        firm_id: int,
        clearing_price_cents: int | None,
        cleared_qty: int,
        buy_depth_qty: int,
        sell_depth_qty: int,
        imbalance_qty: int,
        eligible_orders_count: int,
        fill_count: int,
        skipped_self_trades: int,
        status: str,
    ) -> None:
        if self.store.query_one(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='call_auction_clears'"
        ) is None:
            return
        payload = {
            "tick": int(tick),
            "firm_id": int(firm_id),
            "clearing_price_cents": int(clearing_price_cents) if clearing_price_cents is not None else None,
            "cleared_qty": int(cleared_qty),
            "imbalance_qty": int(imbalance_qty),
            "skipped_self_trades": int(skipped_self_trades),
            "status": status,
        }
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        ).hexdigest()
        ev_id = self.store.log_event(
            int(tick),
            "call_auction_cleared",
            payload,
            phase="MARKET",
            subject_type="firm",
            subject_id=int(firm_id),
            importance=1.5 if cleared_qty > 0 else 0.5,
        )
        self.store.execute(
            "INSERT OR IGNORE INTO call_auction_clears("
            "tick, firm_id, clearing_price_cents, cleared_qty, buy_depth_qty, sell_depth_qty, "
            "imbalance_qty, eligible_orders_count, fill_count, skipped_self_trades, status, "
            "clearing_sha256, created_event_id"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                int(tick), int(firm_id),
                int(clearing_price_cents) if clearing_price_cents is not None else None,
                int(cleared_qty), int(buy_depth_qty), int(sell_depth_qty),
                int(imbalance_qty), int(eligible_orders_count), int(fill_count),
                int(skipped_self_trades), status, digest, ev_id,
            ),
        )

    def match_firm_call_auction(self, tick: int, firm_id: int) -> list[Fill]:
        """Single-price volume-maximizing batch auction with pre-pricing STP."""
        if (self.engine_semantics_version >= FIRM_FINANCE_SEMANTICS_VERSION
                and self.store.scalar("SELECT status FROM firms WHERE id=?", (firm_id,)) != "listed"):
            return []
        firm_currency = str(self.store.scalar(
            "SELECT currency_code FROM firms WHERE id=?", (firm_id,), default="USD") or "USD")
        prev_close = self.last_price(firm_id)
        orders = self.store.query(
            "SELECT * FROM orders WHERE firm_id=? AND status IN ('open','partial') "
            "AND qty_remaining > 0 ORDER BY seq",
            (firm_id,),
        )
        valid_buys: list[dict] = []
        valid_sells: list[dict] = []
        acct_by_order: dict[int, int] = {}
        for o in orders:
            if self.estate_securities is not None and self.estate_securities.enabled:
                if not self.estate_securities.valid_order(o, tick):
                    self._cancel_order(o["id"])
                    continue
            aid = int(o["agent_id"])
            if o["side"] == "buy":
                acct = self.ledger.agent_checking_id(aid)
            else:
                acct = (self.estate_securities.sale_account(o)
                        if self.estate_securities is not None and self.estate_securities.enabled
                        else self.ledger.agent_checking_id(aid))
            if acct is None:
                self._cancel_order(o["id"])
                continue
            acct_ccy = str(self.store.scalar("SELECT currency_code FROM accounts WHERE id=?", (acct,), default="") or "")
            if acct_ccy != firm_currency:
                self._cancel_order(o["id"])
                continue
            lp = o["limit_price_cents"]
            if lp is not None and int(lp) <= 0:
                self._expire_order(o["id"])
                continue
            row = dict(o)
            acct_by_order[int(row["id"])] = int(acct)
            if row["side"] == "buy":
                valid_buys.append(row)
            else:
                valid_sells.append(row)

        eligible_count = len(valid_buys) + len(valid_sells)
        if eligible_count < self.call_auction_min_batch_orders:
            self._record_call_auction_clear(
                tick=tick, firm_id=firm_id, clearing_price_cents=None, cleared_qty=0,
                buy_depth_qty=sum(int(b["qty_remaining"]) for b in valid_buys),
                sell_depth_qty=sum(int(s["qty_remaining"]) for s in valid_sells),
                imbalance_qty=abs(
                    sum(int(b["qty_remaining"]) for b in valid_buys)
                    - sum(int(s["qty_remaining"]) for s in valid_sells)
                ),
                eligible_orders_count=eligible_count, fill_count=0,
                skipped_self_trades=0, status="below_min_batch",
            )
            return []

        limit_prices = sorted({
            int(o["limit_price_cents"])
            for o in (valid_buys + valid_sells)
            if o["limit_price_cents"] is not None
        })
        if not limit_prices:
            if prev_close is None or int(prev_close) <= 0:
                self._record_call_auction_clear(
                    tick=tick, firm_id=firm_id, clearing_price_cents=None, cleared_qty=0,
                    buy_depth_qty=sum(int(b["qty_remaining"]) for b in valid_buys),
                    sell_depth_qty=sum(int(s["qty_remaining"]) for s in valid_sells),
                    imbalance_qty=abs(
                        sum(int(b["qty_remaining"]) for b in valid_buys)
                        - sum(int(s["qty_remaining"]) for s in valid_sells)
                    ),
                    eligible_orders_count=eligible_count, fill_count=0,
                    skipped_self_trades=0, status="no_reference_price",
                )
                return []
            candidate_prices = [int(prev_close)]
        else:
            candidate_prices = limit_prices

        # Snapshot balances and shares once for deterministic simulation.
        base_balances = {
            acct: max(0, int(self.ledger.balance(acct)))
            for acct in set(acct_by_order.values())
        }
        base_shares = {
            int(s["agent_id"]): max(0, int(self.shares_held(firm_id, "agent", int(s["agent_id"]))))
            for s in valid_sells
        }

        def _simulate_at(price: int) -> tuple[int, int, int, int, int, list[tuple[dict, dict, int]]]:
            el_buys = sorted(
                [b for b in valid_buys if b["limit_price_cents"] is None or int(b["limit_price_cents"]) >= price],
                key=lambda o: (-(int(o["limit_price_cents"]) if o["limit_price_cents"] is not None else 10**15), int(o["seq"])),
            )
            el_sells = sorted(
                [s for s in valid_sells if s["limit_price_cents"] is None or int(s["limit_price_cents"]) <= price],
                key=lambda o: ((int(o["limit_price_cents"]) if o["limit_price_cents"] is not None else 0), int(o["seq"])),
            )
            rem_cash = dict(base_balances)
            rem_shares = dict(base_shares)
            buy_work: list[tuple[dict, int]] = []
            for b in el_buys:
                acct = acct_by_order[int(b["id"])]
                aff = rem_cash[acct] // price
                cap = min(int(b["qty_remaining"]), aff)
                if cap > 0:
                    rem_cash[acct] -= cap * price
                    buy_work.append((b, cap))
            sell_work: list[tuple[dict, int]] = []
            for s in el_sells:
                sid = int(s["agent_id"])
                cap = min(int(s["qty_remaining"]), rem_shares[sid])
                if cap > 0:
                    rem_shares[sid] -= cap
                    sell_work.append((s, cap))

            demand = sum(q for _, q in buy_work)
            supply = sum(q for _, q in sell_work)
            imbalance = abs(demand - supply)
            # Pre-pricing STP exact maximum-volume bipartite matching via
            # sequential price-time buy augmentation (transversal matroid
            # optimal): guarantees global max non-self-trade volume AND
            # lexicographic buy price-time priority, so two-sided agents
            # (e.g. A/B buys vs C/B sells) never strand valid volume.
            n_b = len(buy_work)
            n_s = len(sell_work)
            if n_b == 0 or n_s == 0:
                return 0, imbalance, demand, supply, 0, []

            def _build_and_solve(
                buy_caps: list[int],
                sell_caps: list[int],
                *,
                extra_buy_caps: list[int] | None = None,
                extra_sell_caps: list[int] | None = None,
            ) -> tuple[int, int, list[tuple[dict, dict, int]], list[int], list[int]]:
                s_off = n_b
                snk = n_b + n_s
                n_nodes = snk + 1
                adj: list[list[list[int]]] = [[] for _ in range(n_nodes)]

                def _add_edge(u: int, v: int, cap: int) -> list[int]:
                    fwd = [v, cap, len(adj[v])]
                    rev = [u, 0, len(adj[u])]
                    adj[u].append(fwd)
                    adj[v].append(rev)
                    return fwd

                sell_sink_edges: list[list[int]] = []
                for sj in range(n_s):
                    sell_sink_edges.append(_add_edge(s_off + sj, snk, sell_caps[sj]))

                local_skipped = 0
                pair_edges: list[tuple[int, int, int, list[int]]] = []
                for bi, (buy_ord, bq) in enumerate(buy_work):
                    b_aid = int(buy_ord["agent_id"])
                    b_acct = acct_by_order[int(buy_ord["id"])]
                    for sj, (sell_ord, sq) in enumerate(sell_work):
                        s_aid = int(sell_ord["agent_id"])
                        s_acct = acct_by_order[int(sell_ord["id"])]
                        if b_aid == s_aid or b_acct == s_acct:
                            local_skipped += 1
                            continue
                        cap = min(bq, sq)
                        fwd = _add_edge(bi, s_off + sj, cap)
                        pair_edges.append((bi, sj, cap, fwd))

                rem_b = list(buy_caps)
                total_vol = 0

                def _augment_buys(indices: list[int]) -> None:
                    nonlocal total_vol
                    for bi in indices:
                        while rem_b[bi] > 0:
                            parent_node = [-1] * n_nodes
                            parent_edge_idx = [-1] * n_nodes
                            parent_node[bi] = bi
                            queue = [bi]
                            head = 0
                            while head < len(queue) and parent_node[snk] == -1:
                                u = queue[head]
                                head += 1
                                for ei, edge in enumerate(adj[u]):
                                    v, cap, _rev = edge
                                    if cap > 0 and parent_node[v] == -1:
                                        parent_node[v] = u
                                        parent_edge_idx[v] = ei
                                        if v == snk:
                                            break
                                        queue.append(v)
                            if parent_node[snk] == -1:
                                break
                            bottleneck = rem_b[bi]
                            v = snk
                            while v != bi:
                                u = parent_node[v]
                                ei = parent_edge_idx[v]
                                bottleneck = min(bottleneck, adj[u][ei][1])
                                v = u
                            v = snk
                            while v != bi:
                                u = parent_node[v]
                                ei = parent_edge_idx[v]
                                edge = adj[u][ei]
                                edge[1] -= bottleneck
                                adj[v][edge[2]][1] += bottleneck
                                v = u
                            rem_b[bi] -= bottleneck
                            total_vol += bottleneck

                all_b = list(range(n_b))
                _augment_buys(all_b)
                if extra_buy_caps is not None:
                    for bi in range(n_b):
                        rem_b[bi] += extra_buy_caps[bi]
                if extra_sell_caps is not None:
                    for sj in range(n_s):
                        sell_sink_edges[sj][1] += extra_sell_caps[sj]
                if extra_buy_caps is not None or extra_sell_caps is not None:
                    _augment_buys(all_b)

                out_plan: list[tuple[dict, dict, int]] = []
                buy_filled = [0] * n_b
                sell_filled = [0] * n_s
                for bi, sj, init_cap, fwd in pair_edges:
                    flow = init_cap - fwd[1]
                    if flow > 0:
                        out_plan.append((buy_work[bi][0], sell_work[sj][0], flow))
                        buy_filled[bi] += flow
                        sell_filled[sj] += flow
                return total_vol, local_skipped, out_plan, buy_filled, sell_filled

            full_b = [bq for _, bq in buy_work]
            full_s = [sq for _, sq in sell_work]
            exec_vol, skipped_stp, plan, buy_filled, sell_filled = _build_and_solve(full_b, full_s)

            if self.supply_rationing_mode == "proportional_largest_remainder" and exec_vol > 0:
                from .rationing import allocate_largest_remainder

                marg_buy_idx = [
                    bi for bi, (bo, _) in enumerate(buy_work)
                    if bo["limit_price_cents"] is not None and int(bo["limit_price_cents"]) == price
                ]
                marg_sell_idx = [
                    sj for sj, (so, _) in enumerate(sell_work)
                    if so["limit_price_cents"] is not None and int(so["limit_price_cents"]) == price
                ]
                marg_buy_cleared = sum(buy_filled[bi] for bi in marg_buy_idx)
                marg_buy_demand = sum(full_b[bi] for bi in marg_buy_idx)
                marg_sell_cleared = sum(sell_filled[sj] for sj in marg_sell_idx)
                marg_sell_supply = sum(full_s[sj] for sj in marg_sell_idx)

                ration_buys = len(marg_buy_idx) > 1 and 0 < marg_buy_cleared < marg_buy_demand
                ration_sells = len(marg_sell_idx) > 1 and 0 < marg_sell_cleared < marg_sell_supply
                if ration_buys or ration_sells:
                    pass1_b = list(full_b)
                    extra_b = [0] * n_b
                    if ration_buys:
                        b_demands = {int(buy_work[bi][0]["id"]): full_b[bi] for bi in marg_buy_idx}
                        b_alloc = allocate_largest_remainder(marg_buy_cleared, b_demands)
                        for bi in marg_buy_idx:
                            oid = int(buy_work[bi][0]["id"])
                            quota = int(b_alloc.get(oid, 0))
                            pass1_b[bi] = quota
                            extra_b[bi] = full_b[bi] - quota
                    pass1_s = list(full_s)
                    extra_s = [0] * n_s
                    if ration_sells:
                        s_demands = {int(sell_work[sj][0]["id"]): full_s[sj] for sj in marg_sell_idx}
                        s_alloc = allocate_largest_remainder(marg_sell_cleared, s_demands)
                        for sj in marg_sell_idx:
                            oid = int(sell_work[sj][0]["id"])
                            quota = int(s_alloc.get(oid, 0))
                            pass1_s[sj] = quota
                            extra_s[sj] = full_s[sj] - quota
                    r_vol, r_skip, r_plan, _, _ = _build_and_solve(
                        pass1_b,
                        pass1_s,
                        extra_buy_caps=extra_b if ration_buys else None,
                        extra_sell_caps=extra_s if ration_sells else None,
                    )
                    if r_vol == exec_vol:
                        exec_vol, skipped_stp, plan = r_vol, r_skip, r_plan
            return exec_vol, imbalance, demand, supply, skipped_stp, plan

        best: tuple[int, int, int, int, int, int, list[tuple[dict, dict, int]]] | None = None
        for p in candidate_prices:
            exec_vol, imbalance, demand, supply, skipped_stp, plan = _simulate_at(p)
            if best is None or exec_vol > best[0] or (exec_vol == best[0] and imbalance < best[1]):
                best = (exec_vol, imbalance, p, demand, supply, skipped_stp, plan)

        assert best is not None
        best_vol, best_imb, best_price, demand, supply, skipped_stp, plan = best
        if best_vol == 0:
            self._record_call_auction_clear(
                tick=tick, firm_id=firm_id, clearing_price_cents=None, cleared_qty=0,
                buy_depth_qty=demand, sell_depth_qty=supply, imbalance_qty=best_imb,
                eligible_orders_count=eligible_count, fill_count=0,
                skipped_self_trades=skipped_stp, status="no_cross",
            )
            return []

        fills: list[Fill] = []
        estate_enabled = self.estate_securities is not None and self.estate_securities.enabled
        # Maintain updated remaining qty on order dicts for multiple partial fills in one batch.
        qty_rem_map = {int(o["id"]): int(o["qty_remaining"]) for o in (valid_buys + valid_sells)}
        for buy_ord, sell_ord, qty in plan:
            buy_id = int(buy_ord["id"])
            sell_id = int(sell_ord["id"])
            buyer_id = int(buy_ord["agent_id"])
            seller_id = int(sell_ord["agent_id"])
            eff_qty = int(qty)
            if estate_enabled:
                assert self.estate_securities is not None
                b_row = self.store.query_one("SELECT * FROM orders WHERE id=?", (buy_id,))
                s_row = self.store.query_one("SELECT * FROM orders WHERE id=?", (sell_id,))
                if (
                    b_row is None
                    or s_row is None
                    or b_row["status"] not in ("open", "partial")
                    or s_row["status"] not in ("open", "partial")
                ):
                    continue
                if (
                    not self.estate_securities.valid_order(b_row, tick)
                    or not self.estate_securities.valid_order(s_row, tick)
                ):
                    continue
                seller_held = self.shares_held(firm_id, "agent", seller_id)
                buyer_cash = self.ledger.balance(self.ledger.agent_checking_id(buyer_id))
                buyer_aff = buyer_cash // best_price if best_price > 0 else 0
                eff_qty = min(
                    eff_qty,
                    int(b_row["qty_remaining"]),
                    int(s_row["qty_remaining"]),
                    seller_held,
                    buyer_aff,
                )
                auth = self.estate_securities.authorization(sell_id)
                if auth is not None:
                    lot_rem = sum(
                        self.estate_securities.remaining(lot)
                        for lot in self.estate_securities.lots(auth["estate_id"], firm_id)
                    )
                    eff_qty = min(eff_qty, int(lot_rem))
                if eff_qty <= 0:
                    continue
                buy_view = dict(b_row)
                sell_view = dict(s_row)
            else:
                buy_view = dict(buy_ord)
                sell_view = dict(sell_ord)
                buy_view["qty_remaining"] = qty_rem_map[buy_id]
                sell_view["qty_remaining"] = qty_rem_map[sell_id]
            self._settle(tick, firm_id, buy_view, sell_view, buyer_id, seller_id, eff_qty, best_price)
            qty_rem_map[buy_id] = int(buy_view["qty_remaining"]) - eff_qty
            qty_rem_map[sell_id] = int(sell_view["qty_remaining"]) - eff_qty
            fills.append(Fill(firm_id, buyer_id, seller_id, eff_qty, best_price))

        actual_vol = sum(f.qty for f in fills)
        if actual_vol == 0:
            self._record_call_auction_clear(
                tick=tick, firm_id=firm_id, clearing_price_cents=None, cleared_qty=0,
                buy_depth_qty=demand, sell_depth_qty=supply, imbalance_qty=best_imb,
                eligible_orders_count=eligible_count, fill_count=0,
                skipped_self_trades=skipped_stp, status="no_cross",
            )
            return []

        status = "cleared"
        if (self.circuit_breaker_drop and prev_close
                and best_price <= prev_close * (1.0 - self.circuit_breaker_drop)):
            status = "halted_circuit_breaker"
            self.store.log_event(tick, "circuit_breaker", {
                "firm_id": firm_id, "halt_price_cents": best_price,
                "prev_close_cents": prev_close,
                "drop": round(1.0 - best_price / prev_close, 4)}, phase="MARKET",
                subject_type="firm", subject_id=firm_id, importance=3.5)

        self._record_call_auction_clear(
            tick=tick, firm_id=firm_id, clearing_price_cents=best_price, cleared_qty=actual_vol,
            buy_depth_qty=demand, sell_depth_qty=supply, imbalance_qty=best_imb,
            eligible_orders_count=eligible_count, fill_count=len(fills),
            skipped_self_trades=skipped_stp, status=status,
        )
        return fills

    def _settle(self, tick, firm_id, buy, sell, buyer_id, seller_id, qty, price) -> None:
        if self.estate_securities is not None and self.estate_securities.enabled:
            with self.store.savepoint("estate_aware_equity_trade"), self.estate_securities.e.estate_cases._batch():
                self._settle_trade(tick, firm_id, buy, sell, buyer_id, seller_id, qty, price)
        else:
            self._settle_trade(tick, firm_id, buy, sell, buyer_id, seller_id, qty, price)

    def _settle_trade(self, tick, firm_id, buy, sell, buyer_id, seller_id, qty, price) -> None:
        cost = qty * price
        buyer_acct = self.ledger.agent_checking_id(buyer_id)
        seller_acct = (self.estate_securities.sale_account(sell)
            if self.estate_securities is not None and self.estate_securities.enabled
            else self.ledger.agent_checking_id(seller_id))
        transaction = self.ledger.transfer(tick, buyer_acct, seller_acct, cost, kind="equity_trade",
                             memo=f"buy {qty} shares of firm {firm_id} @ {price}")
        self._adjust_shares(firm_id, "agent", seller_id, -qty)
        self._adjust_shares(firm_id, "agent", buyer_id, +qty)

        trade = self.store.insert("trades", tick=tick, firm_id=firm_id, buy_order_id=buy["id"],
                          sell_order_id=sell["id"], buyer_id=buyer_id, seller_id=seller_id,
                          qty=qty, price_cents=price)
        if self.estate_securities is not None and self.estate_securities.enabled:
            self.estate_securities.record_sale(tick, trade, sell, transaction, buyer_acct)
        for o in (buy, sell):
            rem = int(o["qty_remaining"]) - qty
            self.store.execute(
                "UPDATE orders SET qty_remaining=?, status=? WHERE id=?",
                (rem, "filled" if rem == 0 else "partial", o["id"]))
        self.store.record_metric(tick, f"stock:{firm_id}", price)
        self.store.log_event(tick, "trade", {
            "firm_id": firm_id, "buyer": buyer_id, "seller": seller_id,
            "qty": qty, "price_cents": price,
            **({"trade_id": trade, "transaction_id": transaction, "buyer_account_id": buyer_acct,
                "seller_account_id": seller_acct} if self.engine_semantics_version >= FIRM_FINANCE_SEMANTICS_VERSION else {})}, phase="MARKET",
            subject_type="firm", subject_id=firm_id, importance=1.5)

    def _cancel_order(self, order_id: int) -> None:
        self.store.execute("UPDATE orders SET status='cancelled' WHERE id=?", (order_id,))

    def _expire_order(self, order_id: int) -> None:
        self.store.execute("UPDATE orders SET status='expired' WHERE id=?", (order_id,))

    def expire_session(self, tick: int) -> None:
        """Expire session-scoped market orders and resting limit orders past ``order_ttl_ticks``."""
        if self.order_ttl_ticks <= 1:
            self.store.execute(
                "UPDATE orders SET status='expired' WHERE status IN ('open','partial')")
        else:
            cutoff_tick = int(tick) - (self.order_ttl_ticks - 1)
            self.store.execute(
                "UPDATE orders SET status='expired' "
                "WHERE status IN ('open','partial') "
                "AND (order_type='market' OR limit_price_cents IS NULL OR tick <= ?)",
                (cutoff_tick,))

    # ── index (float-weighted) ───────────────────────────────────────────────
    def compute_index(self, tick: int, base_divisor: Optional[float] = None) -> Optional[float]:
        firms = self.store.query(
            "SELECT id, shares_outstanding FROM firms WHERE status='listed'")
        total = 0.0
        weight = 0.0
        for f in firms:
            price = self.last_price(int(f["id"]))
            if price is None:
                continue
            so = int(f["shares_outstanding"]) or 1
            total += price * so
            weight += so
        if weight == 0:
            return None
        # Market-cap weighted average price (in cents), scaled to an index near 100.
        avg = total / weight
        divisor = base_divisor or self.store.scalar(
            "SELECT value FROM metrics WHERE name='index_divisor' ORDER BY tick DESC LIMIT 1")
        if divisor is None:
            divisor = avg / 100.0 if avg else 1.0
            self.store.record_metric(tick, "index_divisor", divisor)
        return avg / divisor if divisor else None
