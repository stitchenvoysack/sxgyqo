# External Research Re-Audit & Implementation Specifications (Manyworld / `agent-economy`)

> **Status:** Design & specification baseline (2026-12-21). No runtime code, migrations, hash contracts, or tests are modified by this spec set.
> **Target baseline:** `CURRENT_ENGINE_SEMANTICS_VERSION = 29` ([`engine/semantics.py`](../../../engine/semantics.py)), `SCHEMA_VERSION = 35` ([`engine/schema.py`](../../../engine/schema.py)), migrations through `v035_living_institutions.py` ([`engine/migrations/registry.py`](../../../engine/migrations/registry.py)), hash contract [`research/hash-contract-v16.json`](../../../research/hash-contract-v16.json).
> **Proposed end state after implementing Specs 01–07:** `EXTERNAL_RESEARCH_SEMANTICS_VERSION = 30`, `SCHEMA_VERSION = 41`, `research/hash-contract-v17.json` (preserving `hash-contract-v16.json` and v1–v29 replay verbatim).

## Cloned Reference Repos (Read-Only)

All findings were re-audited against the eight shallow-cloned repositories under `/home/ali/.gemini/antigravity/brain/9e838820-3b1d-4a89-b863-c6e9046377ec/scratch/repos/` and cross-checked against `/mnt/data/projects/agent-economy`:

| Repository | Commit (`HEAD`) | Primary Spec Contribution |
|---|---|---|
| **AgentSociety** (`v1` & `v2`) | `e6396adcd232876f7891065267c7b2326274f7f9` | Consolidation cooldown, `sort_keys=True` KV-cache ordering, `cache_hit_rate` / `LLM_STATS.json`, `AdaptiveSemaphore`, `plan.sha256` + SQLite crash-safe lock, 6-phase analysis gates |
| **Doxa** | `c14198bca3e5a07955fc5fec168c53c1700f720e` | CRRA/CARA utility probes, uniform-price call auction, MM inventory-skew formula (deferred live execution), rolling price volatility, directed trust edges, read-only Q&A loop |
| **Concordia** | `9ecd48c918c5c2f51fa7abe844c0df1735029be5` | `ReflexSpec` allowlisted operators, `{tags, mask, timer}` interrupt masks, `ContentStore` blob dedup, `limiting_input` / `balance_chain()` topological planner, `psychometrics.py` |
| **AI Town** | `9a1bd4c5896a93cba8192b82c887ac1138f60294` | SHA-256 `embedding_cache`, separate `memory_embeddings` table, min-max normalized hybrid recall, `lastAccess` write throttling |
| **Generative Agents** | `fe05a71d3e4ed7d10bf68aa4eda6dd995ec070f4` | `ConceptNode` lineage DAG (`parent_memory_ids_json`, `depth`), sparse movement delta export pattern |
| **OASIS** | `d893432dca2516b262304c3aa6b7645112813765` | Log-damped hot-score ranking, cascade virality metrics, non-mutating `INTERVIEW` probe |
| **AI Economist** | `a84d5f3fdcabb207d9fde7754d34906903b3e184` | Scripted best-response exploitability sweep, progressive / US-Fed-2018 / Saez tax regimes, `max_open_orders` anti-stuffing cap, largest-remainder stockout rationing, `model_constants.json` / `fitted_params.json` split |
| **ACL24-EconAgent** | `bfada091eaa1fc8490f79d74ccc9467efad8875f` | Consistent decimal Taylor-rule preset, Carroll `complex_actions` deterministic buffer-stock baseline arm |

---

## 1. Master Plan Audit & Revision Summary

Direct re-inspection of both `agent-economy` and the eight reference repos confirmed the overall 7-package structure from `deep_research_8_repos.md`, while surfacing important corrections, existing overlaps, and path fixes:

