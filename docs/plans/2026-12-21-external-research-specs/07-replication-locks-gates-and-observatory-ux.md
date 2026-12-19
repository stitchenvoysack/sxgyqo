# Spec 07 — Replication Locks, 6-Phase Analysis Gates, Sparse Delta Playback & Observatory UX

**Status:** Implementation-ready specification (Phase 2, aligned to frozen Cross-Package Contract `#11`).  
**Primary Reference Repos:** `agentsociety` (`e6396ad`), `Doxa` (`c14198b`), `ai-town` (`9a1bd4c`), `generative_agents` (`fe05a71`).  
**Schema Slot:** **NO migration** (strictly sidecar artifacts, harness tooling, and frontend Observatory UX; zero `SCHEMA_VERSION` bump).  
**Semantics Gate:** **Replay-neutral / off-trajectory** (zero effect on simulation ticks or semantics `1–30` replay hashes).  
**Hash Contract:** Untouched (`research/hash-contract-v17.json` requires no tables from Spec 07).

---

## 1. Re-Audit Findings & Scope Decisions

### 1.1 Confirmed, Adjusted, Added & Dropped vs. `deep_research_8_repos.md`

| Item | Original Research Claim (`deep_research_8_repos.md`) | Verified Codebase Reality & Scope Decision |
|---|---|---|
| **Pre-registered replication locks (`plan.sha256` + crash-safe SQLite lock)** | Proposed adapting `agentsociety2/society/provenance.py` & `replications.py` (`:173-180`). | **Adjusted (reuse existing infra).** `agent-economy` **already has** `research/process_lock.py` (portable `flock`/`msvcrt` lock), `research/artifacts.py` (`create_batch`, atomic `os.link` `publish_json`, `file_sha256`, `code_identity()`), and `research/study_bundle.py` (SHA-256 ZIP verification). **Decision:** Layer an opt-in `--strict-batch` mode over `experiments/harness.py` and `research/counterfactual_studio.py` adding immutable `plan.json` + `plan.sha256`, cross-seed runtime/config equality checks, `run_manifest.resume.json` non-overwrite marker, and a crash-safe SQLite write lock (`timeout=0, BEGIN IMMEDIATE`, auto-released by OS on driver crash). Preserve `SpendApprovalRequiredError` (`research/counterfactual_studio.py:79,276-292`). |
| **6-phase analysis gates (`gates.py`)** | Proposed adapting `agentsociety2/skills/analysis/harness/gates.py` (`:177-179`). | **Confirmed & Scoped.** Implement opt-in `frame → explore → claims → refine → produce → synthesis` checkpoint validator enforcing `structural_pass AND attestation_pass` for each phase before advancing (`prior_phase_gate_issues`), written to sidecar `gates.json`. |
| **Hierarchical/force `CausalGraph.tsx` layout** | Proposed upgrading `CausalGraph.tsx` from circular layout, citing `Doxa/KnowledgeGraph.tsx` ECharts (`:188,193`). | **Adjusted (zero new npm deps).** Verified `dashboard/package.json` contains **no ECharts** (only `react`, `react-dom`, `react-router`, `@tanstack/react-query`, `recharts`, `three`). **Decision:** Upgrade `dashboard/src/visualizations/CausalGraph.tsx` in pure TypeScript + SVG with (a) deterministic layered DAG layout grouped by `(tick, topological_depth)`, (b) deterministic seeded force-directed mode, (c) edge-relation filtering and pan/zoom, preserving `clampGraphZoom` (`dashboard/tests/causal-graph.test.js`) and the existing `nodes.length > 120` accessible table fallback. |
| **Event-synced timeline scrubbing in `recordedPlayback.js`** | Proposed extending `recordedPlayback.js` (`:193`). | **Confirmed & Scoped.** `dashboard/src/lib/recordedPlayback.js` is currently a 10-line forward clock (`playbackElapsed`, `updatePlayback`). Extend it with `seekPlayback`, `stepPlaybackToEvent`, `clampElapsed`, and event-aligned markers while keeping the exact signatures of `playbackElapsed` and `updatePlayback` (`dashboard/tests/recordedPlayback.test.js`). |
| **Sparse delta export (`compress_sim_storage.py`)** | Proposed packing movement deltas like `generative_agents/reverie/compress_sim_storage.py` (`:189`). | **Added (sidecar derived artifact).** Export keyframe + changed-only tick deltas (`sparse_deltas.json`) for fast Observatory timeline scrubbing without replacing canonical SQLite `effective_presence`. |
| **`ai-town` `compressPath` collinearity pruning** | Listed under Tier B / AI Town wins (`:235`). | **Dropped (already implemented).** `dashboard/src/city/cityNavigation.js:128-129` already prunes collinear road waypoints on BFS shortest paths. Do not re-implement. |
| **`ai-town` binary `HistoricalObject` varint codec** | Listed under Domain 6 (`:191`). | **Skipped / Deferred.** Unnecessary for `agent-economy`'s 3-slot/tick recorded city days (`morning`, `business`, `evening`). Sidecar sparse JSON deltas achieve the bandwidth/scrubbing win with human-readable provenance and zero binary schema drift or `MAX_FIELDS` bugs. |
| **`ai-town` `useHistoricalTime.ts` adaptive clock** | Listed under Domain 6 (`:190`). | **Skipped.** Its forward-only snapshot trimming (`useHistoricalTime.ts:110-117`) breaks backward timeline scrubbing, and it calls `Date.now()` directly inside RAF (`:13`). |
| **Sharded `O_APPEND` JSONL `ReplaySink` / `ReplayReader`** | Listed under AgentSociety wins (`:202`). | **Skipped.** Built for Ray 1M-agent clusters; `agent-economy` already has read-only DuckDB/Parquet rollups (`research/analytics_duckdb.py:1-200`) handling closed WAL-header SQLite DBs cleanly without sidecars. |
| **Concordia `structured_logging_html.py` template renderer** | Mentioned in brief (`concordia`). | **Skipped.** Already covered by `world/narrative_director.py` (`render_dossier_html`) and `dashboard/`. |

