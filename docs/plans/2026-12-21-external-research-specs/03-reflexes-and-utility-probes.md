# Spec 03 — Declarative `ReflexSpec` Standing Orders, Quantized Utility Probes & Interrupt Wake Masks

- **Status:** Draft Specification (Phase 2 — implementation-ready)
- **Migration Slot:** `engine/migrations/v038_reflexes_and_interrupt_masks.py` (`SCHEMA_VERSION = 38`, final combined target `41`)
- **Semantics Gate:** `EXTERNAL_RESEARCH_SEMANTICS_VERSION = 30` (`engine_semantics_version >= 30`)
- **Hash Contract Impact:** `research/hash-contract-v17.json` (`agent_reflex_rules`, `agent_reflex_state`, `agent_interrupt_subscriptions` authoritative)
- **Primary Reference Repos:** `concordia` (`9ecd48c`), `Doxa` (`c14198b`), `agentsociety` v2 (`e6396ad`)
- **Phased Rollout:** **Phase B** (after Spec 01 & Spec 02 foundations; may read Spec 06 `social_trust_edges` with lazy `neutral_bps=5000` fallback when absent).

---

## 1. Re-Audit Findings & Scope Decisions

Direct inspection of `engine/life_plan.py`, `agents/decision_candidates.py`, `agents/domain_options.py`, `agents/scheduler.py`, `concordia`, `Doxa`, and `agentsociety` v2 confirmed what already exists and prevented duplicating overlapping features.

### Confirmed, Adjusted, Added, and Dropped vs. `deep_research_8_repos.md`

| Item | Status | Evidence & Rationale |
|---|---|---|
| Declarative `ReflexSpec` standing orders | **Confirmed & Adjusted** | `engine/life_plan.py:16-383` (`v035_living_institutions.py:15-27`) already has 11 columns, 6 `is_salient_wake()` triggers (`:177-208`), and 5 habit compilers (`:210-383`). Rather than overloading `agent_life_plans.plan_json`, store validated rules and operator state in dedicated additive tables `agent_reflex_rules` and `agent_reflex_state` (`v038`). |
| Allowlisted stateful operators (`concordia`) | **Confirmed** | Adapted from `concordia/contrib/pubsub/reflexes.py:66-260`: `json_field`, `threshold`, `deadband`, `moving_average`, `change`, `scale`, `every` + `cooldown` + `last_value` tracking even while suppressed. Zero `eval()`, zero `reactivex` runtime dependency (pure Python evaluator). |
| Quantized CRRA/CARA utility delta & liquidity advisory (`Doxa`) | **Confirmed & Hardened** | `agents/decision_candidates.py:130-213` and `agents/domain_options.py:12-120` already compute exact integer `spending_limit_cents`, `reserve_floor_cents`, `remaining_cash_cents`, and per-currency availability. Add read-only advisory fields (`utility_delta_milli`, `risk_label`, `liquidity_advisory`) adapted from `Doxa/server/engine/agents/AgentEconomics.py:24-166` (used at `DoxaAgent.py:281-291`), gated `>= 30` because they change `evaluation_json` and `menu_hash`. |
| Selective `{tags, mask, timer}` interrupt wake masks (`concordia`) | **Added (Opt-In)** | Adapted from `concordia/prefabs/game_master/interrupt_driven.py:61-89` into `agents/scheduler.py:32-120` via additive `agent_interrupt_subscriptions`. Reduces unnecessary citizen wakes under `engine_semantics_version >= 30`. |
| `agentsociety` v2 `idle_skip_enabled` | **Dropped (Redundant)** | `agentsociety/packages/agentsociety2/agentsociety2/agent/person.py:147,541-619` skips LLM reasoning during deterministic sleep segments. `LifePlanService.is_salient_wake()` (`engine/life_plan.py:177-208`) already routes non-salient turns to `routine_habit` without an LLM call. |

### Reference-Repo Bugs & Pitfalls Guarded Against

