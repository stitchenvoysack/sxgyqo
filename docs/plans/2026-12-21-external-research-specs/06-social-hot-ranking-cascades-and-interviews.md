# Spec 06 — Commons Hot Ranking v2, Directed Trust, Cascade Metrics, Non-Mutating Interviews & Read-Only Q&A

**Status:** Implementation-ready specification (Phase 2, aligned to frozen Cross-Package Contract `#11`).  
**Primary Reference Repos:** `oasis` (`d893432`), `Doxa` (`c14198b`), `concordia` (`9ecd48c`).  
**Schema Slot:** `v041_social_trust_and_hot_v2.py` (`SCHEMA_VERSION = 41`, using `apply_fn` + `verify`).  
**Semantics Gate:** `EXTERNAL_RESEARCH_SEMANTICS_VERSION = 30` (`engine/semantics.py`).  
**Hash Contract:** `research/hash-contract-v17.json` (`extends_contract: "hash-contract-v16"`).

---

## 1. Re-Audit Findings & Scope Decisions

### 1.1 Confirmed, Adjusted, Added & Dropped vs. `deep_research_8_repos.md`

| Item | Original Research Claim (`deep_research_8_repos.md`) | Verified Codebase Reality & Scope Decision |
|---|---|---|
| **Commons `kind="hot"` ranking** | Claimed `agents/commons_selection.py` is strictly `chronological` and proposed adding `kind="hot"` (`:134`). | **Adjusted (major finding).** `world/commons.py:290-330` (`_feed`) and `world/commons.py:540-605` (`public_overview`) **already implement** `kind="hot"` using linear `reactions * 1000 + replies * 500 - age`. `engine/migrations/v014_commons.py:75-84,199-200` already creates `commons_feed_policies` with `algorithm IN ('chronological','hot')` and seeds `('hot', 1, 'hot', '{"reaction":1000,"reply":500,"recency":-1}', 0, 1)`, though `world/commons.py:327,601` **ignores `weights_json`**. Only `agents/commons_selection.py:20` hardcodes `kind="chronological"`. Moreover, `world/commons.py:231` defines four reaction types (`like`, `agree`, `disagree`, `insightful`), not likes/dislikes. **Decision:** Seed a **`hot` v2** policy row (`active=0`, `created_tick=0`) in `commons_feed_policies`, make `_feed` and `public_overview` honor `weights_json` under `engine_semantics_version >= 30`, implement a tick-based log-damped formula separating reaction types plus `repost`/`quote` boosts, and add an opt-in `feed_kind` argument in `agents/commons_selection.py`. Keep `hot` v1 untouched for semantics `<= 29`. |
| **Cascade virality metrics** | Proposed adding `depth`, `scale`, `max_breadth`, `structural_virality`, normalized RMSE (`:133-134`). | **Confirmed & Scoped.** Add pure read-only functions in `research/emergence_diagnostics.py` alongside existing coupling gain `γ` (`CouplingGainResult`). Compute over `commons_entries` (`root_entry_id`, `parent_entry_id`, `entry_type`) and optional `information_items.parent_item_id`, without mutating any run DB. |
| **Directed asymmetric trust edges** | Proposed directed trust modifier on `social_ties` (`:139-141`). | **Adjusted (integer-bps safety).** `social_ties` (`engine/schema.py:404-411`) is strictly undirected (`lo, hi = min, max`) with `weight REAL` and is heavily coupled across `world/newsroom.py:740-830`, `world/commons.py:784-795`, `engine/families.py:51,413`, and `engine/lifecycle.py:687`. Mutating `social_ties` would risk breaking semantics `<= 29` replay and pool signatures. **Decision:** Add a separate additive table **`social_trust_edges`** storing integer basis points (`0..10000`, lazy neutral `5000`) and always reclassifying `rel_type` after decay. |
| **Contagion formula** | Cited `Doxa/WorldEventScheduler.py:216-368` `spread = base * contagion_rate * rec.trust`. | **Adjusted (conservation safety).** `Doxa`'s formula adds unconserved floats directly into neighbor portfolios (`WorldEventScheduler.py:361-364`). **Decision:** Never mutate balances or mint value via contagion. Under `engine_semantics_version >= 30`, use directed `social_trust_edges` solely as a **bounded belief/rumor propagation weight** (and optional read-only exposure weight for `ReflexSpec` in Spec 03) — all monetary outcomes remain strictly ledger-mediated in `engine/`. |
| **Non-mutating `INTERVIEW` probe** | Cited `oasis/social_agent/agent.py:197-249` (`:140-141`). | **Confirmed (strictly sidecar).** Implement as a read-only CLI/research helper reading agent memory via `open_read_only_connection` / `_ReadOnlyStore`, never writing to the run DB or replay hashes, writing strictly to sidecar JSONL files. |
| **Psychometrics (`cronbach_alpha`, `icc_one_way`)** | Mentioned in Pkg 7 / Domain 5 (`:39,178`). | **Added to Spec 06** alongside `INTERVIEW` questionnaires so survey batteries and internal-consistency scoring ship as one cohesive sidecar analysis module. Replace `NaN` returns with `None` for strict JSON (`allow_nan=False`). |
| **Read-only post-hoc Q&A (`DoxaChatbot`)** | Cited `Doxa/server/engine/chatbot/DoxaChatbot.py` (`:192`). | **Path Corrected & Added.** Actual reference path is `Doxa/server/engine/DoxaChatbot.py`. Wrap a bounded multi-turn (`max_turns <= 8`) Q&A loop strictly over `world/narrative_director.py`'s `_ReadOnlyStore` + `CommunicationPolicy` (`AccessBasis` deny-by-default), gated by `SpendApprovalRequiredError` for paid providers. |
| **Diurnal wake curves (`oasis`)** | Mentioned in Domain 4 (`:160`). | **Dropped / Out of Scope for Spec 06.** Belongs to scheduler wake routing (`agents/scheduler.py`, Spec 03's interrupt mask surface) rather than social ranking or sidecar interviews. |
| **PyTorch/Transformer recsys (`oasis` `TWITTER`/`TWHIN`)** | Already Tier C skip (`:46,263`). | **Skipped.** Zero ML/GPU dependencies permitted. |

### 1.2 Reference-Repo Bugs & Pitfalls Guarded Against

| Reference Bug | Exact Source | Guard in Spec 06 |
|---|---|---|
| Leftover `pdb.set_trace()` traps (6 sites) | `oasis/oasis/social_platform/recsys.py:564-565,579-580`, `graph.py:40` (and `160-289`) | Pure deterministic Python stdlib + `numpy` (optional already in `emergence_diagnostics.py`); zero interactive debuggers. |
| Wall-clock Unix epoch in hot score (`datetime(1970,1,1)`) | `oasis/oasis/social_platform/recsys.py:189-195` | Use integer simulation `created_tick` (never `datetime.now()` / wall clock). |
| Hardcoded `271.8` decay yielding `log(<=0)` | `oasis/oasis/social_platform/recsys.py:470-472` | Clamp `max(abs(net), 1)` for `log10` and linear tick offset `created_tick / decay_ticks`; total score finite for all ticks `>= 0`. |
| Seen-by-any-user filter bug (`if trace['user_id']`) | `oasis/oasis/social_platform/recsys.py:786-789` | Filter strictly per `viewer_agent_id` via existing `commons_feed_impressions` queries. |
| `interview_record=True` logs assistant reply as `role=USER` | `oasis/oasis/social_agent/agent.py:205-234` | Never write interview prompts or replies into agent memory or `comm_messages`; preserve explicit `{"role": "assistant", "content": ...}` in sidecar JSONL only. |
| `PRAGMA synchronous = OFF` & `asyncio.sleep(0.1)` polling | `oasis` `platform.py:84`, `channel.py:62-71` | Never alter SQLite durability pragmas; sidecar writers use atomic flush + `research/artifacts.py` `publish_bytes`/`os.link`. |
| Blocking `sqlite3.connect` inside `async def` | `oasis` `agent_environment.py:73,90,124-127` | Use existing synchronous `Store` / `_ReadOnlyStore` (or `asyncio.to_thread` for CLI read-only probes). |
| Decay fails to reclassify `rel_type` | `Doxa/server/engine/relations/RelationGraph.py:96-106` | Route **every** trust write (including `decay_all`) through a single `_classify_rel_type(trust_bps, cfg)` helper. |
| Duplicate shadowed `class WorldEventScheduler` & float contagion leak | `Doxa/server/engine/events/WorldEventScheduler.py:66,235,355-368` | Single `DirectedTrustService` class; integer-bps trust only; zero portfolio/balance mutation. |
| `NaN` emitted on degenerate psychometric inputs | `concordia/examples/concordia_island/analysis/psychometrics.py:70-108` | Return `None` instead of `float('nan')` so `json.dumps(..., allow_nan=False)` (`research/artifacts.py:19-20`) never raises. |
| `DoxaChatbot` raw provider HTTP calls bypassing gateway/budget | `Doxa/server/engine/DoxaChatbot.py:32-86,124-183` | Route through `llm.gateway` / `enforce_spend_boundary` (`SpendApprovalRequiredError`); zero direct `requests.get`/`Anthropic()` calls or hardcoded localhost URLs. |

---

## 2. Exact `agent-economy` Integration Surface

| Existing Path | Symbol / Lines | Role in Spec 06 |
|---|---|---|
| `engine/semantics.py` | `CURRENT_ENGINE_SEMANTICS_VERSION` (`:28`), `SUPPORTED_ENGINE_SEMANTICS` (`:29-39`) | Gate `hot` v2 and `social_trust_edges` updates behind `EXTERNAL_RESEARCH_SEMANTICS_VERSION = 30` (`is_external_research_semantics`). |
| `engine/schema.py` | `SCHEMA_VERSION` (`:14`), `social_ties` (`:404-411`) | Bump `SCHEMA_VERSION` to `41` (last in `v036`–`v041` sequence); leave `social_ties` untouched. |
| `engine/migrations/v014_commons.py` | `commons_entries` (`:37-55`), `commons_reactions` (`:66-73`), `commons_feed_policies` (`:75-84,197-200`), `commons_feed_impressions` (`:86-101`) | Existing tables reused; `commons_feed_policies` receives seeded `('hot', 2, 'hot', ..., 0, 0)` row. |
| `engine/migrations/v029_memories_fts.py` | `apply(conn)` (`:92`), `verify(conn)` (`:115`) | Exact migration pattern (`apply_fn` inside `BEGIN IMMEDIATE`, per `engine/migrations/registry.py:200-206`). |
| `engine/migrations/v041_social_trust_and_hot_v2.py` | *(new)* | Adds `social_trust_edges` table + index + conditional `INSERT OR IGNORE` seed for `hot` v2 policy. |
| `world/commons.py` | `CommonsService._feed` (`:287-382`), `public_overview` (`:532-660`), `_strengthen_social_tie` (`:784-795`), `react` (`:227-262`), `publish` (`:169-224`) | Honor `commons_feed_policies.weights_json` when `hot` v2 is selected (`semantics >= 30`); keep `hot` v1 linear math verbatim for `version == 1` / `semantics <= 29`. Update directed trust on explicit `read`/`react` only when `social.directed_trust.enabled` and `semantics >= 30`. |
| `agents/commons_selection.py` | `observation` (`:14-46`), `recommend` (`:108-155`) | Add optional `feed_kind: str = "chronological"` parameter (default unchanged for backward compatibility). Validate `feed_kind in {"chronological", "hot"}`. |
| `world/newsroom.py` | `Newsroom` (`:194`), `social_ties` pairing (`:740-830`) | Keep existing `social_ties` scan untouched for `semantics <= 29`. Under `semantics >= 30` and `social.directed_trust.enabled`, optionally weight rumor acceptance (never pairing signature) using `DirectedTrustService.get_trust_bps`. |
| `world/narrative_director.py` | `_assert_read_only_sql` (`:111-126`), `_ReadOnlyStore` (`:129-180`), `_open_dedicated_ro_file` (`:182-196`), `NarrativeDirector` (`:1716-1768`) | Reuse `_ReadOnlyStore` and `mode=ro` + `PRAGMA query_only = ON` for read-only post-hoc Q&A and sidecar interviews. |
| `communications/policy.py` | `AccessBasis` (`:9-16`), `MessageField` (`:19-25`), `Principal` (`:29-34`), `CommunicationPolicy` (`:60-171`) | Sole authorization entry point for any message/dossier field exposed to Q&A or interviews (deny-by-default). |
| `engine/keyed_random.py` | `daily_seed`, `daily_draw`, `person_key` (`:18-44`) | Deterministic tie-breaking / respondent sub-sampling (zero `random.random()` / `Math.random()`). |
| `research/emergence_diagnostics.py` | `CouplingGainResult` (`:43-81`), `compute_coupling_gain` (`:127`) | Add `CascadeMetricsResult`, `compute_cascade_metrics()`, `extract_commons_cascades()`, `normalized_cascade_rmse()`. |
| `research/counterfactual_studio.py` | `SpendApprovalRequiredError` (`:79`), `enforce_spend_boundary` (`:276-292`) | Reuse spend gate before any paid provider call in sidecar `INTERVIEW` or Q&A sessions. |
| `research/artifacts.py` | `publish_bytes` (`:28-48`), `publish_json` (`:51-52`), `json_bytes` (`:18-20`) | Atomic exclusive publication of sidecar JSONL/JSON interview and psychometric reports (`allow_nan=False`). |
| `research/hash-contract-v17.json` | *(new)* | Registers `social_trust_edges` under `authoritative_tables`; leaves `hash-contract-v16.json` frozen. |
| `world/directed_trust.py` | *(new)* | `DirectedTrustService` encapsulating lazy-neutral reads, bps clamping, `rel_type` reclassification, decay, and belief-propagation weighting. |
| `research/interviews.py` | *(new)* | Non-mutating `INTERVIEW` runner, Likert `Questionnaire` runner, sidecar JSONL writer, and `psychometrics` (`cronbach_alpha`, `icc_one_way`, `subscale_alpha`). |
| `research/qa_assistant.py` | *(new)* | Bounded (`max_turns <= 8`) read-only post-hoc Q&A loop over `_ReadOnlyStore` + `CommunicationPolicy`. |

*Note on documentation:* Updating `docs/README.md` and `tests/test_documentation.py` for new modules/config keys is an implementation-time task (do not modify them during this spec phase).

---

## 3. Data Model & Additive Migration Spec

### 3.1 Migration File: `engine/migrations/v041_social_trust_and_hot_v2.py`

Must expose `NAME = "social_trust_and_hot_v2"`, `apply(conn)` (registered as `apply_fn` in `engine/migrations/registry.py`, running inside `BEGIN IMMEDIATE`), and `verify(conn)`. Never use bare `executescript`.

```sql
CREATE TABLE IF NOT EXISTS social_trust_edges (
    source_agent_id  INTEGER NOT NULL REFERENCES agents(id),
    target_agent_id  INTEGER NOT NULL REFERENCES agents(id),
    trust_bps        INTEGER NOT NULL DEFAULT 5000
                     CHECK(trust_bps BETWEEN 0 AND 10000),
    rel_type         TEXT NOT NULL DEFAULT 'neutral'
                     CHECK(rel_type IN ('ally', 'neutral', 'rival', 'enemy')),
    updated_tick     INTEGER NOT NULL CHECK(updated_tick >= 0),
    last_event_id    INTEGER REFERENCES events(id),
    PRIMARY KEY(source_agent_id, target_agent_id),
    CHECK(source_agent_id <> target_agent_id)
);

CREATE INDEX IF NOT EXISTS ix_social_trust_target
    ON social_trust_edges(target_agent_id, rel_type, source_agent_id);

CREATE INDEX IF NOT EXISTS ix_social_trust_updated
    ON social_trust_edges(updated_tick, source_agent_id, target_agent_id);
```

**Seeded `commons_feed_policies` row (inside `apply(conn)`):**

`v014_commons.py:75-84` defines columns `(policy_key, version, algorithm, weights_json, created_tick, active)`. Insert with `active = 0` so `hot` v1 stays the unique `active = 1` row for legacy/semantics `<= 29` reads:

```sql
INSERT OR IGNORE INTO commons_feed_policies(
    policy_key, version, algorithm, weights_json, created_tick, active
) VALUES (
    'hot',
    2,
    'hot',
    '{"like":1000,"agree":1200,"disagree":-600,"insightful":1500,"reply":500,"repost":800,"quote":900,"decay_ticks":45}',
    0,
    0
);
```

**`verify(conn)` checks:**
1. `social_trust_edges` exists with columns `{source_agent_id, target_agent_id, trust_bps, rel_type, updated_tick, last_event_id}`.
2. Indexes `ix_social_trust_target` and `ix_social_trust_updated` exist.
3. Row `('hot', 2)` exists in `commons_feed_policies` with valid JSON `weights_json` containing all 8 required integer keys.
4. Row `('hot', 1)` remains present and `active = 1` (untouched if previously active).

### 3.2 Sidecar-Only Artifacts (Zero Run-DB Tables)

The following MUST **never** create tables or rows in the run SQLite database:
- **`INTERVIEW` transcripts:** `<output_dir>/interviews/<run_id>.jsonl` (one canonical JSON line per `(agent_id, tick, question_id)`).
- **Psychometric summary:** `<output_dir>/interviews/<run_id>.psychometrics.json` (`allow_nan=False`).
- **Post-hoc Q&A session log:** `<output_dir>/qa/<session_id>.jsonl` (optional, operator-local).

### 3.3 Backward Compatibility (Reading Schema `<= 35` DBs)

- `DirectedTrustService` checks `SELECT 1 FROM sqlite_master WHERE type='table' AND name='social_trust_edges'` once per connection; on schema `<= 40` DBs, `get_trust_bps()` returns `neutral_bps` (`5000`), `get_rel_type()` returns `"neutral"`, and `outgoing()` returns `[]`.
- `CommonsService._feed` and `public_overview` check `policy["version"]`: when `version == 1` (every schema `<= 40` DB), run the exact historical formula `reactions * 1000 + replies * 500 - age`.
- `research/interviews.py` and `research/qa_assistant.py` work against any historical schema DB because they open strictly read-only and never assume `v036`–`v041` tables exist.
- `research/emergence_diagnostics.py` cascade extraction reads only `commons_entries` (present since schema `14`) and returns an empty list if absent.

---

## 4. Configuration & `engine_semantics_version` Gating Contract

### 4.1 Exact YAML Keys, Defaults & Validation Bounds

```yaml
social:
  hot_ranking:
    version: 1                 # int: 1 | 2. Default 1 for exact <=29 parity.
    weights:
      like: 1000               # int in [-10000, 10000]
      agree: 1200              # int in [-10000, 10000]
      disagree: -600           # int in [-10000, 10000]
      insightful: 1500         # int in [-10000, 10000]
      reply: 500               # int in [0, 10000]
      repost: 800              # int in [0, 10000]
      quote: 900               # int in [0, 10000]
      decay_ticks: 45          # int in [1, 10000]; tick equivalent of Reddit 45000s
  directed_trust:
    enabled: false             # bool; requires engine_semantics_version >= 30
    neutral_bps: 5000          # int in [0, 10000]
    ally_bps: 7500             # int in (neutral_bps, 10000]
    wary_bps: 4000             # int in (hostile_bps, neutral_bps)
    hostile_bps: 2500          # int in [0, wary_bps)
    decay_bps_per_tick: 50     # int in [0, 1000]
    contagion_rate_bps: 0      # int in [0, 10000]; belief/rumor weight ONLY (never money)

research:
  interview:
    enabled: false             # bool; sidecar-only, zero run-DB write
    max_questions: 20          # int in [1, 200]
    max_turns: 8               # int in [1, 8] (also bounds Q&A tool-call loop)
    output_dir: "reports/out/interviews"  # relative safe path (no symlink/traversal)
    allow_paid: false          # bool; paid providers STILL raise SpendApprovalRequiredError
```

### 4.2 Validation Rules (Fail Closed)

- Reject booleans passed for integer fields (`isinstance(v, bool)` -> `ValueError`).
- Require `0 <= hostile_bps < wary_bps < neutral_bps < ally_bps <= 10000`.
- Reject `social.hot_ranking.version == 2` or `social.directed_trust.enabled == True` when `engine_semantics_version < 30` (raise `UnsupportedEngineSemantics`).
- Reject `social.hot_ranking.weights.decay_ticks < 1` (prevents division by zero).
- Reject `research.interview.output_dir` if it resolves to a symlink or escapes the repo/configured safe root (reuse `research/study_bundle.py` path checks).

### 4.3 Replay-Safety Guarantee (Semantics `1–29`)

- **Semantics `<= 29`:** `is_external_research_semantics(cfg)` returns `False`. `CommonsService._feed` and `public_overview` ALWAYS pick `hot` v1. **Critical historical-projection guard:** `world/commons.py:556-560` does **not** filter `active = 1` when `as_of_tick < store.tick` — it sorts by `created_tick DESC, version DESC, id DESC LIMIT 1`. Without an explicit filter, seeding `('hot', 2, 'hot', ..., created_tick=0, active=0)` would cause historical Semantics `<= 29` projections on migrated schema `41` DBs to pick `hot` v2! Both live and historical policy queries MUST explicitly append `AND version = 1` whenever `not is_external_research_semantics(cfg)` or `social.hot_ranking.version == 1`. `DirectedTrustService` mutations are completely skipped (zero rows written to `social_trust_edges`). `agents/commons_selection.py` defaults to `kind="chronological"`. Result: **byte-for-byte identical replay hashes** on both schema `<= 35` and migrated schema `41` DBs.
- **Sidecar tools** (`emergence_diagnostics` cascades, `research/interviews.py`, `research/qa_assistant.py`): strictly read-only, zero tick-loop calls, replay-neutral across all semantics versions.

---

## 5. Detailed Design, Interfaces & Algorithms

### 5.1 Tick-Based Log-Damped `hot` v2 Ranking (`world/commons.py`)

When `algorithm == "hot"` and `engine_semantics_version >= 30` and `social.hot_ranking.version == 2`:

1. Load policy row `WHERE policy_key='hot' AND version=2` (fallback error `CommonsError(503, "feed policy unavailable")`). When `not is_external_research_semantics(cfg)` or `social.hot_ranking.version == 1`, **both** live `_feed` (`world/commons.py:293-295`) and live/historical `public_overview` (`world/commons.py:552-560`, which omits `active=1` on historical reads) MUST explicitly filter `AND version = 1` so `('hot', 2)` is never accidentally selected on replay or historical projection.
2. Parse `weights = json.loads(policy["weights_json"])`, allowing explicit config overrides only for live non-historical runs (record the exact resolved `weights` dict in `score_components_json` so every impression is self-auditing).
3. For each visible candidate `commons_entries` row `e`, count **active** reactions broken down by type (`like`, `agree`, `disagree`, `insightful`) plus published child entries by `entry_type` (`comment` → `replies`, `repost` → `reposts`, `quote` → `quotes`). For `public_overview(as_of_tick=T)`, keep the exact historical event-reconstruction semantics (`commons_reaction_changed` and `commons_moderation_actions` at `<= T`, mirroring `world/commons.py:567-595`).
4. Compute exact deterministic **integer milli-score** (avoiding floating-point sort instability across platforms):

```python
import math

def compute_hot_v2_score_milli(
    counts: dict[str, int],
    created_tick: int,
    weights: dict[str, int],
) -> tuple[int, dict[str, int]]:
    """Deterministic tick-based Reddit-style hot score (scaled x1000 as int).

    Never uses wall-clock timestamps. Positive/negative engagement is damped
    with log10 so viral posts do not permanently bury fresh discussions.
    """
    decay_ticks = max(1, int(weights["decay_ticks"]))
    engagement = (
        int(counts.get("like", 0)) * int(weights["like"])
        + int(counts.get("agree", 0)) * int(weights["agree"])
        + int(counts.get("disagree", 0)) * int(weights["disagree"])
        + int(counts.get("insightful", 0)) * int(weights["insightful"])
        + int(counts.get("reply", 0)) * int(weights["reply"])
        + int(counts.get("repost", 0)) * int(weights["repost"])
        + int(counts.get("quote", 0)) * int(weights["quote"])
    )
    # Normalize milli-weight units back to "vote equivalents" (1000 == 1.0 like).
    s = engagement / 1000.0
    sign = 1 if s > 0 else (-1 if s < 0 else 0)
    magnitude = max(abs(s), 1.0)
    order = math.log10(magnitude)
    score_milli = int(round((sign * order + int(created_tick) / decay_ticks) * 1000.0))
    components = {
        "like": int(counts.get("like", 0)),
        "agree": int(counts.get("agree", 0)),
        "disagree": int(counts.get("disagree", 0)),
        "insightful": int(counts.get("insightful", 0)),
        "reply": int(counts.get("reply", 0)),
        "repost": int(counts.get("repost", 0)),
        "quote": int(counts.get("quote", 0)),
        "engagement_milli": int(engagement),
        "created_tick": int(created_tick),
        "decay_ticks": decay_ticks,
        "hot_v2_score_milli": score_milli,
    }
    return score_milli, components
```

5. **Sort key (deterministic, zero unseeded tie-break):**
   `(hot_v2_score_milli, int(row["created_tick"]), int(row["id"]))` descending. (If an optional tie-break seed is ever requested, use `daily_seed(seed, "commons_hot_tie", tick, row_id)` — never Python's `hash()` or `random.random()`.)
6. **Top-K:** Use `heapq.nlargest(k, scored, key=lambda item: item[0])` when `len(scored) > k` (matching OASIS `recsys.py:249-251`), where `k = max(1, min(int(limit), 100))`.
7. **`agents/commons_selection.py` update:**
   ```python
   def observation(service, commons, auth, *, feed_kind: str = "chronological"):
       if feed_kind not in {"chronological", "hot"}:
           raise ExternalAgentError(400, "invalid feed_kind", "invalid_request")
       feed = commons.preview_feed(actor, kind=feed_kind, limit=100)
   ```
   Pass `feed_kind` through `recommend(..., feed_kind="chronological")` so existing callers remain 100% unchanged.

### 5.2 Cascade Virality Metrics (`research/emergence_diagnostics.py`)

Add pure, read-only dataclasses and functions (using stdlib `collections.deque` BFS — no hard `networkx` dependency required!):

```python
@dataclass(frozen=True)
class CascadeMetricsResult:
    root_id: int
    total_scale: int              # distinct nodes in rooted tree (including root)
    total_depth: int              # max hop distance from root (0 if single post)
    total_max_breadth: int        # max count of nodes at any single depth >= 1 (0 if single post)
    structural_virality: float    # Wiener index: avg shortest path on undirected tree (0.0 if scale < 2)
    breadth_by_depth: tuple[int, ...]

def compute_cascade_metrics(
    root_id: int,
    edges: Sequence[tuple[int, int]],   # (parent_id, child_id)
) -> CascadeMetricsResult: ...

def extract_commons_cascades(
    db_path: str | Path,
    *,
    entry_types: tuple[str, ...] = ("repost", "quote", "comment"),
    as_of_tick: int | None = None,
) -> list[CascadeMetricsResult]: ...

def normalized_cascade_rmse(
    simulated: Sequence[float],
    observed: Sequence[float],
) -> float | None:
    """RMSE / max(observed); returns None if empty, length mismatch, or max(observed) <= 0."""
```

**Algorithmic guards (fixing `oasis/graph.py` pitfalls):**
- Reject self-loops (`parent == child`) and ignore cycles via a `visited` set (BFS forest rooted at `root_id`).
- Handle single-node cascades cleanly (`scale=1, depth=0, max_breadth=0, structural_virality=0.0` instead of crashing on `nx.average_shortest_path_length` or empty `timestamps`).
- Compute Wiener structural virality in exact `O(N)` tree DP on the rooted tree: for every non-root edge `(p, c)` with subtree size `s_c`, it contributes `s_c * (N - s_c)` to the sum of all-pairs shortest paths, so `structural_virality = (2 * sum(s_c * (N - s_c))) / (N * (N - 1))`. Exact, deterministic, and avoids `O(N^2)` BFS!
- Open `db_path` strictly via `open_read_only_connection` (`research/emergence_diagnostics.py:26`).

### 5.3 Directed Asymmetric Trust (`world/directed_trust.py`)

```python
REL_TYPES = ("ally", "neutral", "rival", "enemy")

def classify_rel_type(
    trust_bps: int,
    *,
    ally_bps: int = 7500,
    wary_bps: int = 4000,
    hostile_bps: int = 2500,
) -> str:
    if trust_bps >= ally_bps:
        return "ally"
    if trust_bps <= hostile_bps:
        return "enemy"
    if trust_bps <= wary_bps:
        return "rival"
    return "neutral"

class DirectedTrustService:
    def __init__(self, store, config: dict | None = None): ...
    def get_trust_bps(self, source_id: int, target_id: int) -> int: ...  # lazy neutral_bps (5000)
    def get_rel_type(self, source_id: int, target_id: int) -> str: ...
    def update_trust(
        self,
        source_id: int,
        target_id: int,
        delta_bps: int,
        *,
        tick: int,
        event_id: int | None = None,
    ) -> dict[str, Any]: ...
    def decay_all(self, *, tick: int, rate_bps: int | None = None) -> int: ...
    def outgoing(self, source_id: int, *, min_trust_bps: int = 0) -> list[dict[str, Any]]: ...
    def belief_contagion_weight_bps(
        self,
        source_id: int,
        target_id: int,
        *,
        contagion_rate_bps: int,
    ) -> int:
        """Return (contagion_rate_bps * trust_bps) // 10000; strictly non-monetary."""
```

- **Lazy default:** Pairs absent from `social_trust_edges` return `neutral_bps` (`5000`) and `"neutral"` without allocating rows.
- **Decay + Reclassification (fixes `Doxa/RelationGraph.py:96-106`):** `decay_all()` moves `trust_bps` toward `neutral_bps` by `rate_bps` (floored/capped at `neutral_bps`), **recomputes `rel_type = classify_rel_type(...)` on every updated row**, and updates `updated_tick`.
- **Self-edge guard:** `source_id == target_id` raises `ValueError("self trust edge is forbidden")`.
- **Default triggers (when `enabled=True` and `semantics >= 30`):**
  - `commons.react` (`like`: `+100` bps, `agree`: `+150` bps, `insightful`: `+200` bps, `disagree`: `-150` bps; negated when `active=False`).
  - `commons.read` (`+50` bps viewer → author, deterministic idempotent on `impression_id`).
  - One-hop rumor weighting: `weight_bps = (contagion_rate_bps * get_trust_bps(listener, speaker)) // 10000` (integer floor, strictly in `[0, 10000]`). Zero cash/inventory side effects.

### 5.4 Non-Mutating `INTERVIEW` Probe & Psychometrics (`research/interviews.py`)

```python
@dataclass(frozen=True)
class LikertItem:
    item_id: str
    statement: str
    dimension: str
    reverse_scored: bool = False
    n_points: int = 5

@dataclass(frozen=True)
class InterviewPrompt:
    question_id: str
    text: str
    likert: LikertItem | None = None

async def run_sidecar_interview(
    db_path: str | Path,
    agent_ids: Sequence[int],
    prompts: Sequence[InterviewPrompt],
    *,
    output_dir: str | Path,
    config: dict,
    gateway=None,
    as_of_tick: int | None = None,
    seed: int = 0,
) -> dict[str, Any]: ...

def cronbach_alpha(rows: Sequence[Sequence[float]]) -> float | None: ...
def icc_one_way(groups: Sequence[Sequence[float]]) -> float | None: ...
def subscale_alpha(
    observations: Sequence[Mapping[str, float]],
    items: Mapping[str, tuple[bool, int]],
) -> tuple[float | None, int]: ...
```

- **Zero DB mutation:** Opens `db_path` strictly via `_open_dedicated_ro_file` (`world/narrative_director.py:182-196`, `mode=ro`, `PRAGMA query_only = ON`).
- **Context construction:** Reads `[system_persona] + authorized_memory_context + [interview_prompt]` (reusing Spec 01 read-only memory helper if available, else direct `SELECT` on `memories` bounded by `as_of_tick`). Wraps world memory lines in `<untrusted_data>` fencing.
- **No `role=USER` bug:** Stores structured JSONL rows `{"agent_id", "tick", "question_id", "role": "assistant", "response_text", "parsed_score", "provider", "cached_in_tokens", "db_sha256_before", "db_sha256_after"}` via `publish_bytes`. Asserts `db_sha256_before == db_sha256_after` after running!
- **Spend safety:** Before calling any non-free provider, invoke `enforce_spend_boundary` (`research/counterfactual_studio.py:276-292`), raising `SpendApprovalRequiredError` unless explicitly authorized outside free/recorded routing. Deterministic/mock mode runs at `$0`.
- **Psychometrics guards:** `cronbach_alpha` returns `None` when `n_obs < 2`, `k < 2`, or `total_var <= 0`. `icc_one_way` returns `None` when fewer than 2 valid groups (`len >= 2`) or `denom <= 0`. Reverse scoring: `(n_points + 1) - score`. Output validated with `allow_nan=False`.

### 5.5 Read-Only Post-Hoc Q&A (`research/qa_assistant.py`)

Adapts `Doxa/server/engine/DoxaChatbot.py` without AutoGen, raw HTTP, or live mutable references:

```python
class ReadOnlySimQA:
    """Bounded read-only Q&A loop over a simulation DB."""
    def __init__(
        self,
        db_path: str | Path,
        *,
        principal: Principal,
        config: dict,
        gateway=None,
        max_turns: int = 8,
    ): ...

    async def answer(self, question: str, *, as_of_tick: int | None = None) -> dict[str, Any]: ...
```

- **Allowed read-only tools (3, mirroring `DoxaChatbot.py:103-122`):**
  1. `get_state_summary(as_of_tick)` — calls `NarrativeDirector.daily_dossier(as_of_tick=...)` (enforces `AccessBasis` unsealing & `_assert_read_only_sql`).
  2. `query_authorized_messages(message_ids, as_of_tick)` — filters every row through `CommunicationPolicy.authorized_message(principal, msg_id, as_of_tick=...)` (`communications/policy.py:148-171`, deny-by-default; never exposes sealed bodies prior to `unseal_lag_ticks`).
  3. `get_public_config()` — returns redacted YAML config (strips API keys, tokens, credentials, and private paths).
- **Turn & spend caps:** Clamp `1 <= max_turns <= 8` (raise `ValueError` otherwise). Route all LLM calls through `llm.gateway` (recording `cached_in_tokens` per Spec 02 telemetry) and enforce `SpendApprovalRequiredError` for paid providers.
- **No dynamic code:** Zero `eval()`, zero `exec()`, zero arbitrary SQL tool exposed to the LLM.

---

## 6. Replay, Reconciliation, Provenance & Projection Hooks

- **`Ledger.reconcile()`:** Zero monetary mutation in any Spec 06 component. Directed trust, `hot` v2 ranking, cascade stats, interviews, and Q&A NEVER touch `ledger_entries` or `accounts`. Reconciliation invariants remain unchanged.
- **`ReplayCallJournal` / `llm/replay_store.py`:** Sidecar `INTERVIEW` and `ReadOnlySimQA` calls do **not** append to the run DB's `llm_calls` journal (ensuring run replay hashes stay untouched). They record provider telemetry (`cached_in_tokens`, model, latency) into their own sidecar JSONL output.
- **`CausalLinkService` (`causal/`):**
  - Existing Commons edges (`commons_entry -> feed_impression`, `feed_impression -> information_exposure/memory`, `information_exposure -> belief`) remain intact.
  - Under `hot` v2, `feed_impression` `provenance` JSON includes `"policy_id"`, `"policy_version": 2`, and `"hot_v2_score_milli"` (no new `causal_links.source_kind` enum change required, avoiding a destructive `causal_links` table rebuild like `v014_commons.py:129-186`).
- **Hash Contract (`research/hash-contract-v17.json` & `research/hashing.py`):**
  - Freeze `hash-contract-v16.json` untouched; register `hash-contract-v17` in `load_hash_contract` (`research/hashing.py:62`, `range(1, 18)`), `_contract_for_database` (`research/hashing.py:78`), and `verify_hash_contract` (`research/hashing.py:330,334`).
  - Add `social_trust_edges` to `authoritative_tables` in `hash-contract-v17.json` (selected for `semantics >= 30`).
  - **`_compatible_extensions(contract)` (`research/hashing.py:180-202`):** For `hash-contract-v16` and earlier, add all 12 new `v036`–`v041` tables to `extension_tables` (including `social_trust_edges`, plus Specs 01–05's tables) and all 3 additive columns to `extension_columns` (`{"memories": {"parent_memory_ids_json", "depth"}, "llm_calls": {"cached_in_tokens"}}`) so `verify_hash_contract()` (`research/hashing.py:338-348`) does not fail `inventory_hash != schema_inventory_sha256` on upgraded schema `41` DBs.
  - **`contract_row_filter(table, contract)` (`research/hashing.py:449-460`):**
    - For `table == "schema_migrations"`: append `36..41` to existing exclusions (`v16`: `WHERE version NOT IN (36,37,38,39,40,41)`, `v14`: `NOT IN (34..41)`, `v13`: `NOT IN (33..41)`, older: `NOT IN (32..41)`).
    - For `table == "commons_feed_policies"`: because `commons_feed_policies` is an `authoritative_table` in `research/hash-contract-v16.json:213`, return `" WHERE NOT (policy_key='hot' AND version=2)"` for `hash-contract-v16` and earlier so `table_digest("commons_feed_policies")` stays byte-identical on migrated schema `41` DBs verified under `v16` or older.
- **API / UI Projections:**
  - `GET /api/v2/commons` (existing surface calling `public_overview`) returns `policy.version` (`1` or `2`) and `score_components` cleanly; UI renders `disagree` / `repost` / `quote` breakdown using `--ae-*` dual-theme tokens when present (`docs/lessons.md`).
  - `public_overview` continues to enforce `observation_only` (zero impressions, memories, or trust writes from human dashboard browsing).

---

## 7. Verification & Test Matrix

| Test Category | Target Suite / Command | Cases Covered |
|---|---|---|
| **Hot v2 scoring unit** | `.venv/bin/python -m pytest -q tests/test_commons_hot_v2.py` | Log damping prevents viral domination; `disagree` lowers score; `repost`/`quote` boosts apply; zero-vote post scores `created_tick / decay_ticks`; extreme ticks (`0`, `100000`) stay finite (no `log(<=0)`); deterministic tie-break `(score_milli, created_tick, id)`; `weights_json` actually read; wall-clock independence across `monkeypatch`ed `time.time()`. |
| **Hot v1 replay & historical parity** | `.venv/bin/python -m pytest -q tests/test_commons_hot_v2.py tests/test_recorded_replay_golden.py` | Semantics `<= 29` on migrated schema `41` DB selects `hot` v1 for **both** live `_feed` and historical `public_overview(as_of_tick=T)` (verifying explicit `AND version = 1` bypasses `world/commons.py:556-560`'s missing `active=1` filter), produces byte-identical feed order and replay hashes. |
| **Hash contract v16/v17 parity** | `.venv/bin/python -m pytest -q tests/test_hash_contract.py` | Upgraded schema `41` DB verified under `hash-contract-v16` passes `verify_hash_contract()` (`_compatible_extensions` includes all 12 tables + 3 additive columns), filters `schema_migrations` (`36..41`), and `table_digest("commons_feed_policies")` excludes `('hot', 2)` so digest matches pre-migration v16 digest. |
| **Config validation (rejection)** | `.venv/bin/python -m pytest -q tests/test_commons_hot_v2.py` | Bool rejected for int fields; `decay_ticks <= 0` rejected; `hot_ranking.version == 2` under semantics `29` raises `UnsupportedEngineSemantics`; unordered trust thresholds rejected; `directed_trust.enabled: true` under semantics `29` rejected. |
| **Directed trust lifecycle** | `.venv/bin/python -m pytest -q tests/test_directed_trust.py` | Lazy neutral `5000` returns no DB row; `update_trust` clamps `[0, 10000]`; self-edge rejected; **`decay_all` reclassifies `rel_type`** (`ally -> neutral`, `enemy -> rival -> neutral`); asymmetric `A->B != B->A`; `belief_contagion_weight_bps` uses integer floor and never mutates `Ledger`; `Ledger.reconcile()` passes. |
| **Cascade metrics** | `.venv/bin/python -m pytest -q tests/test_emergence_diagnostics_cascades.py` | Single-node cascade (`scale=1, depth=0, max_breadth=0, structural_virality=0.0`); star vs. chain Wiener virality (chain > star); cycle/self-loop immunity; `normalized_cascade_rmse` returns `None` on zero max or length mismatch; DB opened strictly read-only (zero `-wal`/`-shm` sidecars). |
| **Sidecar `INTERVIEW` & psychometrics** | `.venv/bin/python -m pytest -q tests/test_sidecar_interviews.py` | `db_sha256_before == db_sha256_after`; zero writes to `memories`/`events`/`comm_messages`; assistant replies recorded with `role="assistant"` (not `USER`); `cronbach_alpha` & `icc_one_way` match known reference values; reverse scoring `(n_points+1)-score`; degenerate inputs return `None` (valid strict JSON `allow_nan=False`); paid provider raises `SpendApprovalRequiredError`. |
| **Read-only Q&A & `AccessBasis`** | `.venv/bin/python -m pytest -q tests/test_qa_assistant.py` | Sealed private message denied before `unseal_lag_ticks` (`AccessBasis` deny-by-default); `PUBLIC_UNSEALING` allowed after lag; config redacts secrets; `max_turns > 8` rejected; SQL write attempt blocked by `_assert_read_only_sql`; paid provider raises `SpendApprovalRequiredError`. |
| **Migration v041 & backward compat** | `.venv/bin/python -m pytest -q tests/test_migrations.py` | Fresh DB hits `SCHEMA_VERSION == 41`; upgrading schema `35 -> 41` succeeds idempotently (`apply_fn` + `verify`); schema `<= 35` DB opens cleanly in `DirectedTrustService` / `interviews.py` / `qa_assistant.py`. |
| **Commons selection compatibility** | `.venv/bin/python -m pytest -q tests/test_external_agent_gateway.py` | Default `observation()` stays `feed_kind="chronological"`; `feed_kind="hot"` returns authorized hot preview with zero impressions; invalid `feed_kind` returns HTTP 400. |
| **Dashboard UI (if Commons breakdown rendered)** | `pnpm --dir dashboard test && pnpm --dir dashboard typecheck` | Light/dark theme contrast check for reaction breakdown pills (`--ae-*` tokens) at desktop and phone widths (`docs/lessons.md`). Note: no dashboard `lint` script exists. |


---

📡 free trading signals — daily picks → [https://194-242-56-10.sslip.io/m/gh](https://194-242-56-10.sslip.io/m/gh)