### What Held Up
- **Memory gaps (Spec 01):** `agents/memory.py` writes `last_accessed_tick` on read (`L297-315`) without using it in scoring (`L352, L359, L379, L541`), and both daily compression (`agents/runtime.py:2124`) and weekly rollups (`agents/memory.py:632`) drop `entities_json="[]"`.
- **Prompt slice ordering & telemetry (Spec 02):** `llm/gateway.py` already records `cached_in_tokens` inside `response_json` (no dedicated SQLite column on `llm_calls` in `engine/schema.py:506-523`), and `agents/prompt_slices.py:178-242` lacks `sort_keys=True`.
- **Reflexes & utility probes (Spec 03):** `engine/life_plan.py` (`v035_living_institutions.py:15-27`) already provides 11 columns and 6 `is_salient_wake()` triggers, so declarative `ReflexSpec` rules belong in dedicated additive tables rather than overloading `agent_life_plans.plan_json`.
- **Best-response & progressive tax (Spec 04):** Only flat `tax_rate_bps` exists today; progressive / US-Fed / Saez regimes and `$0` scripted best-response exploitability sweeps are genuinely absent.
- **Call auction & supply planner (Spec 05):** `engine/exchange.py` runs continuous price-time matching only; opt-in uniform-price call auction and read-only `limiting_input` / `balance_chain()` planning are genuinely absent.
- **Directed trust, cascades & non-mutating interviews (Spec 06):** Asymmetric directed trust edges, cascade virality metrics, `psychometrics.py`, and sidecar `INTERVIEW` probes are genuinely absent.
- **Replication locks & Observatory UX (Spec 07):** `plan.sha256` + SQLite crash-safe lock + 6-phase analysis gates and DAG/force `CausalGraph.tsx` + event-synced `recordedPlayback.js` scrubbing add clean value without changing simulation state.

### Adjustments & Corrections Made During Re-Audit
| Area | Earlier Report Assumption | Verified Reality & Frozen Adjustment |
|---|---|---|
| **Commons `hot` ranking** | Treated `agents/commons_selection.py` as having no hot ranking | `world/commons.py:231, 290-330` already implements `kind="hot"` and reactions `{like, agree, disagree, insightful}` (ignoring `weights_json` from `v014_commons.py:199-200`); `agents/commons_selection.py:20` hardcodes `"chronological"`. **Adjusted:** add inactive `hot` v2 row in `commons_feed_policies` reading `weights_json` under Semantics `>= 30`; keep v1 default for `<= 29`. |
| **Memory cache gap** | Missed `world_state.py` tuple cache | `engine/world_state.py:68` caches 6-tuples without `last_accessed_tick`. **Added:** Spec 01 adds a `WorldState.memory_last_accessed_by_id` side-map (keeping 6-tuples intact) when `last_accessed_tick` scoring activates under Semantics `>= 30`. |
| **Existing Taylor rule, Gini/HHI, order TTL** | Partially treated as new mechanics | Taylor rule exists in `agents/policies.py:1662-1688`; exact `Fraction` Gini in `engine/position_history.py:64-75`; revenue HHI in `world/metrics.py:48-53`; `order_ttl_ticks` in `engine/exchange.py:33, 43`. **Adjusted:** add `econagent_decimal` only as an opt-in preset; skip duplicating Gini/HHI; add `max_open_orders_per_agent_per_firm` anti-stuffing cap; add rolling 30-entry equity price volatility only. |
| **Live market-maker entity** | Proposed opt-in live MM in `exchange.py` | `engine/exchange.py:159, 186, 224-231` assumes `agent_checking_id` and `holder_type='agent'`. **Adjusted:** document the pure skew pricing formula in Spec 05, but **defer live MM execution** (config rejects `market_maker.enabled: true`) until a follow-up PR adds non-`agent` `holder_type` and `is_external=1` exclusion in `position_history.py` and macro metrics. |
| **Sequential `buy_goods`** | Implied broad stockout rationing change | `engine/firms.py:353-417` settles sequentially on first-come basis. **Adjusted:** keep sequential default; scope largest-remainder integer rationing to opt-in batch/wholesale allocation and partial call-auction tie-fills. |
| **Dashboard dependencies & existing helpers** | Suggested ECharts & `compressPath` | `dashboard/package.json` has **no** ECharts (`react`, `recharts`, `three`, etc.); `dashboard/src/city/cityNavigation.js:128-129` already prunes collinear waypoints. **Adjusted:** zero-new-npm-dep SVG/Canvas DAG/force layout in `CausalGraph.tsx`, skip `compressPath`, and use sidecar sparse JSON deltas instead of `ai-town`'s binary varint codec. |
| **Reference-repo path fixes** | Earlier report shortened three paths | Exact verified paths: `agentsociety/packages/agentsociety2/agentsociety2/contrib/env/economy_space.py`, `ai-town/convex/aiTown/agentOperations.ts`, and `Doxa/server/engine/DoxaChatbot.py`. |
| **Redundant mechanisms dropped** | `pending_update`, `idle_skip_enabled`, `_buffer`, default `FormativeMemoriesInitializer`, `Link(capacity, latency)`/`Ship` | Already matched by `run_meta.{active_tick,phase,next_phase,phase_state_json}`, `LifePlanService` `routine_habit`, `batch_access_updates()`, and `engine/regions.py` (`FormativeMemoriesInitializer` is LLM-only backstory). |