### 1.2 Reference-Repo Bugs & Pitfalls Guarded Against

| Reference Bug | Exact Source | Guard in Spec 07 |
|---|---|---|
| Hardcoded ECharts colors (`#ffffff`, `#1d2d3a`, `#cbd7e3`) | `Doxa/client/src/components/KnowledgeGraph.tsx:22-24,39-40,49` | Use **paired `--ae-*` CSS custom properties** from `dashboard/src/design/tokens.css` (`--ae-surface-1`, `--ae-text-hi`, `--ae-text-2`, `--ae-border`, `--ae-accent`) so light and dark themes both clear WCAG AA (`>= 4.5:1` body, `>= 3:1` non-text) per `docs/lessons.md`. |
| Unindexed full-dict rewrite & destructive `shutil.rmtree` | `generative_agents/reverie/compress_sim_storage.py:29-56`, `reverie.py` | Key sparse deltas explicitly by `tick` + `keyframe_interval_ticks`; publish exclusively via `research/artifacts.py` `publish_json` (never overwrite or delete source runs). |
| Off-by-one `>= MAX_FIELDS` & `Date.now()` leaks | `ai-town/convex/engine/historicalObject.ts:81`, `useHistoricalTime.ts:13` | Pass explicit monotonic `now` into playback helpers; avoid binary field-count tables entirely. |
| Forward-only interval trimming breaks seeking | `ai-town/src/hooks/useHistoricalTime.ts:110-117` | Keep full bounded event index array so users can scrub backward and forward freely. |
| Missing `run_manifest.resume.json` check or silent overwrite | `agentsociety/.../provenance.py`, `replications.py:187` | Reject resumed attempts from strict-batch finalization when `run_manifest.resume.json` exists; record failures without deleting prior attempt directories. |
| `AgentSociety` `replications.py` using `psutil` hard dependency | `agentsociety/.../replications.py:308` | Use SQLite crash-safe lock (`timeout=0, BEGIN IMMEDIATE`) + existing `research/process_lock.py` (zero new Python dependency). |
| Unseeded force layout jitter | Generic force-graph pitfall | Seed initial node coordinates deterministically by sorted `kind:id` and run fixed iteration count (`FORCE_ITERATIONS = 120`) with deterministic spring/repulsion math — zero `Math.random()`. |

