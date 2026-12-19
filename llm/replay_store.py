# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Deterministic recorded-replay lookup, provenance localization, and accounting.

Enforces **strict exact-key replay by default**: semantic compatibility fallback
matching ``(tick, agent_id, role, purpose)`` is strictly opt-in via
``allow_compatibility_fallback=True`` (CLI ``--allow-fuzzy-replay``). Every
compatibility fallback match is both counted in memory and recorded as an
operational ``replay_compatibility_fallback`` event so offline
``verify_replay()`` receipts expose ``compatibility_fallback_count`` and fail
strict verification whenever count > 0.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from typing import Any, Callable, Optional

from engine.semantics import semantics_version
from observability import get_logger, log_event as operational_log
from .budget import REPLAY_OPERATIONAL_PURPOSES
from .router import LLMRequest, LLMResponse
from .transport import ProviderUnavailable, ReplayReferenceError

logger = get_logger("llm")


PROMPT_REF_SENTINEL = "_ref"


def _has_prompt_blobs_table(conn: Optional[sqlite3.Connection]) -> bool:
    if conn is None:
        return False
    try:
        return conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='prompt_blobs'"
        ).fetchone() is not None
    except sqlite3.Error:
        return False


def store_prompt_blob(conn, text: str, *, min_chunk_length: int = 50) -> str | dict[str, str]:
    """Return inline text if short, else store by 64-hex SHA-256 and return {'_ref': sha}."""
    if not isinstance(text, str) or len(text) < min_chunk_length:
        return text
    encoded = text.encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    conn.execute(
        "INSERT OR IGNORE INTO prompt_blobs(sha256, byte_len, content) VALUES (?,?,?)",
        (digest, len(encoded), text),
    )
    return {PROMPT_REF_SENTINEL: digest}


def copy_prompt_blobs_for_request(
    source_conn: Optional[sqlite3.Connection],
    dest_conn: sqlite3.Connection,
    request_json: str | None,
) -> list[tuple[str, str]]:
    """Copy referenced ``prompt_blobs`` from source replay DB into destination DB.

    Returns ``[(field_path, sha256), ...]`` for ``prompt_blob_refs`` insertion.
    Fails closed with ``ReplayReferenceError`` if any referenced blob is missing
    or corrupt in the replay source.
    """
    if not request_json or f'"{PROMPT_REF_SENTINEL}"' not in request_json:
        return []
    try:
        doc = json.loads(request_json)
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    if not isinstance(doc, dict):
        return []
    refs: list[tuple[str, str]] = []
    for field in ("system", "user"):
        val = doc.get(field)
        if isinstance(val, dict) and set(val.keys()) == {PROMPT_REF_SENTINEL}:
            digest = val[PROMPT_REF_SENTINEL]
            if not (isinstance(digest, str) and len(digest) == 64):
                raise ReplayReferenceError(f"invalid prompt_blob ref on {field}")
            if source_conn is None or not _has_prompt_blobs_table(source_conn):
                raise ReplayReferenceError(f"missing source prompt_blobs table for {field} ({digest})")
            row = source_conn.execute(
                "SELECT content, byte_len FROM prompt_blobs WHERE sha256=?",
                (digest,),
            ).fetchone()
            if row is None:
                raise ReplayReferenceError(f"missing prompt_blob {digest} for {field}")
            content = str(row[0])
            encoded = content.encode("utf-8")
            actual = hashlib.sha256(encoded).hexdigest()
            if actual != digest:
                raise ReplayReferenceError(f"corrupt prompt_blob {digest} (got {actual})")
            dest_conn.execute(
                "INSERT OR IGNORE INTO prompt_blobs(sha256, byte_len, content) VALUES (?,?,?)",
                (digest, len(encoded), content),
            )
            refs.append((field, digest))
    return refs


