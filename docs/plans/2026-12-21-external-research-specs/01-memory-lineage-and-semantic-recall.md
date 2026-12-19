# Spec 01 — Memory Lineage, Rollup Hygiene, Consolidation Cooldown & Cached Semantic Recall

- **Status:** Draft Specification (Phase 2 — implementation-ready)
- **Migration Slot:** `engine/migrations/v036_memory_lineage_and_embeddings.py` (`SCHEMA_VERSION = 36`, final combined target `41`)
- **Semantics Gate:** `EXTERNAL_RESEARCH_SEMANTICS_VERSION = 30` (`engine_semantics_version >= 30`)
- **Hash Contract Impact:** `research/hash-contract-v17.json` (`memory_consolidation_state`, `memory_embeddings` authoritative; `embedding_cache` excluded)
- **Primary Reference Repos:** `ai-town` (`9a1bd4c`), `generative_agents` (`fe05a71`), `agentsociety` v2 (`e6396ad`), `concordia` (`9ecd48c`)
- **Phased Rollout:** Step 1 (entity rollup preservation + `last_accessed_tick` + `world_state.py` cache fix) in **Phase A**; Steps 2–3 (`v036` lineage DAG, consolidation cooldown, cached semantic recall) in **Phase B**.

---

## 1. Re-Audit Findings & Scope Decisions

Independent re-inspection of the cloned reference repositories and `/mnt/data/projects/agent-economy` confirmed the core package value and surfaced additional concrete defects inside `agent-economy` and the reference codebases.

### Confirmed, Adjusted, Added, and Dropped vs. `deep_research_8_repos.md`

| Item | Status | Evidence & Rationale |
|---|---|---|
| Preserve `entities_json` on daily compression & weekly rollups | **Confirmed & Expanded** | Report cited `agents/runtime.py:2124` and `agents/memory.py:632`. Re-audit also found `Memory.write_summary()` (`agents/memory.py:581-584`) and `Memory.weekly_rollup()` (`agents/memory.py:600`) omit `entities`, so all 4 summary/rollup write paths drop entity tags. |
| Fix unused `last_accessed_tick` in retrieval scoring | **Confirmed & Expanded** | `_mark_accessed()` updates `last_accessed_tick` (`agents/memory.py:297-315`), while all 3 `retrieve()` paths compute `age = tick - m_tick` (`agents/memory.py:352,359,379,541`). **New finding:** `WorldState.recent_memories_by_agent` (`engine/world_state.py:68,641`) caches 6-tuples `(id, tick, kind, text, importance, ents)` omitting `last_accessed_tick`; fixing scoring requires extending or side-mapping that cache. |
| Deterministic tie-breaking on non-FTS5 retrieval | **Added** | FTS5 path sorts `(-score, -m_tick, -mid)` (`agents/memory.py:564`), whereas the non-FTS5 paths (`agents/memory.py:356,362,393`) sort only on score/insertion order. Semantics 30+ must break ties deterministically by `(-score, -m_tick, -mid)` (and fixed-point integer-millipoint or quantized scores where vectors are used). |
| `parent_memory_ids_json` & `depth` lineage DAG | **Confirmed** | Adapted from `generative_agents` `ConceptNode` (`associative_memory.py:19-44,161,207-212`). Links `observation → summary → weekly_summary` (and future reflections) with `depth = 1 + max(parent.depth)`. |
| Consolidation empty-streak circuit breaker | **Confirmed (Bug Fix Applied)** | Adapted from `agentsociety` v2 `memory_runtime.py:471-521` with an explicit fix: when `not new_episodes`, return `True` (not bare `return`/`None`). Backed by durable `memory_consolidation_state` table. |
| SHA-256 `embedding_cache` + separate `memory_embeddings` table | **Confirmed & Hardened** | Adapted from `ai-town` `embeddingsCache.ts:14-67` & `memory.ts:12-231`. Uses **full 64-hex SHA-256** (not truncated prefixes), stores quantized `int16` normalized vectors as little-endian BLOBs so replay makes zero model/network calls and avoids BLAS float drift. |
| `lastAccess` write throttling | **Adjusted** | `ai-town` throttles writes to `300_000` ms (`memory.ts:12,225`). In `agent-economy`, time is discrete ticks: add `memory.last_access_write_interval_ticks` (default `1` to match existing semantics; operators may set `>= 2` to cut write amplification). |
| Concordia `EntityAgent._buffer` atomic memory commit | **Dropped (Redundant)** | `concordia/concordia/components/agent/memory.py:132,206,220-222` buffers observations until flush. `agent-economy` already provides `Memory.batch_access_updates()` (`agents/memory.py:175-211`) and SQLite `savepoint()` transactions (`agents/runtime.py:2127,2197`). |
| Concordia `FormativeMemoriesInitializer` | **Dropped from Default Path** | `concordia/concordia/components/game_master/formative_memories_initializer.py:32-99` requires LLM calls at episode genesis. Keep out of default deterministic simulation; may be revisited later as an opt-in spend-gated scenario seeder. |

