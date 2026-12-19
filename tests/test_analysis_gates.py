# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Verification suite for Spec 07: 6-phase analysis gates."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from research.analysis_gates import (
    PHASE_ORDER,
    evaluate_gate,
    gate_status,
    prior_phase_gate_issues,
    write_gates_json,
)


def test_analysis_gates_full_sequence_and_blocking(tmp_path: Path):
    state: dict = {}
    # Jumping ahead triggers prior_phase_gate_blocked.
    issues = prior_phase_gate_issues(state, "synthesis")
    assert len(issues) == 5
    assert all(i["code"] == "prior_phase_gate_blocked" for i in issues)

    # Missing attestation blocks phase even if structural passes.
    cp0 = evaluate_gate("frame", state=state, structural_result={"passed": True}, attestation=None)
    assert cp0["gate_pass"] is False and "missing_attestation" in cp0["attestation_issues"]

    # Walk all 6 phases cleanly.
    for phase in PHASE_ORDER:
        cp = evaluate_gate(
            phase,
            state=state,
            structural_result={"passed": True},
            attestation={"passed": True},
        )
        assert cp["gate_pass"] is True

    st = gate_status(state)
    assert st["all_passed"] is True
    assert st["next_phase"] is None

    out = write_gates_json(tmp_path / "gates.json", state)
    parsed = json.loads(out.read_text(encoding="utf-8"))
    assert parsed["all_passed"] is True

    with pytest.raises(ValueError, match="unknown analysis phase"):
        evaluate_gate("bogus", state=state, structural_result={"passed": True}, attestation={"passed": True})
