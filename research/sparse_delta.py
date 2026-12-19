# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Read-only keyframed sparse delta exporter (Spec 07 / Generative Agents adapted).

Converts ``effective_presence`` and key events into compact keyframe + delta JSON
for Observatory scrubbing without replacing or mutating the canonical run DB.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.store import open_read_only_connection
from research.artifacts import file_sha256, publish_json

_SLOT_INDEX = {"morning": 0, "business": 1, "evening": 2}


def export_sparse_deltas(
    db_path: str | Path,
    destination: str | Path,
    *,
    keyframe_interval_ticks: int = 10,
) -> dict[str, Any]:
    if isinstance(keyframe_interval_ticks, bool) or not isinstance(keyframe_interval_ticks, int) or not (1 <= keyframe_interval_ticks <= 100):
        raise ValueError("keyframe_interval_ticks must be an integer in [1, 100]")
    dest = Path(destination)
    if dest.is_symlink():
        raise ValueError(f"sparse delta destination must not be a symlink: {dest}")
    db_file = Path(db_path)
    src_sha = file_sha256(db_file)
    conn = open_read_only_connection(str(db_file))
    try:
        has_presence = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='effective_presence'"
        ).fetchone() is not None
        if not has_presence:
            doc: dict[str, Any] = {
                "schema": "manyworld-sparse-delta-v1",
                "source_db_sha256": src_sha,
                "keyframe_interval_ticks": keyframe_interval_ticks,
                "max_tick": 0,
                "presence_available": False,
                "illustrative_routes": True,
                "keyframes": {},
                "deltas": {},
            }
            publish_json(dest, doc)
            return doc

        pres_rows = conn.execute(
            "SELECT tick, agent_id, slot, place_id FROM effective_presence "
            "WHERE agent_id IS NOT NULL ORDER BY tick, agent_id"
        ).fetchall()
        ev_rows = conn.execute(
            "SELECT tick, id, kind, importance FROM events ORDER BY tick, id"
        ).fetchall()
    finally:
        conn.close()

    by_tick_presence: dict[int, dict[str, list[int | None]]] = {}
    max_tick = 0
    for t_raw, aid_raw, slot_raw, pid_raw in pres_rows:
        if aid_raw is None:
            continue
        t = int(t_raw)
        max_tick = max(max_tick, t)
        idx = _SLOT_INDEX.get(str(slot_raw))
        if idx is None:
            continue
        t_map = by_tick_presence.setdefault(t, {})
        key = str(int(aid_raw))
        triple = t_map.get(key)
        if triple is None:
            triple = [None, None, None]
            t_map[key] = triple
        triple[idx] = int(pid_raw) if pid_raw is not None else None

    by_tick_events: dict[int, list[dict[str, Any]]] = {}
    for t_raw, eid_raw, kind_raw, imp_raw in ev_rows:
        t = int(t_raw)
        max_tick = max(max_tick, t)
        by_tick_events.setdefault(t, []).append({
            "id": int(eid_raw),
            "kind": str(kind_raw),
            "importance": float(imp_raw or 0.0),
        })

    keyframes: dict[str, dict[str, Any]] = {}
    deltas: dict[str, dict[str, Any]] = {}
    prev_state: dict[str, list[int | None]] = {}
    for t in range(0, max_tick + 1):
        cur_state: dict[str, list[int | None]] = {
            aid_key: list(triple) for aid_key, triple in by_tick_presence.get(t, {}).items()
        }
        events = by_tick_events.get(t, [])
        if t % keyframe_interval_ticks == 0:
            keyframes[str(t)] = {
                "presence": {k: list(v) for k, v in sorted(cur_state.items())},
                "events": events,
            }
        else:
            changed: dict[str, list[int | None] | None] = {
                k: list(v)
                for k, v in sorted(cur_state.items())
                if prev_state.get(k) != v
            }
            for removed_key in sorted(prev_state.keys()):
                if removed_key not in cur_state:
                    changed[removed_key] = None
            if changed or events:
                deltas[str(t)] = {"presence": changed, "events": events}
        prev_state = cur_state

    doc = {
        "schema": "manyworld-sparse-delta-v1",
        "source_db_sha256": src_sha,
        "keyframe_interval_ticks": keyframe_interval_ticks,
        "max_tick": max_tick,
        "presence_available": True,
        "illustrative_routes": True,
        "keyframes": keyframes,
        "deltas": deltas,
    }
    publish_json(dest, doc)
    return doc


def reconstruct_presence_at_tick(doc: dict[str, Any], tick: int) -> dict[str, list[int | None]]:
    """Reconstruct exact presence map at ``tick`` in ``O(keyframe_interval_ticks)``."""
    interval = max(1, int(doc.get("keyframe_interval_ticks", 10)))
    target = max(0, int(tick))
    kf_tick = (target // interval) * interval
    keyframes = doc.get("keyframes") or {}
    deltas = doc.get("deltas") or {}
    state: dict[str, list[int | None]] = {
        k: list(v) for k, v in ((keyframes.get(str(kf_tick)) or {}).get("presence") or {}).items()
    }
    for t in range(kf_tick + 1, target + 1):
        d = deltas.get(str(t))
        if not d:
            continue
        for k, v in (d.get("presence") or {}).items():
            if v is None:
                state.pop(k, None)
            else:
                state[k] = list(v)
    return state