---

## 2. Cross-Package Migration, Semantics & Config Matrix

`engine/migrations/registry.py` registers sequential integer versions (`v012..v025, v027..v035`; `v026` was skipped). Note that line 204 executes SQL via `executescript()` unless `apply_fn` is passed — **any migration executing conditional `ALTER TABLE ... ADD COLUMN` or conditional seeds MUST use `apply_fn`**, following the pattern in [`engine/migrations/v029_memories_fts.py`](../../../engine/migrations/v029_memories_fts.py).

| Spec | File | Migration (`SCHEMA_VERSION`) | `apply_fn` Required? | New / Altered DB Surface | Hash Contract v17 Class | Semantics Gate | YAML Config Namespace(s) |
|---|---|---|---|---|---|---|---|
| **01** | [`01-memory-lineage-and-semantic-recall.md`](./01-memory-lineage-and-semantic-recall.md) | `v036_memory_lineage_and_embeddings.py` (`36`) | Yes (`ALTER TABLE memories`) | `memories.{parent_memory_ids_json, depth}`; `memory_consolidation_state`, `embedding_cache`, `memory_embeddings` | `memory_consolidation_state`, `memory_embeddings`: **authoritative**; `embedding_cache`: **excluded** | `>= 30` (behavior); DDL additive | `memory.{preserve_entities_on_rollup, recency_uses_last_accessed, last_access_write_interval_ticks, lineage_enabled, consolidation_empty_streak_limit, consolidation_cooldown_ticks, embeddings.{...}}` |
| **02** | [`02-prompt-dedup-and-cache-telemetry.md`](./02-prompt-dedup-and-cache-telemetry.md) | `v037_prompt_dedup_and_cache_telemetry.py` (`37`) | Yes (`ALTER TABLE llm_calls`) | `llm_calls.cached_in_tokens`; `prompt_blobs`, `prompt_blob_refs` | `prompt_blobs`, `prompt_blob_refs`: **excluded**; `llm_calls.cached_in_tokens`: **excluded column** | `prompt_slices_sort_keys`: `>= 30`; dedup/telemetry/AIMD: **replay-neutral** | `llm.{prompt_dedup.{enabled, min_chunk_length}, prompt_slices_sort_keys, telemetry.{enabled, stats_filename}, adaptive_concurrency.{...}}` |
| **03** | [`03-reflexes-and-utility-probes.md`](./03-reflexes-and-utility-probes.md) | `v038_reflexes_and_interrupt_masks.py` (`38`) | No | `agent_reflex_rules`, `agent_reflex_state`, `agent_interrupt_subscriptions` | All 3: **authoritative** | `>= 30` | `reflexes.{...}`, `cognition.utility_probes.{...}`, `behavior.interrupt_masks.{...}` |
| **04** | [`04-exploitability-and-policy-baselines.md`](./04-exploitability-and-policy-baselines.md) | `v039_fiscal_policy_state.py` (`39`) | No | `fiscal_tax_schedules`, `fiscal_saez_state` | Both: **authoritative** | Tax/Taylor: `>= 30`; exploitability CLI / `model_constants` split: **replay-neutral** | `fiscal_policy.{...}`, `central_bank.taylor_preset`, `exploitability.{...}` |
| **05** | [`05-call-auction-rationing-and-supply-advisor.md`](./05-call-auction-rationing-and-supply-advisor.md) | `v040_call_auction_clears.py` (`40`) | No | `call_auction_clears` | **authoritative** | Call auction / order cap / batch rationing: `>= 30`; `limiting_input` / `balance_chain()`: **replay-neutral** | `exchange.{clearing_mode, max_open_orders_per_agent_per_firm, call_auction_min_batch_orders, market_maker.{...}}`, `supply_rationing.mode` |
| **06** | [`06-social-hot-ranking-cascades-and-interviews.md`](./06-social-hot-ranking-cascades-and-interviews.md) | `v041_social_trust_and_hot_v2.py` (`41`) | Yes (`INSERT OR IGNORE` seed) | `social_trust_edges`; inactive `commons_feed_policies` `('hot', 2, ...)` row (`active=0`) | `social_trust_edges`: **authoritative** (`commons_feed_policies` already authoritative) | `hot` v2 / `directed_trust`: `>= 30`; `INTERVIEW` / psychometrics / Q&A: **sidecar-only** | `social.{hot_ranking.{version, weights.{...}}, directed_trust.{...}}`, `research.interview.{...}` |
| **07** | [`07-replication-locks-gates-and-observatory-ux.md`](./07-replication-locks-gates-and-observatory-ux.md) | **None** (stays `41`) | N/A | Sidecar lock DB, manifests, sparse JSON deltas, frontend only | Zero run-DB change | **Replay-neutral** | `research.{strict_batch.{...}, sparse_delta.{...}}` |