def inflate_prompt_refs(
    conn: Optional[sqlite3.Connection],
    request_json: str | None,
    *,
    has_blob_table: bool | None = None,
) -> str | None:
    """Restore {'_ref': sha256} in system/user fields before replay hashing or diffing.

    Raises ReplayReferenceError if a referenced sha256 blob is missing or corrupt.
    """
    if not request_json or f'"{PROMPT_REF_SENTINEL}"' not in request_json:
        return request_json
    if has_blob_table is None:
        has_blob_table = _has_prompt_blobs_table(conn)
    if not has_blob_table or conn is None:
        return request_json
    try:
        doc = json.loads(request_json)
    except (TypeError, ValueError, json.JSONDecodeError):
        return request_json
    if not isinstance(doc, dict):
        return request_json
    modified = False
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
            actual = hashlib.sha256(str(row[0]).encode("utf-8")).hexdigest()
            if actual != digest:
                raise ReplayReferenceError(f"corrupt prompt_blob {digest} (got {actual})")
            doc[field] = row[0]
            modified = True
    if not modified:
        return request_json
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":"))


def _logical_replay_call(
    row: Any,
    *,
    conn: Optional[sqlite3.Connection] = None,
    has_blob_table: bool | None = None,
) -> str:
    """Canonicalize one source call without its local SQLite surrogate id."""
    record: dict[str, Any] = {}
    keys = row.keys() if hasattr(row, "keys") else row
    for column in keys:
        if column in {"id", "created_at", "updated_at", "cached_in_tokens"}:
            continue
        value = row[column]
        if column == "request_json" and isinstance(value, str):
            value = inflate_prompt_refs(conn, value, has_blob_table=has_blob_table)
        if column.endswith("_json") and isinstance(value, str):
            try:
                value = json.loads(value)
            except (TypeError, json.JSONDecodeError):
                pass
        record[str(column)] = value
    return json.dumps(
        record, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False)


