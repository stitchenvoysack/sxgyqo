# Spec 05: Opt-In Call Auction, Stockout Rationing & Supply-Chain Advisor

> **Status:** Implementation-Ready Specification (Phase 2)
> **Cross-Package Contract:** Frozen (`EXTERNAL_RESEARCH_SEMANTICS_VERSION = 30`, `SCHEMA_VERSION = 40` slot, final rolled-up `SCHEMA_VERSION = 41`, `hash-contract-v17.json`)
> **Primary Reference Repos:** `Doxa` (`c14198bca3e5a07955fc5fec168c53c1700f720e`), `ai-economist` (`a84d5f3fdcabb207d9fde7754d34906903b3e184`), `concordia` (`9ecd48c918c5c2f51fa7abe844c0df1735029be5`)
> **Companion Specs:** [README](./README.md) · [Spec 04 (Exploitability & Policy Baselines)](./04-exploitability-and-policy-baselines.md) · [Spec 07 (Replication Locks, Gates & Observatory UX)](./07-replication-locks-gates-and-observatory-ux.md)

---

## 1. Re-Audit Findings & Scope Decisions

Re-inspection of `Doxa/server/engine/market/`, `ai-economist/foundation/components/continuous_double_auction.py` & `firm_rbc.cu`, `concordia/contrib/components/game_master/{stock_flow_ledger,marketplace}.py`, and `agent-economy`'s `engine/{exchange,firms,production_network}.py` confirmed Package 05 with three important scope adjustments.

### 1.1 Confirmed / Adjusted / Added / Dropped vs. `deep_research_8_repos.md`

| Mechanism | Decision | Rationale & Verified Evidence |
|---|---|---|
| **Uniform-price batch call auction** (`Doxa` `server/engine/market/MarketEngine.py:370-454`) | **Confirmed (STP bug fixed)** | True volume-maximizing uniform-price auction (unlike `concordia/marketplace.py:366` discriminatory midpoint). Fix Doxa's bug where `best_vol`/`best_price` are computed *before* excluding self-trades (`MarketEngine.py:416-418`), and handle `NULL` market-order prices explicitly. Gated `engine_semantics_version >= 30`. |
| **Per-agent open order cap (`max_open_orders_per_agent_per_firm`)** (`ai-economist` `continuous_double_auction.py:66,154-164`) | **Added** | `engine/exchange.py:33,43,257-268` **already implements** `order_ttl_ticks` (default `1`). Only the anti-stuffing open-order cap is missing; enforce it in `engine/actions.py:_do_place_order` under `semantics >= 30`. |
| **MM inventory skew pricing formula** (`Doxa` `MarketEngine.py:463-491`) | **Adjusted (formula only; live MM entity deferred)** | `engine/exchange.py:159,186,224-231` assumes `agent_checking_id` and `holder_type='agent'`, and `position_history.py:57-58` filters `owner_type='agent'`. Live MM quoting MUST stay rejected (`market_maker.enabled: true` fails closed) until a follow-up adds explicit non-`agent` `holder_type` routing and `is_external=1` exclusion in `exchange.py` / `position_history.py`. |
| **Proportional largest-remainder stockout rationing** (`ai-economist` `firm_rbc.cu:666-706`) | **Adjusted (opt-in batch mode only)** | `engine/firms.py:353-417` (`buy_goods`) settles **sequentially** on first-come basis during `EXECUTION`. Do NOT silently rewrite sequential `buy_goods`. Apply exact integer largest-remainder apportionment strictly to opt-in batch/wholesale allocation and partial call-auction marginal tie-fills under `semantics >= 30`. |
| **Topological supply-chain advisor (`limiting_input`, `balance_chain()`)** (`concordia` `stock_flow_ledger.py:352-384,601-688`) | **Confirmed (Phase-A read-only win)** | Pure read-only helper on `engine/production_network.py` (zero DB migration, zero ledger mutation, zero replay impact). Surfaces exact bottleneck input and upstream batch requirements before `production` exits `mode="retain"` in `agents/decision_domains.py:42`. |
| **Order TTL / expiry (`order_duration`)** (`ai-economist` `continuous_double_auction.py:30-31,352-406`, `Doxa` `Order.py:57`) | **Dropped (already exists)** | `engine/exchange.py:33,43,257-268` already implements `order_ttl_ticks` and `expire_session(tick)`. |
| **`Link(capacity, latency)` / `Ship` transit queue** (`concordia` `stock_flow_ledger.py:92-109,450-526`) | **Deferred** | `supplier_orders` in `engine/production_network.py` fulfill instantaneously today; cross-region shipping with latency already lives in `engine/regions.py`. |
| **Discriminatory midpoint & unimplemented highest-bid stub** (`concordia` `marketplace.py:366,541-559`) | **Dropped** | Lacks collateral escrow, allows `qty == 0` (`L693`), and `_clear_highest_bid_auction` returns `(nan, [])`. |
| **Unbacked MM minting & float `_portfolios`** (`Doxa` `MarketEngine.py:495-499`, `SimulationEnvironment.py:195-202`) | **Dropped** | Violates double-entry `Ledger` conservation and contaminates Gini/HHI. |