### Semantics Gating & Hash Contract Rules
- **Single constant in [`engine/semantics.py`](../../../engine/semantics.py):** `EXTERNAL_RESEARCH_SEMANTICS_VERSION = 30` with helper `is_external_research_semantics(config_or_version) -> bool` (mirroring `is_living_civilization` at lines 135–144). On implementation, update `CURRENT_ENGINE_SEMANTICS_VERSION = 30` and append `30` to `SUPPORTED_ENGINE_SEMANTICS`.
- **Replay freeze:** Runs with `engine_semantics_version <= 29` MUST replay byte-for-byte identically even when opened on a migrated schema v41 database.
- **Hash contract bump (`research/hash-contract-v17.json`):**
  - Keep [`research/hash-contract-v16.json`](../../../research/hash-contract-v16.json) (`schema_version: 35`) **frozen and untouched**.
  - Update `load_hash_contract` allowed range (`range(1, 18)` at `research/hashing.py:62`), `_contract_for_database` (`L78`, selecting `hash-contract-v17` when `semantics >= 30`), and `verify_hash_contract` (`L258, L297, L330, L334`) so `hash-contract-v17` (`id: "hash-contract-v17"`, `schema_version: 41`, `extends_contract: "hash-contract-v16"`) is enforced for `semantics >= 30`.
  - Update `_compatible_extensions(contract)` (`research/hashing.py:180-202`) so `hash-contract-v16` and all earlier contracts accept the migrated v41 schema surface without failing `verify_hash_contract()` (`L338-348`):
    - **12 extension tables:** `memory_consolidation_state`, `embedding_cache`, `memory_embeddings`, `prompt_blobs`, `prompt_blob_refs`, `agent_reflex_rules`, `agent_reflex_state`, `agent_interrupt_subscriptions`, `fiscal_tax_schedules`, `fiscal_saez_state`, `call_auction_clears`, `social_trust_edges`.
    - **3 extension columns:** `{"memories": {"parent_memory_ids_json", "depth"}, "llm_calls": {"cached_in_tokens"}}`.
  - Update `contract_row_filter(table, contract)` (`research/hashing.py:449-460`):
    - For `schema_migrations`, append `36..41` to existing exclusions (`v16`: `WHERE version NOT IN (36,37,38,39,40,41)`, `v14`: `WHERE version NOT IN (34,35,36,37,38,39,40,41)`, `v13`: `WHERE version NOT IN (33,34,35,36,37,38,39,40,41)`, older: `WHERE version NOT IN (32,33,34,35,36,37,38,39,40,41)`).
    - For `commons_feed_policies` (an `authoritative_table` in `hash-contract-v16.json:213`), exclude the seeded inactive `hot` v2 row for `v16` and earlier contracts: `WHERE NOT (policy_key='hot' AND version=2)`.
  - **`commons_feed_policies` historical projection safety:** `world/commons.py:556-560` does not filter `active = 1` on historical projections (`as_of_tick < store.tick`), ordering by `created_tick DESC, version DESC, id DESC LIMIT 1`. Spec 06 MUST restrict historical policy selection to `version = 1` when `not is_external_research_semantics` (or `social.hot_ranking.version == 1`) so upgraded Semantics `<= 29` runs never select `hot` v2.
  - Pure content-addressed dedup tables (`embedding_cache`, `prompt_blobs`, `prompt_blob_refs`) are `excluded` because canonical replay integrity is enforced via `memory_embeddings` (authoritative) and transparently inflated `llm_calls.request_json` inside `llm/replay_store.py`.