### Reference-Repo Bugs & Pitfalls Guarded Against

1. **`generative_agents` inverted recency sort (`retrieve.py:224-228` + `145-150`):** `sorted(nodes, key=lambda x: x[0])` sorts `last_accessed` ascending, giving the **oldest** memory `decay ** 1` (highest score). Spec 01 always computes `age = max(0, current_tick - effective_tick)` and decays monotonically.
2. **`generative_agents` bare-string lineage corruption (`reflect.py:48-55`):** fallback `{"this is blank": "node_1"}` polluted shipped `nodes.json` files. Spec 01 validates `parent_memory_ids_json` as a strict JSON array of positive integers existing for the same `agent_id`.
3. **`agentsociety` v2 false-cooldown bug (`memory_runtime.py:520-521`):** returns `None` instead of `True` when `not new_episodes`, falsely incrementing `consolidation_empty_streak`. Spec 01 enforces explicit `bool` return (`True` on no-op skip, `False` only on attempted consolidation returning empty output).
4. **`ai-town` zero-range NaN & unquoted reflection JSON (`memory.ts:182-188` vs `362,375`):** Spec 01 preserves `ai-town`'s safe `normalize()` (`0` when `max == min`) and enforces strict `json.loads()` validation on all JSON fields.
5. **`ai-town` wall-clock timestamps & 14-day vacuum (`memory.ts:196`, `crons.ts:22-89`):** Never use `Date.now()` or delete memories mid-run (breaks genesis replay and dangles `parent_memory_ids_json`).

---

## 2. Exact `agent-economy` Integration Surface

| File | Symbol / Lines | Role in Spec 01 |
|---|---|---|
| `engine/schema.py` | `SCHEMA_VERSION` (`:14`), `memories` DDL (`:381-392`) | Bump to `36` (`41` combined); `memories` gains 2 nullable/defaulted columns via `v036`. |
| `engine/migrations/registry.py` | `_MIGRATIONS` (`:65-127`), `apply_migrations` (`:172-224`) | Register `v036_memory_lineage_and_embeddings` using `apply_fn` (like `v029_memories_fts.py:92-113`), never bare `executescript`. |
| `engine/semantics.py` | `CURRENT_ENGINE_SEMANTICS_VERSION` (`:28`), `SUPPORTED_ENGINE_SEMANTICS` (`:29-39`) | Add `EXTERNAL_RESEARCH_SEMANTICS_VERSION = 30` and `is_external_research_semantics()`. |
| `engine/world_state.py` | `recent_memories_by_agent` (`:68,641`), `on_summaries_demoted` (`:674`), `_sync_memory_store` (`:714`) | Maintain side map `memory_last_accessed_by_id: dict[int, int]` (or extend cached tuple) without breaking callers expecting 6-tuples; update on `_mark_accessed()` / `flush_access_updates()`. |
| `agents/memory.py` | `Memory.__init__` (`:121-153`), `observe` (`:156-161`), `observe_many` (`:163-171`), `_mark_accessed` (`:297-315`), `retrieve` (`:318-573`), `write_summary` (`:581-584`), `weekly_rollup` (`:586-607`), `weekly_rollup_many` (`:609-663`) | Preserve `entities_json` union; compute recency from `last_accessed_tick` under Semantics 30+; deterministic tie-breaks; write `parent_memory_ids_json` & `depth`; optional consolidation cooldown & hybrid vector scoring. |
| `agents/runtime.py` | `compress_memories` (`:2081-2263`) | Pass union of child `entities_json` & child `id`s during daily compression (`:2103-2128`), periphery weekly rollups (`:2177-2200`), and core weekly rollups (`:2203-2263`); guard LLM consolidation calls with `memory_consolidation_state`. |
| `research/hashing.py` | `load_hash_contract` (`:59-101`), `_compatible_extensions` (`:180-202`), `verify_hash_contract` (`:258,297,330,334,338-348`), `contract_row_filter` (`:449-460`) | Freeze `hash-contract-v16.json`; register `v036` tables in `_compatible_extensions` `extension_tables` and `memories.{parent_memory_ids_json, depth}` in `extension_columns`; append `36..41` to `schema_migrations` exclusions in `contract_row_filter`; add `hash-contract-v17.json`. |
| `causal/` (`CausalLinkService`) | `engine/actions.py:28,216`, `world/narrative_director.py:22,396` | Optional read-only projection of `memories.parent_memory_ids_json` into lineage DAG views (consumed by Spec 07 `CausalGraph.tsx`). |