### 1.2 Verified Reference-Repo Bugs & Pitfalls Guarded Against

| Reference Bug (Verified `file:line`) | Impact in Source Repo | Guard in Spec 05 |
|---|---|---|
| `Doxa` `MarketEngine.py:416-418` | `_call_auction_clear` computes `best_vol`/`best_price` *including* self-crossable orders, then skips `bid.agent_id == ask.agent_id` by incrementing `ai += 1` without re-checking price or volume — mis-prices clears and leaves executable volume unfilled. | Evaluate feasible crossable volume `vol(p)` with **self-trade-excluded matching** (greedy deterministic STP sweep or exact bipartite cap per candidate `p`) so `best_price` and `best_vol` reflect actual executable non-self-trade volume. |
| `Doxa` `MarketEngine.py:495-499` | Synthetic `__mm_{resource}` silently sets `port[currency] = bid_cost * 2` and `port[resource] = depth * 2` (mints cash and inventory out of thin air). | Config validation rejects `exchange.market_maker.enabled: true` until a dedicated funded `is_external=1` ledger account contract is implemented in a follow-up. |
| `Doxa` `DoxaEngine.py:826-829` + `MarketEngine.py:99-102` | Killing an agent deletes `_portfolios[id]` without cancelling open LOB orders; fills/refunds disappear into a detached `{}`. | `exchange.py` validates `buyer_acct is not None` and `seller_acct is not None` at match time and cancels dead/invalid orders deterministically (already guarded in `exchange.py:159-166`). |
| `ai-economist` `firm_rbc.cu:689-690,792` | Initializes `cs_budget_delta = 0.01` and `fm_budget_delta = 0.01` (consumer leaks `+0.01` every step; firm overwrites line 792). | Exact integer largest-remainder apportionment guarantees `sum(allocations) == min(stock, sum(demands))` with **zero** phantom cash/units. |
| `concordia` `marketplace.py:366,371,693` | No collateral check on submit, `qty == 0` accepted, float midpoint rounding. | Reject `qty <= 0`, validate integer `limit_price_cents > 0`, settle cash exclusively via `Ledger.transfer()` in integer cents. |
| `concordia` `stock_flow_ledger.py:352-384,637-688` | Uses `float` batches and `math.inf`. | Keep pure advisory planner strictly integer-safe (`Fraction` / `int` exact arithmetic for `balance_chain()`, integer floor division for `max_batches` and `limiting_input`, rejecting non-positive inputs and cycles cleanly). |

---

## 2. Exact `agent-economy` Integration Surface

