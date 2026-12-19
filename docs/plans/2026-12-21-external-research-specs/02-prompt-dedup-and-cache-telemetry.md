# Spec 02 — Content-Addressed Prompt Dedup, Cache-Hit Telemetry, Canonical Slice Ordering & Adaptive Concurrency

- **Status:** Draft Specification (Phase 2 — implementation-ready)
- **Migration Slot:** `engine/migrations/v037_prompt_dedup_and_cache_telemetry.py` (`SCHEMA_VERSION = 37`, final combined target `41`)
- **Semantics Gate:** `EXTERNAL_RESEARCH_SEMANTICS_VERSION = 30` **ONLY** for `llm.prompt_slices_sort_keys`; storage dedup (`prompt_blobs`), `cached_in_tokens` column, `LLM_STATS.json`, and `AdaptiveSemaphore` are **operational / replay-neutral** across all semantics versions.
- **Hash Contract Impact:** `research/hash-contract-v17.json` (`prompt_blobs`, `prompt_blob_refs` excluded tables; `llm_calls.cached_in_tokens` excluded column)
- **Primary Reference Repos:** `concordia` (`9ecd48c`), `agentsociety` v2 (`e6396ad`)
- **Phased Rollout:** Operational dedup, `LLM_STATS.json`, and `AdaptiveSemaphore` in **Phase A**; `v037` migration + semantics-gated `prompt_slices_sort_keys` in **Phase B**.

---

## 1. Re-Audit Findings & Scope Decisions

Re-checking `llm/gateway.py`, `llm/adapters.py`, `llm/budget.py`, `llm/replay_store.py`, and `agents/prompt_slices.py` against `concordia` and `agentsociety` v2 corrected two assumptions in `deep_research_8_repos.md` and found one new KV-cache busting gap.

### Confirmed, Adjusted, Added, and Dropped vs. `deep_research_8_repos.md`

| Item | Status | Evidence & Rationale |
|---|---|---|
| `llm_calls.cached_in_tokens` column | **Adjusted (New Finding)** | `llm/adapters.py:327-338,411-423,531-542,730-738` already extracts `cached_in_tokens`, and `llm/gateway.py:2275-2276` already persists it **inside `response_json`**. However, `llm_calls` (`engine/schema.py:506-523`) only has boolean `cached INTEGER`. Adding additive `cached_in_tokens INTEGER NOT NULL DEFAULT 0` enables O(N) SQL rollups without parsing JSON blobs. |
| `sort_keys=True` in `agents/prompt_slices.py` | **Confirmed Gap (Gated `>= 30`)** | `agents/prompts.py:342,355,435` uses `sort_keys=True` for authorization hashes, while `render_cognition_and_civic_user_slices()` (`agents/prompt_slices.py:178-242`) has **zero** `sort_keys=True` calls. Changing JSON key order alters prompt bytes & `cache_key`, so **MUST** be gated behind `engine_semantics_version >= 30`. |
| Content-addressed `prompt_blobs` dedup | **Confirmed & Hardened** | Adapted from `concordia/utils/structured_logging.py:36-143` (`ContentStore`, `_DEFAULT_MIN_CHUNK_LENGTH = 50`). Upgraded from 16-hex SHA-256 prefix to **full 64-hex SHA-256** to eliminate collision risk, plus explicit `prompt_blob_refs` mapping table for integrity/GC safety and transparent inflation in `llm/replay_store.py`. |
| Per-role/model `cache_hit_rate` + `LLM_STATS.json` | **Confirmed** | Adapted from `agentsociety` v2 `llm_dispatcher.py:523-562` and `society.py:771-837`. Strictly clamps `cached_in / total_in` into `[0.0, 1.0]` and retains raw counters alongside ratio (handling Anthropic-style usage conventions). |
| `AdaptiveSemaphore` AIMD concurrency | **Confirmed (Opt-In Operational)** | Adapted from `agentsociety` v2 `llm_dispatcher.py:266-419` onto `PriorityProviderGate` (`llm/budget.py:33-92`). Purely operational (live HTTP latency/429 backoff); zero replay/trajectory impact. |
| `SOCIETY_STEP.json` `pending_update` torn-step guard | **Dropped (Redundant)** | `agentsociety` v2 `society.py:176,709` tracks pending step writes in a sidecar file. `agent-economy` already persists `active_tick`, `phase`, `next_phase`, and `phase_state_json` inside transactional `run_meta` (`engine/schema.py:113-115`). |

