# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Memory pipeline (TECH-SPEC §7, PRD R2).

- Observation capture: engine events touching the agent + conversation lines heard
  become verbatim `memories(kind=observation)`.
- Retrieval: Generative-Agents-style scoring —
  score = 0.5·recency_decay + 0.3·importance + 0.2·relevance (keyword/entity match),
  plus opt-in deterministic SQLite FTS5 BM25 retrieval across full memory history
  beyond the 200-row recency cutoff without per-row read-time UPDATEs.
- Nightly compression + weekly roll-up are orchestrated by the runtime (they need
  the gateway); this module owns the durable reads/writes and the scoring.
- Beliefs are numeric so narrative → behaviour is measurable.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import heapq
import json
import math
import re
import sqlite3
import struct
from typing import Any, Callable, Optional

from engine.semantics import is_external_research_semantics
from engine.store import Store, load_json
from llm.transport import ReplayReferenceError
from .numeric_grounding import model_grounding_active

RECENCY_HALFLIFE = 10.0   # ticks
_RECENCY_DECAY_TABLE = tuple(0.5 ** (age / RECENCY_HALFLIFE) for age in range(256))
_FTS5_TOKEN_RE = re.compile(r"[^\W_]+(?::[^\W_]+)*", re.UNICODE)
_FTS5_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
_FTS5_OPERATORS = frozenset({"AND", "OR", "NOT", "NEAR"})
_FTS5_MAX_QUERY_TOKENS = 16
_ENTITIES_CACHE: dict[str, frozenset[str]] = {
    "[]": frozenset(),
    '["self"]': frozenset({"self"}),
}


def _recency_decay(age: int) -> float:
    if 0 <= age < 256:
        return _RECENCY_DECAY_TABLE[age]
    return 0.5 ** (max(0, age) / RECENCY_HALFLIFE)


def _parse_entities_fast(raw: Any) -> frozenset[str]:
    if isinstance(raw, frozenset):
        return raw
    if not raw or raw == "[]":
        return frozenset()
    if isinstance(raw, str):
        cached = _ENTITIES_CACHE.get(raw)
        if cached is not None:
            return cached
        parsed = frozenset(load_json(raw, ()) or ())
        if len(_ENTITIES_CACHE) < 4096:
            _ENTITIES_CACHE[raw] = parsed
        return parsed
    return frozenset(load_json(raw, ()) or ())


def retrieval_score(*, recency_decay: float, importance: float,
                    relevance: float) -> float:
    """Return the TECH-SPEC's authoritative additive retrieval score."""
    return 0.5 * recency_decay + 0.3 * importance + 0.2 * relevance


def fts5_retrieval_score(*, recency_decay: float, importance: float,
                         relevance: float) -> float:
    """Blend recency, importance, and BM25/entity relevance for full-history recall."""
    return 0.25 * recency_decay + 0.20 * importance + 0.55 * relevance


def _extract_fts5_terms(
    query_text: Optional[str] = None,
    query_entities: Optional[list[str]] = None,
) -> list[str]:
    """Extract normalized Unicode FTS5 terms (preserving `entity:id` as phrases)."""
    parts: list[str] = []
    if query_text:
        parts.append(str(query_text))
    if query_entities:
        parts.extend(str(ent) for ent in query_entities if ent)
    if not parts:
        return []
    terms: list[str] = []
    seen: set[str] = set()
    for raw_token in _FTS5_TOKEN_RE.findall(" ".join(parts)):
        if ":" in raw_token:
            subtokens = [sub.lower() for sub in _FTS5_WORD_RE.findall(raw_token) if sub]
            if not subtokens:
                continue
            phrase = " ".join(subtokens)
            if phrase in seen:
                continue
            seen.add(phrase)
            terms.append(phrase)
        else:
            lowered = raw_token.lower()
            if len(lowered) < 2 and not lowered.isdigit():
                continue
            if raw_token.upper() in _FTS5_OPERATORS:
                continue
            if lowered in seen:
                continue
            seen.add(lowered)
            terms.append(lowered)
        if len(terms) >= _FTS5_MAX_QUERY_TOKENS:
            break
    return terms


def build_fts5_query(
    query_text: Optional[str] = None,
    query_entities: Optional[list[str]] = None,
) -> str:
    """Sanitize arbitrary text/entity tokens into a safe SQLite FTS5 MATCH expression."""
    terms = _extract_fts5_terms(query_text=query_text, query_entities=query_entities)
    return " OR ".join(f'"{term}"' for term in terms)


def merge_memory_entities(
    entity_lists: list[str | list[str] | frozenset[str]],
) -> list[str]:
    """Return sorted unique entity tags, preserving 'self' first if present (Spec 01)."""
    merged: set[str] = set()
    for raw in entity_lists:
        merged.update(_parse_entities_fast(raw))
    if "self" in merged:
        return ["self", *sorted(e for e in merged if e != "self")]
    return sorted(merged)


def compute_lineage_depth(parent_depths: list[int]) -> int:
    """DAG depth = 0 for root observations, else 1 + max(parent.depth) (Spec 01)."""
    return 0 if not parent_depths else 1 + max(int(d) for d in parent_depths)


def quantize_q15_unit_vector(vector: list[float], dimensions: int) -> bytes:
    """L2-normalize and pack a vector as little-endian signed Q15 int16 BLOB (Spec 01)."""
    if len(vector) != dimensions:
        raise ValueError(f"embedding dimension mismatch: expected {dimensions}, got {len(vector)}")
    vals = [float(x) for x in vector]
    if not all(math.isfinite(x) for x in vals):
        raise ValueError("embedding vector contains non-finite value")
    norm = math.sqrt(sum(x * x for x in vals))
    if norm == 0.0:
        return struct.pack(f"<{dimensions}h", *([0] * dimensions))
    q = [max(-32767, min(32767, int(round((x / norm) * 32767.0)))) for x in vals]
    return struct.pack(f"<{dimensions}h", *q)


def unpack_q15_vector(blob: bytes, dimensions: int) -> tuple[int, ...]:
    if len(blob) != dimensions * 2:
        raise ValueError(f"embedding blob length mismatch: expected {dimensions * 2}, got {len(blob)}")
    return struct.unpack(f"<{dimensions}h", blob)


def dot_q15(vec_a: tuple[int, ...], vec_b: tuple[int, ...]) -> int:
    """Exact arbitrary-precision integer dot product for Q15 vectors."""
    return sum(a * b for a, b in zip(vec_a, vec_b))