| File | Existing Symbols / Lines | Planned Change |
|---|---|---|
| `engine/semantics.py` | `CURRENT_ENGINE_SEMANTICS_VERSION = 29` (line 27) | Gate new clearing/cap/rationing behavior behind shared `EXTERNAL_RESEARCH_SEMANTICS_VERSION = 30` (`is_external_research_semantics`). |
| `engine/schema.py` | `SCHEMA_VERSION = 35` (line 14), `orders` (lines 277-290), `trades` (lines 292-303) | Bump through migration chain to `SCHEMA_VERSION = 41` (Spec 05 owns slot `40`). Leave `orders` and `trades` schemas unchanged. |
| `engine/migrations/v040_call_auction_clears.py` | *New file* (registered in `engine/migrations/registry.py`) | Additive immutable table `call_auction_clears`. |
| `engine/wiring.py` | `Exchange(...)` instantiation lines `80-89` | Pass `clearing_mode`, `max_open_orders_per_agent_per_firm`, `call_auction_min_batch_orders`, and validated `market_maker` config (rejecting `enabled: true`). |
| `engine/exchange.py` | `Exchange.__init__` lines `29-43`, `place_order` lines `76-82`, `match_firm` lines `85-213`, `_settle_trade` lines `222-249`, `expire_session` lines `257-268` | Add `match_firm_call_auction(tick, firm_id)` dispatched by `clearing_mode == "call_auction"` when `semantics >= 30` (records `below_min_batch` and leaves orders resting until threshold or TTL expiry). Add pure helper `compute_mm_skew_quotes(...)` (unwired to live trading). |
| `engine/actions.py` | `_do_place_order` lines `1220-1260`, `_do_cancel_orders` lines `1262-1266` | Enforce `max_open_orders_per_agent_per_firm` when `semantics >= 30` and configured `> 0`. |
| `engine/rationing.py` | *New file* | Pure integer largest-remainder apportionment helper `allocate_largest_remainder(available_units, demands_by_id) -> dict[int, int]` + optional `clear_batch_goods(...)` wrapper for opt-in batch/wholesale allocation. |
| `engine/firms.py` | `buy_goods` lines `353-417` | Leave sequential `buy_goods` behavior **unchanged by default**; expose opt-in `buy_goods_batch(tick, firm_id, requests)` delegating to `engine/rationing.py` when `supply_rationing.mode == "proportional_largest_remainder"` and `semantics >= 30`. |
| `engine/production_network.py` | `ProductionNetwork` (`recipe` line `169`, `site_at` line `593`, `decision_context` lines `631-674`) | Add pure read-only `limiting_input(firm_id, tick)`, `max_batches(firm_id, tick)`, and `balance_chain(target_firm_id, target_units)` using `production_sites` + `production_recipe_inputs`; include bottleneck metadata in `decision_context()` without altering `eligible_actions` until `production` exits `mode="retain"`. |
| `world/loop.py` | `_phase_market` lines `1487-1493` | No signature change required — `match_firm(tick, firm_id)` dispatches internally based on `clearing_mode`. |
| `research/hashing.py` | `load_hash_contract` line `62`, `_contract_for_database` line `78`, `_compatible_extensions` lines `180-202`, `verify_hash_contract` lines `330-348`, `contract_row_filter` lines `449-460` | Register `hash-contract-v17.json` (`range(1, 18)`, selected when `semantics >= 30`); classify `call_auction_clears` as `authoritative_table` in `v17`; update `_compatible_extensions()` for `v16` and earlier to include all 12 new tables (incl. `call_auction_clears`) and the 3 additive columns (`memories.{parent_memory_ids_json, depth}`, `llm_calls.cached_in_tokens`); update `contract_row_filter("schema_migrations", ...)` to append `36..41` to existing exclusions. |

*Implementation-time doc update note:* Do not edit `docs/README.md` or `tests/test_documentation.py` during spec authoring; update them when `v040_call_auction_clears.py` lands.

---

## 3. Data Model & Additive Migration Spec

**Assigned migration slot:** `engine/migrations/v040_call_auction_clears.py` (`version = 40`, `NAME = "call_auction_clears"`, `SCHEMA_VERSION = 40`; final rolled-up `SCHEMA_VERSION = 41` after Spec 06).

Pure `CREATE TABLE` additive migration with immutable append-only triggers (matching `v032_production_network.py:108-114`):

```sql
CREATE TABLE call_auction_clears (
    id                      INTEGER PRIMARY KEY,
    tick                    INTEGER NOT NULL CHECK(tick >= 0),
    firm_id                 INTEGER NOT NULL REFERENCES firms(id),
    clearing_price_cents    INTEGER CHECK(clearing_price_cents IS NULL OR clearing_price_cents > 0),
    cleared_qty             INTEGER NOT NULL CHECK(cleared_qty >= 0),
    buy_depth_qty           INTEGER NOT NULL CHECK(buy_depth_qty >= 0),
    sell_depth_qty          INTEGER NOT NULL CHECK(sell_depth_qty >= 0),
    imbalance_qty           INTEGER NOT NULL CHECK(imbalance_qty >= 0),
    eligible_orders_count   INTEGER NOT NULL CHECK(eligible_orders_count >= 0),
    fill_count              INTEGER NOT NULL CHECK(fill_count >= 0),
    skipped_self_trades     INTEGER NOT NULL DEFAULT 0 CHECK(skipped_self_trades >= 0),
    status                  TEXT NOT NULL CHECK(status IN (
                                'cleared',
                                'no_cross',
                                'below_min_batch',
                                'halted_circuit_breaker',
                                'no_reference_price'
                            )),
    clearing_sha256         TEXT NOT NULL CHECK(length(clearing_sha256) = 64),
    created_event_id        INTEGER REFERENCES events(id),
    UNIQUE(tick, firm_id)
);
CREATE INDEX ix_call_auction_clears_firm_tick
    ON call_auction_clears(firm_id, tick DESC);

CREATE TRIGGER call_auction_clears_immutable BEFORE UPDATE ON call_auction_clears
BEGIN SELECT RAISE(ABORT, 'call_auction_clears is immutable'); END;
CREATE TRIGGER call_auction_clears_no_delete BEFORE DELETE ON call_auction_clears
BEGIN SELECT RAISE(ABORT, 'call_auction_clears is permanent'); END;
```