1. **Doxa `-1e9` utility cliff (`AgentEconomics.py:74-75`):** returns `-1e9` when `wealth <= 1e-9`, distorting trade comparisons near zero cash. Spec 03 clamps `wealth_cents >= 1` for CRRA/log evaluation (returning an explicit `bankrupt_floor` marker rather than injecting `-1e9` float spikes) and quantizes utility deltas deterministically to integer milli-utils.
2. **Doxa float portfolios & unused `price_expectation_window` (`AgentEconomics.py:32,48-65`):** Spec 03 reads integer-cent ledger balances directly (never mutates floats or balances) and drops dead EWA fields.
3. **Doxa raw `eval()` (`SimulationEnvironment.py:137`):** Reflex pipelines use ONLY the 7-operator static allowlist; no expressions, format-string attribute access, or arbitrary code execution.
4. **Concordia `Reflexes` cooldown `last_value` trap:** keep updating stateful operator windows (`moving_average`, `change`, `every`) and `last_value` even while suppressed by `cooldown` so hysteresis does not fire stale signals when cooldown expires.
5. **Concordia `interrupt_driven` missing timer deadlock:** every subscription must enforce a bounded positive `timer_tick` (never `NULL` / infinite sleep) so agents cannot permanently vanish from scheduling.

---

## 2. Exact `agent-economy` Integration Surface

| File | Symbol / Lines | Role in Spec 03 |
|---|---|---|
| `engine/schema.py` | `SCHEMA_VERSION` (`:14`), `agent_life_plans` (`v035_living_institutions.py:15-27`) | Bump to `38` (`41` combined); leave `agent_life_plans` untouched. |
| `engine/migrations/registry.py` | `_MIGRATIONS` (`:65-127`) | Register `v038_reflexes_and_interrupt_masks`. |
| `engine/life_plan.py` | `LifePlanService` (`:44-383`), `is_salient_wake` (`:177-208`), `compile_habit_actions` (`:210-383`) | Evaluate enabled `agent_reflex_rules` over actor-visible metrics during wake checks & habit compilation (semantics `>= 30`). |
| `agents/decision_candidates.py` | `DecisionMenu` (`:19-48`), `compile_candidates` (`:105-225`) | Optionally annotate candidate `facts` with `utility_delta_milli`, `risk_label`, `liquidity_advisory` when `cognition.utility_probes.enabled` and `semantics >= 30`. |
| `agents/domain_options.py` | `options_for` (`:12-120`) | Pass integer-cent wealth & cost inputs to shared pure utility-probe helper (`agents/utility_probes.py` or inline module). |
| `agents/domain_candidates.py` | `compile_domain_candidates` (`:30-120`) | Include optional `utility_probe` advisory block in v4 `projection` when enabled and `semantics >= 30`. |
| `agents/scheduler.py` | `Scheduler.scheduled_agents` (`:32-108`), `_wake_state` (`:110-120`) | Honor opt-in `agent_interrupt_subscriptions` (`{tags, mask, timer}`) when `behavior.interrupt_masks.enabled` and `semantics >= 30`. |
| `communications/policy.py` | `AccessBasis` (`:9`) | Restrict `reflex_rules` input topics strictly to actor-visible signals (own cash/health/employment, own beliefs, public market quotes, authorized inbox/commons, optional `social_trust_edges` where `source_agent_id = actor_id`). |
| `research/hashing.py` | `load_hash_contract` (`:59-101`), `_compatible_extensions` (`:180-202`), `verify_hash_contract` (`:258,297,330,334,338-348`), `contract_row_filter` (`:449-460`) | Register `agent_reflex_rules`, `agent_reflex_state`, `agent_interrupt_subscriptions` in `_compatible_extensions` `extension_tables` for `v16` and earlier; append `36..41` to `schema_migrations` exclusions in `contract_row_filter`; add all 3 tables to `hash-contract-v17.json` `authoritative_tables`. |

> **Implementation-time docs task:** update `docs/README.md` / `tests/test_documentation.py` when `v038` lands.

---

## 3. Data Model & Additive Migration Spec

**File:** `engine/migrations/v038_reflexes_and_interrupt_masks.py`
**Assigned Version:** `38` (`NAME = "reflexes_and_interrupt_masks"`)
**Execution Mode:** Standard SQL DDL + `verify(conn)` (no `ALTER TABLE` needed).