def normalize_micro_units(values: list[int]) -> list[int]:
    """Safe integer min-max normalization into [0, 1_000_000]; 0 on constant range."""
    if not values:
        return []
    lo = min(values)
    hi = max(values)
    if hi == lo:
        return [0] * len(values)
    span = hi - lo
    return [((v - lo) * 1_000_000) // span for v in values]


def _strict_int_config(val: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{name} must be an integer")
    if not (lo <= val <= hi):
        raise ValueError(f"{name} must be in [{lo}, {hi}]")
    return val


def _validate_embeddings_config(cfg: dict[str, Any]) -> dict[str, Any]:
    enabled = bool(cfg.get("enabled", False))
    model_id = str(cfg.get("model_id", "") or "").strip()
    dimensions = _strict_int_config(cfg.get("dimensions", 384), "memory.embeddings.dimensions", 32, 4096)
    top_k_multiplier = _strict_int_config(
        cfg.get("top_k_multiplier", 10), "memory.embeddings.top_k_multiplier", 2, 50
    )
    raw_weights = cfg.get("hybrid_weights")
    if raw_weights is None:
        weights = {"recency": 2500, "importance": 2000, "relevance": 5500}
    else:
        if not isinstance(raw_weights, dict) or set(raw_weights.keys()) != {"recency", "importance", "relevance"}:
            raise ValueError(
                "memory.embeddings.hybrid_weights must contain exactly recency, importance, relevance"
            )
        weights = {
            key: _strict_int_config(raw_weights[key], f"memory.embeddings.hybrid_weights.{key}", 0, 10_000)
            for key in ("recency", "importance", "relevance")
        }
        if sum(weights.values()) != 10_000:
            raise ValueError("memory.embeddings.hybrid_weights must sum to 10000")
    if enabled and not model_id:
        raise ValueError("memory.embeddings.model_id must be non-empty when enabled=true")
    return {
        "enabled": enabled,
        "model_id": model_id,
        "dimensions": dimensions,
        "hybrid_weights": weights,
        "top_k_multiplier": top_k_multiplier,
    }


DETERMINISTIC_HASH_MODEL_ID = "deterministic-hash-q15"


def build_deterministic_hash_encoder(dimensions: int) -> Callable[[str], list[float]]:
    """Deterministic local SHA-256 signed feature-hashing encoder for provider-free Q15 recall."""
    dims = int(dimensions)

    def _encode(text: str) -> list[float]:
        vec = [0.0] * dims
        tokens = [t for t in re.findall(r"[a-z0-9_]+", str(text or "").lower()) if t]
        features: list[str] = []
        for tok in tokens:
            features.append(f"w:{tok}")
            if len(tok) >= 3:
                for i in range(len(tok) - 2):
                    features.append(f"g:{tok[i:i + 3]}")
        if not features:
            features = ["__empty__"]
        for feat in features:
            digest = hashlib.sha256(feat.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % dims
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign
        return vec

    return _encode


class Memory:
    def __init__(
        self,
        store: Store,
        config: Optional[dict] = None,
        *,
        world_state: Any = None,
        embedding_encoder: Optional[Callable[[str], list[float]]] = None,
    ):
        self.store = store
        self.config = config or {}
        self.world_state = world_state
        self.embedding_encoder = embedding_encoder
        memory_cfg = self.config.get("memory") or {}
        self.fts5_enabled = bool(memory_cfg.get("fts5_enabled", False))
        self.preserve_entities_on_rollup = bool(memory_cfg.get("preserve_entities_on_rollup", True))
        self.recency_uses_last_accessed = bool(memory_cfg.get("recency_uses_last_accessed", True))
        self.last_access_write_interval_ticks = _strict_int_config(
            memory_cfg.get("last_access_write_interval_ticks", 1),
            "memory.last_access_write_interval_ticks", 1, 365,
        )
        self.lineage_enabled = bool(memory_cfg.get("lineage_enabled", True))
        self.consolidation_empty_streak_limit = _strict_int_config(
            memory_cfg.get("consolidation_empty_streak_limit", 2),
            "memory.consolidation_empty_streak_limit", 1, 100,
        )
        self.consolidation_cooldown_ticks = _strict_int_config(
            memory_cfg.get("consolidation_cooldown_ticks", 16),
            "memory.consolidation_cooldown_ticks", 1, 365,
        )
        self.embeddings_cfg = _validate_embeddings_config(memory_cfg.get("embeddings") or {})
        if (
            self.embeddings_cfg["enabled"]
            and self._external_research_active()
            and self.embedding_encoder is None
            and not getattr(self.store, "read_only", False)
        ):
            if self.embeddings_cfg["model_id"] == DETERMINISTIC_HASH_MODEL_ID:
                self.embedding_encoder = build_deterministic_hash_encoder(
                    self.embeddings_cfg["dimensions"]
                )
            else:
                raise ValueError(
                    f"memory.embeddings.enabled=true with model_id={self.embeddings_cfg['model_id']!r} "
                    f"requires an explicit embedding_encoder (or model_id={DETERMINISTIC_HASH_MODEL_ID!r})"
                )
        self._access_batch_depth = 0
        self._pending_access_updates: dict[int, int] = {}
        self._fts5_available: Optional[bool] = None
        self._lineage_cols_available: Optional[bool] = None
        self._consolidation_table_available: Optional[bool] = None
        self._embedding_tables_available: Optional[bool] = None
        self._belief_cache: Optional[dict[tuple[int, str], tuple[int, float]]] = None
        self._belief_cache_agents: Optional[set[int]] = None
        self._pending_belief_updates: Optional[dict[int, tuple[float, int]]] = None
        beliefs = (config or {}).get("beliefs", {})
        self.audit_history = bool(beliefs.get("audit_history", False))
        self.enforce_reserved_ranges = bool(
            beliefs.get("enforce_reserved_ranges", False))
        try:
            self.model_max_reserved_step = float(
                beliefs.get("model_max_reserved_step", 0.05))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                "beliefs.model_max_reserved_step must be finite and nonnegative"
            ) from exc
        if (not math.isfinite(self.model_max_reserved_step)
                or self.model_max_reserved_step < 0):
            raise ValueError(
                "beliefs.model_max_reserved_step must be finite and nonnegative")

    def _has_lineage_cols(self) -> bool:
        if self._lineage_cols_available is None:
            cols = {str(r[1]) for r in self.store.query("PRAGMA table_info(memories)")}
            self._lineage_cols_available = {"parent_memory_ids_json", "depth"} <= cols
        return self._lineage_cols_available

    def _has_consolidation_table(self) -> bool:
        if self._consolidation_table_available is None:
            self._consolidation_table_available = self.store.query_one(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_consolidation_state'"
            ) is not None
        return self._consolidation_table_available

    def _has_embedding_tables(self) -> bool:
        if self._embedding_tables_available is None:
            t1 = self.store.query_one(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='embedding_cache'"
            ) is not None
            t2 = self.store.query_one(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_embeddings'"
            ) is not None
            self._embedding_tables_available = t1 and t2
        return self._embedding_tables_available

    def _external_research_active(self) -> bool:
        return is_external_research_semantics(self.config)

    def _validate_and_resolve_lineage(
        self, agent_id: int, parent_ids: Optional[list[int]], depth: Optional[int],
    ) -> tuple[Optional[str], int]:
        if not parent_ids:
            resolved_depth = max(0, int(depth)) if depth is not None else 0
            return None, resolved_depth
        clean_ids: list[int] = []
        seen: set[int] = set()
        for pid in parent_ids:
            if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
                raise ValueError(f"parent memory id must be a positive integer: {pid!r}")
            if pid not in seen:
                seen.add(pid)
                clean_ids.append(pid)
        clean_ids.sort()
        marks = ",".join("?" for _ in clean_ids)
        has_cols = self._has_lineage_cols()
        sql = (
            f"SELECT id, agent_id, {'depth' if has_cols else '0 AS depth'} "
            f"FROM memories WHERE id IN ({marks})"
        )
        rows = self.store.query(sql, tuple(clean_ids))
        found = {int(r["id"]): (int(r["agent_id"]), int(r["depth"] or 0)) for r in rows}
        parent_depths: list[int] = []
        for pid in clean_ids:
            if pid not in found:
                raise ValueError(f"parent memory id {pid} does not exist")
            p_agent, p_depth = found[pid]
            if p_agent != int(agent_id):
                raise ValueError(f"cross-agent parent memory id {pid} forbidden for agent {agent_id}")
            parent_depths.append(p_depth)
        resolved_depth = compute_lineage_depth(parent_depths)
        return json.dumps(clean_ids, separators=(",", ":")), resolved_depth

    def _encode_and_store_embedding(self, memory_id: int, agent_id: int, tick: int, text: str) -> Optional[bytes]:
        if not (
            self.embeddings_cfg["enabled"]
            and self._external_research_active()
            and self._has_embedding_tables()
            and not self.store.read_only
        ):
            return None
        model_id = self.embeddings_cfg["model_id"]
        dims = self.embeddings_cfg["dimensions"]
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        cached = self.store.query_one(
            "SELECT model_id, dimensions, vec_blob FROM embedding_cache WHERE text_sha256=?",
            (digest,),
        )
        blob: Optional[bytes] = None
        if cached is not None and str(cached["model_id"]) == model_id and int(cached["dimensions"]) == dims:
            blob = bytes(cached["vec_blob"])
        elif self.embedding_encoder is not None:
            raw_vec = self.embedding_encoder(text)
            blob = quantize_q15_unit_vector(raw_vec, dims)
            self.store.execute(
                "INSERT OR REPLACE INTO embedding_cache("
                "text_sha256, model_id, dimensions, quantization, vec_blob, created_tick"
                ") VALUES (?,?,?,?,?,?)",
                (digest, model_id, dims, "q15_int16_le", blob, int(tick)),
            )
        if blob is not None:
            self.store.execute(
                "INSERT OR REPLACE INTO memory_embeddings("
                "memory_id, agent_id, model_id, text_sha256, dimensions, quantization, vec_blob"
                ") VALUES (?,?,?,?,?,?,?)",
                (int(memory_id), int(agent_id), model_id, digest, dims, "q15_int16_le", blob),
            )
        return blob

    def _resolve_query_vector(self, query_text: str, tick: int) -> tuple[int, ...]:
        model_id = self.embeddings_cfg["model_id"]
        dims = self.embeddings_cfg["dimensions"]
        digest = hashlib.sha256(query_text.encode("utf-8")).hexdigest()
        if self._has_embedding_tables():
            cached = self.store.query_one(
                "SELECT model_id, dimensions, vec_blob FROM embedding_cache WHERE text_sha256=?",
                (digest,),
            )
            if cached is not None and str(cached["model_id"]) == model_id and int(cached["dimensions"]) == dims:
                return unpack_q15_vector(bytes(cached["vec_blob"]), dims)
        if self.store.read_only or bool(self.config.get("replay", False)):
            raise ReplayReferenceError(f"missing recorded embedding vector for query sha256={digest}")
        if self.embedding_encoder is None:
            raise RuntimeError("memory.embeddings.enabled=true requires an embedding_encoder")
        blob = quantize_q15_unit_vector(self.embedding_encoder(query_text), dims)
        if self._has_embedding_tables():
            self.store.execute(
                "INSERT OR REPLACE INTO embedding_cache("
                "text_sha256, model_id, dimensions, quantization, vec_blob, created_tick"
                ") VALUES (?,?,?,?,?,?)",
                (digest, model_id, dims, "q15_int16_le", blob, int(tick)),
            )
        return unpack_q15_vector(blob, dims)

    # ── capture ──────────────────────────────────────────────────────────────
    def observe(self, agent_id: int, tick: int, text: str, *, importance: float = 1.0,
                entities: Optional[list[str]] = None, kind: str = "observation",
                parent_ids: Optional[list[int]] = None, depth: Optional[int] = None) -> int:
        if (
            self.lineage_enabled
            and self._external_research_active()
            and self._has_lineage_cols()
            and (parent_ids is not None or depth is not None)
        ):
            parent_json, resolved_depth = self._validate_and_resolve_lineage(
                agent_id, parent_ids, depth
            )
            mem_id = self.store.insert(
                "memories", agent_id=agent_id, tick=tick, kind=kind, text=text,
                importance=float(importance), entities_json=json.dumps(entities or []),
                last_accessed_tick=tick, demoted=0,
                parent_memory_ids_json=parent_json, depth=resolved_depth)
        else:
            mem_id = self.store.insert(
                "memories", agent_id=agent_id, tick=tick, kind=kind, text=text,
                importance=float(importance), entities_json=json.dumps(entities or []),
                last_accessed_tick=tick, demoted=0)
        if self.embeddings_cfg["enabled"] and self.embedding_encoder is not None:
            self._encode_and_store_embedding(mem_id, int(agent_id), int(tick), text)
        return mem_id

    def observe_many(self, rows: list[tuple]) -> None:
        """Bulk-insert observation tuples (8-tuple legacy or 10-tuple with lineage)."""
        if not rows:
            return
        use_lineage = len(rows[0]) == 10 and self._has_lineage_cols()
        capture_embeddings = bool(self.embeddings_cfg["enabled"] and self.embedding_encoder is not None)
        if capture_embeddings:
            for row in rows:
                if use_lineage:
                    mem_id = self.store.insert(
                        "memories",
                        agent_id=row[0], tick=row[1], kind=row[2], text=row[3],
                        importance=row[4], entities_json=row[5],
                        last_accessed_tick=row[6], demoted=row[7],
                        parent_memory_ids_json=row[8], depth=row[9],
                    )
                else:
                    mem_id = self.store.insert(
                        "memories",
                        agent_id=row[0], tick=row[1], kind=row[2], text=row[3],
                        importance=row[4], entities_json=row[5],
                        last_accessed_tick=row[6], demoted=row[7],
                    )
                self._encode_and_store_embedding(mem_id, int(row[0]), int(row[1]), str(row[3]))
            return
        if use_lineage:
            self.store.executemany(
                "INSERT INTO memories (agent_id, tick, kind, text, importance, "
                "entities_json, last_accessed_tick, demoted, parent_memory_ids_json, depth) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                rows,
            )
            return
        self.store.executemany(
            "INSERT INTO memories (agent_id, tick, kind, text, importance, "
            "entities_json, last_accessed_tick, demoted) VALUES (?,?,?,?,?,?,?,?)",
            rows,
        )

    # ── consolidation empty-streak cooldown (Spec 01 §5.3) ───────────────────
    def consolidation_allowed(self, agent_id: int, tick: int) -> bool:
        """Return True if agent is not in empty-consolidation cooldown."""
        if not self._external_research_active() or not self._has_consolidation_table():
            return True
        row = self.store.query_one(
            "SELECT cooldown_until_tick FROM memory_consolidation_state WHERE agent_id=?",
            (int(agent_id),),
        )
        if row is None:
            return True
        return int(tick) >= int(row["cooldown_until_tick"])

    def _upsert_consolidation_state(
        self,
        agent_id: int,
        *,
        empty_streak: int,
        cooldown_until_tick: int,
        last_consolidated_tick: int,
        last_max_source_mem_id: int,
    ) -> None:
        self.store.execute(
            "INSERT INTO memory_consolidation_state("
            "agent_id, empty_streak, cooldown_until_tick, last_consolidated_tick, last_max_source_mem_id"
            ") VALUES (?,?,?,?,?) "
            "ON CONFLICT(agent_id) DO UPDATE SET "
            "empty_streak=excluded.empty_streak, "
            "cooldown_until_tick=excluded.cooldown_until_tick, "
            "last_consolidated_tick=excluded.last_consolidated_tick, "
            "last_max_source_mem_id=excluded.last_max_source_mem_id",
            (
                int(agent_id),
                int(empty_streak),
                int(cooldown_until_tick),
                int(last_consolidated_tick),
                int(last_max_source_mem_id),
            ),
        )

    def record_consolidation_result(
        self,
        agent_id: int,
        tick: int,
        *,
        had_new_episodes: bool,
        produced_output: bool,
        max_source_mem_id: int = 0,
    ) -> bool:
        """Return True if consolidation succeeded or was cleanly skipped (no-op).

        Explicitly returns True when not had_new_episodes — fixing AgentSociety v2's
        memory_runtime.py:520-521 bug that returned None and falsely tripped cooldown.
        """
        if not had_new_episodes:
            return True
        if not self._external_research_active() or not self._has_consolidation_table():
            return bool(produced_output)
        if produced_output:
            self._upsert_consolidation_state(
                agent_id,
                empty_streak=0,
                cooldown_until_tick=0,
                last_consolidated_tick=tick,
                last_max_source_mem_id=max_source_mem_id,
            )
            return True
        row = self.store.query_one(
            "SELECT empty_streak FROM memory_consolidation_state WHERE agent_id=?",
            (int(agent_id),),
        )
        streak = (int(row["empty_streak"]) if row is not None else 0) + 1
        cooldown_until = (
            int(tick) + self.consolidation_cooldown_ticks
            if streak >= self.consolidation_empty_streak_limit
            else 0
        )
        self._upsert_consolidation_state(
            agent_id,
            empty_streak=streak,
            cooldown_until_tick=cooldown_until,
            last_consolidated_tick=tick,
            last_max_source_mem_id=max_source_mem_id,
        )
        return False

    # ── batched access bookkeeping ───────────────────────────────────────────
    @contextmanager
    def batch_access_updates(self):
        """Defer `last_accessed_tick` writes during reads and flush once on exit."""
        self._access_batch_depth += 1
        succeeded = False
        try:
            yield
            succeeded = True
        finally:
            self._access_batch_depth = max(0, self._access_batch_depth - 1)
            if self._access_batch_depth == 0:
                if succeeded:
                    self.flush_access_updates()
                else:
                    self._pending_access_updates.clear()

    def flush_access_updates(self) -> int:
        """Persist buffered `last_accessed_tick` updates in chunked bulk UPDATEs."""
        if not self._pending_access_updates:
            return 0
        pending = dict(self._pending_access_updates)
        by_tick: dict[int, list[int]] = {}
        for mem_id, access_tick in pending.items():
            by_tick.setdefault(int(access_tick), []).append(int(mem_id))
        updated = 0
        ws = self.world_state
        with self.store.savepoint("memory_access_batch"):
            for access_tick, ids in by_tick.items():
                ids.sort()
                for start in range(0, len(ids), 500):
                    chunk = ids[start:start + 500]
                    marks = ",".join("?" for _ in chunk)
                    self.store.execute(
                        f"UPDATE memories SET last_accessed_tick=? WHERE id IN ({marks})",
                        (access_tick, *chunk),
                    )
                    updated += len(chunk)
                    if ws is not None and hasattr(ws, "memory_last_accessed_by_id"):
                        for mid in chunk:
                            prev = ws.memory_last_accessed_by_id.get(mid)
                            if prev is None or access_tick > prev:
                                ws.memory_last_accessed_by_id[mid] = access_tick
        self._pending_access_updates.clear()
        return updated

    def _has_fts5(self) -> bool:
        if self._fts5_available is None:
            self._fts5_available = self.store.query_one(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memories_fts'"
            ) is not None
        return self._fts5_available

    def sync_fts5(self) -> int:
        """Synchronize watermark-tracked `memories_fts` with all new/edited `memories` rows."""
        if not self._has_fts5() or self.store.read_only:
            return 0
        state_row = self.store.query_one(
            "SELECT max_synced_id, dirty FROM memories_fts_state WHERE id=1"
        )
        if state_row is None:
            return 0
        max_synced = int(state_row["max_synced_id"] or 0)
        dirty = int(state_row["dirty"] or 0)
        max_mem = int(self.store.scalar(
            "SELECT COALESCE(MAX(id), 0) FROM memories", default=0
        ))
        if not dirty and max_mem <= max_synced:
            return 0
        with self.store.savepoint("memories_fts_sync"):
            if dirty:
                self.store.execute("INSERT INTO memories_fts(memories_fts) VALUES('rebuild')")
                synced = max_mem
            else:
                self.store.execute(
                    "INSERT INTO memories_fts(rowid, text) "
                    "SELECT id, text FROM memories WHERE id > ? ORDER BY id",
                    (max_synced,),
                )
                synced = max(0, max_mem - max_synced)
            self.store.execute(
                "UPDATE memories_fts_state SET max_synced_id=?, dirty=0 WHERE id=1",
                (max_mem,),
            )
        return synced

    def flush_belief_updates(self) -> None:
        """Write buffered belief updates to SQLite without tearing down the cache."""
        pending = self._pending_belief_updates
        if not pending:
            return
        self._pending_belief_updates = {}
        self.store.executemany(
            "UPDATE beliefs SET value=?, updated_tick=? WHERE id=?",
            [(val, utick, bid) for bid, (val, utick) in pending.items()],
        )

    @contextmanager
    def cache_beliefs(self, agent_ids: Optional[list[int]] = None):
        """Preload existing belief rows and batch SQL UPDATEs across an execution pass."""
        if self._belief_cache is not None:
            yield
            return
        cache: dict[tuple[int, str], tuple[int, float]] = {}
        if agent_ids is None:
            for bid, aid, key, val in self.store.query_tuples(
                "SELECT id, agent_id, key, value FROM beliefs"
            ):
                cache[(int(aid), str(key))] = (int(bid), float(val))
        else:
            unique_ids = sorted({int(aid) for aid in agent_ids})
            for start in range(0, len(unique_ids), 500):
                chunk = unique_ids[start:start + 500]
                marks = ",".join("?" for _ in chunk)
                for bid, aid, key, val in self.store.query_tuples(
                    f"SELECT id, agent_id, key, value FROM beliefs WHERE agent_id IN ({marks})",
                    chunk,
                ):
                    cache[(int(aid), str(key))] = (int(bid), float(val))
        self._belief_cache = cache
        self._belief_cache_agents = set(unique_ids) if agent_ids is not None else None
        self._pending_belief_updates = {}
        try:
            yield
            self.flush_belief_updates()
        finally:
            self._belief_cache = None
            self._belief_cache_agents = None
            self._pending_belief_updates = None

    def _mark_accessed(self, memory_ids: list[int], tick: int) -> None:
        if not memory_ids:
            return
        access_tick = int(tick)
        ws = self.world_state
        interval = self.last_access_write_interval_ticks
        if interval > 1:
            filtered: list[int] = []
            seen_cache: dict[int, int] = (
                ws.memory_last_accessed_by_id
                if ws is not None and hasattr(ws, "memory_last_accessed_by_id")
                else {}
            )
            missing_ids = [int(mid) for mid in set(memory_ids) if int(mid) not in seen_cache]
            if missing_ids:
                marks = ",".join("?" for _ in missing_ids)
                for row_id, prev_acc in self.store.query_tuples(
                    f"SELECT id, last_accessed_tick FROM memories WHERE id IN ({marks})",
                    tuple(missing_ids),
                ):
                    if prev_acc is not None:
                        seen_cache[int(row_id)] = int(prev_acc)
            for mid in memory_ids:
                mid_int = int(mid)
                prev_tick = seen_cache.get(mid_int)
                if prev_tick is None or (access_tick - prev_tick) >= interval:
                    filtered.append(mid_int)
            memory_ids = filtered
            if not memory_ids:
                return
        if self._access_batch_depth > 0:
            for mid in memory_ids:
                prev = self._pending_access_updates.get(mid)
                if prev is None or access_tick > prev:
                    self._pending_access_updates[mid] = access_tick
            return
        if len(memory_ids) == 1:
            mid_int = int(memory_ids[0])
            self.store.update("memories", mid_int, last_accessed_tick=access_tick)
            if ws is not None and hasattr(ws, "memory_last_accessed_by_id"):
                ws.memory_last_accessed_by_id[mid_int] = access_tick
            return
        ordered = sorted(set(memory_ids))
        marks = ",".join("?" for _ in ordered)
        self.store.execute(
            f"UPDATE memories SET last_accessed_tick=? WHERE id IN ({marks})",
            (access_tick, *ordered),
        )
        if ws is not None and hasattr(ws, "memory_last_accessed_by_id"):
            for mid_int in ordered:
                ws.memory_last_accessed_by_id[mid_int] = access_tick

    # ── retrieval ────────────────────────────────────────────────────────────
    def retrieve(self, agent_id: int, tick: int, k: int = 6,
                 query_entities: Optional[list[str]] = None, *,
                 query_text: Optional[str] = None,
                 use_fts5: Optional[bool] = None,
                 mark_access: bool = True,
                 texts_only: bool = False) -> list:
        agent_id = int(agent_id)
        tick = int(tick)
        fts5_active = self.fts5_enabled if use_fts5 is None else bool(use_fts5)

        ws = self.world_state
        ws_tuples = None
        if (
            ws is not None
            and ws.is_ready(tick)
            and agent_id in ws.memories_hydrated_for
        ):
            ws_tuples = ws.recent_memories_by_agent.get(agent_id, [])
            recent_rows = None
        else:
            recent_rows = self.store.query(
                "SELECT * FROM memories WHERE agent_id=? AND demoted=0 ORDER BY tick DESC LIMIT 200",
                (agent_id,))

        qset = frozenset(query_entities or ())
        qlen = len(qset)
        ext_research = self._external_research_active()
        use_last_acc = ext_research and self.recency_uses_last_accessed
        use_embeddings = (
            ext_research
            and self.embeddings_cfg["enabled"]
            and bool(query_text)
            and self._has_embedding_tables()
        )
        if use_embeddings:
            model_id = self.embeddings_cfg["model_id"]
            dims = self.embeddings_cfg["dimensions"]
            q_vec = self._resolve_query_vector(str(query_text), tick)
            overfetch = max(k, k * self.embeddings_cfg["top_k_multiplier"])
            emb_rows = self.store.query(
                "SELECT m.id, m.tick, m.kind, m.text, m.importance, m.entities_json, "
                "m.last_accessed_tick, e.vec_blob "
                "FROM memories m "
                "LEFT JOIN memory_embeddings e ON e.memory_id=m.id AND e.model_id=? AND e.agent_id=m.agent_id "
                "WHERE m.agent_id=? AND m.demoted=0 "
                "ORDER BY m.tick DESC, m.id DESC LIMIT ?",
                (model_id, agent_id, max(200, overfetch)),
            )
            if emb_rows:
                rec_raw: list[int] = []
                imp_raw: list[int] = []
                rel_raw: list[int] = []
                meta: list[tuple[int, int, str, str, float]] = []
                for r in emb_rows:
                    mid = int(r["id"])
                    m_tick = int(r["tick"])
                    m_last = int(r["last_accessed_tick"]) if r["last_accessed_tick"] is not None else m_tick
                    eff_tick = max(m_tick, m_last) if use_last_acc else m_tick
                    age = max(0, tick - eff_tick)
                    rec_u = int(round(_recency_decay(age) * 1_000_000))
                    m_imp = float(r["importance"])
                    imp_u = 1_000_000 if m_imp >= 10.0 else int(round(max(0.0, m_imp) * 100_000))
                    blob = r["vec_blob"]
                    if blob is not None:
                        rel_v = dot_q15(q_vec, unpack_q15_vector(bytes(blob), dims))
                    elif qlen:
                        ents = _parse_entities_fast(r["entities_json"])
                        rel_v = int(round((len(ents & qset) / qlen) * 1_000_000)) if ents else 0
                    else:
                        rel_v = 0
                    rec_raw.append(rec_u)
                    imp_raw.append(imp_u)
                    rel_raw.append(rel_v)
                    meta.append((mid, m_tick, str(r["text"]), str(r["kind"]), m_imp))
                rec_norm = normalize_micro_units(rec_raw)
                imp_norm = normalize_micro_units(imp_raw)
                rel_norm = normalize_micro_units(rel_raw)
                w = self.embeddings_cfg["hybrid_weights"]
                scored_emb: list[tuple[int, int, int, str, str, float]] = []
                for idx, (mid, m_tick, m_text, m_kind, m_imp) in enumerate(meta):
                    score_u = (
                        w["recency"] * rec_norm[idx]
                        + w["importance"] * imp_norm[idx]
                        + w["relevance"] * rel_norm[idx]
                    ) // 10_000
                    scored_emb.append((score_u, m_tick, mid, m_text, m_kind, m_imp))
                scored_emb.sort(key=lambda t: (-t[0], -t[1], -t[2]))
                top_emb = scored_emb[:k]
                if mark_access and top_emb:
                    self._mark_accessed([t[2] for t in top_emb], tick)
                if texts_only:
                    return [t[3] for t in top_emb]
                return [
                    {"id": t[2], "tick": t[1], "text": t[3], "kind": t[4], "importance": t[5]}
                    for t in top_emb
                ]

        if not fts5_active:
            scored = []
            if ws_tuples is not None:
                r_table = _RECENCY_DECAY_TABLE
                last_acc_map = (
                    ws.memory_last_accessed_by_id
                    if use_last_acc and ws is not None and hasattr(ws, "memory_last_accessed_by_id")
                    else None
                )
                if ext_research:
                    scored_det: list[tuple[float, int, int, int]] = []
                    sd_append = scored_det.append
                    for idx, (mid, m_tick, _m_kind, _m_text, m_imp, ents) in enumerate(ws_tuples):
                        eff_tick = (
                            max(m_tick, last_acc_map.get(mid, m_tick))
                            if last_acc_map is not None else m_tick
                        )
                        age = tick - eff_tick if tick >= eff_tick else 0
                        recency = r_table[age] if age < 256 else 0.5 ** (age / RECENCY_HALFLIFE)
                        imp_term = 0.3 if m_imp >= 10.0 else (0.3 * (m_imp / 10.0))
                        rel_term = (0.2 * (len(ents & qset) / qlen)) if (qlen and ents) else 0.0
                        sd_append((-(0.5 * recency + imp_term + rel_term), -m_tick, -mid, idx))
                    if len(scored_det) > k * 2:
                        chosen_idx = [row[3] for row in heapq.nsmallest(k, scored_det)]
                    else:
                        scored_det.sort()
                        chosen_idx = [row[3] for row in scored_det[:k]]
                else:
                    scored_idx: list[tuple[float, int]] = []
                    s_append = scored_idx.append
                    if qlen:
                        for idx, (_mid, m_tick, _m_kind, _m_text, m_imp, ents) in enumerate(ws_tuples):
                            age = tick - m_tick if tick >= m_tick else 0
                            recency = r_table[age] if age < 256 else 0.5 ** (age / RECENCY_HALFLIFE)
                            imp_term = 0.3 if m_imp >= 10.0 else (0.3 * (m_imp / 10.0))
                            rel_term = (0.2 * (len(ents & qset) / qlen)) if ents else 0.0
                            s_append((-(0.5 * recency + imp_term + rel_term), idx))
                    else:
                        for idx, (_mid, m_tick, _m_kind, _m_text, m_imp, _ents) in enumerate(ws_tuples):
                            age = tick - m_tick if tick >= m_tick else 0
                            recency = r_table[age] if age < 256 else 0.5 ** (age / RECENCY_HALFLIFE)
                            imp_term = 0.3 if m_imp >= 10.0 else (0.3 * (m_imp / 10.0))
                            s_append((-(0.5 * recency + imp_term), idx))
                    if len(scored_idx) > k * 2:
                        chosen_idx = [idx for _, idx in heapq.nsmallest(k, scored_idx)]
                    else:
                        scored_idx.sort()
                        chosen_idx = [idx for _, idx in scored_idx[:k]]
                top_t = [ws_tuples[idx] for idx in chosen_idx]
                if mark_access and top_t:
                    self._mark_accessed([t[0] for t in top_t], tick)
                if texts_only:
                    return [t[3] for t in top_t]
                return [
                    {"id": t[0], "tick": t[1], "text": t[3], "kind": t[2], "importance": t[4]}
                    for t in top_t
                ]
            for r in recent_rows:
                m_tick = int(r["tick"])
                if use_last_acc:
                    raw_acc = r["last_accessed_tick"]
                    eff_tick = max(m_tick, int(raw_acc)) if raw_acc is not None else m_tick
                else:
                    eff_tick = m_tick
                recency = _recency_decay(tick - eff_tick if tick >= eff_tick else 0)
                m_imp = float(r["importance"])
                importance = 1.0 if m_imp >= 10.0 else (m_imp / 10.0)
                if qlen:
                    ents = _parse_entities_fast(r["entities_json"])
                    relevance = (len(ents & qset) / qlen) if ents else 0.0
                else:
                    relevance = 0.0
                score = retrieval_score(
                    recency_decay=recency,
                    importance=importance,
                    relevance=relevance,
                )
                scored.append((score, r))
            if ext_research:
                scored.sort(key=lambda t: (-t[0], -int(t[1]["tick"]), -int(t[1]["id"])))
            else:
                scored.sort(key=lambda t: -t[0])
            top = scored[:k]
            if mark_access and top:
                self._mark_accessed([int(r["id"]) for _, r in top], tick)
            if texts_only:
                return [r["text"] for _, r in top]
            return [{"id": int(r["id"]), "tick": int(r["tick"]), "text": r["text"],
                     "kind": r["kind"], "importance": float(r["importance"])} for _, r in top]

        # FTS5 BM25 retrieval: combine full-history FTS5 hits (beyond 200 rows)
        # with the recent 200-row candidate window deterministically.
        candidates: dict[int, tuple[int, int, str, str, float, frozenset[str]]] = {}
        if ws_tuples is not None:
            for item in ws_tuples:
                candidates[item[0]] = item
        else:
            for r in recent_rows:
                mid = int(r["id"])
                candidates[mid] = (
                    mid,
                    int(r["tick"]),
                    str(r["kind"]),
                    str(r["text"]),
                    float(r["importance"]),
                    _parse_entities_fast(r["entities_json"]),
                )
        fts_ranks: dict[int, float] = {}
        query_terms = _extract_fts5_terms(query_text=query_text, query_entities=query_entities)
        fts_query = " OR ".join(f'"{term}"' for term in query_terms)
        if fts_query:
            fts_limit = max(64, int(k) * 10)
            read_only_fallback_min_id: Optional[int] = None
            has_fts5 = self._has_fts5()
            query_synced_fts = has_fts5
            synced_max_id: Optional[int] = None
            if not has_fts5:
                read_only_fallback_min_id = 0
            elif self.store.read_only:
                state_row = self.store.query_one(
                    "SELECT max_synced_id, dirty FROM memories_fts_state WHERE id=1"
                )
                max_synced = int(state_row["max_synced_id"] or 0) if state_row else 0
                dirty = int(state_row["dirty"] or 0) if state_row else 1
                max_mem = int(self.store.scalar(
                    "SELECT COALESCE(MAX(id), 0) FROM memories", default=0
                ))
                if dirty:
                    query_synced_fts = False
                    read_only_fallback_min_id = 0
                else:
                    synced_max_id = max_synced
                    query_synced_fts = max_synced > 0
                    if max_mem > max_synced:
                        read_only_fallback_min_id = max_synced
            else:
                self.sync_fts5()

            if query_synced_fts:
                try:
                    if synced_max_id is not None:
                        fts_rows = self.store.query(
                            "SELECT m.id, m.tick, m.kind, m.text, m.importance, m.entities_json, "
                            "bm25(memories_fts) AS fts_rank "
                            "FROM memories_fts "
                            "JOIN memories m ON m.id = memories_fts.rowid "
                            "WHERE memories_fts MATCH ? AND m.agent_id=? AND m.demoted=0 "
                            "AND m.id <= ? "
                            "ORDER BY fts_rank ASC, m.tick DESC, m.id DESC "
                            "LIMIT ?",
                            (fts_query, agent_id, synced_max_id, fts_limit),
                        )
                    else:
                        fts_rows = self.store.query(
                            "SELECT m.id, m.tick, m.kind, m.text, m.importance, m.entities_json, "
                            "bm25(memories_fts) AS fts_rank "
                            "FROM memories_fts "
                            "JOIN memories m ON m.id = memories_fts.rowid "
                            "WHERE memories_fts MATCH ? AND m.agent_id=? AND m.demoted=0 "
                            "ORDER BY fts_rank ASC, m.tick DESC, m.id DESC "
                            "LIMIT ?",
                            (fts_query, agent_id, fts_limit),
                        )
                except sqlite3.OperationalError:
                    fts_rows = []
                for r in fts_rows:
                    mid = int(r["id"])
                    if mid not in candidates:
                        candidates[mid] = (
                            mid,
                            int(r["tick"]),
                            str(r["kind"]),
                            str(r["text"]),
                            float(r["importance"]),
                            _parse_entities_fast(r["entities_json"]),
                        )
                    fts_ranks[mid] = float(r["fts_rank"])

            if read_only_fallback_min_id is not None:
                # Read-only DB has unsynced or dirty FTS rows: scan those rows
                # deterministically without mutating the read-only artifact.
                term_parts = [term.split() for term in query_terms]
                unsynced_rows = self.store.query_tuples(
                    "SELECT id, tick, kind, text, importance, entities_json "
                    "FROM memories WHERE agent_id=? AND demoted=0 AND id > ? "
                    "ORDER BY tick DESC, id DESC",
                    (agent_id, read_only_fallback_min_id),
                )
                fallback_hits: list[tuple[float, int, int, str, str, float, Any]] = []
                for mid_raw, m_tick, m_kind, m_text, m_imp, raw_ents in unsynced_rows:
                    words = [w.lower() for w in _FTS5_WORD_RE.findall(str(m_text))]
                    if not words:
                        continue
                    word_set = set(words)
                    matched = 0
                    for parts in term_parts:
                        if len(parts) == 1:
                            if parts[0] in word_set:
                                matched += 1
                        else:
                            plen = len(parts)
                            if parts[0] in word_set and any(
                                words[idx:idx + plen] == parts
                                for idx in range(len(words) - plen + 1)
                            ):
                                matched += 1
                    if matched > 0:
                        pseudo_rank = -(matched / max(1, len(term_parts)))
                        fallback_hits.append((
                            pseudo_rank, int(m_tick), int(mid_raw),
                            str(m_kind), str(m_text), float(m_imp), raw_ents,
                        ))
                fallback_hits.sort(key=lambda t: (t[0], -t[1], -t[2]))
                for pseudo_rank, m_tick, mid, m_kind, m_text, m_imp, raw_ents in fallback_hits[:fts_limit]:
                    if mid not in candidates:
                        candidates[mid] = (
                            mid, m_tick, m_kind, m_text, m_imp,
                            _parse_entities_fast(raw_ents),
                        )
                    if mid not in fts_ranks or pseudo_rank < fts_ranks[mid]:
                        fts_ranks[mid] = pseudo_rank

        best_mag = max(
            (max(0.0, -rank) for rank in fts_ranks.values()),
            default=0.0,
        )
        has_fts_hits = bool(fts_ranks)
        fts_last_acc: dict[int, int] = {}
        if use_last_acc:
            if ws is not None and hasattr(ws, "memory_last_accessed_by_id"):
                fts_last_acc.update(ws.memory_last_accessed_by_id)
            missing_fts = [mid for mid in candidates if mid not in fts_last_acc]
            if missing_fts:
                for start_i in range(0, len(missing_fts), 500):
                    chunk = missing_fts[start_i:start_i + 500]
                    marks = ",".join("?" for _ in chunk)
                    for row_id, prev_acc in self.store.query_tuples(
                        f"SELECT id, last_accessed_tick FROM memories WHERE id IN ({marks})",
                        tuple(chunk),
                    ):
                        if prev_acc is not None:
                            fts_last_acc[int(row_id)] = int(prev_acc)
        scored_fts = []
        for mid, (_, m_tick, m_kind, m_text, m_imp, ents) in candidates.items():
            eff_tick = max(m_tick, fts_last_acc.get(mid, m_tick)) if use_last_acc else m_tick
            recency = _recency_decay(tick - eff_tick if tick >= eff_tick else 0)
            importance = 1.0 if m_imp >= 10.0 else (m_imp / 10.0)
            entity_rel = (len(ents & qset) / qlen) if (qlen and ents) else 0.0
            if mid in fts_ranks:
                mag = max(0.0, -fts_ranks[mid])
                bm25_rel = min(1.0, mag / best_mag) if best_mag > 0.0 else 1.0
            else:
                bm25_rel = 0.0
            relevance = max(entity_rel, bm25_rel)
            score = (
                fts5_retrieval_score(
                    recency_decay=recency,
                    importance=importance,
                    relevance=relevance,
                )
                if has_fts_hits
                else retrieval_score(
                    recency_decay=recency,
                    importance=importance,
                    relevance=relevance,
                )
            )
            scored_fts.append((score, m_tick, mid, m_text, m_kind, m_imp))
        scored_fts.sort(key=lambda t: (-t[0], -t[1], -t[2]))
        top_fts = scored_fts[:k]
        if mark_access and top_fts:
            self._mark_accessed([t[2] for t in top_fts], tick)
        if texts_only:
            return [t[3] for t in top_fts]
        return [
            {"id": t[2], "tick": t[1], "text": t[3], "kind": t[4], "importance": t[5]}
            for t in top_fts
        ]

    def todays_observations(self, agent_id: int, tick: int) -> list[dict]:
        rows = self.store.query(
            "SELECT * FROM memories WHERE agent_id=? AND tick=? AND kind='observation' ORDER BY id",
            (agent_id, tick))
        return [{"text": r["text"], "importance": float(r["importance"]), "kind": r["kind"]} for r in rows]

    def write_summary(
        self,
        agent_id: int,
        tick: int,
        summary: str,
        importance: float,
        *,
        entities: Optional[list[str]] = None,
        parent_ids: Optional[list[int]] = None,
    ) -> None:
        if not summary:
            return
        use_ext = self._external_research_active()
        self.observe(
            agent_id, tick, summary, importance=importance, kind="summary",
            entities=(entities if (use_ext and self.preserve_entities_on_rollup) else None),
            parent_ids=(parent_ids if (use_ext and self.lineage_enabled) else None),
        )

    def weekly_rollup(
        self,
        agent_id: int,
        tick: int,
        summary: str,
        importance: float = 1.0,
        window_start: Optional[int] = None,
        *,
        entities: Optional[list[str]] = None,
        parent_ids: Optional[list[int]] = None,
    ) -> None:
        """Persist one weekly synthesis, then demote the daily source summaries.

        `window_start` is the first tick of the roll-up window the runtime used.
        It defaults to the seven-day window so existing callers are unchanged.
        """
        if not summary:
            return
        existing = self.store.query_one(
            "SELECT id FROM memories WHERE agent_id=? AND kind='weekly_summary' AND tick=?",
            (agent_id, tick))
        if not existing:
            use_ext = self._external_research_active()
            self.observe(
                agent_id, tick, summary, importance=importance, kind="weekly_summary",
                entities=(entities if (use_ext and self.preserve_entities_on_rollup) else None),
                parent_ids=(parent_ids if (use_ext and self.lineage_enabled) else None),
            )
        start = tick - 6 if window_start is None else int(window_start)
        cur = self.store.execute(
            "UPDATE memories SET demoted=1 WHERE agent_id=? AND kind='summary' "
            "AND tick BETWEEN ? AND ? AND demoted=0",
            (agent_id, start, tick))
        if self.world_state is not None and cur.rowcount:
            self.world_state.on_summaries_demoted(agent_id, start, tick, cur.rowcount)

    def weekly_rollup_many(
        self,
        tick: int,
        items: list[tuple],
        *,
        window_start: Optional[int] = None,
    ) -> None:
        """Batch-persist weekly summaries and demote daily summaries for a cohort.

        Accepts legacy 3-tuples ``(aid, summary, imp)`` or Semantics 30+ 5-tuples
        ``(aid, summary, imp, entities, parent_ids)``.
        """
        normalized: list[tuple[int, str, float, Optional[list[str]], Optional[list[int]]]] = []
        for item in items:
            if len(item) == 5:
                aid, summary, imp, entities, parent_ids = item
            else:
                aid, summary, imp = item
                entities, parent_ids = None, None
            if summary:
                normalized.append((int(aid), str(summary), float(imp), entities, parent_ids))
        if not normalized:
            return
        agent_ids = [row[0] for row in normalized]
        existing: set[int] = set()
        for start_i in range(0, len(agent_ids), 500):
            chunk = agent_ids[start_i:start_i + 500]
            marks = ",".join("?" for _ in chunk)
            for (aid,) in self.store.query_tuples(
                f"SELECT agent_id FROM memories WHERE agent_id IN ({marks}) "
                "AND kind='weekly_summary' AND tick=?",
                (*chunk, tick),
            ):
                existing.add(int(aid))
        use_ext = self._external_research_active()
        has_lineage = use_ext and self.lineage_enabled and self._has_lineage_cols()
        use_entities = use_ext and self.preserve_entities_on_rollup
        to_insert: list[tuple] = []
        for aid, summary, imp, entities, parent_ids in normalized:
            if aid in existing:
                continue
            ent_json = json.dumps(merge_memory_entities([entities])) if (use_entities and entities) else "[]"
            if has_lineage:
                parent_json, resolved_depth = self._validate_and_resolve_lineage(aid, parent_ids, None)
                to_insert.append(
                    (aid, tick, "weekly_summary", summary, imp, ent_json, tick, 0, parent_json, resolved_depth)
                )
            else:
                to_insert.append((aid, tick, "weekly_summary", summary, imp, ent_json, tick, 0))
        if to_insert:
            self.observe_many(to_insert)
        start = tick - 6 if window_start is None else int(window_start)
        ws = self.world_state
        for start_i in range(0, len(agent_ids), 500):
            chunk = agent_ids[start_i:start_i + 500]
            marks = ",".join("?" for _ in chunk)
            if ws is not None:
                counts_by_agent = {
                    int(aid): int(cnt)
                    for aid, cnt in self.store.query_tuples(
                        f"SELECT agent_id, COUNT(*) FROM memories "
                        f"WHERE agent_id IN ({marks}) AND kind='summary' "
                        "AND tick BETWEEN ? AND ? AND demoted=0 GROUP BY agent_id",
                        (*chunk, start, tick),
                    )
                }
            else:
                counts_by_agent = {}
            self.store.execute(
                f"UPDATE memories SET demoted=1 WHERE agent_id IN ({marks}) "
                "AND kind='summary' AND tick BETWEEN ? AND ? AND demoted=0",
                (*chunk, start, tick),
            )
            if ws is not None:
                for aid, cnt in counts_by_agent.items():
                    if cnt:
                        ws.on_summaries_demoted(aid, start, tick, cnt)

    # ── beliefs ──────────────────────────────────────────────────────────────
    def get_beliefs(self, agent_id: int, *, tick: Optional[int] = None) -> dict[str, float]:
        ws = self.world_state
        if (
            ws is not None
            and ws.valid
            and (tick is None or ws.tick == int(tick))
            and (ws.cohort_agent_ids is None or int(agent_id) in ws.cohort_agent_ids)
        ):
            return ws.agent_beliefs_copy(agent_id)
        rows = self.store.query("SELECT key, value FROM beliefs WHERE agent_id=?", (agent_id,))
        return {r["key"]: float(r["value"]) for r in rows}

    @staticmethod
    def _reserved_range(key: str) -> Optional[tuple[float, float]]:
        if key.startswith("trust:bank:"):
            return 0.0, 1.0
        if key == "sentiment":
            return -1.0, 1.0
        if key == "inflation_expectation":
            return -0.05, 0.25
        return None

    def set_belief(
        self,
        agent_id: int,
        key: str,
        value: float,
        tick: int,
        *,
        source: str = "direct",
        source_llm_call_id: Optional[int] = None,
    ) -> float:
        raw_value = float(value)
        if not math.isfinite(raw_value):
            if self.audit_history:
                self.store.log_event(
                    tick, "belief_update_rejected", {
                        "agent_id": agent_id, "key": key,
                        "raw_value": str(raw_value), "reason": "non_finite",
                        "source": source, "source_llm_call_id": source_llm_call_id,
                    }, phase="MEMORY" if source == "memory" else "EXECUTION",
                    subject_type="agent", subject_id=agent_id, importance=1.0)
            raise ValueError("belief value must be finite")

        normalized = raw_value
        reserved_bounds = self._reserved_range(key)
        bounds = reserved_bounds if self.enforce_reserved_ranges else None
        if bounds is not None:
            normalized = min(bounds[1], max(bounds[0], raw_value))

        belief_cache = self._belief_cache
        cache_eligible = (
            belief_cache is not None
            and (self._belief_cache_agents is None or int(agent_id) in self._belief_cache_agents)
        )
        cache_key = (int(agent_id), str(key))
        cached_existing = belief_cache.get(cache_key) if cache_eligible else None
        if cached_existing is not None:
            existing_id: Optional[int] = cached_existing[0]
            old_value: Optional[float] = cached_existing[1]
        else:
            existing = self.store.query_one(
                "SELECT id, value FROM beliefs WHERE agent_id=? AND key=?", (agent_id, key))
            existing_id = int(existing["id"]) if existing else None
            old_value = float(existing["value"]) if existing else None
        if (
            reserved_bounds is not None
            and self._is_model_authored(source_llm_call_id)
            and model_grounding_active(self.config, tick)
        ):
            if existing_id is None:
                self._log_grounding_rejection(
                    agent_id,
                    key,
                    raw_value,
                    tick,
                    source,
                    source_llm_call_id,
                    reason="missing_model_baseline",
                    old_value=None,
                )
                raise ValueError(
                    "grounded model belief update requires an existing baseline")
            if abs(raw_value - old_value) > self.model_max_reserved_step:
                self._log_grounding_rejection(
                    agent_id,
                    key,
                    raw_value,
                    tick,
                    source,
                    source_llm_call_id,
                    reason="model_reserved_step_limit",
                    old_value=old_value,
                )
                raise ValueError(
                    "grounded model belief update exceeds the configured step")
        if existing_id is not None:
            if cache_eligible and self._pending_belief_updates is not None:
                self._pending_belief_updates[existing_id] = (normalized, tick)
            else:
                self.store.update(
                    "beliefs", existing_id, value=normalized, updated_tick=tick)
            if cache_eligible and belief_cache is not None:
                belief_cache[cache_key] = (existing_id, normalized)
        else:
            new_id = self.store.insert("beliefs", agent_id=agent_id, key=key, value=normalized,
                                       updated_tick=tick)
            if cache_eligible and belief_cache is not None:
                belief_cache[cache_key] = (new_id, normalized)

        if self.audit_history:
            payload = {
                "agent_id": agent_id, "key": key, "old_value": old_value,
                "raw_value": raw_value, "new_value": normalized,
                "normalized": normalized != raw_value, "source": source,
                "source_llm_call_id": source_llm_call_id,
            }
            phase = "MEMORY" if source == "memory" else (
                "NIGHT_CLOSE" if source == "genesis" else "EXECUTION")
            if normalized != raw_value:
                self.store.log_event(
                    tick, "belief_update_normalized", payload, phase=phase,
                    subject_type="agent", subject_id=agent_id, importance=1.0)
            self.store.log_event(
                tick, "belief_updated", payload, phase=phase,
                subject_type="agent", subject_id=agent_id, importance=0.5)
        return normalized

    def _is_model_authored(self, source_llm_call_id: Optional[int]) -> bool:
        if source_llm_call_id is None:
            return False
        provider = self.store.scalar(
            "SELECT provider FROM llm_calls WHERE id=?",
            (int(source_llm_call_id),),
            default=None,
        )
        return str(provider or "").lower() != "scripted"

    def _log_grounding_rejection(
        self,
        agent_id: int,
        key: str,
        raw_value: float,
        tick: int,
        source: str,
        source_llm_call_id: Optional[int],
        *,
        reason: str,
        old_value: Optional[float],
    ) -> None:
        self.store.log_event(
            tick,
            "belief_update_rejected",
            {
                "agent_id": agent_id,
                "key": key,
                "old_value": old_value,
                "raw_value": raw_value,
                "reason": reason,
                "source": source,
                "source_llm_call_id": source_llm_call_id,
                "model_max_reserved_step": self.model_max_reserved_step,
            },
            phase="MEMORY" if source == "memory" else "EXECUTION",
            subject_type="agent",
            subject_id=agent_id,
            importance=1.0,
        )

    def apply_belief_updates(
        self,
        agent_id: int,
        updates: list[dict],
        tick: int,
        *,
        source: str = "direct",
        source_llm_call_id: Optional[int] = None,
    ) -> None:
        if not updates:
            return
        if (
            self._belief_cache is not None
            and self._pending_belief_updates is not None
            and source_llm_call_id is None
        ):
            from datetime import datetime, timezone
            now = datetime.now(timezone.utc).isoformat()
            override = getattr(self.store, "_event_phase_override", None)
            phase = "MEMORY" if source == "memory" else (
                "NIGHT_CLOSE" if source == "genesis" else "EXECUTION")
            effective_phase = override if (override is not None and phase == "NIGHT_CLOSE") else phase
            event_rows: list[tuple] = []
            for u in updates:
                if not isinstance(u, dict):
                    continue
                key = u.get("key")
                if key is None:
                    continue
                try:
                    raw_value = float(u.get("value", 0.0))
                except (TypeError, ValueError, OverflowError):
                    continue
                key_str = str(key)
                if not math.isfinite(raw_value):
                    if self.audit_history:
                        event_rows.append((
                            tick,
                            "MEMORY" if source == "memory" else "EXECUTION",
                            "belief_update_rejected",
                            "agent",
                            agent_id,
                            1.0,
                            json.dumps({
                                "agent_id": agent_id, "key": key_str,
                                "raw_value": str(raw_value), "reason": "non_finite",
                                "source": source, "source_llm_call_id": None,
                            }),
                            now,
                        ))
                    continue
                normalized = raw_value
                if self.enforce_reserved_ranges:
                    bounds = self._reserved_range(key_str)
                    if bounds is not None:
                        normalized = min(bounds[1], max(bounds[0], raw_value))
                cache_key = (int(agent_id), key_str)
                cache_eligible = (
                    self._belief_cache_agents is None
                    or int(agent_id) in self._belief_cache_agents
                )
                cached = self._belief_cache.get(cache_key) if cache_eligible else None
                if cached is not None:
                    existing_id, old_value = cached
                    self._pending_belief_updates[existing_id] = (normalized, tick)
                    self._belief_cache[cache_key] = (existing_id, normalized)
                else:
                    existing_row = self.store.query_one(
                        "SELECT id, value FROM beliefs WHERE agent_id=? AND key=?",
                        (agent_id, key_str),
                    )
                    if existing_row is not None:
                        existing_id = int(existing_row["id"])
                        old_value = float(existing_row["value"])
                        if cache_eligible:
                            self._pending_belief_updates[existing_id] = (normalized, tick)
                            self._belief_cache[cache_key] = (existing_id, normalized)
                        else:
                            self.store.update(
                                "beliefs", existing_id, value=normalized, updated_tick=tick
                            )
                    else:
                        old_value = None
                        new_id = self.store.insert(
                            "beliefs", agent_id=agent_id, key=key_str,
                            value=normalized, updated_tick=tick)
                        if cache_eligible:
                            self._belief_cache[cache_key] = (new_id, normalized)
                if self.audit_history:
                    payload_json = json.dumps({
                        "agent_id": agent_id, "key": key_str, "old_value": old_value,
                        "raw_value": raw_value, "new_value": normalized,
                        "normalized": normalized != raw_value, "source": source,
                        "source_llm_call_id": None,
                    })
                    if normalized != raw_value:
                        event_rows.append((
                            tick, effective_phase, "belief_update_normalized",
                            "agent", agent_id, 1.0, payload_json, now,
                        ))
                    event_rows.append((
                        tick, effective_phase, "belief_updated",
                        "agent", agent_id, 0.5, payload_json, now,
                    ))
            if event_rows:
                self.store.log_events_many(event_rows)
            return
        for u in updates:
            if not isinstance(u, dict):
                # Model-authored updates may be malformed; skip, never crash.
                continue
            key = u.get("key")
            if key is None:
                continue
            try:
                self.set_belief(
                    agent_id, str(key), float(u.get("value", 0.0)), tick,
                    source=source, source_llm_call_id=source_llm_call_id)
            except (TypeError, ValueError, OverflowError):
                continue