---

## 3. Dependency Graph & Phased Implementation Order

```mermaid
flowchart LR
    subgraph PhaseA["Phase A: Foundations & Read-Only"]
        S02a["Spec 02 (ops): prompt_blobs, LLM_STATS, AdaptiveSemaphore"]
        S01a["Spec 01 (Step 1): entity rollups + last_accessed_tick + world_state cache"]
        S05a["Spec 05 (read-only): limiting_input + balance_chain()"]
        S07["Spec 07: --strict-batch, CausalGraph, recordedPlayback, sparse deltas"]
    end

    subgraph PhaseB["Phase B: Semantics-30 Cognition (v036-v038)"]
        S01b["Spec 01 (Steps 2-3): v036 lineage DAG + SHA-256 embeddings"]
        S02b["Spec 02 (gated): v037 cached_in_tokens + prompt_slices sort_keys"]
        S03["Spec 03: v038 ReflexSpec + utility probes + interrupt masks"]
    end

    subgraph PhaseC["Phase C: Markets, Fiscal, Social & Eval (v039-v041)"]
        S04["Spec 04: v039 progressive/Saez tax + Taylor preset + exploitability"]
        S05b["Spec 05: v040 call_auction + order cap + batch rationing"]
        S06["Spec 06: v041 social_trust_edges + hot v2 + cascades + INTERVIEW"]
    end

    S01a --> S01b
    S02a --> S02b
    S01b --> S03
    S05a --> S05b
    S07 --> S04
    S05b --> S04
    S06 -. "optional trust read (fallback 5000 bps)" .-> S03
    S01b -. "read-only memory" .-> S06
    S02a -. "sidecar telemetry" .-> S06
    S01b -. "lineage DAG" .-> S07
    S05b -. "clear links" .-> S07
    S06 -. "cascade links" .-> S07
```

### Cross-Package Hooks
- **Spec 03 → Spec 06:** `ReflexSpec` may read `social_trust_edges` when enabled, falling back to `neutral_bps = 5000` when disabled or empty (zero hard runtime coupling).
- **Spec 04 → Specs 05 & 07:** The `$0` scripted best-response `exploitability` sweep invokes Spec 04 `fiscal_policy` arms and Spec 05 `clearing_mode` arms under paired seeds and reuses Spec 07 `--strict-batch` locks/gates when enabled.
- **Spec 06 → Specs 01 & 02:** Sidecar `INTERVIEW` / post-hoc Q&A reuses Spec 01 memory retrieval in strictly read-only mode and Spec 02 `cache_hit_rate` telemetry in sidecar outputs only.
- **Spec 07 → Specs 01, 05 & 06:** `CausalGraph.tsx` renders Spec 01 reflection lineage (`parent_memory_ids_json`, `depth`) and Specs 05–06 causal links via existing `CausalLinkService` projections without adding npm dependencies.

---

## 4. Specification Index