---

## 2. Exact `agent-economy` Integration Surface

| Existing Path | Symbol / Lines | Role in Spec 07 |
|---|---|---|
| `experiments/harness.py` | `load_spec` (`:50-72`), `run_experiment` (`:101-150`) | Add opt-in `strict_batch: bool = False` wrapper invoking `StrictBatchCoordinator`. Default behavior unchanged. |
| `run.py` | `--experiment` (`:12,131,201,482`) | Add `--strict-batch` CLI flag forwarded to `run_experiment`. |
| `research/counterfactual_studio.py` | `SpendApprovalRequiredError` (`:79`), `enforce_spend_boundary` (`:276-292`) | Preserve spend gate inside strict-batch sweeps; opt-in strict-batch lock wraps batch execution. |
| `research/process_lock.py` | `process_lock`, `ProcessLockBusy` (`:8-46`) | Existing OS file lock retained; complemented by batch-level SQLite `BEGIN IMMEDIATE` lock for crash recovery. |
| `research/artifacts.py` | `digest_json` (`:14`), `json_bytes` (`:18`), `file_sha256` (`:23`), `publish_json` (`:51`), `code_identity` (`:86`), `create_batch` (`:103`) | Reused directly for atomic `plan.json` / `plan.sha256` / `gates.json` / `sparse_deltas.json` publication (`allow_nan=False`, `os.link`). |
| `research/study_bundle.py` | `export_study_bundle` (`:98-172`), `_name` (`:35-45`), `_linked` (`:48-51`) | Reuse safe portable member path & symlink rejection when bundling `plan.json`, `plan.sha256`, `gates.json`. |
| `research/analytics_duckdb.py` | `open_readonly_duckdb` (`:154-190`), `export_run_parquet_rollup` (`:193`) | Reused for read-only cross-seed verification queries without creating SQLite `-wal`/`-shm` sidecars. |
| `research/strict_batch.py` | *(new)* | `create_strict_plan()`, `verify_strict_plan()`, `acquire_batch_lock()`, `execute_strict_batch()`, `verify_completed_runs()`. |
| `research/analysis_gates.py` | *(new)* | 6-phase `frame → explore → claims → refine → produce → synthesis` gate evaluator (`structural_pass AND attestation_pass`). |
| `research/sparse_delta.py` | *(new)* | Read-only exporter converting `effective_presence` + key events into keyframed sparse JSON deltas (`sparse_deltas.json`). |
| `dashboard/src/visualizations/CausalGraph.tsx` | `clampGraphZoom` (`:10`), `CausalGraph` (`:12-69`) | Upgrade circular SVG layout to deterministic layered DAG + seeded force layout, pan, edge-relation filter, keyboard navigation. Keep `clampGraphZoom` exported verbatim. |
| `dashboard/src/workspaces/MultiverseDiffWorkspace.tsx` | `<CausalGraph>` (`:19,894`) | Consumer of `CausalGraph` (backward-compatible props; new layout/filter props optional). |
| `dashboard/src/workspaces/InvestigationsWorkspace.tsx` | `<CausalGraph>` (`:15,351`) | Consumer of `CausalGraph` (backward-compatible props). |
| `dashboard/src/lib/recordedPlayback.js` | `playbackElapsed` (`:2`), `updatePlayback` (`:7`) | Extend with `seekPlayback`, `stepPlaybackToEvent`, `buildEventMarkers`; keep existing signatures unchanged. |
| `dashboard/src/city/CityScene.ts` | imports `recordedPlayback.js` (`:12`) | Consumer of continuous playback clock; zero change to citizen gait/road logic. |
| `dashboard/src/components/LiveCity.tsx` | imports `recordedPlayback.js` (`:11`) | Mounts event-synced scrubber bar, illustrative-route disclosure strip, and keyboard seek shortcuts. |
| `dashboard/src/city/cityNavigation.js` | `NAV_CLEARANCE = 2.6` (`:4`), `createRoadLayout` (`:8`), collinear pruning (`:128-129`) | **Read-only invariant**: shared street plan between renderer and walkers; never bypassed. |
| `dashboard/src/city/cityStreets.js` | `planCityStreets` (`:4-6`) | **Read-only invariant**: delegates directly to `createRoadLayout(instances).scenery`. |
| `dashboard/src/city/cityMotion.js` | `createCityDay` (`:5`), `citizenPose` (`:49`) | **Read-only invariant**: holds disconnected itineraries, no building-crossing shortcuts. |
| `dashboard/src/city/CityCitizens.ts` | `CityCitizens` (`:12-50`) | **Read-only invariant**: articulated instanced citizens with stride/heading animation and bounded phone scale (`1..2.4`). |
| `dashboard/src/components/CitizenBiographyDrawer.tsx` | `CitizenBiographyDrawer` (`:72-250`) | Reference surface for `docs/lessons.md` dual-theme contrast discipline. |
| `dashboard/src/design/tokens.css` | `:root` dark tokens (`:27-45`), `[data-theme="light"]` (`:192-229`) | Mandatory `--ae-*` surface/text/border pairs for all new Observatory UI chrome. |
| `dashboard/package.json` | `scripts` (`:6-15`) | Uses `pnpm --dir dashboard test`, `typecheck`, `build`, `licenses:check`, `exec playwright test` (no `lint` script configured). |

