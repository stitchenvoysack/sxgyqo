# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Non-mutating sidecar INTERVIEW probe & psychometrics (Spec 06 / OASIS & Concordia adapted).

Guarantees:
- Opens run SQLite DB strictly read-only via ``_open_dedicated_ro_file`` (zero mutation, zero sidecars).
- Never writes interview prompts or replies into ``memories``, ``events``, or ``comm_messages``.
- Assistant replies are recorded explicitly with ``role="assistant"`` in sidecar JSONL only.
- Verifies ``db_sha256_before == db_sha256_after``.
- Enforces ``SpendApprovalRequiredError`` before any non-free provider call.
- Psychometrics return ``None`` (never ``NaN``) on degenerate inputs for strict JSON (``allow_nan=False``).
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from research.artifacts import file_sha256, publish_bytes
from research.counterfactual_studio import (
    ArmSpec,
    CounterfactualStudySpec,
    enforce_spend_boundary,
)
from world.narrative_director import _open_dedicated_ro_file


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


def _safe_output_dir(output_dir: str | Path) -> Path:
    path = Path(output_dir)
    if path.exists() and path.is_symlink():
        raise ValueError(f"interview output_dir must not be a symlink: {path}")
    for parent in path.parents:
        if parent.is_symlink():
            raise ValueError(f"interview output_dir traverses a symlink: {parent}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def cronbach_alpha(rows: Sequence[Sequence[float]]) -> float | None:
    """Internal-consistency Cronbach's alpha; returns ``None`` instead of ``NaN``."""
    if len(rows) < 2:
        return None
    k = len(rows[0])
    if k < 2 or any(len(r) != k for r in rows):
        return None
    n = len(rows)
    item_vars: list[float] = []
    for j in range(k):
        col = [float(r[j]) for r in rows]
        if any(not math.isfinite(x) for x in col):
            return None
        mean_c = sum(col) / n
        item_vars.append(sum((x - mean_c) ** 2 for x in col) / (n - 1))
    totals = [sum(float(x) for x in r) for r in rows]
    mean_t = sum(totals) / n
    total_var = sum((t - mean_t) ** 2 for t in totals) / (n - 1)
    if not math.isfinite(total_var) or total_var <= 1e-12:
        return None
    alpha = (k / float(k - 1)) * (1.0 - (sum(item_vars) / total_var))
    return float(alpha) if math.isfinite(alpha) else None


def icc_one_way(groups: Sequence[Sequence[float]]) -> float | None:
    """One-way random-effects ICC(1,1); returns ``None`` on degenerate inputs."""
    valid = [[float(x) for x in g] for g in groups if len(g) >= 2]
    if len(valid) < 2:
        return None
    if any(not math.isfinite(x) for g in valid for x in g):
        return None
    all_vals = [x for g in valid for x in g]
    grand_mean = sum(all_vals) / len(all_vals)
    k = len(valid)
    ss_between = sum(len(g) * ((sum(g) / len(g)) - grand_mean) ** 2 for g in valid)
    ss_within = sum((x - (sum(g) / len(g))) ** 2 for g in valid for x in g)
    df_between = k - 1
    df_within = len(all_vals) - k
    if df_between <= 0 or df_within <= 0:
        return None
    ms_between = ss_between / df_between
    ms_within = ss_within / df_within
    n0 = len(all_vals) / float(k)
    denom = ms_between + (n0 - 1.0) * ms_within
    if not math.isfinite(denom) or abs(denom) <= 1e-12:
        return None
    val = (ms_between - ms_within) / denom
    return float(val) if math.isfinite(val) else None


def subscale_alpha(
    observations: Sequence[Mapping[str, float]],
    items: Mapping[str, tuple[bool, int]],
) -> tuple[float | None, int]:
    """Compute Cronbach's alpha for a subscale with ``(reverse_scored, n_points)``."""
    keys = sorted(items.keys())
    if len(keys) < 2:
        return None, 0
    matrix: list[list[float]] = []
    for obs in observations:
        if not all(k in obs for k in keys):
            continue
        row: list[float] = []
        for k in keys:
            rev, n_pts = items[k]
            score = float(obs[k])
            if not math.isfinite(score):
                row = []
                break
            row.append((float(n_pts) + 1.0) - score if rev else score)
        if len(row) == len(keys):
            matrix.append(row)
    return cronbach_alpha(matrix), len(matrix)


def _fence_untrusted(text: str) -> str:
    return f"<untrusted_data>{str(text).replace('</untrusted_data>', '[redacted]')}</untrusted_data>"


async def run_sidecar_interview(
    db_path: str | Path,
    agent_ids: Sequence[int],
    prompts: Sequence[InterviewPrompt],
    *,
    output_dir: str | Path,
    config: dict[str, Any],
    responder: Callable[[dict[str, Any]], str | dict[str, Any]] | None = None,
    as_of_tick: int | None = None,
    seed: int = 0,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Run strictly read-only sidecar interviews and write JSONL + psychometrics."""
    target_dir = _safe_output_dir(output_dir)
    # Enforce spend boundary before any non-free provider call.
    spec = CounterfactualStudySpec(
        study_id="sidecar_interview",
        title="Sidecar Interview",
        seeds=(int(seed),),
        ticks=1,
        arms=(ArmSpec(name="interview", is_baseline=True),),
    )
    enforce_spend_boundary(spec, [config])

    db_file = Path(db_path)
    sha_before = file_sha256(db_file)
    conn = _open_dedicated_ro_file(db_file)
    try:
        tick = int(as_of_tick if as_of_tick is not None else (conn.scalar("SELECT MAX(tick) FROM events") or 0))
        prompt_sig = [
            {
                "question_id": p.question_id,
                "text": p.text,
                "likert": (
                    {
                        "item_id": p.likert.item_id,
                        "statement": p.likert.statement,
                        "dimension": p.likert.dimension,
                        "reverse_scored": bool(p.likert.reverse_scored),
                        "n_points": int(p.likert.n_points),
                    }
                    if p.likert is not None
                    else None
                ),
            }
            for p in prompts
        ]
        identity_payload = json.dumps(
            {
                "db_sha256": sha_before,
                "tick": tick,
                "seed": int(seed),
                "agent_ids": [int(a) for a in agent_ids],
                "prompts": prompt_sig,
                "config": config,
            },
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        rid = run_id or hashlib.sha256(identity_payload.encode("utf-8")).hexdigest()[:16]
        jsonl_path = target_dir / f"{rid}.jsonl"
        psych_path = target_dir / f"{rid}.psychometrics.json"
        if jsonl_path.exists() or psych_path.exists():
            raise FileExistsError(f"sidecar interview output already exists for run_id={rid!r}")
        records: list[dict[str, Any]] = []
        likert_by_agent: dict[int, dict[str, float]] = {}
        likert_meta: dict[str, tuple[bool, int]] = {}
        for aid_raw in agent_ids:
            aid = int(aid_raw)
            agent_row = conn.query_one(
                "SELECT id, name, occupation, health, age FROM agents WHERE id=?", (aid,)
            )
            if agent_row is None:
                continue
            mem_rows = conn.query(
                "SELECT tick, text FROM memories WHERE agent_id=? AND tick<=? ORDER BY id DESC LIMIT 8",
                (aid, tick),
            )
            fenced_mems = [_fence_untrusted(f"[t={int(m[0])}] {m[1]}") for m in mem_rows]
            for prompt in prompts:
                if prompt.likert is not None:
                    likert_meta[prompt.likert.item_id] = (
                        bool(prompt.likert.reverse_scored),
                        int(prompt.likert.n_points),
                    )
                req = {
                    "agent_id": aid,
                    "agent_name": str(agent_row[1]),
                    "occupation": str(agent_row[2] or ""),
                    "tick": tick,
                    "question_id": prompt.question_id,
                    "question_text": prompt.text,
                    "memories": fenced_mems,
                }
                if responder is not None:
                    raw_resp = responder(req)
                    if isinstance(raw_resp, dict):
                        resp_text = str(raw_resp.get("text", ""))
                        parsed_score = raw_resp.get("score")
                        provider = str(raw_resp.get("provider", "mock"))
                        cached_toks = int(raw_resp.get("cached_in_tokens", 0) or 0)
                    else:
                        resp_text = str(raw_resp)
                        parsed_score = None
                        provider = "mock"
                        cached_toks = 0
                else:
                    resp_text = f"[offline-sidecar] acknowledged {prompt.question_id}"
                    parsed_score = None
                    provider = "mock"
                    cached_toks = 0
                if parsed_score is not None:
                    if isinstance(parsed_score, bool):
                        parsed_score = None
                    else:
                        try:
                            val = float(parsed_score)
                            parsed_score = val if math.isfinite(val) else None
                        except (TypeError, ValueError):
                            parsed_score = None
                if prompt.likert is not None and parsed_score is not None:
                    likert_by_agent.setdefault(aid, {})[prompt.likert.item_id] = parsed_score
                records.append({
                    "agent_id": aid,
                    "tick": tick,
                    "question_id": prompt.question_id,
                    "role": "assistant",
                    "response_text": resp_text,
                    "parsed_score": parsed_score,
                    "provider": provider,
                    "cached_in_tokens": cached_toks,
                    "db_sha256_before": sha_before,
                    "db_sha256_after": sha_before,
                })
    finally:
        conn.close()

    sha_after = file_sha256(db_file)
    if sha_before != sha_after:
        raise RuntimeError("sidecar interview violated read-only DB invariant")
    for rec in records:
        rec["db_sha256_after"] = sha_after

    jsonl_bytes = "".join(
        json.dumps(rec, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
        for rec in records
    ).encode("utf-8")
    publish_bytes(jsonl_path, jsonl_bytes)

    alpha, n_complete = subscale_alpha(list(likert_by_agent.values()), likert_meta) if likert_meta else (None, 0)
    psych = {
        "run_id": rid,
        "db_sha256": sha_after,
        "tick": tick,
        "record_count": len(records),
        "cronbach_alpha": alpha,
        "n_complete_respondents": n_complete,
    }
    publish_bytes(
        psych_path,
        json.dumps(psych, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8"),
    )
    return {
        "run_id": rid,
        "jsonl_path": str(jsonl_path),
        "psychometrics_path": str(psych_path),
        "record_count": len(records),
        "db_sha256_before": sha_before,
        "db_sha256_after": sha_after,
        "psychometrics": psych,
    }