**Verification function (`verify(conn)`):** Asserts `call_auction_clears`, `ix_call_auction_clears_firm_tick`, and both immutability triggers exist.

**Backward Compatibility (Schema ≤ 35 DBs):**
- Existing `orders` and `trades` tables are untouched.
- Upgrading a historical Semantics 1–29 DB to schema 41 leaves `call_auction_clears` empty (0 rows) and preserves byte-identical replay under `hash-contract-v16.json`.
- Read-only queries against schema ≤ 35 DBs treat missing `call_auction_clears` as empty (`[]`).

---

## 4. Configuration & `engine_semantics_version` Gating Contract

### 4.1 Exact YAML Namespaces (Frozen Contract #11)

```yaml
exchange:
  circuit_breaker_drop: null               # existing key preserved
  order_ttl_ticks: 1                       # existing key preserved (>= 1)
  clearing_mode: "continuous"              # "continuous" | "call_auction"
  max_open_orders_per_agent_per_firm: 0    # int >= 0 (0 = unlimited, preserves legacy)
  call_auction_min_batch_orders: 2         # int >= 2 (minimum total open+partial orders to run auction)
  market_maker:
    enabled: false                         # MUST be false until follow-up adds non-agent holder_type
    skew_factor: 0.5                       # float in [0.0, 2.0] (pure formula helper only)
    spread_bps: 400                        # int in [1, 5000] (4% default spread)
    inv_limit: 200                         # int >= 1
    account_isolation_mode: "deferred_external_only"  # literal constant while enabled=false

supply_rationing:
  mode: "sequential"                       # "sequential" | "proportional_largest_remainder"
```

### 4.2 Validation Rules (Fail Closed)

- `exchange.clearing_mode`: must be `"continuous"` or `"call_auction"`.
- `exchange.max_open_orders_per_agent_per_firm`: `int` (reject `bool`), `>= 0`.
- `exchange.call_auction_min_batch_orders`: `int` (reject `bool`), `>= 2`.
- `exchange.market_maker.enabled`: **if `True`, raise `ValueError("live synthetic market_maker is deferred until non-agent holder_type and is_external=1 exclusion are implemented; keep market_maker.enabled=false")`**.
- `exchange.market_maker.spread_bps`: `int` in `[1, 5000]`; `skew_factor`: finite float in `[0.0, 2.0]`; `inv_limit`: `int >= 1`.
- `supply_rationing.mode`: must be `"sequential"` or `"proportional_largest_remainder"`.
- Setting `clearing_mode == "call_auction"`, `max_open_orders_per_agent_per_firm > 0`, or `supply_rationing.mode == "proportional_largest_remainder"` with `engine_semantics_version < 30` raises `UnsupportedEngineSemantics`.

### 4.3 Replay-Safety Guarantee (Semantics 1–29)

- Under `engine_semantics_version < 30`: `Exchange.match_firm()` executes continuous price-time matching exactly as in `engine/exchange.py:85-213`; `_do_place_order()` skips open-order caps; `call_auction_clears` stays empty; `buy_goods()` remains sequential.
- `limiting_input()`, `max_batches()`, and `balance_chain()` in `engine/production_network.py` are **pure read-only advisory functions** — zero ledger mutation, zero DB writes, safe to call on any Semantics 23+ run DB without affecting replay hashes.

---

## 5. Detailed Design, Interfaces & Algorithms

### 5.1 Uniform-Price Batch Call Auction (`engine/exchange.py`)