*Note on documentation:* Updating `docs/README.md` and `tests/test_documentation.py` is an implementation-time task (do not modify them now).

---

## 3. Data Model & Additive Migration Spec

**NO SQLite schema migration is required.** `SCHEMA_VERSION` stays at `41` (assigned to Spec 06's `v041_social_trust_and_hot_v2.py`). Spec 07 creates only **sidecar files** inside the batch/report directory and ephemeral SQLite lock files:

### 3.1 Strict-Batch Directory Layout (Sidecar Only)

```text
<data_root>/<key[:24]>/<manifest12>-<batch12>/
├── manifest.json                 # existing research/artifacts.py claim
├── plan.json                     # frozen spec, seeds, config sha256, code_identity(), temperatures
├── plan.sha256                   # sha256 hex of plan.json (verified on every read/resume)
├── execution.lock.sqlite3        # crash-safe single-writer lock (timeout=0, BEGIN IMMEDIATE)
├── gates.json                    # 6-phase gate checkpoints (if require_gates=true)
└── runs/
    └── <seed>/
        ├── attempt-1/
        │   ├── run_manifest.json
        │   ├── run_manifest.resume.json   # written ONLY on resume; disqualifies strict completion
        │   └── exit.json
        └── completed.json        # {attempt, manifest_sha256, code_identity_sha256}
```

### 3.2 Sparse Delta Export Format (`sparse_deltas.json`)

```json
{
  "schema": "manyworld-sparse-delta-v1",
  "source_db_sha256": "<64-hex>",
  "keyframe_interval_ticks": 10,
  "max_tick": 40,
  "illustrative_routes": true,
  "keyframes": {
    "0": {
      "presence": {"1": [10, 12, 10], "2": [14, 14, 14]},
      "events": []
    }
  },
  "deltas": {
    "1": {
      "presence": {"1": [10, 15, 10]},
      "events": [{"id": 42, "kind": "bank_run", "importance": 1.0}]
    }
  }
}
```

- `presence[agent_id]` stores `[morning_place_id, business_place_id, evening_place_id]` (or `null` for missing/anonymized slots — strictly respecting `privacy_aggregate` `agent_id: null` omission from `dashboard/src/lib/liveCity.js:19-21`).
- Only agents whose tuple changed since `tick - 1` appear in `deltas[tick].presence` (except keyframes every `keyframe_interval_ticks` for `O(interval)` random seeking).
- `illustrative_routes: true` explicitly propagates the `docs/lessons.md` disclosure requirement into downstream viewers.

### 3.3 Backward Compatibility (Reading Schema `<= 35` DBs)

- `research/sparse_delta.py` reads `effective_presence` and `events` strictly via `open_read_only_connection`; if `effective_presence` is absent (very old DB), it emits an empty `keyframes`/`deltas` document with `"presence_available": false` rather than crashing.
- `CausalGraph.tsx` keeps existing `{nodes, edges, selected, onSelect}` props required and all new layout/filter props optional so `MultiverseDiffWorkspace.tsx` and `InvestigationsWorkspace.tsx` remain compatible with historical API responses.
- `recordedPlayback.js` preserves `playbackElapsed(clock, now)` and `updatePlayback(clock, next, now)` exactly.

---

## 4. Configuration & `engine_semantics_version` Gating Contract

### 4.1 Exact YAML Keys, Defaults & Validation Bounds

```yaml
research:
  strict_batch:
    enabled: false             # bool; opt-in --strict-batch mode
    max_run_attempts: 1        # int in [1, 10]
    require_gates: false       # bool; enforce 6-phase gates.json before final synthesis
    lock_timeout_s: 0.0        # float in [0.0, 300.0]; 0.0 = fail immediately if locked
  sparse_delta:
    enabled: false             # bool; write derived sparse_deltas.json after run/export
    keyframe_interval_ticks: 10 # int in [1, 100]
```

### 4.2 Validation Rules (Fail Closed)

- Reject booleans for `max_run_attempts` / `keyframe_interval_ticks` / `lock_timeout_s`.
- Reject `plan.json` if `plan.sha256` mismatches or any frozen input file is a symlink or outside the batch directory (reusing `_linked`/`_name` checks from `research/study_bundle.py:35-51`).
- Reject duplicate seeds, negative seeds, or seeds outside uint32 `[0, 2**32 - 1]`.
- Preserve `SpendApprovalRequiredError`: `strict_batch.enabled: true` never bypasses `enforce_spend_boundary()` (`research/counterfactual_studio.py:276-292`).

### 4.3 Replay-Safety Guarantee

- Spec 07 introduces **zero** changes to `engine/`, `world/`, or `agents/` tick execution.
- Replay hashes for `engine_semantics_version` `1–30` are **100% invariant** whether `strict_batch` or `sparse_delta` is enabled or disabled.

---

## 5. Detailed Design, Interfaces & Algorithms

### 5.1 Pre-Registered Replication Locks (`research/strict_batch.py`)

```python
@dataclass(frozen=True)
class StrictPlan:
    schema_version: int            # 1
    registered_at: str             # ISO-8601 UTC
    configuration_sha256: str      # SHA-256 of canonical config + overrides
    code_identity_sha256: str      # from research.artifacts.code_identity()
    seeds: tuple[int, ...]         # distinct uint32 seeds
    arms: tuple[str, ...]
    ticks: int
    max_run_attempts: int
    require_gates: bool
    llm_temperatures: dict[str, float]  # stripped of any API keys/URLs with creds

def create_strict_plan(batch_dir: Path, spec: dict, *, max_run_attempts: int = 1,
                       require_gates: bool = False) -> StrictPlan: ...
def verify_strict_plan(batch_dir: Path) -> StrictPlan: ...

@contextmanager
def acquire_batch_lock(batch_dir: Path, *, timeout_s: float = 0.0):
    """Process-scoped SQLite BEGIN IMMEDIATE lock; OS releases automatically on crash."""
    lock_path = batch_dir.resolve() / "execution.lock.sqlite3"
    if lock_path.is_symlink():
        raise ValueError("batch lock must not be a symbolic link")
    conn = sqlite3.connect(str(lock_path), timeout=max(0.0, float(timeout_s)),
                           isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
    finally:
        try:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
        finally:
            conn.close()

def verify_completed_runs(batch_dir: Path) -> list[Path]: ...
```

**Verification invariants on `verify_completed_runs()`:**
1. `file_sha256(batch_dir / "plan.json") == (batch_dir / "plan.sha256").read_text().strip()`.
2. Every seed slot has `completed.json` referencing a valid `attempt-<N>` directory (non-symlink, regex `^attempt-[1-9][0-9]*$`).
3. **No `run_manifest.resume.json`** exists inside any counted attempt (resumed runs remain preserved on disk for forensic inspection per `docs/lessons.md`, but cannot silently satisfy a strict replication claim).
4. Identical `(code_identity_sha256, llm_settings, execution_settings, runtime_fingerprint)` across all seeds (excluding `seed`/`PYTHONHASHSEED`).
5. Preserve runtime source checkout rule (`docs/lessons.md`): verify `code_identity()` matches the registered `code_identity_sha256` before starting each attempt.

### 5.2 6-Phase Analysis Gates (`research/analysis_gates.py`)

Exact phase order (mirroring `agentsociety/.../gates.py`):

```python
PHASE_ORDER = ("frame", "explore", "claims", "refine", "produce", "synthesis")

@dataclass(frozen=True)
class GateCheckpoint:
    phase: str
    structural_pass: bool
    attestation_pass: bool
    gate_pass: bool               # structural_pass and attestation_pass
    structural_issues: tuple[str, ...]
    attestation_issues: tuple[str, ...]
    completed_at: str | None

def prior_phase_gate_issues(state: dict, target_phase: str) -> list[dict]: ...
def evaluate_gate(phase: str, *, state: dict, structural_result: dict,
                  attestation: dict | None = None) -> dict: ...
def gate_status(state: dict) -> dict: ...
```

- Every phase requires `structural_pass == True` **AND** `attestation_pass == True` (`gate_pass`).
- Advancing to phase `k` checks `prior_phase_gate_issues` across all phases `0..k-1`; any missing/blocked prior gate emits `prior_phase_gate_blocked` and prevents promotion to `synthesis`.
- Persisted atomically to `gates.json` via `publish_json` (or new immutable revision `gates.<rev>.json` when re-evaluated, preserving audit history).

### 5.3 Sparse Delta Exporter (`research/sparse_delta.py`)

```python
def export_sparse_deltas(
    db_path: str | Path,
    destination: str | Path,
    *,
    keyframe_interval_ticks: int = 10,
) -> dict[str, Any]: ...

def reconstruct_presence_at_tick(doc: dict[str, Any], tick: int) -> dict[str, list[int | None]]:
    """Reconstruct exact presence map at `tick` in O(keyframe_interval_ticks)."""
```

- Opens `db_path` strictly read-only (`open_read_only_connection`).
- Never leaks `privacy_aggregate` rows (`agent_id IS NULL` skipped).
- Validates `destination` is not a symlink and does not overwrite an existing file (`publish_json`).

### 5.4 Zero-New-Dep `CausalGraph.tsx` Upgrade (`dashboard/src/visualizations/CausalGraph.tsx`)

Keep existing exports (`clampGraphZoom`, `CausalGraph`) and add optional props:

```tsx
export type GraphLayoutMode = "dag" | "force" | "circle";

export function CausalGraph({
  nodes,
  edges,
  selected,
  onSelect,
  layout = "dag",
  enabledRelations,
  onToggleRelation,
}: {
  nodes: CausalNode[];
  edges: CausalEdge[];
  selected: string | null;
  onSelect: (ref: StableReference) => void;
  layout?: GraphLayoutMode;
  enabledRelations?: ReadonlySet<string>;
  onToggleRelation?: (relation: string) => void;
})
```

- **`layout="dag"` (default):** Assign layer `col` by sorted unique `node.tick` (monotonic left→right causal time arrow), and row `y` by deterministic topological barycenter pass (2 sweeps, tie-break by `kind:id`) to minimize crossings. Self-contained pure TS (~70 lines, zero deps).
- **`layout="force"`:** Deterministic initial circle sorted by `kind:id`, fixed `FORCE_ITERATIONS = 120` Fruchterman-Reingold step with clamped displacement (`maxStep = 18`), zero `Math.random()`.
- **`layout="circle"`:** Preserves existing circular geometry for quick comparison.
- **Pan & zoom:** Keep `clampGraphZoom` (`[0.7, 1.8]`, `0.2` rounded step) + pointer drag panning + keyboard arrow/reset controls (`aria-label` on every button).
- **Edge-relation filtering:** Accessible toggle chips for distinct `edge.relation` values (`delivered`, `observed`, `cited`, `motivated`, `triggered`, `settled`, `inferred`), hiding filtered edges without discarding nodes unless isolated toggle is requested.
- **Large-state fallback:** Keep existing `nodes.length > 120 || typeof SVGSVGElement === "undefined"` accessible table fallback.
- **Dual-theme contrast (`docs/lessons.md`):** Zero hardcoded hexes! Style nodes, edges, arrow markers, labels, and active-selection rings exclusively with `--ae-surface-1`, `--ae-surface-2`, `--ae-text-hi`, `--ae-text`, `--ae-text-2`, `--ae-border`, `--ae-accent`, `--ae-wash-accent` (`dashboard/src/design/tokens.css`). Verify rendered contrast `>= 4.5:1` for text and `>= 3:1` for strokes/borders in **both** dark and `[data-theme="light"]` at desktop (`1280×800`) and phone (`390×844`) widths.

### 5.5 Event-Synced Timeline Scrubbing (`dashboard/src/lib/recordedPlayback.js`)

Preserve `playbackElapsed(clock, now)` and `updatePlayback(clock, next, now)` verbatim, and add pure helpers:

```js
/** Clamp presentation elapsed time into [0, durationMs]. */
export function clampElapsed(elapsed, durationMs) { ... }

/** Seek cleanly without changing playing/speed state. */
export function seekPlayback(clock, targetElapsed, durationMs, now) {
  const clamped = clampElapsed(targetElapsed, durationMs);
  return { ...clock, elapsed: clamped, startedAt: clock.startedAt !== null ? now : null };
}

/** Build sorted, normalized scrub markers from recorded tick events. */
export function buildEventMarkers(events, { maxTick, durationMs }) { ... }

/** Jump to the previous or next event marker relative to current elapsed. */
export function stepPlaybackToEvent(clock, markers, direction, durationMs, now) { ... }
```

### 5.6 Non-Negotiable `docs/lessons.md` 3D City Invariants

Every Observatory playback change MUST preserve all three lessons from `docs/lessons.md`:
1. **Theme-aware contrast:** Pair surface and text `--ae-*` tokens on the scrubber bar, event-marker tooltips, graph controls, and `CitizenBiographyDrawer`. Check secondary labels, badges, and input placeholders in both light and dark themes at desktop and phone widths.
2. **Recognizable animated citizens:** Verify `CityCitizens` (`dashboard/src/city/CityCitizens.ts:42-50`) retains articulated body parts and bounded scale (`1..2.4`) and prove both translation and stride animation in rendered playback (not static pulses).
3. **Shared street plan & illustrative route label:** All movement stays routed through `cityNavigation.js` (`createRoadLayout`, `NAV_CLEARANCE = 2.6`, `cityStreets.js`), holding disconnected itineraries in `cityMotion.js:39-44`, with a permanent visible label stating routes are **illustrative** rather than measured travel.

---

## 6. Replay, Reconciliation, Provenance & Projection Hooks

- **`Ledger.reconcile()`:** Zero simulation or ledger code touched; all batch runs inherit existing `execute_attempt` / `verify_attempt` reconciliation checks.
- **`ReplayCallJournal`:** Untouched. `--strict-batch` enforces that `run_manifest.resume.json` cannot slip into strict replication claims.
- **`CausalLinkService`:** `CausalGraph.tsx` consumes existing `CausalNode` / `CausalEdge` payloads from `MultiverseDiffWorkspace.tsx` and `InvestigationsWorkspace.tsx` (including Spec 01 memory lineage and Spec 06 Commons causal links when present).
- **`hash-contract`:** Zero schema/hash changes required for Spec 07.
- **`research/study_bundle.py`:** Extend `_inventory` (implementation time) to include `plan.json`, `plan.sha256`, `gates.json`, and optional `sparse_deltas.json` inside exported study ZIPs with SHA-256 verification.
- **API / UI:** No new mutating API endpoints; scrubber operates strictly on client-side presentation time (`playbackElapsed` is never a simulation tick or world command).

---

## 7. Verification & Test Matrix

| Test Category | Target Suite / Command | Cases Covered |
|---|---|---|
| **Strict-batch lock & provenance** | `.venv/bin/python -m pytest -q tests/test_strict_batch.py` | `plan.json` + `plan.sha256` match passes; tampered `plan.json` rejected; symlink input rejected; concurrent second writer raises `sqlite3.OperationalError` (`timeout=0`); crashed writer releases OS lock automatically; `run_manifest.resume.json` disqualifies strict completion; mismatched `code_identity_sha256` across seeds rejected; paid provider still raises `SpendApprovalRequiredError`. |
| **6-phase analysis gates** | `.venv/bin/python -m pytest -q tests/test_analysis_gates.py` | Full `frame → synthesis` passes when both `structural_pass` & `attestation_pass` are true; missing attestation blocks phase; jumping ahead triggers `prior_phase_gate_blocked`; `gates.json` serialized strictly (`allow_nan=False`). |
| **Sparse delta export & reconstruction** | `.venv/bin/python -m pytest -q tests/test_sparse_delta.py` | `reconstruct_presence_at_tick(doc, t)` matches full `effective_presence` for every tick `0..max_tick` (keyframes & mid-interval); unchanged agents omitted in non-keyframe deltas; `privacy_aggregate` (`agent_id IS NULL`) never leaked; schema `<= 35` / missing table degrades gracefully; source DB untouched (zero `-wal`/`-shm` sidecars). |
| **Harness parity** | `.venv/bin/python -m pytest -q tests/test_experiments_harness.py` (or existing harness test) | Default `run_experiment()` without `--strict-batch` behaves identically; `--strict-batch` writes `plan.json`/`plan.sha256` and verifies completed runs. |
| **CausalGraph unit** | `pnpm --dir dashboard test` (`dashboard/tests/causal-graph.test.js`) | Existing `clampGraphZoom` exact-bound test passes; DAG layout assigns monotonic `x` by `tick`; force layout produces identical coordinates across repeated calls (zero `Math.random()`); relation filter hides targeted edges; `>120` nodes triggers table fallback. |
| **RecordedPlayback unit** | `pnpm --dir dashboard test` (`dashboard/tests/recordedPlayback.test.js`) | Existing continuous-clock test passes; `seekPlayback` clamps `[0, durationMs]` and preserves `speed`; `stepPlaybackToEvent` jumps forward/backward accurately; empty marker list is a safe no-op. |
| **3D city invariants** | `pnpm --dir dashboard test` (`city-streets.test.js`, `city-navigation.test.js`, `cityMotion.test.js`) | Shared road plan unchanged; `NAV_CLEARANCE = 2.6` respected; disconnected itineraries held; collinear pruning still passes. |
| **Dashboard typecheck & build** | `pnpm --dir dashboard typecheck && pnpm --dir dashboard run licenses:check` | Zero TypeScript errors; zero new npm dependencies introduced (third-party notices unchanged). For build verification without overwriting committed `server/static/`, use a temp `--outDir`. *(Note: no dashboard `lint` script exists.)* |
| **Playwright dual-theme & mobile E2E** | `pnpm --dir dashboard exec playwright test` | Inspect `CausalGraph` (DAG/force/filter/keyboard focus), scrubber bar, and `CitizenBiographyDrawer` in **both dark and `[data-theme="light"]`** at **desktop (`1280×800`) and phone (`390×844`)** widths verifying contrast (`>= 4.5:1` body, `>= 3:1` non-text), secondary labels, badges, placeholders, illustrative-route disclosure label, and animated `CityCitizens` translation + stride across scrubbed frames (`docs/lessons.md`). |