### Reference-Repo Bugs & Pitfalls Guarded Against

1. **Concordia truncated 16-hex hash IDs (`structured_logging.py:60-85`):** 64-bit truncation introduces birthday-collision risk over long multi-run archives. Spec 02 uses full 256-bit (64-hex) SHA-256 digests and verifies length `= 64` in SQLite `CHECK`.
2. **`agentsociety` v2 `cache_hit_rate` Anthropic denominator quirk (`llm_dispatcher.py:546-562`):** naive `cached / input` can exceed `1.0` when gateways report uncached `prompt_tokens` separately from `cache_read_input_tokens`. Note `AnthropicAdapter` (`llm/adapters.py:540`) already sums `input_tokens + cached_in + cache_write`, and Spec 02 still clamps `max(0.0, min(1.0, cached / total_input))` and emits raw token totals.
3. **`agentsociety` v2 unbounded AIMD ramp (`llm_dispatcher.py:269,406`):** `max_limit=None` can exhaust local sockets/rate limits. Spec 02 requires an explicit finite `max_limit` (default `64`, ceiling `512`) and preserves `ramp_cap = 16`, `backoff_factor = 0.7`, `cooldown_rounds = 3`.
4. **Replay-digest drift:** storing `{"_ref": sha256}` inside `llm_calls.request_json` without inflating inside `_logical_replay_call()` (`llm/replay_store.py:29-45`) would break cross-schema replay digests. Spec 02 inflates blobs transparently before computing `_logical_replay_call()` and `_exact_localized_recorded_row()`.

---

## 2. Exact `agent-economy` Integration Surface

| File | Symbol / Lines | Role in Spec 02 |
|---|---|---|
| `engine/schema.py` | `SCHEMA_VERSION` (`:14`), `llm_calls` DDL (`:506-525`) | Bump to `37` (`41` combined); `llm_calls` gains `cached_in_tokens`. |
| `engine/migrations/registry.py` | `_MIGRATIONS` (`:65-127`) | Register `v037_prompt_dedup_and_cache_telemetry` with `apply_fn=apply`. |
| `agents/prompt_slices.py` | `render_cognition_and_civic_user_slices` (`:178-242`), `assemble_domain_system_prompt` (`:245-456`) | Add keyword `sort_keys: bool = False` (passed `True` only when `llm.prompt_slices_sort_keys` and `engine_semantics_version >= 30`). |
| `llm/gateway.py` | `_log_call` (`:2260-2280`), completion paths (`:968-970,1299-1301,1325-1327`) | Persist `cached_in_tokens` column; when `prompt_dedup.enabled`, replace repeated `system`/`user` strings `>= min_chunk_length` with `{"_ref": sha256}` and record rows in `prompt_blobs` + `prompt_blob_refs`; write `LLM_STATS.json` rollup when `telemetry.enabled`. |
| `llm/replay_store.py` | `_logical_replay_call` (`:29-45`), `_exact_localized_recorded_row` (`:179-242`), `lookup_recorded_call` (`:245-366`) | Add `inflate_prompt_refs(conn, request_json)` helper (no-op if `prompt_blobs` absent on schema `<= 36` DBs); invoke before hashing logical calls or comparing prompts. |
| `llm/budget.py` | `PriorityProviderGate` (`:33-92`) | Optional AIMD concurrency controller adjusting `self.capacity` safely under `self._lock` and waking waiters via `_dispatch_locked()`. |
| `research/hashing.py` | `load_hash_contract` (`:59-101`), `_compatible_extensions` (`:180-202`), `verify_hash_contract` (`:258,297,330,334,338-348`), `contract_row_filter` (`:449-460`) | Register `prompt_blobs`, `prompt_blob_refs` in `_compatible_extensions` `extension_tables` and `{"llm_calls": {"cached_in_tokens"}}` in `extension_columns` for `v16` and earlier; append `36..41` to `schema_migrations` exclusions in `contract_row_filter`; add `hash-contract-v17.json` (excluding `prompt_blobs`, `prompt_blob_refs`, and `llm_calls.cached_in_tokens`). |