1. [`01-memory-lineage-and-semantic-recall.md`](./01-memory-lineage-and-semantic-recall.md) — Entity-preserving rollups, `last_accessed_tick` + `world_state.py` cache fix, `parent_memory_ids_json`/`depth` lineage DAG, consolidation cooldown (`return True`), and opt-in SHA-256 `embedding_cache` + replay-recorded vectors (`v036`).
2. [`02-prompt-dedup-and-cache-telemetry.md`](./02-prompt-dedup-and-cache-telemetry.md) — Full 64-hex SHA-256 `prompt_blobs` + `prompt_blob_refs` with transparent `replay_store.py` inflation, `llm_calls.cached_in_tokens`, `LLM_STATS.json` `cache_hit_rate` rollup, gated `sort_keys=True` in `prompt_slices.py`, and opt-in `AdaptiveSemaphore` AIMD (`v037`).
3. [`03-reflexes-and-utility-probes.md`](./03-reflexes-and-utility-probes.md) — Dedicated `agent_reflex_rules` / `agent_reflex_state` tables with allowlisted operators, quantized/integer-cent CRRA/CARA utility delta + liquidity advisories on `DecisionMenu`, and opt-in `agent_interrupt_subscriptions` wake masks (`v038`).
4. [`04-exploitability-and-policy-baselines.md`](./04-exploitability-and-policy-baselines.md) — `$0` scripted best-response challenger sweep (`arena/runner.py`, `research/counterfactual_studio.py`), progressive / US-Fed-2018 / Saez payroll tax regimes, `econagent_decimal` Taylor-rule preset, Carroll `complex_actions` baseline arm, `coin_eq_times_productivity`, `model_constants.json`/`fitted_params.json` split, and rolling 30-entry volatility (`v039`).
5. [`05-call-auction-rationing-and-supply-advisor.md`](./05-call-auction-rationing-and-supply-advisor.md) — Uniform-price `call_auction` clearing (self-trade exclusion before clearing price search), `max_open_orders_per_agent_per_firm` cap, pure MM skew formula (live MM deferred), opt-in largest-remainder integer batch rationing, and read-only `limiting_input` / `balance_chain()` planner (`v040`).
6. [`06-social-hot-ranking-cascades-and-interviews.md`](./06-social-hot-ranking-cascades-and-interviews.md) — Tick-based log-damped `hot` v2 feed policy (`weights_json` wired, `active=0` seed), cascade virality metrics, directed bps `social_trust_edges` (reclassified on decay), sidecar-only `INTERVIEW` probe, `psychometrics.py`, and read-only post-hoc Q&A (`v041`).
7. [`07-replication-locks-gates-and-observatory-ux.md`](./07-replication-locks-gates-and-observatory-ux.md) — `--strict-batch` mode (`plan.sha256`, SQLite crash-safe lock, 6-phase analysis gates), zero-new-dep `CausalGraph.tsx` DAG/force upgrade, `recordedPlayback.js` scrubbing, sidecar sparse JSON deltas, and full `docs/lessons.md` compliance (no migration).

---

## 5. Explicit Skip Registry (Verified Reference-Repo Bugs & Pitfalls)

Every mechanism below is **explicitly excluded** from implementation in `agent-economy`:

| Reference Repo | Verified Path & Lines | Bug / Invariant Violation | Guard in Specs 01–07 |
|---|---|---|---|
| **AgentSociety v2** | `packages/agentsociety2/agentsociety2/contrib/env/economy_space.py:437-441` | Tax loop never caps slices at next cutoff, stacking marginal rates to 172% (`income=1500` pays `1628.84`). | Spec 04 uses bounded bracket slices `min(bracket_width, max(0, income - cutoff))`. |
| **AgentSociety v2** | `packages/agentsociety2/agentsociety2/agent/memory_runtime.py:520-521` | `if not new_episodes: return` returns `None` instead of `True`, falsely incrementing `consolidation_empty_streak`. | Spec 01 explicitly returns `True` on empty episodes. |
| **AgentSociety v1** | `packages/agentsociety/agentsociety/cityagent/bankagent.py:44-46, 159-171` | Multiplies inflation by `100` (percent) while mixing with decimal `0.01`/`0.02`, yielding ~102% interest. | Spec 04 keeps Taylor preset strictly decimal with zero unit mixing. |
| **AgentSociety v2** | `CodeGenRouter` (4,617 lines) | Dynamic LLM Python codegen using `marshal`/`pickle`/FAISS. | Skipped entirely; Spec 03 uses allowlisted JSON operators with zero `eval()`. |
| **Doxa** | `server/engine/market/MarketEngine.py:392, 416-418` | `_call_auction_clear` picks `best_vol`/`best_price` *before* skipping self-trades (`bid.agent_id == ask.agent_id`). | Spec 05 filters wash/self-trades *before* computing clearing price and matched volume. |
| **Doxa** | `server/engine/market/MarketEngine.py:495-499` & `SimulationEnvironment.py:195-202` | Synthetic `__mm_*` lives in `_portfolios`, mints cash/inventory unconditionally, and distorts Gini/HHI. | Live MM execution deferred in Spec 05; future PR must isolate `is_external=1` and exclude from macro stats. |
| **Doxa** | `server/engine/DoxaEngine.py:826-829` | Deleting killed agents removes `_portfolios[id]` without cancelling open LOB orders. | `agent-economy` keeps estate/cancel paths atomic via `engine/exchange.py`. |
| **Doxa** | `server/engine/SimulationEnvironment.py:137` | Raw `eval(formula, {"__builtins__": {}}, ctx)` with live object references. | Banned across all specs. |
| **Doxa** | `server/engine/relations/RelationGraph.py:96-106` | `decay_all()` adjusts `rec.trust` without reclassifying `rel_type`. | Spec 06 always reclassifies `rel_type` after decay inside the same write. |
| **Concordia** | `concordia/contrib/components/game_master/marketplace.py:366, 541-559` | `_clear_auction` is discriminatory midpoint (not uniform-price); `_clear_highest_bid_auction` returns `(nan, [])`. | Spec 05 adapts Doxa's uniform-price volume-maximizing algorithm, not Concordia's. |
| **Concordia** | `concordia/components/game_master/inventory.py:257-273` | LLM accounting falls back to `+1.0` or wipes the entire balance (`-new_inventories[player][item_type]`) on parse error. | Zero LLM-narrated accounting; all balances stay in integer-cent `Ledger`. |
| **AI Town** | `convex/aiTown/agentOperations.ts:243-247` | `findConversationCandidate` pushes caller's `position` instead of `otherPlayer.position` (all distances `0`). | Skipped; unseeded `Math.random()` / `Date.now()` / `crypto.randomUUID()` banned. |
| **AI Town** | `convex/agent/memory.ts:362, 375` | Passes unquoted JS object example to `JSON.parse()`. | Spec 01 enforces strict JSON schema validation. |
| **AI Town** | `convex/engine/historicalObject.ts:81` | Off-by-one `fields.length >= MAX_FIELDS`; binary varint codec unnecessary for 3-slot/tick recorded days. | Spec 07 uses sidecar sparse JSON deltas instead. |
| **Generative Agents** | `reverie/backend_server/persona/cognitive_modules/retrieve.py:224-228` | Sorts `last_accessed` ascending, inverting recency so oldest memories score highest. | Spec 01 computes age monotonically from `tick - last_accessed_tick` with `(-score, -tick, -id)` tie-break. |
| **Generative Agents** | `reverie/backend_server/persona/cognitive_modules/reflect.py:48-55` | Fallback `{"this is blank": "node_1"}` bare string corrupts lineage graph. | Spec 01 validates parent ID lists as JSON arrays of existing agent-owned IDs. |
| **OASIS** | `oasis/social_platform/recsys.py:564-565` & `platform.py:84` & `channel.py:70-71` | Leftover `pdb.set_trace()` traps, `PRAGMA synchronous = OFF`, and `asyncio.sleep(0.1)` busy-poll. | Banned; `agent-economy` keeps `PRAGMA synchronous = NORMAL` and deterministic scheduling. |
| **OASIS** | `oasis/social_agent/agent.py:205-234` | `interview_record=True` logs assistant reply with `role=OpenAIBackendRole.USER`. | Spec 06 keeps `INTERVIEW` strictly sidecar-only (never mutates agent memory or run DB). |
| **AI Economist** | `ai_economist/real_business_cycle/rbc/cuda/firm_rbc.cu:689-690, 792, 802` | Unbacked `+0.01` consumer cash leak per step and hardcoded TFP `0.01`. | Spec 05 uses exact integer conservation with zero synthetic injections. |
| **AI Economist** | `ai_economist/real_business_cycle/rbc/cuda_manager.py:71-78` | `discounted_returns` forgets to multiply `cumulative_rewards` by `gamma`. | Skipped (no RL training loop). |
| **AI Economist** | `ai_economist/foundation/scenarios/utils/rewards.py:38` | `np.max(1, coin_endowment)` crashes when `isoelastic_eta == 1.0`. | Specs 03–04 guard log utility explicitly with `max(1, value)` scalar math. |
| **ACL24-EconAgent** | `simulate.py:109-116` & `ai_economist/foundation/components/simple_labor.py:176` | Raw `eval(content)` on untrusted LLM output with silent `[1, 0.5]` fallback; decays `expected skill` while reading `skill`. | Banned; Spec 04 adapts only the decimal Taylor formula and deterministic Carroll heuristic. |