> **Implementation-time docs task (do not edit during spec authoring):** update `docs/README.md` / `tests/test_documentation.py` handbook references when `v036` and `EXTERNAL_RESEARCH_SEMANTICS_VERSION = 30` land.

---

## 3. Data Model & Additive Migration Spec

**File:** `engine/migrations/v036_memory_lineage_and_embeddings.py`
**Assigned Version:** `36` (`NAME = "memory_lineage_and_embeddings"`)
**Execution Mode:** `apply_fn=apply`, `verify=verify` (transactional `BEGIN IMMEDIATE`, matching `v029_memories_fts.py`).

```sql
-- Conditional column additions executed via apply_fn after checking PRAGMA table_info(memories):
--   ALTER TABLE memories ADD COLUMN parent_memory_ids_json TEXT;
--   ALTER TABLE memories ADD COLUMN depth INTEGER NOT NULL DEFAULT 0 CHECK(depth >= 0);

CREATE INDEX IF NOT EXISTS ix_memories_agent_depth
    ON memories(agent_id, depth, tick DESC, id DESC);

CREATE TABLE IF NOT EXISTS memory_consolidation_state (
    agent_id                  INTEGER PRIMARY KEY REFERENCES agents(id),
    empty_streak              INTEGER NOT NULL DEFAULT 0 CHECK(empty_streak >= 0),
    cooldown_until_tick       INTEGER NOT NULL DEFAULT 0 CHECK(cooldown_until_tick >= 0),
    last_consolidated_tick    INTEGER NOT NULL DEFAULT 0 CHECK(last_consolidated_tick >= 0),
    last_max_source_mem_id    INTEGER NOT NULL DEFAULT 0 CHECK(last_max_source_mem_id >= 0)
);

CREATE TABLE IF NOT EXISTS embedding_cache (
    text_sha256   TEXT PRIMARY KEY CHECK(length(text_sha256) = 64),
    model_id      TEXT NOT NULL,
    dimensions    INTEGER NOT NULL CHECK(dimensions > 0 AND dimensions <= 4096),
    quantization  TEXT NOT NULL CHECK(quantization IN ('q15_int16_le')),
    vec_blob      BLOB NOT NULL CHECK(length(vec_blob) = dimensions * 2),
    created_tick  INTEGER NOT NULL CHECK(created_tick >= 0)
);

CREATE TABLE IF NOT EXISTS memory_embeddings (
    memory_id     INTEGER NOT NULL REFERENCES memories(id),
    agent_id      INTEGER NOT NULL REFERENCES agents(id),
    model_id      TEXT NOT NULL,
    text_sha256   TEXT NOT NULL CHECK(length(text_sha256) = 64),
    dimensions    INTEGER NOT NULL CHECK(dimensions > 0 AND dimensions <= 4096),
    quantization  TEXT NOT NULL CHECK(quantization IN ('q15_int16_le')),
    vec_blob      BLOB NOT NULL CHECK(length(vec_blob) = dimensions * 2),
    PRIMARY KEY (memory_id, model_id)
);
CREATE INDEX IF NOT EXISTS ix_memory_embeddings_agent_model
    ON memory_embeddings(agent_id, model_id, memory_id);
```