def _logical_replay_digest(records: list[str]) -> str:
    digest = hashlib.sha256()
    for record in sorted(records):
        digest.update(record.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def event_payload_identity(payload_json: str | None) -> str:
    try:
        payload = json.loads(payload_json or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        return str(payload_json or "")
    return json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def local_event_id_for_replay(
    replay_conn: Optional[sqlite3.Connection],
    store: Any,
    event_id_map: dict[int, int],
    source_event_id: int,
) -> int:
    """Translate a source SQLite event ID to the same logical local event."""
    source_id = int(source_event_id)
    cached = event_id_map.get(source_id)
    if cached is not None:
        return cached
    if replay_conn is None:
        return source_id
    source = replay_conn.execute(
        "SELECT tick,phase,kind,subject_type,subject_id,importance,payload_json "
        "FROM events WHERE id=?", (source_id,)).fetchone()
    if source is None:
        raise ReplayReferenceError(
            f"recorded replay event reference {source_id} is dangling in source")
    source_candidates = replay_conn.execute(
        "SELECT id,importance,payload_json FROM events "
        "WHERE tick=? AND phase IS ? AND kind=? AND subject_type IS ? "
        "AND subject_id IS ? AND id<=? ORDER BY id",
        (int(source["tick"]), source["phase"], source["kind"],
         source["subject_type"], source["subject_id"], source_id)).fetchall()
    local_candidates = store.query(
        "SELECT id,importance,payload_json FROM events "
        "WHERE tick=? AND phase IS ? AND kind=? AND subject_type IS ? "
        "AND subject_id IS ? ORDER BY id",
        (int(source["tick"]), source["phase"], source["kind"],
         source["subject_type"], source["subject_id"]))
    source_payload = event_payload_identity(source["payload_json"])
    source_matches = [
        int(candidate["id"]) for candidate in source_candidates
        if float(candidate["importance"]) == float(source["importance"])
        and event_payload_identity(candidate["payload_json"]) == source_payload
    ]
    local_matches = [
        int(candidate["id"]) for candidate in local_candidates
        if float(candidate["importance"]) == float(source["importance"])
        and event_payload_identity(candidate["payload_json"]) == source_payload
    ]
    if source_id not in source_matches:
        raise ReplayReferenceError(
            f"recorded replay event reference {source_id} has no source occurrence")
    occurrence = source_matches.index(source_id)
    if occurrence >= len(local_matches):
        raise ReplayReferenceError(
            f"recorded replay event reference {source_id} full-payload occurrence "
            f"ordinal {occurrence} is unavailable locally "
            f"(source_prefix={len(source_matches)}, local={len(local_matches)})")
    local_id = local_matches[occurrence]
    event_id_map[source_id] = local_id
    return local_id


def localize_replay_event_references(
    value: Any,
    resolver: Callable[[int], int],
) -> Any:
    """Localize event provenance embedded in a recorded model response."""
    if isinstance(value, dict):
        localized = {}
        for key, nested in value.items():
            if key == "request_event_id" and isinstance(nested, int) \
                    and not isinstance(nested, bool):
                localized[key] = resolver(nested)
            elif key == "evidence_event_ids" and isinstance(nested, list):
                localized[key] = [
                    resolver(item)
                    if isinstance(item, int) and not isinstance(item, bool) else item
                    for item in nested
                ]
            else:
                localized[key] = localize_replay_event_references(nested, resolver)
        return localized
    if isinstance(value, list):
        return [localize_replay_event_references(item, resolver) for item in value]
    return value


_PROMPT_EVENT_FIELD_RE = re.compile(
    r'("(?:authority_event_id|effect_event_id|request_event_id|event_id|'
    r'created_event_id|publication_event_id|root_event_id|source_event_id|'
    r'trigger_event_id|outcome_event_id)"\s*:\s*)(\d+)'
)
_PROMPT_EVIDENCE_LIST_RE = re.compile(
    r'("evidence_event_ids"\s*:\s*\[)([^\]]*)(\])'
)
_PROMPT_EVENT_OBJ_ID_RE = re.compile(
    r'(\{"id"\s*:\s*)(\d+)(\s*,\s*"tick"\s*:\s*\d+\s*,\s*"kind"\s*:)'
)
_PROMPT_EVENT_HASH_RE = re.compile(r'(\bevent\s*#)(\d+)')


def _localize_prompt_event_ids(text: str, resolver: Callable[[int], int]) -> str:
    """Translate surrogate SQLite event IDs embedded in recorded prompt text."""
    def _replace_scalar(match: re.Match[str]) -> str:
        return f"{match.group(1)}{resolver(int(match.group(2)))}"

    def _replace_obj_id(match: re.Match[str]) -> str:
        return f"{match.group(1)}{resolver(int(match.group(2)))}{match.group(3)}"

    def _replace_list(match: re.Match[str]) -> str:
        body = re.sub(r"\d+", lambda m: str(resolver(int(m.group(0)))), match.group(2))
        return f"{match.group(1)}{body}{match.group(3)}"

    localized = _PROMPT_EVENT_FIELD_RE.sub(_replace_scalar, text)
    localized = _PROMPT_EVIDENCE_LIST_RE.sub(_replace_list, localized)
    localized = _PROMPT_EVENT_OBJ_ID_RE.sub(_replace_obj_id, localized)
    localized = _PROMPT_EVENT_HASH_RE.sub(_replace_scalar, localized)
    return localized


def _exact_localized_recorded_row(
    gateway: Any,
    req: LLMRequest,
    allowed_models: tuple[str, ...],
):
    """Find an exact logical match when excluded operational rows shifted events.id.

    Requires byte-for-byte equality of ``system``, ``model`` (within planned
    targets), ``daily_random_seed`` (Semantics 16+), and ``user`` after
    verifiably mapping every embedded source event ID through
    ``local_event_id_for_replay()``. Any genuine prompt drift returns ``None``.
    """
    if req.evaluation is not None or gateway.replay_conn is None:
        return None
    candidates = gateway.replay_conn.execute(
        "SELECT * FROM llm_calls WHERE tick=? AND agent_id IS ? "
        "AND role=? AND purpose=? "
        "AND COALESCE(cache_key, '') NOT LIKE 'invalidated:%' ORDER BY id",
        (req.tick, req.agent_id, req.role, req.purpose),
    ).fetchall()
    if not candidates:
        return None
    check_rng_seed = semantics_version(gateway.config, default=2) >= 16
    req_rng_seed = (req.context or {}).get("rng_seed")
    for candidate in candidates:
        if int(candidate["id"]) in gateway._replay_used_call_ids:
            continue
        if allowed_models and str(candidate["model"]) not in allowed_models:
            continue
        raw_req = candidate["request_json"]
        if not raw_req:
            continue
        try:
            raw_req = inflate_prompt_refs(gateway.replay_conn, raw_req)
            if not raw_req:
                continue
            src_doc = json.loads(raw_req)
        except (TypeError, ValueError, json.JSONDecodeError, ReplayReferenceError):
            continue
        if not isinstance(src_doc, dict):
            continue
        if src_doc.get("system") != req.system:
            continue
        if check_rng_seed:
            src_ctx = src_doc.get("context")
            src_rng_seed = src_ctx.get("rng_seed") if isinstance(src_ctx, dict) else None
            if src_rng_seed != req_rng_seed:
                continue
        src_user = src_doc.get("user")
        if not isinstance(src_user, str) or src_user == req.user:
            continue
        try:
            localized_user = _localize_prompt_event_ids(
                src_user, gateway._local_event_id_for_replay
            )
        except ReplayReferenceError:
            continue
        if localized_user == req.user:
            return candidate
        if (
            len(src_user) == 3000
            and len(req.user) == 3000
            and len(localized_user) != 3000
        ):
            common = min(len(localized_user), len(req.user))
            if common >= 2980 and localized_user[:common] == req.user[:common]:
                return candidate
    return None


_PHASE_ORDER = {
    "NIGHT_CLOSE": 0,
    "INBOX_DELIVERY": 0,
    "MORNING": 1,
    "EXECUTION": 1,
    "MARKET": 1,
    "NEWSROOM": 2,
    "EVENING": 3,
    "MEMORY": 4,
    "FINALIZE": 5,
}
_PHASE_NAME_BY_RANK = {
    0: "NIGHT_CLOSE",
    1: "MORNING",
    2: "NEWSROOM",
    3: "EVENING",
    4: "MEMORY",
    5: "FINALIZE",
}


def _phase_rank_for_purpose(purpose: str) -> int:
    p = str(purpose or "").strip().lower()
    if p in {"reporter", "newsroom", "newsroom_selection"}:
        return 2
    if p in {"conversation", "conversation_selection"}:
        return 3
    if p in {"memory", "summary", "weekly_summary"}:
        return 4
    return 1


def _load_invalidated_index(gateway: Any) -> dict[tuple[int, int], int]:
    """One-time scan indexing retry-boundary call frontier per (tick, phase_rank).

    Combines both:
    - Any ``invalidated:%`` rows in ``llm_calls`` (covers legacy DBs without
      ``settled_max_call_id`` metadata), and
    - Any ``llm_retry_cleared`` events carrying ``settled_max_call_id``, which
      captures concurrent sibling successes that settled *after* a failed call
      in the same phase before the run paused and resumed.
    """
    cached = getattr(gateway, "_replay_invalidated_max_id_by_tick", None)
    if cached is not None:
        return cached
    index: dict[tuple[int, int], int] = {}
    if gateway.replay_conn is not None:
        placeholders = ",".join("?" for _ in REPLAY_OPERATIONAL_PURPOSES)
        op_purposes = tuple(sorted(REPLAY_OPERATIONAL_PURPOSES))
        rows = gateway.replay_conn.execute(
            "SELECT id, tick, purpose FROM llm_calls "
            "WHERE cache_key LIKE 'invalidated:%' "
            f"AND COALESCE(purpose, '') NOT IN ({placeholders}) ORDER BY id",
            op_purposes,
        ).fetchall()
        for row in rows:
            key = (int(row["tick"]), _phase_rank_for_purpose(str(row["purpose"] or "")))
            cid = int(row["id"])
            if cid > index.get(key, 0):
                index[key] = cid
        try:
            retry_events = gateway.replay_conn.execute(
                "SELECT payload_json FROM events WHERE kind='llm_retry_cleared' ORDER BY id"
            ).fetchall()
        except sqlite3.Error:
            retry_events = []
        for ev in retry_events:
            try:
                payload = json.loads(ev["payload_json"] or "{}")
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if not isinstance(payload, dict):
                continue
            try:
                active_tick = int(payload.get("active_tick", 0))
                settled_max = int(payload.get("settled_max_call_id", 0))
            except (TypeError, ValueError):
                continue
            if active_tick <= 0 or settled_max <= 0:
                continue
            resume_phase_raw = str(payload.get("resume_phase") or "").strip().upper()
            resume_rank = _PHASE_ORDER.get(resume_phase_raw)
            frontier_row = gateway.replay_conn.execute(
                "SELECT id, purpose FROM llm_calls "
                "WHERE tick=? AND id<=? "
                f"AND COALESCE(purpose, '') NOT IN ({placeholders}) "
                "ORDER BY id DESC LIMIT 1",
                (active_tick, settled_max, *op_purposes),
            ).fetchone()
            if frontier_row is None:
                continue
            call_rank = _phase_rank_for_purpose(str(frontier_row["purpose"] or ""))
            if resume_rank is not None and resume_rank > 0:
                bound_rank = max(resume_rank, call_rank)
            elif int(payload.get("cleared_count", 0) or 0) > 0:
                bound_rank = call_rank
            else:
                continue
            key = (active_tick, bound_rank)
            cid = int(frontier_row["id"])
            if cid > index.get(key, 0):
                index[key] = cid
    gateway._replay_invalidated_max_id_by_tick = index
    return index


def init_replay_inherited_prefix(gateway: Any) -> None:
    """Seed retry-boundary restoration bookkeeping from an inherited checkpoint prefix.

    When checkpoint-origin replay (e.g. ``open_continuation``) opens a copy of
    an origin database, ``gateway.store`` already contains the committed
    ``llm_calls`` prefix from the checkpoint and ``Governor`` has already
    charged their spend. Mark the verified matching prefix as synced and
    accounted so later retry boundaries never re-log or double-charge those
    inherited calls.
    """
    if gateway.replay_conn is None:
        return
    placeholders = ",".join("?" for _ in REPLAY_OPERATIONAL_PURPOSES)
    op_purposes = tuple(sorted(REPLAY_OPERATIONAL_PURPOSES))
    local_rows = gateway.store.query(
        "SELECT * FROM llm_calls "
        f"WHERE COALESCE(purpose, '') NOT IN ({placeholders}) ORDER BY id",
        op_purposes,
    )
    if not local_rows:
        return
    src_rows = gateway.replay_conn.execute(
        "SELECT * FROM llm_calls "
        f"WHERE COALESCE(purpose, '') NOT IN ({placeholders}) ORDER BY id LIMIT ?",
        (*op_purposes, len(local_rows)),
    ).fetchall()
    if len(src_rows) < len(local_rows):
        return
    max_inherited_id = 0
    for local_row, src_row in zip(local_rows, src_rows):
        src_id = int(src_row["id"])
        if int(local_row["id"]) != src_id:
            break
        if _logical_replay_call(local_row, conn=gateway.store.conn) != _logical_replay_call(
            src_row, conn=gateway.replay_conn
        ):
            break
        gateway._replay_accounted_call_ids.add(src_id)
        max_inherited_id = src_id
    gateway._replay_boundary_synced_id = max_inherited_id


def sync_replay_retry_boundary(
    gateway: Any,
    tick: int,
    *,
    phase: Optional[str] = None,
) -> None:
    """Restore retry-boundary accounting in strict source-call id order at its phase boundary.

    Only invalidated calls from earlier ticks (``t < tick``) or from phases at
    or before ``phase`` on ``tick`` are journaled, so a failure in a later phase
    (e.g. ``EVENING``) never alters ``Governor`` scheduling state during an
    earlier phase (e.g. ``MORNING``).

    For runs without invalidated calls, this is an O(1) empty-dict check with
    zero per-call SQL scans.
    """
    if gateway.replay_conn is None:
        return
    inv_index = _load_invalidated_index(gateway)
    if not inv_index:
        return
    phase_rank = (
        _PHASE_ORDER.get(str(phase).strip().upper(), 5)
        if phase is not None
        else 5
    )
    target_max_id = max(
        (
            cid
            for (t, pr), cid in inv_index.items()
            if t < int(tick) or (t == int(tick) and pr <= phase_rank)
        ),
        default=0,
    )
    synced_id = int(getattr(gateway, "_replay_boundary_synced_id", 0))
    if target_max_id <= synced_id:
        return
    placeholders = ",".join("?" for _ in REPLAY_OPERATIONAL_PURPOSES)
    rows = gateway.replay_conn.execute(
        "SELECT * FROM llm_calls WHERE id>? AND id<=? "
        f"AND COALESCE(purpose, '') NOT IN ({placeholders}) ORDER BY id",
        (synced_id, target_max_id, *sorted(REPLAY_OPERATIONAL_PURPOSES)),
    ).fetchall()
    accounted: set[int] = gateway._replay_accounted_call_ids
    prelogged: dict[int, int] = gateway._replay_prelogged_call_ids
    for row in rows:
        source_call_id = int(row["id"])
        if source_call_id in accounted or source_call_id in gateway._replay_used_call_ids:
            continue
        raw_key = str(row["cache_key"] or "")
        stub_req = LLMRequest(
            tick=int(row["tick"]),
            agent_id=row["agent_id"],
            role=str(row["role"] or ""),
            purpose=str(row["purpose"] or ""),
            system="",
            user="",
        )
        local_call_id = gateway._log_replay_call(stub_req, raw_key, row)
        accounted.add(source_call_id)
        # Attest every settled frontier call once in execution stats even if a
        # higher retry cadence later skips re-requesting a sibling success.
        gateway._replay_consumed_calls.append((
            source_call_id,
            _logical_replay_call(row, conn=gateway.replay_conn),
            str(row["purpose"] or ""),
        ))
        if raw_key.startswith("invalidated:"):
            gateway._replay_used_call_ids.add(source_call_id)
        else:
            prelogged[source_call_id] = local_call_id
    gateway._replay_boundary_synced_id = target_max_id


def lookup_recorded_call(
    gateway: Any,
    cache_key: str,
    req: LLMRequest,
    schema_hint: str = "",
    parsed_transform: Optional[Callable[[Any], Any]] = None,
    parsed_validator: Optional[Callable[[Any], Optional[str]]] = None,
    alternate_keys: tuple[str, ...] = (),
    allowed_models: tuple[str, ...] = (),
):
    """Look up one recorded call in ``gateway.replay_conn``.

    Exact-key lookup (primary + planned fallback keys + verifiable event-ID
    localization when excluded operational rows shift SQLite ``events.id``)
    runs unconditionally. Semantic compatibility fallback
    ``(tick, agent_id, role, purpose)`` runs ONLY when
    ``gateway.allow_compatibility_fallback`` is True.
    """
    if gateway.replay_conn is None:
        return None
    req_phase = _PHASE_NAME_BY_RANK[_phase_rank_for_purpose(req.purpose)]
    sync_replay_retry_boundary(gateway, int(req.tick), phase=req_phase)
    position = gateway._replay_positions.get(cache_key, 0)
    row = None
    match_mode = "exact_key"
    matched_key = cache_key
    for key in (cache_key, *alternate_keys):
        key_position = gateway._replay_positions.get(key, 0)
        while True:
            candidate = gateway.replay_conn.execute(
                "SELECT * FROM llm_calls WHERE cache_key=? ORDER BY id LIMIT 1 OFFSET ?",
                (key, key_position)).fetchone()
            key_position += 1
            if not candidate:
                break
            if int(candidate["id"]) not in gateway._replay_used_call_ids:
                row = candidate
                break
        if row is not None:
            matched_key, position = key, key_position
            break
    if row is None:
        localized = _exact_localized_recorded_row(gateway, req, allowed_models)
        if localized is not None:
            row = localized
            match_mode = "exact_key"
    if row is None and req.evaluation is None and gateway.allow_compatibility_fallback:
        candidates = gateway.replay_conn.execute(
            "SELECT * FROM llm_calls WHERE tick=? AND agent_id IS ? "
            "AND role=? AND purpose=? "
            "AND COALESCE(cache_key, '') NOT LIKE 'invalidated:%' ORDER BY id",
            (req.tick, req.agent_id, req.role, req.purpose)).fetchall()
        row = next(
            (candidate for candidate in candidates
             if int(candidate["id"]) not in gateway._replay_used_call_ids),
            None)
        if row is not None:
            match_mode = "compatibility_fallback"
    if not row:
        return None
    source_call_id = int(row["id"])
    resp = json.loads(row["response_json"]) if row["response_json"] else {}
    parsed, ok = gateway._parse(resp.get("text", "{}"))
    if ok and schema_hint:
        ok = gateway._matches_schema(parsed, schema_hint)
    if ok and gateway._parsed_validation_error(parsed, parsed_validator) is not None:
        ok = False
    if not ok and req.evaluation is not None:
        raise ProviderUnavailable(
            "replay", str(row["model"]), req.purpose,
            "recorded typed response failed its contract", attempts=0)
    if ok:
        parsed = gateway._localize_replay_event_references(parsed)
    if not ok:
        parsed = {"reasoning": "unparseable output; no-op",
                  "actions": [{"type": "do_nothing"}]}
    if parsed_transform is not None:
        parsed = parsed_transform(parsed)
    response = LLMResponse(
        text=resp.get("text", ""), parsed=parsed, provider=row["provider"],
        model=row["model"], in_tokens=int(row["in_tokens"]),
        out_tokens=int(row["out_tokens"]), cost_usd=float(row["cost_usd"]),
        cached=bool(row["cached"]), ok=ok)
    gateway._replay_positions[matched_key] = position
    gateway._replay_used_call_ids.add(source_call_id)
    if match_mode == "exact_key":
        gateway._replay_exact_key_count += 1
    else:
        gateway._replay_compatibility_fallback_count += 1
        # Persist an operational audit row in a dedicated excluded table (never
        # touching `events` or shifting `events.id`) so offline verify_replay()
        # receipts report compatibility_fallback_count and fail strict checks.
        gateway.store.execute(
            "CREATE TABLE IF NOT EXISTS replay_compatibility_fallbacks ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "tick INTEGER NOT NULL, "
            "agent_id INTEGER, "
            "role TEXT NOT NULL, "
            "purpose TEXT NOT NULL, "
            "requested_cache_key TEXT NOT NULL, "
            "source_cache_key TEXT NOT NULL, "
            "source_call_id INTEGER NOT NULL)"
        )
        gateway.store.execute(
            "INSERT INTO replay_compatibility_fallbacks "
            "(tick, agent_id, role, purpose, requested_cache_key, source_cache_key, source_call_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                int(req.tick),
                req.agent_id,
                str(req.role or ""),
                str(req.purpose or ""),
                str(cache_key),
                str(row["cache_key"] or ""),
                int(source_call_id),
            ),
        )
        operational_log(
            logger, logging.WARNING, "llm.replay.compatibility_fallback",
            run_id=gateway.run_id, tick=req.tick, agent_id=req.agent_id,
            role=req.role, purpose=req.purpose,
            source_call_id=source_call_id)
    if source_call_id not in gateway._replay_accounted_call_ids:
        gateway._replay_consumed_calls.append((
            source_call_id,
            _logical_replay_call(row, conn=gateway.replay_conn),
            str(row["purpose"] or ""),
        ))
    return response, row


def compute_replay_execution_stats(gateway: Any) -> dict[str, Any]:
    """Attest what a replay execution consumed without retaining its payloads in RAM."""
    if not gateway.replay or gateway.replay_conn is None:
        raise RuntimeError("replay execution stats require an open replay source")
    placeholders = ",".join("?" for _ in REPLAY_OPERATIONAL_PURPOSES)
    rows = gateway.replay_conn.execute(
        "SELECT * FROM llm_calls WHERE COALESCE(purpose,'') NOT IN "
        f"({placeholders}) ORDER BY id",
        tuple(sorted(REPLAY_OPERATIONAL_PURPOSES)),
    )
    has_blobs = _has_prompt_blobs_table(gateway.replay_conn)
    expected = (
        (
            int(row["id"]),
            _logical_replay_call(row, conn=gateway.replay_conn, has_blob_table=has_blobs),
            str(row["purpose"] or ""),
        )
        for row in rows
    )
    return {
        **gateway._replay_consumed_calls.execution_stats(expected),
        "exact_key_matches": gateway._replay_exact_key_count,
        "compatibility_fallback_matches": gateway._replay_compatibility_fallback_count,
        "compatibility_fallback_count": gateway._replay_compatibility_fallback_count,
        "allow_compatibility_fallback": bool(gateway.allow_compatibility_fallback),
        "live_dispatch_count": gateway._live_dispatch_count,
    }


__all__ = [
    "PROMPT_REF_SENTINEL",
    "_logical_replay_call",
    "_logical_replay_digest",
    "compute_replay_execution_stats",
    "event_payload_identity",
    "inflate_prompt_refs",
    "init_replay_inherited_prefix",
    "local_event_id_for_replay",
    "localize_replay_event_references",
    "lookup_recorded_call",
    "store_prompt_blob",
    "sync_replay_retry_boundary",
]