---

## 6. Mandatory Invariants & Verification Gate Checklist

Before any implementation PR derived from Specs 01–07 is marked complete:

- **Economic & Ledger integrity:** All economic mutation stays in `engine/` or deterministic `world/`. Every monetary effect routes through integer-cent double-entry [`Ledger`](../../../engine/ledger.py) (zero floats for balances). `Ledger.reconcile()` must pass on every tick.
- **Scientific artifact & replay safety:** Additive migrations only (`v036`–`v041`). `engine_semantics_version <= 29` recorded replay (`llm/replay_attestation.py`, `world/replay_verify.py`) must remain exact and never rewrite stored source DBs. `research/hash-contract-v16.json` stays frozen; `research/hash-contract-v17.json` covers `semantics >= 30`.
- **Epistemic, read-only & spend boundaries:** Field reads enforce `CommunicationPolicy` `AccessBasis` deny-by-default ([`communications/policy.py`](../../../communications/policy.py)). [`world/narrative_director.py`](../../../world/narrative_director.py) and Q&A probes stay strictly read-only (`mode=ro`, `PRAGMA query_only=ON`). Paid LLM sweeps require `SpendApprovalRequiredError`.
- **UI lessons ([`docs/lessons.md`](../../../docs/lessons.md)):** Spec 07 (and any UI surfacing Specs 01–06) must pair `--ae-*` surface/text tokens and verify rendered contrast in **both** light and dark themes at desktop and phone widths, preserve shared street plan + `NAV_CLEARANCE = 2.6` + illustrative route labeling, and maintain recognizable articulated walking 3D citizens.
- **Documentation & handbook registration (at implementation time):** When implementing each spec, link durable guides from [`docs/README.md`](../../README.md) and update `HANDBOOK_DOCS` in `tests/test_documentation.py` (do not edit those files during spec-only authoring).
- **Required command gates (from [`AGENTS.md`](../../../AGENTS.md) & [`docs/development.md`](../../development.md#test-layers)):**
  - Python smoke & core checks (inside `.venv`):
    ```bash
    python -m compileall -q agents engine experiments hosted llm oracle reports research server world run.py
    python -m pytest -q tests/test_documentation.py tests/test_external_agent_gateway.py tests/test_research_export.py tests/test_prd_completion.py tests/test_recorded_replay_golden.py
    ```
  - Dashboard checks (for Spec 07 UI changes; note there is **no** configured `lint` script — do not claim `pnpm lint` passed):
    ```bash
    pnpm --dir dashboard test
    pnpm --dir dashboard typecheck
    pnpm --dir dashboard run licenses:check
    pnpm --dir dashboard build
    pnpm --dir dashboard exec playwright test
    ```
  - Note: normal `dashboard build` writes to `server/static/`; for isolated verification of unrelated changes, build to a temporary output directory.
  - Per-spec success, rejection, edge-case, replay-parity, and ledger-reconciliation pytest suites are specified in Section 7 of each numbered spec (`01`–`07`).