```sql
CREATE TABLE IF NOT EXISTS agent_reflex_rules (
    id                INTEGER PRIMARY KEY,
    agent_id          INTEGER NOT NULL REFERENCES agents(id),
    name              TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 64),
    input_topic       TEXT NOT NULL CHECK(length(input_topic) BETWEEN 1 AND 64),
    pipeline_json     TEXT NOT NULL,
    emit_kind         TEXT NOT NULL CHECK(emit_kind IN ('escalate_wake', 'action_template')),
    emit_json         TEXT NOT NULL,
    cooldown_ticks    INTEGER NOT NULL DEFAULT 0 CHECK(cooldown_ticks BETWEEN 0 AND 365),
    enabled           INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
    created_tick      INTEGER NOT NULL CHECK(created_tick >= 0),
    updated_tick      INTEGER NOT NULL CHECK(updated_tick >= 0),
    UNIQUE (agent_id, name)
);
CREATE INDEX IF NOT EXISTS ix_reflex_rules_agent_enabled
    ON agent_reflex_rules(agent_id, enabled, id);

CREATE TABLE IF NOT EXISTS agent_reflex_state (
    rule_id           INTEGER PRIMARY KEY REFERENCES agent_reflex_rules(id),
    operator_state_json TEXT NOT NULL DEFAULT '[]',
    last_value_num    REAL,
    last_fired_tick   INTEGER CHECK(last_fired_tick IS NULL OR last_fired_tick >= 0),
    fire_count        INTEGER NOT NULL DEFAULT 0 CHECK(fire_count >= 0),
    updated_tick      INTEGER NOT NULL CHECK(updated_tick >= 0)
);

CREATE TABLE IF NOT EXISTS agent_interrupt_subscriptions (
    agent_id             INTEGER PRIMARY KEY REFERENCES agents(id),
    mask_prefixes_json   TEXT NOT NULL DEFAULT '[""]',
    tags_json            TEXT NOT NULL DEFAULT '[]',
    timer_tick           INTEGER NOT NULL CHECK(timer_tick >= 0),
    timer_reason         TEXT NOT NULL DEFAULT 'periodic_check' CHECK(length(timer_reason) <= 120),
    buffered_events_json TEXT NOT NULL DEFAULT '[]',
    updated_tick         INTEGER NOT NULL CHECK(updated_tick >= 0)
);
CREATE INDEX IF NOT EXISTS ix_interrupt_subs_timer
    ON agent_interrupt_subscriptions(timer_tick, agent_id);
```

### Backward Compatibility (Schema `<= 35` DBs)
- None of the 3 tables exist on schema `<= 35/37` DBs. Readers check `sqlite_master` before querying; missing tables yield zero rules / no custom interrupt masks (exact existing behavior).
- `agent_life_plans` (`v035_living_institutions.py:15-27`) is completely unchanged.

---

## 4. Configuration & `engine_semantics_version` Gating Contract

Three disjoint YAML namespaces (matching the frozen Cross-Package Contract):

```yaml
reflexes:
  enabled: false                    # Active only when semantics >= 30
  max_rules_per_agent: 8            # int, [1, 32]
  max_history_len: 16               # int, [1, 64] (caps moving_average window n)
  default_cooldown_ticks: 3         # int, [0, 365]

cognition:
  utility_probes:
    enabled: false                  # Active only when semantics >= 30
    default_model: "crra"           # "linear" | "crra" | "cara"
    default_eta: 1.5                # float in [0.0, 10.0] (CRRA gamma)
    default_rho: 0.0001             # float in [1e-7, 1.0] (CARA alpha per cent -> scale safely)
    reserve_buffer_months: 3        # int, [0, 24]

behavior:
  interrupt_masks:
    enabled: false                  # Active only when semantics >= 30
    max_subscriptions_per_agent: 16 # int, [1, 64] (max prefixes in mask_prefixes_json)
    max_buffered_events: 16         # int, [1, 64] (FIFO cap on buffered_events_json)
```

### Validation Bounds & Fail-Closed Rules
- `reflexes.max_rules_per_agent`: strict `int` `[1, 32]`; reject exceeding rules with `ValueError`.
- `reflexes.max_history_len`: strict `int` `[1, 64]`; `moving_average` parameter `n` must satisfy `1 <= n <= max_history_len`.
- `cognition.utility_probes.default_model`: must be in `{"linear", "crra", "cara"}`.
- `default_eta`, `default_rho`: finite floats in bounds (`math.isfinite`). Note: `default_rho` is scaled per dollar (`cents / 100.0`) inside `exp(-alpha * dollars)` to prevent IEEE-754 underflow on large cent balances!
- `behavior.interrupt_masks.max_subscriptions_per_agent` & `max_buffered_events`: strict `int` `[1, 64]`.