Fixes Doxa's self-trade-after-pricing bug (`MarketEngine.py:416-418`), explicitly handles `NULL` market-order prices, enforces deterministic tie-breaking, and settles strictly in integer cents via `Ledger.transfer()`.

```python
def match_firm_call_auction(self, tick: int, firm_id: int) -> list[Fill]:
    """Single-price volume-maximizing batch auction with pre-pricing STP."""
```

**Exact Algorithm:**
1. **Eligibility:** Reject unlisted firms (`status != "listed"`). Load all active orders (`status IN ('open','partial') AND qty_remaining > 0`) for `firm_id` ordered deterministically by `seq`.
2. **Pre-filter invalid orders** (estate securities check, missing account, currency mismatch with `firm_currency`): cancel invalid orders using existing helpers (`exchange.py:115-120,159-185`).
3. **Batch threshold:** If `len(active_buys) + len(active_sells) < self.call_auction_min_batch_orders`, log `call_auction_clears` row with `status="below_min_batch"`, `cleared_qty=0`, `clearing_price_cents=None`, and return `[]`.
4. **Candidate price grid:**
   - Collect all positive integer limit prices `limit_prices = sorted({int(o["limit_price_cents"]) for o in active_buys + active_sells if o["limit_price_cents"] is not None})`.
   - If `limit_prices` is empty (market orders only): try `prev_close = self.last_price(firm_id)`. If `prev_close is None` or `prev_close <= 0`, record `status="no_reference_price"` and return `[]`; else `candidate_prices = [int(prev_close)]`.
   - Else `candidate_prices = limit_prices` (ascending!).