> **Implementation-time docs task:** update `docs/README.md` / `tests/test_documentation.py` when `v037` lands.

---

## 3. Data Model & Additive Migration Spec

**File:** `engine/migrations/v037_prompt_dedup_and_cache_telemetry.py`
**Assigned Version:** `37` (`NAME = "prompt_dedup_and_cache_telemetry"`)
**Execution Mode:** `apply_fn=apply`, `verify=verify` (`BEGIN IMMEDIATE`).

```sql
-- Conditional column addition via apply_fn after checking PRAGMA table_info(llm_calls):
--   ALTER TABLE llm_calls
--       ADD COLUMN cached_in_tokens INTEGER NOT NULL DEFAULT 0
--       CHECK(cached_in_tokens >= 0);

-- Idempotent backfill during apply_fn (bounded batching on large DBs):
--   UPDATE llm_calls
--   SET cached_in_tokens = MAX(0, COALESCE(
--       CAST(json_extract(response_json, '$.cached_in_tokens') AS INTEGER), 0))
--   WHERE cached_in_tokens = 0 AND response_json IS NOT NULL
--     AND json_valid(response_json);

CREATE TABLE IF NOT EXISTS prompt_blobs (
    sha256       TEXT PRIMARY KEY CHECK(length(sha256) = 64),
    byte_len     INTEGER NOT NULL CHECK(byte_len >= 0),
    content      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prompt_blob_refs (
    llm_call_id  INTEGER NOT NULL REFERENCES llm_calls(id),
    field_path   TEXT NOT NULL CHECK(field_path IN ('system', 'user')),
    sha256       TEXT NOT NULL REFERENCES prompt_blobs(sha256),
    PRIMARY KEY (llm_call_id, field_path)
);
CREATE INDEX IF NOT EXISTS ix_prompt_blob_refs_sha256
    ON prompt_blob_refs(sha256);
```

### Backward Compatibility (Schema `<= 36` DBs)
- On schema `<= 35/36` read-only DBs, `prompt_blobs`, `prompt_blob_refs`, and `llm_calls.cached_in_tokens` may be absent:
  - `inflate_prompt_refs()` checks once if `prompt_blobs` exists in `sqlite_master`; if absent, returns `request_json` verbatim.
  - Telemetry aggregator checks `PRAGMA table_info(llm_calls)`: uses `cached_in_tokens` column if present, else falls back to `json_extract(response_json, '$.cached_in_tokens')` in read-only mode.
  - Never modifies a stored source DB during replay.
- **Note on backfill & `hash-contract`:** `llm_calls.cached_in_tokens` is excluded in `hash-contract-v17.json` (and absent from `v16`), so backfilling it never alters authoritative hashes. If an existing `v16` DB is opened read-only for replay, zero migration runs.

---

## 4. Configuration & `engine_semantics_version` Gating Contract

Extends the `llm:` YAML section (no collisions with existing `llm.*` keys):

```yaml
llm:
  prompt_dedup:
    enabled: false                    # Operational storage dedup (replay-neutral)
    min_chunk_length: 50              # int, [32, 4096]; strings shorter than this stay inline
  prompt_slices_sort_keys: true       # Active ONLY when engine_semantics_version >= 30
  telemetry:
    enabled: true                     # Operational rollup (replay-neutral)
    stats_filename: "LLM_STATS.json"  # Relative basename only (no path traversal)
  adaptive_concurrency:
    enabled: false                    # Opt-in AIMD on PriorityProviderGate (replay-neutral)
    initial: 10                       # int, [min_limit, max_limit]
    min_limit: 1                      # int, [1, 64]
    max_limit: 64                     # int, [min_limit, 512] (must be finite)
    overload_ratio_threshold: 0.10    # float, (0.0, 1.0]
    slow_latency_ms: 15000            # int or null, >= 100 when set
    backoff_factor: 0.7               # float, (0.1, 0.99]
    ramp_cap: 16                      # int, [1, 64]
    cooldown_rounds: 3                # int, [0, 20]
```