### Backward Compatibility (Schema `<= 35` DBs)
- Existing `memories` rows retain `parent_memory_ids_json = NULL` and `depth = 0` upon upgrade.
- Read-only queries on unmigrated schema `<= 35` DBs detect missing columns/tables via `PRAGMA table_info(memories)` and `sqlite_master` once per `Memory` instance (cached like `_fts5_available` in `agents/memory.py:135,213-218`), treating missing `parent_memory_ids_json` as `[]`, `depth` as `0`, and disabling embeddings/consolidation state transparently without mutating the source DB.
- `embedding_cache` is deliberately excluded from `hash-contract-v17.json` (pure content-addressed storage cache); `memory_embeddings` is authoritative so recorded vectors replay identically offline.
- Note on `embedding_cache` keying: for multi-model runs in the same DB, `PRIMARY KEY (text_sha256)` assumes one active `model_id` per run; if `model_id` mismatches on lookup, treat as a cache miss (do not return another model's vector). A composite PK `(text_sha256, model_id)` may be substituted if future configs allow switching models mid-run.

---

## 4. Configuration & `engine_semantics_version` Gating Contract

Extends the existing `memory:` YAML block (retaining `memory.fts5_enabled` from `agents/memory.py:132`):

```yaml
memory:
  fts5_enabled: false
  preserve_entities_on_rollup: true          # Active only when semantics >= 30
  recency_uses_last_accessed: true           # Active only when semantics >= 30
  last_access_write_interval_ticks: 1        # int, [1, 365]; throttle DB UPDATEs
  lineage_enabled: true                      # Active only when semantics >= 30
  consolidation_empty_streak_limit: 2        # int, [1, 100]
  consolidation_cooldown_ticks: 16           # int, [1, 365]
  embeddings:
    enabled: false                           # Opt-in; requires explicit model_id & provider/local encoder
    model_id: ""                             # Non-empty str when enabled=true
    dimensions: 384                          # int, [32, 4096]
    hybrid_weights:
      recency: 2500                          # int bps, >= 0
      importance: 2000                       # int bps, >= 0
      relevance: 5500                        # int bps, >= 0 (sum must equal 10000)
    top_k_multiplier: 10                     # int, [2, 50]
```

### Validation Bounds & Fail-Closed Rules
- `last_access_write_interval_ticks`: strict `int` (reject `bool`/`float`), range `[1, 365]`.
- `consolidation_empty_streak_limit`: strict `int`, range `[1, 100]`.
- `consolidation_cooldown_ticks`: strict `int`, range `[1, 365]`.
- `embeddings.dimensions`: strict `int`, range `[32, 4096]`.
- `embeddings.hybrid_weights`: keys must be exactly `{"recency", "importance", "relevance"}`, each strict `int >= 0`, summing strictly to `10000`.
- `embeddings.top_k_multiplier`: strict `int`, range `[2, 50]`.
- When `embeddings.enabled: true`, `model_id` must be non-empty and must match the persisted `memory_embeddings.model_id` when resuming.

### Replay-Safety Guarantee (`engine_semantics_version <= 29`)
- Gate helper: `is_external_research_semantics(config_or_version)` (`engine_semantics_version >= 30`).
- When `engine_semantics_version < 30`:
  - Daily compression & weekly rollups emit `entities_json = "[]"`, `parent_memory_ids_json = NULL`, `depth = 0` (exact historical bytes).
  - `retrieve()` uses `age = tick - m_tick` and original sort keys (exact v1–v29 tie order).
  - `embeddings.enabled` is ignored during replay/execution; `memory_consolidation_state` is neither read nor written.
  - Even on a DB migrated to schema `v41`, Semantics 1–29 replay remains byte-for-byte identical.

---

## 5. Detailed Design, Interfaces & Algorithms

### 5.1 Entity Rollup Union & Lineage Helper

```python
def merge_memory_entities(entity_lists: list[str | list[str] | frozenset[str]]) -> list[str]:
    """Return sorted unique entity tags, preserving 'self' first if present."""
    merged: set[str] = set()
    for raw in entity_lists:
        merged.update(_parse_entities_fast(raw))
    if "self" in merged:
        return ["self", *sorted(e for e in merged if e != "self")]
    return sorted(merged)

def compute_lineage_depth(parent_depths: list[int]) -> int:
    """DAG depth = 0 for root observations, else 1 + max(parent.depth)."""
    return 0 if not parent_depths else 1 + max(int(d) for d in parent_depths)
```

- `Memory.observe(..., parent_ids: Optional[list[int]] = None, depth: Optional[int] = None) -> int`:
  - When `lineage_enabled` and `is_external_research_semantics(self.config)` and `parent_ids`:
    - Validate every `pid` is a strict positive `int`, exists in `memories`, and belongs to the same `agent_id` (raise `ValueError` on missing/cross-agent parent — strict `AccessBasis` isolation).
    - Deduplicate and sort `parent_ids`. Store `json.dumps(sorted_ids, separators=(",", ":"))` in `parent_memory_ids_json` and `1 + max(parent_depths)` in `depth`.
- `Memory.write_summary(..., entities: Optional[list[str]] = None, parent_ids: Optional[list[int]] = None) -> int`
- `Memory.weekly_rollup(..., entities: Optional[list[str]] = None, parent_ids: Optional[list[int]] = None) -> None`
- `Memory.weekly_rollup_many(tick, items, *, window_start=None)` accepts 3-tuples `(aid, summary, imp)` (legacy) or 5-tuples `(aid, summary, imp, entities, parent_ids)` (Semantics 30+).
- `agents/runtime.py:compress_memories()` gathers `(id, text, importance, entities_json, depth)` in one SQL query for both daily compression and weekly rollups (periphery and core).

### 5.2 `last_accessed_tick` Scoring & `WorldState` Side-Map

- Extend `WorldState` (`engine/world_state.py:68`) with `memory_last_accessed_by_id: dict[int, int] = {}`, keeping `recent_memories_by_agent` 6-tuples unchanged for backward compatibility with all callers.
- On `Memory._mark_accessed(memory_ids, tick)`:
  - If `last_access_write_interval_ticks > 1`, skip queuing an UPDATE when `tick - prev_access_tick < interval`.
  - Update `ws.memory_last_accessed_by_id[mid] = tick` atomically when `flush_access_updates()` commits.
- On `retrieve()` when `recency_uses_last_accessed and is_external_research_semantics(self.config)`:
  - `effective_tick = max(m_tick, last_accessed_tick)` (never earlier than creation tick; prevents inverted recency).
  - `age = max(0, tick - effective_tick)`.
  - `recency = _recency_decay(age)`.
  - Sort key on **all** paths: `(-score, -m_tick, -mid)` (strictly deterministic).

### 5.3 Consolidation Empty-Streak Cooldown

```python
def consolidation_allowed(self, agent_id: int, tick: int) -> bool:
    """Return True if agent is not in empty-consolidation cooldown."""
    row = self.store.query_one(
        "SELECT cooldown_until_tick FROM memory_consolidation_state WHERE agent_id=?",
        (int(agent_id),),
    )
    if row is None:
        return True
    return int(tick) >= int(row["cooldown_until_tick"])

def record_consolidation_result(
    self, agent_id: int, tick: int, *,
    had_new_episodes: bool, produced_output: bool, max_source_mem_id: int,
) -> bool:
    """Return True if consolidation succeeded or was cleanly skipped (no-op).

    Explicitly returns True when not had_new_episodes — fixing AgentSociety v2's
    memory_runtime.py:520-521 bug that returned None and falsely tripped cooldown.
    """
    if not had_new_episodes:
        return True
    if produced_output:
        self._upsert_consolidation_state(
            agent_id, empty_streak=0, cooldown_until_tick=0,
            last_consolidated_tick=tick, last_max_source_mem_id=max_source_mem_id,
        )
        return True
    # Attempted consolidation with new episodes, but produced empty output.
    streak = self._current_empty_streak(agent_id) + 1
    cooldown_until = (
        tick + self.consolidation_cooldown_ticks
        if streak >= self.consolidation_empty_streak_limit else 0
    )
    self._upsert_consolidation_state(
        agent_id, empty_streak=streak, cooldown_until_tick=cooldown_until,
        last_consolidated_tick=tick, last_max_source_mem_id=max_source_mem_id,
    )
    return False
```

### 5.4 Quantized SHA-256 Embedding Cache & Deterministic Hybrid Recall

- **Hashing & Quantization (zero float BLAS drift):**
  1. `text_sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()` (64 lowercase hex chars).
  2. L2-normalize encoder output vector `v` of length `D` (`norm = math.sqrt(sum(x*x for x in v))`; if `norm == 0.0`, store all zeros).
  3. Quantize each component to signed Q15 integer: `q_i = max(-32767, min(32767, int(round((v_i / norm) * 32767))))`, packed with `struct.pack(f"<{D}h", *q)`.
  4. **Integer Cosine Similarity (dot product):** `dot = sum(qa * qb for qa, qb in zip(vec_a, vec_b))` (exact Python arbitrary-precision int). Compare across candidates using integer min-max scaling in **micro-units `[0, 1_000_000]`**:
     - If `max_val == min_val`: normalized score is `0` (safe zero-range guard, matching `ai-town` `memory.ts:186`).
     - Else: `norm_i = (val_i - min_val) * 1_000_000 // (max_val - min_val)`.
  5. **Hybrid Fixed-Point Score (`hybrid_weights` sum to `10_000`):**
     - `score_u = (w_rec * rec_norm_u + w_imp * imp_norm_u + w_rel * rel_norm_u) // 10_000`
     - Deterministic sort: `(-score_u, -m_tick, -mid)`.
- **Security & `AccessBasis` Boundary:**
  - `memory_embeddings` queries ALWAYS filter `WHERE agent_id = ?`. Cross-agent vector similarity is forbidden.
  - Parent lineage IDs in `parent_memory_ids_json` MUST belong to the same `agent_id`.
  - No raw `eval()` or dynamic plugin code loading.
- **Error Handling & Rejection:**
  - Embedding provider unavailable in **live** mode: raise explicit `RuntimeError` or fall back to FTS5/keyword ONLY if caller passes `allow_fallback=True` (never silent swallow).
  - Embedding provider missing in **replay** mode: read strictly from `memory_embeddings` / `embedding_cache` inside the source DB; raise `ReplayReferenceError` if a required vector is absent.
  - Dimension mismatch against `memory.embeddings.dimensions`: raise `ValueError`.

---

## 6. Replay, Reconciliation, Provenance & Projection Hooks

- **`ReplayCallJournal` (`llm/replay_attestation.py`):** Embeddings are stored inside `memory_embeddings` in the run SQLite artifact. Under `--replay`, `Memory` performs **zero** HTTP/model embedding calls and reads recorded Q15 vectors directly (or skips vector scoring when `semantics < 30`). `ReplayCallJournal` counts remain unchanged for Semantics 1–29.
- **`Ledger.reconcile()`:** Spec 01 performs zero monetary mutation; `Ledger.reconcile()` must stay identically balanced across all runs.
- **`CausalLinkService` (`causal/`):** No duplicate edge table; lineage edges remain canonical on `memories.parent_memory_ids_json` / `depth` and may be projected read-only into `CausalGraph.tsx` (Spec 07) with node kind `"memory"`.
- **Hash Contract:**
  - `research/hash-contract-v16.json` stays untouched.
  - `research/hashing.py`:
    - `_compatible_extensions(contract)` (`:180-202`): for `hash-contract-v16` and earlier, add `memory_consolidation_state`, `embedding_cache`, `memory_embeddings` to `extension_tables` and `{"memories": {"parent_memory_ids_json", "depth"}}` to `extension_columns` (so migrated v41 DBs pass `verify_hash_contract()` `:338-348` under v16 and earlier without `schema_inventory_sha256` mismatch).
    - `contract_row_filter("schema_migrations", contract)` (`:449-460`): append `36..41` to existing exclusions (`v16`: `NOT IN (36,37,38,39,40,41)`, `v14`: `NOT IN (34..41)`, `v13`: `NOT IN (33..41)`, older: `NOT IN (32..41)`).
    - `load_hash_contract` (`:62`, `range(1, 18)`), `_contract_for_database` (`:78`), and `verify_hash_contract` (`:258,297,330,334`): add `hash-contract-v17`.
  - `research/hash-contract-v17.json` adds `memory_consolidation_state` and `memory_embeddings` to `authoritative_tables`, and `embedding_cache` to `excluded_tables`.
- **API / UI Projections:** Read-only biography/memory endpoints may expose `depth` and `parent_memory_ids` (only for authorized `AccessBasis` views of that agent's memories).

---

## 7. Verification & Test Matrix

| Test File | Case | Expected Outcome |
|---|---|---|
| `tests/test_memory_lineage_v036.py` | **Migration upgrade (`<=35 → 36`)** | `memories` gets `parent_memory_ids_json` (`NULL`), `depth` (`0`); new tables/indexes created; `verify(conn)` passes; re-running `apply_migrations` is idempotent. |
| `tests/test_memory_lineage_v036.py` | **Schema `<=35` read-only compatibility** | Opening an unmigrated v35 DB in `mode=ro` succeeds with `retrieve()`, returns `depth=0`, makes zero writes. |
| `tests/test_memory_lineage_v036.py` | **Entity rollup union (daily + weekly)** | Under `semantics >= 30`, daily compression & both `weekly_rollup`/`weekly_rollup_many` preserve sorted unique `entities_json` (`"self"` first). Under `semantics <= 29`, emits `"[]"`. |
| `tests/test_memory_lineage_v036.py` | **Lineage DAG & cross-agent rejection** | `obs(depth=0) → summary(depth=1) → weekly(depth=2)` sets exact `parent_memory_ids_json` & `depth`; passing another agent's `memory_id` raises `ValueError`. |
| `tests/test_memory_lineage_v036.py` | **`last_accessed_tick` & `WorldState` cache** | Accessed older memory outranks unaccessed newer memory under `semantics >= 30` (both hydrated `WorldState` and cold SQL paths); `tick - m_tick` retained under `<= 29`. Never inverts recency like `generative_agents`. |
| `tests/test_memory_lineage_v036.py` | **Write throttle interval** | `last_access_write_interval_ticks=5` suppresses DB writes within 4 ticks and writes on tick 5. |
| `tests/test_memory_lineage_v036.py` | **Deterministic tie-break** | Equal-score memories sort deterministically by `(-score, -tick, -id)` on both FTS5 and non-FTS5 paths. |
| `tests/test_memory_lineage_v036.py` | **Consolidation cooldown & no-op guard** | `had_new_episodes=False` returns `True` and leaves `empty_streak=0`; two consecutive `had_new_episodes=True, produced_output=False` set `cooldown_until_tick = tick + 16`; valid output resets streak to `0`. |
| `tests/test_memory_lineage_v036.py` | **Embedding cache, Q15 dot & zero-range** | Identical text hits `embedding_cache` (1 encode call); all-equal relevance/importance yields normalized `0` (no `NaN`/ZeroDivisionError); cross-agent embeddings never mix; dimension mismatch raises `ValueError`. |
| `tests/test_memory_lineage_v036.py` | **Config validation bounds** | Rejects `bool` ints, weights not summing to `10000`, `dimensions=10`, empty `model_id` when `enabled=true`. |
| `tests/test_recorded_replay_golden.py` | **v1–v29 replay parity** | Existing golden replays pass byte-for-byte with zero drift on migrated schema v36+ DBs. |
| `tests/test_memory_lineage_v036.py` | **Ledger reconciliation** | `Ledger.reconcile()` reports zero discrepancies after Semantics 30 run with lineage + embeddings enabled. |