5. **Pre-pricing STP simulation per candidate `p`:**
   - Effective buy eligibility: `(limit is None or limit >= p)`. Sort by `(-(limit if limit is not None else 10**15), seq)`.
   - Effective sell eligibility: `(limit is None or limit <= p)`. Sort by `((limit if limit is not None else 0), seq)`.
   - Cap each buy's executable qty by `min(qty_remaining, balance(buyer_acct) // p)` (using cumulative cash tracking per `buyer_acct` so an agent with multiple bids cannot double-spend cash in the same clear!) and each sell's executable qty by `min(qty_remaining, shares_held(firm_id, 'agent', seller_id))` (cumulative share tracking per `seller_id`).
   - Run two-pointer greedy non-self-trade matching (`buyer_id != seller_id and buyer_acct != seller_acct`) to compute **actual executable `exec_vol(p)`**, `skipped_stp(p)`, `demand(p)`, `supply(p)`, and `imbalance(p) = abs(demand(p) - supply(p))`.
   - *(Note: This eliminates Doxa's bug where self-crossable bids/asks inflate `best_vol` and distort `best_price`.)*
6. **Price selection (deterministic ascending scan):**
   - Pick `p` maximizing `exec_vol(p)`; break ties by minimizing `imbalance(p)`; break remaining ties by **lowest `p`** (guaranteed by ascending `candidate_prices` with strict `>` / `<`).
   - If `best_vol == 0`: record `status="no_cross"`, return `[]`.
7. **Deterministic allocation at uniform price `best_price`:**
   - If marginal price level has total demand > supply (or supply > demand) at `p == best_price`, allocate strictly via price-time FIFO (`seq` ascending) — or when `supply_rationing.mode == "proportional_largest_remainder"` allocate the **marginal** tie slice at `p == best_price` using `allocate_largest_remainder()` (§5.3) while filling strictly inframarginal orders 100%!
   - Settle each fill via existing `_settle(tick, firm_id, buy, sell, buyer_id, seller_id, qty, best_price)` (`exchange.py:215-249`). Every fill uses `best_price` (uniform price).
   - Check circuit breaker: if `self.circuit_breaker_drop and prev_close and best_price <= prev_close * (1.0 - self.circuit_breaker_drop)`, emit `circuit_breaker` event (`exchange.py:206-210`) and mark `status="halted_circuit_breaker"`. *(In a single-price call auction, halt prevents subsequent sessions/continuous restarts within the same tick.)*
8. **Record audit row:** Insert immutable `call_auction_clears` row with SHA-256 over canonical JSON summary (`tick`, `firm_id`, `clearing_price_cents`, `cleared_qty`, `imbalance_qty`, `skipped_self_trades`, `status`).

### 5.2 Anti-Stuffing Cap (`engine/actions.py:_do_place_order`)

When `engine_semantics_version >= 30` and `max_open_orders_per_agent_per_firm > 0`:
```python
open_count = int(self.store.scalar(
    "SELECT COUNT(*) FROM orders WHERE agent_id=? AND firm_id=? AND status IN ('open','partial')",
    (actor_id, firm_id), default=0))
if open_count >= self.e.exchange.max_open_orders_per_agent_per_firm:
    return {"ok": False, "reason": f"open order limit reached ({open_count}/{cap})"}
```

### 5.3 Pure MM Skew Pricing Formula (Unwired — Follow-Up Gated)

Preserved from `Doxa` `MarketEngine.py:463-491` as a pure integer-cent helper for research/testing only (NOT called in `World._phase_market` while `market_maker.enabled` is rejected):

```python
def compute_mm_skew_quotes(
    mid_price_cents: int,
    inventory: int,
    *,
    spread_bps: int = 400,
    inv_limit: int = 200,
    skew_factor: float = 0.5,
    min_price_cents: int = 1,
) -> tuple[int, int] | None:
    """Return (bid_cents, ask_cents) or None if spread collapses.

    inv_ratio = clamp(inventory / inv_limit, -1.0, 1.0)
    skew = inv_ratio * skew_factor * (spread_bps / 10_000.0)
    bid = max(min_price_cents, int(round(mid_price_cents * (1.0 - spread/2 - skew))))
    ask = int(round(mid_price_cents * (1.0 + spread/2 - skew)))
    Returns None if bid >= ask.
    """
```

**Deferred follow-up requirement before enabling live MM:** Add `holder_type='system'`/`'market_maker'` support in `engine/exchange.py:159,186,224-231`, fund the MM account explicitly from `SYS_EXTERNAL` with `is_external=1` (zero minting!), and verify exclusion in `engine/position_history.py:57-58` and `world/metrics.py`.

### 5.4 Exact Integer Largest-Remainder Stockout Rationing (`engine/rationing.py`)

Adapted from `ai-economist` `firm_rbc.cu:666-706` to exact integer arithmetic (zero float leakage, zero `+0.01` cash bug):

```python
def allocate_largest_remainder(
    available_units: int,
    demands_by_id: dict[int, int],
) -> dict[int, int]:
    """Allocate integer units proportionally with exact conservation.

    Guarantees:
      - Every allocation satisfies ``0 <= alloc[k] <= max(0, demands[k])``.
      - ``sum(alloc.values()) == min(max(0, available_units), sum(pos_demands))``.
      - Deterministic remainder tie-breaking: descending remainder numerator,
        then ascending integer ``id``.
    """
    stock = max(0, int(available_units))
    clean = {int(k): int(v) for k, v in demands_by_id.items() if int(v) > 0}
    total_demand = sum(clean.values())
    if stock == 0 or total_demand == 0:
        return {int(k): 0 for k in demands_by_id}
    if stock >= total_demand:
        return {int(k): max(0, int(v)) for k, v in demands_by_id.items()}

    quotients: dict[int, int] = {}
    remainders: list[tuple[int, int]] = []
    for k, d in sorted(clean.items()):
        num = d * stock
        q, rem = divmod(num, total_demand)
        quotients[k] = q
        remainders.append((rem, k))

    leftover = stock - sum(quotients.values())
    # Largest remainder first; ascending id on exact tie (fully deterministic).
    remainders.sort(key=lambda item: (-item[0], item[1]))
    for _, k in remainders[:leftover]:
        quotients[k] += 1
    return {int(k): quotients.get(int(k), 0) for k in demands_by_id}
```

**Opt-in batch retail helper (`engine/firms.py:buy_goods_batch`):**
- Only runs when `supply_rationing.mode == "proportional_largest_remainder"` and `engine_semantics_version >= 30`.
- Filters out unaffordable requests (capped at `balance // unit_price_cents`) and cross-currency requests before calling `allocate_largest_remainder(stock, capped_demands)`.
- Settles every allocated unit through `Ledger.transfer(..., kind="goods_purchase")` inside a single savepoint; emits `goods_sale` events and `network.retail_receipt(...)` identically to `buy_goods`.

### 5.5 Read-Only Supply-Chain Bottleneck Advisor (`engine/production_network.py`)

Adapted from `concordia` `stock_flow_ledger.py:352-384,601-688`, using exact integer / `Fraction` arithmetic (zero floats, zero DB mutation):

```python
@dataclass(frozen=True)
class BottleneckReport:
    firm_id: int
    max_batches: int | None          # remaining finite units or min input batches; None only if unconstrained
    limiting_input: str | None       # product_key, "resource_reserve", "capital_capacity", or None
    input_batches_available: dict[str, int]

@dataclass(frozen=True)
class ChainPlan:
    target_firm_id: int
    target_units: int
    required_units_by_firm: dict[int, int]     # firm_id -> exact units needed (ceil if fractional ratio)
    external_raw_inputs: dict[str, int]        # product_key -> raw units drawn from finite reserves
    topological_order: tuple[int, ...]         # consumers before producers (deterministic ascending id tie-break)
```

- `max_batches(firm_id, tick)`:
  - For recipe site: for each `(input_key, units_per_output)` in sorted `self.recipe(firm_id).items()`, compute `available_stock[input_key] // units_per_output`. Take minimum across inputs (and remaining capital capacity if `capital_product_key` is set).
  - For raw-resource site: `max(0, resource_units - produced_to_date)`.
- `limiting_input(firm_id, tick)`: returns the first `product_key` (sorted deterministically) attaining the minimum `batches_available`, or `"resource_reserve"` / `"capital_capacity"` when tighter, or `None` if unconstrained.
- `balance_chain(target_firm_id, target_units)`:
  - Rejects `target_units < 0`, unknown `firm_id`, or cyclic supplier dependencies (`ProductionError("circular production chain through ...")` using 3-color DFS: `0=unvisited, 1=visiting, 2=done`).
  - Resolves each input to its unique/lowest-`firm_id` local supplier in the same `(region_id, currency_code)` matching `production_network.py:131-135`.
  - Traverses reverse topological order accumulating exact `demand[product_key]`; for integer output quantities uses `Fraction` during propagation and exact `math.ceil` for integer unit recommendations (never silently truncating below required input!).
- Surfaced inside `ProductionNetwork.decision_context()` (`production_network.py:631-674`) under `"bottleneck"` key per site (strictly additive read-only field).

### 5.6 Error & Rejection Paths

| Error Condition | Behavior |
|---|---|
| `market_maker.enabled: true` | Raises `ValueError` at config load / `Exchange.__init__`. |
| `clearing_mode="call_auction"` or `supply_rationing.mode="proportional_largest_remainder"` with `semantics < 30` | Raises `UnsupportedEngineSemantics`. |
| Open orders `>= max_open_orders_per_agent_per_firm` | `_do_place_order` returns `{"ok": False, "reason": "open order limit reached ..."}`. |
| Market-order-only call auction with no `last_price` | Records `status="no_reference_price"`, returns `[]`, leaves orders resting until TTL. |
| Circular recipe graph in `balance_chain()` | Raises `ProductionError("circular production chain through ...")`. |
| `qty <= 0` or negative demand in `allocate_largest_remainder` | Ignored/clamped to `0` (in `buy_goods_batch` rejected upstream with `{"ok": False, "reason": "qty must be positive"}`). |

---

## 6. Replay, Reconciliation, Provenance & Projection Hooks

- **`ReplayCallJournal` (`llm/replay_attestation.py:11`):** Pure deterministic engine mechanics; zero LLM calls. Under `semantics >= 30`, call-auction price discovery, STP exclusion, largest-remainder tie-breaks, and `call_auction_clears` hashes reproduce bit-identically across replay.
- **`Ledger.reconcile()` (`engine/ledger.py:824-872`):** Every call-auction fill settles via existing `_settle_trade` -> `Ledger.transfer(..., kind="equity_trade")`; every batch retail fill settles via `Ledger.transfer(..., kind="goods_purchase")`. Zero float balances, zero unbacked minting.
- **`CausalLinkService` (`causal/links.py:61`):** Emit `call_auction_cleared` event referencing `call_auction_clears.id` and `firm_id` so `CausalLinkService` and Observatory `CausalGraph.tsx` (Spec 07) can trace `order_placed -> call_auction_clears -> trade -> ledger_transaction`.
- **Hash Contract (`research/hash-contract-v17.json`):** `call_auction_clears` is an **`authoritative_table`**. `hash-contract-v16.json` remains frozen; `research/hashing.py` MUST update:
  1. `load_hash_contract` (`line 62`): allow `hash-contract-v17` (`range(1, 18)`), and `_contract_for_database` (`line 78`): select `v17` for `semantics >= 30`.
  2. `_compatible_extensions(contract)` (`lines 180-202`): add `call_auction_clears` (alongside the other 11 new tables from Specs 01–04, 06) to `extension_tables`, and add `{"memories": {"parent_memory_ids_json", "depth"}, "llm_calls": {"cached_in_tokens"}}` to `extension_columns` for `v16` and older contracts so `verify_hash_contract()` (`lines 338-348`) does not fail closed on migrated schema v41 DBs.
  3. `contract_row_filter("schema_migrations", contract)` (`lines 449-460`): append `36..41` to existing exclusions (`v16`: `NOT IN (36..41)`, `v14`: `NOT IN (34..41)`, `v13`: `NOT IN (33..41)`, older: `NOT IN (32..41)`).
  4. `verify_hash_contract` (`lines 330-337`): include `"hash-contract-v17"` in the housing and living-civilization contract ID guards (alongside `v14`/`v16`).
- **API / UI Projections:** Read-only endpoint/projection helpers can expose `call_auction_clears` clearing-price/imbalance series and `ProductionNetwork.limiting_input()` bottleneck badges without modifying run DBs.

---

## 7. Verification & Test Matrix

| Test File | Case | Assertion |
|---|---|---|
| `tests/test_call_auction.py` *(new)* | Uniform clearing price & volume max | Single uniform `price_cents` maximizes `cleared_qty`; ties in `(vol, imbalance)` break to lowest `price_cents`. |
| `tests/test_call_auction.py` | Pre-pricing STP bug guard | Agent placing crossing bid+ask cannot inflate `cleared_qty` or shift `clearing_price_cents` (guards `Doxa/MarketEngine.py:416-418`). |
| `tests/test_call_auction.py` | Market orders (`limit_price_cents IS NULL`) | Handled cleanly against priced counterparties and `last_price`; market-only book with no `last_price` logs `status="no_reference_price"`. |
| `tests/test_call_auction.py` | Batch threshold & circuit breaker | `< call_auction_min_batch_orders` logs `status="below_min_batch"`; drop past `circuit_breaker_drop` emits `circuit_breaker` event and logs `halted_circuit_breaker`. |
| `tests/test_call_auction.py` | Double-spend / share exhaustion across multiple orders | Multiple bids from one buyer never overdraw `balance(buyer_acct)`; cumulative cash & share tracking enforced. |
| `tests/test_call_auction.py` | Open-order anti-stuffing cap | `(cap + 1)`-th order rejected in `_do_place_order`; succeeds after cancel/expire. |
| `tests/test_call_auction.py` | Deferred MM fail-closed guard | `market_maker.enabled: true` raises `ValueError`; `compute_mm_skew_quotes` unit tests verify skew direction and degenerate-spread `None`. |
| `tests/test_call_auction.py` | Semantics `< 30` rejection & immutability | `clearing_mode="call_auction"` raises under `semantics=29`; UPDATE/DELETE on `call_auction_clears` blocked by triggers; `Ledger.reconcile()[0] is True`. |
| `tests/test_rationing_and_supply_advisor.py` *(new)* | Largest-remainder conservation | Prime stock & demands satisfy `sum(alloc) == min(stock, sum(demands))` and `0 <= alloc[k] <= demand[k]`; ties break by ascending `id` (zero phantom `+0.01`). |
| `tests/test_rationing_and_supply_advisor.py` | `buy_goods_batch` integration | Unaffordable/cross-currency requests excluded; ledger & firm inventory reconcile exactly; sequential `buy_goods` unchanged when `mode="sequential"`. |
| `tests/test_rationing_and_supply_advisor.py` | `limiting_input` & `max_batches` | Returns exact bottleneck `product_key`, `"resource_reserve"`, or `"capital_capacity"`; zero DB mutation. |
| `tests/test_rationing_and_supply_advisor.py` | `balance_chain()` DAG & cycle rejection | Diamond/shared-input DAG sums demand once (no double count); cycle raises `ProductionError`. |
| `tests/test_recorded_replay_golden.py` *(existing)* | Semantics 1–29 replay parity | Historical runs replay byte-identically on migrated schema v41 DBs (`hash-contract-v16.json`). |
| `tests/test_migrations.py` *(existing/extend)* | `v040_call_auction_clears` | Fresh & upgraded schema ≤ 35 DBs pass `verify(conn)` and trigger immutability tests. |
| `tests/test_documentation.py` *(existing, impl-time)* | Handbook parity | Passes after implementation updates `docs/README.md` for `v040`. |