### Validation Bounds & Fail-Closed Rules
- `stats_filename`: must be a simple filename (`Path(name).name == name`, ending `.json`, no `..`, `/`, or `\`) to prevent path traversal outside `run_dir`.
- `min_chunk_length`: strict `int`, `[32, 4096]`.
- `adaptive_concurrency`: strict `min_limit <= initial <= max_limit <= 512`; reject `bool`, `NaN`, `inf`, or `max_limit=None`.

### Replay-Safety Guarantee (`engine_semantics_version <= 29`)
- `prompt_slices_sort_keys` is **hard-gated** by `is_external_research_semantics(config_or_version)` (`>= 30`). Under Semantics `<= 29`, `render_cognition_and_civic_user_slices()` emits exact historical insertion-order JSON so prompt bytes and `cache_key` match v1–v29 recordings verbatim.
- `prompt_dedup`, `telemetry`, and `adaptive_concurrency` do not change prompts, RNG, model outputs, or `events`; inflated `request_json` produces the exact same `_logical_replay_call()` SHA-256 digest whether deduplicated or inline.

---

## 5. Detailed Design, Interfaces & Algorithms

### 5.1 Content-Addressed Prompt Dedup & Inflation

```python
PROMPT_REF_SENTINEL = "_ref"

def store_prompt_blob(conn, text: str, *, min_chunk_length: int = 50) -> str | dict[str, str]:
    """Return inline text if short, else store by 64-hex SHA-256 and return {'_ref': sha}."""
    if len(text) < min_chunk_length:
        return text
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    conn.execute(
        "INSERT OR IGNORE INTO prompt_blobs(sha256, byte_len, content) VALUES (?,?,?)",
        (digest, len(text.encode("utf-8")), text),
    )
    return {PROMPT_REF_SENTINEL: digest}

def inflate_prompt_refs(conn, request_json: str | None, *, has_blob_table: bool) -> str | None:
    """Restore {'_ref': sha256} in system/user fields before replay hashing or diffing.

    Raises ReplayReferenceError if a referenced sha256 blob is missing or corrupt.
    """
    if not request_json or not has_blob_table:
        return request_json
    if '"_ref"' not in request_json:
        return request_json
    doc = json.loads(request_json)
    if not isinstance(doc, dict):
        return request_json
    for field in ("system", "user"):
        val = doc.get(field)
        if isinstance(val, dict) and set(val.keys()) == {PROMPT_REF_SENTINEL}:
            digest = val[PROMPT_REF_SENTINEL]
            if not (isinstance(digest, str) and len(digest) == 64):
                raise ReplayReferenceError(f"invalid prompt_blob ref on {field}")
            row = conn.execute(
                "SELECT content FROM prompt_blobs WHERE sha256=?", (digest,)
            ).fetchone()
            if row is None:
                raise ReplayReferenceError(f"missing prompt_blob {digest} for {field}")
            actual = hashlib.sha256(row[0].encode("utf-8")).hexdigest()
            if actual != digest:
                raise ReplayReferenceError(f"corrupt prompt_blob {digest} (got {actual})")
            doc[field] = row[0]
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
```

- **Important:** When writing `llm_calls.request_json` with `prompt_dedup.enabled: true`, write `prompt_blob_refs(llm_call_id, field_path, sha256)` in the same savepoint as `llm_calls` insert. Verify `cache_key` is ALWAYS computed from the **inflated** prompt bytes (never the `{"_ref": ...}` JSON).
- **Security:** `field_path` is allowlisted (`'system' | 'user'`); `prompt_blobs` content is never executed or interpolated into SQL.

### 5.2 Per-Role & Per-Model `cache_hit_rate` Rollup (`LLM_STATS.json`)

```python
def compute_cache_hit_rate(cached_input: int, total_input: int) -> float:
    """Clamped prompt-prefix cache hit rate in [0.0, 1.0]."""
    if total_input <= 0:
        return 0.0
    return max(0.0, min(1.0, cached_input / total_input))
```

Query aggregates `GROUP BY role, model` over `llm_calls`:
- `calls`, `in_tokens`, `out_tokens`, `cached_in_tokens`, `cost_usd`, `cache_hit_rate`
- Top-level buckets matching `agentsociety` v2 `society.py:808-832`:
  - `schema_version: 1`
  - `models`: per-model totals + `cache_hit_rate`
  - `roles`: per-role totals + `cache_hit_rate`
  - `buckets`:
    - `agent_side`: simulation actor calls (`purpose NOT IN ('oracle','oracle_plan','report_narrative','hermes_selection','commons_selection')`)
    - `helper_side`: `purpose IN ('hermes_selection','commons_selection')` (`ADVISORY_SELECTION_PURPOSES`, `llm/budget.py:19`)
    - `oracle_side`: `purpose IN ('oracle','oracle_plan')`
    - `report_side`: `purpose = 'report_narrative'`
  - `totals`: overall sum + `cache_hit_rate`
  - Written atomically (temp file + `os.replace`) into `run_dir / stats_filename`.

### 5.3 Canonical Key Ordering in `agents/prompt_slices.py`

In `render_cognition_and_civic_user_slices(context: Mapping[str, Any], *, sort_keys: bool = False)`:
- Pass `sort_keys=sort_keys` to every `json.dumps(...)` call at `agents/prompt_slices.py:184,188,192,196,200,204,208,212,221,229,236,240`.
- Callers pass `sort_keys=(bool((config.get("llm") or {}).get("prompt_slices_sort_keys", True)) and is_external_research_semantics(semantics_version))`.

### 5.4 Opt-In `AdaptiveSemaphore` AIMD on `PriorityProviderGate`

Extend `PriorityProviderGate.__init__` (`llm/budget.py:36`) with optional `adaptive_cfg: dict | None = None`:
- When `None` or `enabled=False`: exact existing static-capacity behavior.
- When `enabled=True`:
  - Track `_round_finished`, `_round_overloaded` (HTTP 429 / 503 / timeout), `_round_slow` (`latency_ms > slow_latency_ms` when configured), `_step = 1`, `_cooldown_remaining = 0`.
  - Add `record_outcome(self, *, latency_ms: float, overloaded: bool) -> None` (called in `release` path under `self._lock`).
  - `round_size = max(16, min(self.capacity, 64))`. When `_round_finished >= round_size`:
    - `combined = (_round_overloaded + _round_slow) / _round_finished`
    - If `combined > overload_ratio_threshold`:
      - `self.capacity = max(min_limit, int(self.capacity * backoff_factor))`
      - `_step = 1`, `_cooldown_remaining = cooldown_rounds`
    - Else if `_cooldown_remaining > 0`:
      - `_cooldown_remaining -= 1`
    - Else:
      - `self.capacity = min(max_limit, self.capacity + _step)`
      - `_step = min(_step * 2, ramp_cap)`
    - Reset round counters and invoke `self._dispatch_locked()`.
- Never reduces capacity below `min_limit` (`>= 1`) or drops active in-flight holders.

---

## 6. Replay, Reconciliation, Provenance & Projection Hooks

- **`ReplayCallJournal` & `_logical_replay_call()` (`llm/replay_store.py:29-45`):**
  - `_logical_replay_call(row)` MUST call `inflate_prompt_refs()` on `row["request_json"]` before hashing/canonicalizing, so a deduplicated v37+ recording matches an inline recording byte-for-byte.
  - `_logical_replay_call()` MUST also skip `cached_in_tokens` (matching `hash-contract-v17.json` excluded columns, like `latency_ms` and `created_at`).
- **`Ledger.reconcile()`:** Zero economic/ledger mutations; conservation unchanged.
- **`CausalLinkService`:** No causal edges generated by Spec 02.
- **Hash Contract:**
  - `prompt_blobs`, `prompt_blob_refs` are excluded tables in `hash-contract-v17.json`; `llm_calls.cached_in_tokens` is an excluded column.
  - `research/hashing.py`:
    - `_compatible_extensions(contract)` (`:180-202`): for `hash-contract-v16` and earlier, add `prompt_blobs`, `prompt_blob_refs` to `extension_tables` and `{"llm_calls": {"cached_in_tokens"}}` to `extension_columns` so migrated v41 DBs pass `verify_hash_contract()` (`:338-348`).
    - `contract_row_filter("schema_migrations", contract)` (`:449-460`): append `36..41` to existing exclusions (`v16`: `NOT IN (36,37,38,39,40,41)`, `v14`: `NOT IN (34..41)`, `v13`: `NOT IN (33..41)`, older: `NOT IN (32..41)`).
    - `load_hash_contract` (`:62`, `range(1, 18)`), `_contract_for_database` (`:78`), and `verify_hash_contract` (`:258,297,330,334`): add `hash-contract-v17`.
- **API / UI Projections:** Optional read-only diagnostics endpoint (or run summary artifact) reads `LLM_STATS.json` to display per-role cache hit rates and estimated prefix-cache savings.

---

## 7. Verification & Test Matrix

| Test File | Case | Expected Outcome |
|---|---|---|
| `tests/test_prompt_dedup_v037.py` | **Migration upgrade (`<=36 → 37`)** | `llm_calls.cached_in_tokens` added and backfilled from `response_json`; `prompt_blobs`/`prompt_blob_refs` created; idempotent on re-run. |
| `tests/test_prompt_dedup_v037.py` | **Dedup round-trip & short-string inline** | Strings `< min_chunk_length` stay inline; repeated strings `>= min_chunk_length` store 1 `prompt_blobs` row with 64-hex SHA-256 and multiple `prompt_blob_refs` rows; `inflate_prompt_refs()` returns byte-identical prompt JSON. |
| `tests/test_prompt_dedup_v037.py` | **Missing / corrupt blob rejection** | Missing SHA-256 or altered `prompt_blobs.content` raises `ReplayReferenceError` (never silently passes corrupt prompt). |
| `tests/test_prompt_dedup_v037.py` | **Logical replay digest parity** | `_logical_replay_call()` produces identical SHA-256 for an inline schema v35 row and a deduplicated schema v37 row with identical content. |
| `tests/test_prompt_dedup_v037.py` | **Read-only schema `<=36` compatibility** | Telemetry & replay lookup succeed cleanly on an unmigrated v35 DB in `mode=ro`. |
| `tests/test_prompt_dedup_v037.py` | **`LLM_STATS.json` clamping & buckets** | Handles `total_input == 0` (`0.0`), Anthropic-style `cached > input` (clamped `1.0`), separates `agent_side`/`helper_side`/`oracle_side`/`report_side`, rejects traversal `stats_filename="../evil.json"`. |
| `tests/test_prompt_dedup_v037.py` | **`prompt_slices_sort_keys` gating** | Dict insertion order `{b:1, a:2}` vs `{a:2, b:1}` yields identical serialized slices under `semantics=30` and preserves historical order under `semantics=29`. |
| `tests/test_prompt_dedup_v037.py` | **`AdaptiveSemaphore` AIMD** | Clean rounds ramp `+1, +2, +4, +8, +16` capped at `max_limit`; `>10%` overload backs off `0.7×` floored at `min_limit` and enforces 3-round cooldown; wakes queued waiters via `_dispatch_locked()`. |
| `tests/test_recorded_replay_golden.py` | **v1–v29 replay parity** | All existing golden replays pass byte-for-byte with zero drift. |
| `tests/test_prompt_dedup_v037.py` | **Ledger reconciliation** | `Ledger.reconcile()` reports zero discrepancies (operational-only change). |


---

[📡 free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