### Replay-Safety Guarantee (`engine_semantics_version <= 29`)
- All three subsystems (`reflexes`, `cognition.utility_probes`, `behavior.interrupt_masks`) are gated behind `is_external_research_semantics(config_or_version)` (`engine_semantics_version >= 30`).
- Under Semantics `<= 29`: zero reflex evaluation, zero utility-probe fields appended to `DecisionMenu` (`menu_hash` and `evaluation_json` stay byte-identical), and exact existing `Scheduler.scheduled_agents()` behavior.

---

## 5. Detailed Design, Interfaces & Algorithms

### 5.1 Declarative `ReflexSpec` Evaluator (Zero `eval()`)

**Allowlisted Input Topics (`AccessBasis` deny-by-default):**
- `self.cash` (`{"checking_cents": int, "savings_cents": int, "currency_code": str}`)
- `self.health` (`{"health": str, "sick": int}`)
- `self.employment` (`{"employed": int, "wage_cents": int}`)
- `self.beliefs` (dict of actor's own `beliefs` keys, e.g., `trust:bank:2`, `sentiment`, `inflation_expectation`)
- `self.social_trust` (outbound edges from `social_trust_edges` where `source_agent_id = actor_id`, falling back to `5000` neutral bps when Spec 06 table is absent or unseeded)
- `market.quotes` (public last prices for listed firms in actor's currency)

Any topic outside this allowlist is rejected at `ReflexSpec.from_dict()` with `ValueError("unauthorized reflex input_topic")`.

**Allowlisted Pipeline Operators (7 max, matching `concordia/contrib/pubsub/reflexes.py:195-218`):**

| Op | Required / Optional Params | State persisted in `operator_state_json` |
|---|---|---|
| `json_field` | `path: str` (dotted identifier path, no `__` / leading `_`, depth ≤ 6) | `None` |
| `threshold` | `above?: float`, `below?: float` (at least one finite) | `None` |
| `deadband` | `threshold: float >= 0` | `{"last_emitted": float}` |
| `moving_average` | `n: int` (`1 <= n <= max_history_len`) | `{"window": list[float]}` |
| `change` | *(none)* | `{"prev": float}` |
| `scale` | `factor: float` (finite) | `None` |
| `every` | `n: int >= 1` | `{"count": int}` |

**Evaluation Semantics:**
```python
@dataclass(frozen=True)
class ReflexSpec:
    name: str
    input_topic: str
    pipeline: tuple[dict[str, Any], ...]
    emit_kind: str  # "escalate_wake" | "action_template"
    emit_payload: dict[str, Any]
    cooldown_ticks: int = 0

def evaluate_reflex(
    spec: ReflexSpec,
    state: dict[str, Any],
    payload: dict[str, Any],
    tick: int,
) -> tuple[bool, float | None, dict[str, Any]]:
    """Run allowlisted pipeline; return (fired, last_value, next_state).

    Stateful operator windows and last_value ALWAYS advance even during cooldown.
    Only emission is suppressed when tick - last_fired_tick < cooldown_ticks.
    """
    value: Any = payload
    op_states = list(state.get("operator_state", [None] * len(spec.pipeline)))
    passed = True
    last_num: float | None = state.get("last_value_num")
    for idx, stage in enumerate(spec.pipeline):
        value, passed, op_states[idx] = _step_operator(stage, value, op_states[idx])
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)):
            last_num = float(value)
        if not passed:
            break
    last_fired = state.get("last_fired_tick")
    in_cooldown = (
        last_fired is not None
        and spec.cooldown_ticks > 0
        and (tick - int(last_fired)) < spec.cooldown_ticks
    )
    fired = passed and not in_cooldown
    next_state = {
        "operator_state": op_states,
        "last_value_num": last_num,
        "last_fired_tick": tick if fired else last_fired,
        "fire_count": int(state.get("fire_count", 0)) + (1 if fired else 0),
    }
    return fired, last_num, next_state
```

- **`emit_kind = "escalate_wake"`:** returns `(True, f"reflex:{spec.name}")` from `LifePlanService.is_salient_wake()`, routing the agent to strategic LLM cognition.
- **`emit_kind = "action_template"`:** `emit_payload` must pass `ACTION_DOMAIN` validation and static integer bounds (no string interpolation or `eval()`); action executes through standard `engine/actions.py` + integer-cent `Ledger` validation (failing cleanly if unaffordable).

### 5.2 Quantized Dry-Run Utility Probes (`Doxa` Adapted)

Pure function operating on integer cents (read-only advisory — zero ledger mutation):

```python
def compute_utility_dollars(
    wealth_cents: int,
    *,
    model: str = "crra",
    eta: float = 1.5,
    rho: float = 0.0001,
) -> float:
    """Compute scalar utility over positive integer-cent wealth (dollars scale)."""
    w = max(1, int(wealth_cents)) / 100.0  # Guards Doxa's -1e9 cliff at wealth <= 1e-9
    if model == "linear":
        return w
    if model == "crra":
        if abs(eta - 1.0) < 1e-6:
            return math.log(w)
        return (w ** (1.0 - eta)) / (1.0 - eta)
    if model == "cara":
        exponent = max(-700.0, min(700.0, -rho * w))  # Overflow-safe
        return -math.exp(exponent) / max(1e-9, rho)
    raise ValueError(f"unsupported utility model: {model}")

def evaluate_candidate_utility_delta_milli(
    wealth_cents: int,
    delta_cents: int,
    *,
    model: str = "crra",
    eta: float = 1.5,
    rho: float = 0.0001,
) -> dict[str, Any]:
    """Return quantized integer milli-util delta and liquidity status (no float drift in JSON)."""
    post_cents = int(wealth_cents) + int(delta_cents)
    u0 = compute_utility_dollars(wealth_cents, model=model, eta=eta, rho=rho)
    u1 = compute_utility_dollars(post_cents, model=model, eta=eta, rho=rho)
    raw_delta = u1 - u0
    delta_milli = int(round(raw_delta * 1000.0)) if math.isfinite(raw_delta) else 0
    return {
        "utility_model": model,
        "utility_delta_milli": delta_milli,
        "post_wealth_below_floor": post_cents <= 0,
        "risk_label": "CONSERVATIVE" if eta >= 2.0 else ("MODERATE" if eta >= 1.0 else "AGGRESSIVE"),
    }
```

- Liquidity advisory compares `remaining_cash_cents` against `reserve_floor_cents` (already computed in `agents/decision_candidates.py:212`) and optional `reserve_buffer_months * monthly_spend_estimate_cents`.
- Appended to each candidate's `facts` only when `cognition.utility_probes.enabled` and `engine_semantics_version >= 30`.

### 5.3 Selective `{tags, mask, timer}` Interrupt Wake Masks

- Event tags follow dot-delimited prefixes (e.g., `bank.stress`, `market.fill`, `labor.offer`, `legal.notice`, `commons.reply`).
- Matching rule (from `concordia/prefabs/game_master/interrupt_driven.py:68-71`):
  - `[""]` matches every tag.
  - `[]` suppresses all non-timer tags until `timer_tick`.
  - `["bank.", "labor."]` matches any event tag starting with any listed prefix.
- Mandatory timer rule: `timer_tick >= current_tick + 1` (bounded maximum horizon `current_tick + 365`).
- Non-matching events observed while masked are appended to `buffered_events_json` (FIFO capped at `max_buffered_events`) and delivered on the agent's next wake; polling clears/rotates the timer and buffer atomically.
- **Safety overrides:** `health_shock`, `active_court_matter`, and `civic_required_action` (`engine/life_plan.py:190-203`, `agents/scheduler.py:78-92`) **always bypass** an empty interrupt mask.

---

## 6. Replay, Reconciliation, Provenance & Projection Hooks

- **`ReplayCallJournal`:** Reflexes and utility probes make **zero** LLM calls. Escalated wakes (`emit_kind="escalate_wake"`) record normal decision calls under `llm_calls` and replay identically because `agent_reflex_rules`/`agent_reflex_state` are authoritative deterministic tables.
- **`Ledger.reconcile()`:** Utility probes are strictly read-only. Reflex `action_template` emissions route through standard `engine/actions.py` + `Ledger.post()` (integer cents, double-entry); `Ledger.reconcile()` verifies zero imbalance.
- **`CausalLinkService`:** When a reflex fires (`fired=True`), emit an event `reflex_fired` (`subject_type="agent"`, `subject_id=agent_id`, payload `{"rule_id", "rule_name", "emit_kind", "last_value_num"}`) so causal traces link reflex triggers to subsequent actions/wakes.
- **Hash Contract:**
  - `agent_reflex_rules`, `agent_reflex_state`, and `agent_interrupt_subscriptions` are all `authoritative_tables` in `research/hash-contract-v17.json`.
  - `research/hashing.py`:
    - `_compatible_extensions(contract)` (`:180-202`): for `hash-contract-v16` and earlier, add all 3 tables to `extension_tables` so migrated v41 DBs pass `verify_hash_contract()` (`:338-348`).
    - `contract_row_filter("schema_migrations", contract)` (`:449-460`): append `36..41` to existing exclusions (`v16`: `NOT IN (36,37,38,39,40,41)`, `v14`: `NOT IN (34..41)`, `v13`: `NOT IN (33..41)`, older: `NOT IN (32..41)`).
    - `load_hash_contract` (`:62`, `range(1, 18)`), `_contract_for_database` (`:78`), and `verify_hash_contract` (`:258,297,330,334`): add `hash-contract-v17`.
- **API / UI Projections:** Read-only citizen inspector views may surface active `reflex_rules` (name, topic, cooldown, `fire_count`, `last_fired_tick`) and `interrupt_subscription` (`mask`, `timer_tick`, `timer_reason`).

---

## 7. Verification & Test Matrix

| Test File | Case | Expected Outcome |
|---|---|---|
| `tests/test_reflexes_and_utility_v038.py` | **Migration upgrade (`<=37 → 38`)** | Creates 3 tables + 2 indexes; `verify(conn)` passes; idempotent re-run. |
| `tests/test_reflexes_and_utility_v038.py` | **Schema `<=35` read-only compatibility** | Unmigrated v35 DB executes scheduling, `LifePlanService`, and `DecisionMenu` with zero errors/writes. |
| `tests/test_reflexes_and_utility_v038.py` | **All 7 allowlisted operators** | Deterministic output verified for `json_field`, `threshold`, `deadband`, `moving_average`, `change`, `scale`, `every`. |
| `tests/test_reflexes_and_utility_v038.py` | **Cooldown keeps advancing state** | `moving_average` window and `last_value_num` update during suppressed cooldown ticks; fires accurately once cooldown expires. |
| `tests/test_reflexes_and_utility_v038.py` | **Security & `AccessBasis` rejections** | Rejects unknown operator, `eval`-like path `__class__`, unauthorized topic (e.g., another agent's `checking_cents`), exceeding `max_rules_per_agent`, `n > max_history_len`. |
| `tests/test_reflexes_and_utility_v038.py` | **CRRA / CARA / Linear utility probes** | Handles `eta == 1.0` (`log`), `wealth_cents == 0` (no `-1e9` cliff), large `wealth_cents` (`10**12`, no `OverflowError`), returns exact integer `utility_delta_milli`. |
| `tests/test_reflexes_and_utility_v038.py` | **`DecisionMenu` hash gating** | Under `semantics=29`, `menu_hash` and `evaluation_json` are byte-identical whether `utility_probes.enabled` is true or false; under `semantics=30`, advisory fields appear cleanly. |
| `tests/test_reflexes_and_utility_v038.py` | **Interrupt masks & safety overrides** | `[]` suppresses `commons.reply` (buffering FIFO up to `max_buffered_events`) until `timer_tick`; `health_shock` / `active_court_matter` bypass mask; rejects missing/past `timer_tick`. |
| `tests/test_reflexes_and_utility_v038.py` | **Cross-package `social_trust_edges` fallback** | Reflex reading `self.social_trust` returns `5000` neutral bps cleanly when Spec 06 table is absent or unseeded. |
| `tests/test_recorded_replay_golden.py` | **v1–v29 replay parity** | All existing golden replays pass byte-for-byte with zero drift. |
| `tests/test_reflexes_and_utility_v038.py` | **Ledger reconciliation** | Reflex-triggered `action_template` actions pass `Ledger.reconcile()` with zero imbalance and integer-cent accounting. |
