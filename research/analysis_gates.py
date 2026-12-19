# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""6-phase analysis gate checkpoints (Spec 07 / AgentSociety v2 adapted).

Enforces ``frame -> explore -> claims -> refine -> produce -> synthesis`` with
``gate_pass = structural_pass and attestation_pass``.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from research.artifacts import publish_json

PHASE_ORDER: tuple[str, ...] = ("frame", "explore", "claims", "refine", "produce", "synthesis")


@dataclass(frozen=True)
class GateCheckpoint:
    phase: str
    structural_pass: bool
    attestation_pass: bool
    gate_pass: bool
    structural_issues: tuple[str, ...]
    attestation_issues: tuple[str, ...]
    completed_at: str | None


def prior_phase_gate_issues(state: dict[str, Any], target_phase: str) -> list[dict[str, Any]]:
    if target_phase not in PHASE_ORDER:
        raise ValueError(f"unknown analysis phase: {target_phase!r}")
    idx = PHASE_ORDER.index(target_phase)
    checkpoints = state.get("gates") or {}
    issues: list[dict[str, Any]] = []
    for prior in PHASE_ORDER[:idx]:
        cp = checkpoints.get(prior)
        if not isinstance(cp, dict) or not bool(cp.get("gate_pass", False)):
            issues.append({
                "code": "prior_phase_gate_blocked",
                "blocking_phase": prior,
                "target_phase": target_phase,
            })
    return issues


def evaluate_gate(
    phase: str,
    *,
    state: dict[str, Any],
    structural_result: dict[str, Any],
    attestation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if phase not in PHASE_ORDER:
        raise ValueError(f"unknown analysis phase: {phase!r}")
    prior_issues = prior_phase_gate_issues(state, phase)
    s_issues = [str(x) for x in (structural_result.get("issues") or [])]
    s_pass = bool(structural_result.get("passed", False)) and not s_issues
    a_issues = [str(x) for x in ((attestation or {}).get("issues") or [])]
    a_pass = bool((attestation or {}).get("passed", False)) and not a_issues
    if attestation is None:
        a_issues.append("missing_attestation")
        a_pass = False
    gate_pass = s_pass and a_pass and not prior_issues
    cp = {
        "phase": phase,
        "structural_pass": s_pass,
        "attestation_pass": a_pass,
        "gate_pass": gate_pass,
        "structural_issues": s_issues,
        "attestation_issues": a_issues,
        "prior_phase_issues": prior_issues,
        "completed_at": datetime.now(timezone.utc).isoformat() if gate_pass else None,
    }
    state.setdefault("gates", {})[phase] = cp
    return cp


def gate_status(state: dict[str, Any]) -> dict[str, Any]:
    gates = state.get("gates") or {}
    passed = [p for p in PHASE_ORDER if isinstance(gates.get(p), dict) and bool(gates[p].get("gate_pass", False))]
    all_passed = len(passed) == len(PHASE_ORDER)
    next_phase = next((p for p in PHASE_ORDER if p not in passed), None)
    return {
        "phases": list(PHASE_ORDER),
        "passed_phases": passed,
        "next_phase": next_phase,
        "all_passed": all_passed,
        "gates": gates,
    }


def write_gates_json(path: str | Path, state: dict[str, Any]) -> Path:
    dest = Path(path)
    if dest.is_symlink():
        raise ValueError(f"gates path must not be a symlink: {dest}")
    publish_json(dest, gate_status(state))
    return dest
