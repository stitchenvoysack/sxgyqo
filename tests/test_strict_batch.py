# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Verification suite for Spec 07: strict-batch replication locks & resume disqualification."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3

import pytest

from research.strict_batch import (
    acquire_batch_lock,
    build_runtime_provenance,
    create_strict_plan,
    verify_completed_runs,
    verify_strict_plan,
)


def test_strict_plan_tamper_and_symlink_and_lock(tmp_path: Path):
    batch = tmp_path / "batch"
    plan = create_strict_plan(
        batch,
        {"seeds": [1, 2], "arms": ["control", "treatment"], "ticks": 5, "llm_temperatures": {"default": 0.0}},
    )
    loaded = verify_strict_plan(batch)
    assert loaded.code_identity_sha256 == plan.code_identity_sha256
    assert loaded.seeds == (1, 2)

    # Concurrent second writer fails immediately (timeout=0).
    with acquire_batch_lock(batch, timeout_s=0.0):
        with pytest.raises(sqlite3.OperationalError):
            with acquire_batch_lock(batch, timeout_s=0.0):
                pass
    # After exit, lock is released and re-acquirable.
    with acquire_batch_lock(batch, timeout_s=0.0):
        pass

    # Completed run verification & resume disqualification.
    prov = build_runtime_provenance({"engine_semantics_version": 30, "llm": {"default_route": {"provider": "mock"}}})
    for seed in (1, 2):
        ad = batch / "runs" / str(seed) / "attempt-1"
        ad.mkdir(parents=True)
        (batch / "runs" / str(seed) / "completed.json").write_text(
            json.dumps({
                "attempt": "attempt-1",
                "code_identity_sha256": plan.code_identity_sha256,
                "llm_settings": prov["llm_settings"],
                "execution_settings": prov["execution_settings"],
                "runtime_fingerprint": prov["runtime_fingerprint"],
            }),
            encoding="utf-8",
        )
    assert len(verify_completed_runs(batch)) == 2

    # Attempt exceeding max_run_attempts -> rejected!
    ad2 = batch / "runs" / "2" / "attempt-2"
    ad2.mkdir(parents=True)
    (batch / "runs" / "2" / "completed.json").write_text(
        json.dumps({
            "attempt": "attempt-2",
            "code_identity_sha256": plan.code_identity_sha256,
            "llm_settings": prov["llm_settings"],
            "execution_settings": prov["execution_settings"],
            "runtime_fingerprint": prov["runtime_fingerprint"],
        }),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="exceeds max_run_attempts"):
        verify_completed_runs(batch)

    # Mismatched llm_settings across seeds -> rejected!
    (batch / "runs" / "2" / "completed.json").write_text(
        json.dumps({
            "attempt": "attempt-1",
            "code_identity_sha256": plan.code_identity_sha256,
            "llm_settings": {"default_route": {"provider": "different"}},
            "execution_settings": prov["execution_settings"],
            "runtime_fingerprint": prov["runtime_fingerprint"],
        }),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="llm_settings mismatch"):
        verify_completed_runs(batch)

    # Restore matching seed 2 completed.json, then test resume disqualification.
    (batch / "runs" / "2" / "completed.json").write_text(
        json.dumps({
            "attempt": "attempt-1",
            "code_identity_sha256": plan.code_identity_sha256,
            "llm_settings": prov["llm_settings"],
            "execution_settings": prov["execution_settings"],
            "runtime_fingerprint": prov["runtime_fingerprint"],
        }),
        encoding="utf-8",
    )

    # Inject run_manifest.resume.json -> disqualified!
    (batch / "runs" / "1" / "attempt-1" / "run_manifest.resume.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="disqualified"):
        verify_completed_runs(batch)

    # Mismatched code_identity_sha256 -> rejected!
    (batch / "runs" / "1" / "attempt-1" / "run_manifest.resume.json").unlink()
    (batch / "runs" / "2" / "completed.json").write_text(
        json.dumps({
            "attempt": "attempt-1",
            "code_identity_sha256": "0" * 64,
            "llm_settings": prov["llm_settings"],
            "execution_settings": prov["execution_settings"],
            "runtime_fingerprint": prov["runtime_fingerprint"],
        }),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="code_identity_sha256 mismatch"):
        verify_completed_runs(batch)

    # Forged code_identity_sha256 in spec -> rejected at plan creation!
    with pytest.raises(ValueError, match="does not match executing checkout"):
        create_strict_plan(tmp_path / "forged", {"seeds": [1], "ticks": 1, "code_identity_sha256": "0" * 64})

    # Tampered plan.json -> rejected!
    (batch / "plan.json").write_text('{"tampered": true}', encoding="utf-8")
    with pytest.raises(ValueError, match="sha256 mismatch"):
        verify_strict_plan(batch)

    # Duplicate seeds rejected.
    with pytest.raises(ValueError, match="distinct"):
        create_strict_plan(tmp_path / "dup", {"seeds": [1, 1], "ticks": 2})

    # Symlink lock rejected.
    sym_dir = tmp_path / "sym"
    sym_dir.mkdir()
    real_lock = tmp_path / "real.lock"
    real_lock.write_text("")
    (sym_dir / "execution.lock.sqlite3").symlink_to(real_lock)
    with pytest.raises(ValueError, match="symbolic link"):
        with acquire_batch_lock(sym_dir):
            pass


def test_strict_batch_require_gates_enforces_analysis_gates_json(tmp_path: Path):
    from research.analysis_gates import PHASE_ORDER, evaluate_gate, write_gates_json

    batch = tmp_path / "gated_batch"
    plan = create_strict_plan(
        batch,
        {"seeds": [7], "ticks": 3},
        require_gates=True,
    )
    ad = batch / "runs" / "7" / "attempt-1"
    ad.mkdir(parents=True)
    prov = build_runtime_provenance({"engine_semantics_version": 30})
    (batch / "runs" / "7" / "completed.json").write_text(
        json.dumps({
            "attempt": "attempt-1",
            "code_identity_sha256": plan.code_identity_sha256,
            "llm_settings": prov["llm_settings"],
            "execution_settings": prov["execution_settings"],
            "runtime_fingerprint": prov["runtime_fingerprint"],
        }),
        encoding="utf-8",
    )

    # Missing analysis_gates.json must fail closed.
    with pytest.raises(ValueError, match="missing required analysis_gates.json"):
        verify_completed_runs(batch)

    # Incomplete gates (only frame passed) must fail closed.
    partial_state: dict = {}
    evaluate_gate("frame", state=partial_state, structural_result={"passed": True}, attestation={"passed": True})
    write_gates_json(ad / "analysis_gates.json", partial_state)
    with pytest.raises(ValueError, match="required analysis gate failed or missing"):
        verify_completed_runs(batch)

    # All 6 phases passing -> succeeds.
    (ad / "analysis_gates.json").unlink()
    full_state: dict = {}
    for phase in PHASE_ORDER:
        evaluate_gate(phase, state=full_state, structural_result={"passed": True}, attestation={"passed": True})
    write_gates_json(ad / "analysis_gates.json", full_state)
    assert verify_completed_runs(batch) == [ad]


def test_run_experiment_strict_batch_produces_verifiable_artifacts(tmp_path: Path):
    from experiments.harness import run_experiment
    from run_config import load_config

    base_cfg = load_config("runs/base.yaml")
    base_cfg["checkpoint_every"] = 0
    spec = {
        "name": "strict_smoke",
        "config": base_cfg,
        "seeds": [101],
        "ticks": 1,
        "control": True,
        "shocks": [],
        "metrics": ["gdp_proxy"],
        "event_outcomes": [],
    }
    payload = run_experiment(
        spec,
        out_dir=str(tmp_path / "out"),
        data_root=str(tmp_path / "data"),
        quiet=True,
        strict_batch=True,
    )
    assert payload["strict_batch"]["verified"] is True
    assert payload["strict_batch"]["arms"] == ["treatment", "control"]
    batch_data = Path(payload["batch"]["data_dir"])
    plan = verify_strict_plan(batch_data)
    assert plan.arms == ("treatment", "control")
    verified = verify_completed_runs(batch_data)
    assert len(verified) == 1
    assert (batch_data / "runs" / "101" / "completed.json").is_file()

    # require_gates configured in spec["config"]["research"]["strict_batch"] must fail closed when gates absent.
    gated_cfg = load_config("runs/base.yaml")
    gated_cfg["checkpoint_every"] = 0
    gated_cfg.setdefault("research", {})["strict_batch"] = {"require_gates": True}
    gated_spec = {**spec, "name": "strict_gated_fail", "config": gated_cfg}
    with pytest.raises(ValueError, match="missing required analysis_gates.json"):
        run_experiment(
            gated_spec,
            out_dir=str(tmp_path / "out_g"),
            data_root=str(tmp_path / "data_g"),
            quiet=True,
            strict_batch=True,
        )


def test_strict_batch_provenance_preserves_token_limits_and_strips_secret_tokens():
    p1 = build_runtime_provenance({
        "engine_semantics_version": 30,
        "llm": {
            "decision_max_tokens": 900,
            "max_output_tokens": 512,
            "api_key": "sk-secret",
            "auth_token": "tok-secret",
        },
    })
    p2 = build_runtime_provenance({
        "engine_semantics_version": 30,
        "llm": {
            "decision_max_tokens": 1800,
            "max_output_tokens": 512,
            "api_key": "sk-other",
            "auth_token": "tok-other",
        },
    })
    assert p1["llm_settings"]["decision_max_tokens"] == 900
    assert p2["llm_settings"]["decision_max_tokens"] == 1800
    assert p1["llm_settings"]["max_output_tokens"] == 512
    assert "api_key" not in p1["llm_settings"]
    assert "auth_token" not in p1["llm_settings"]
    assert p1["llm_settings"] != p2["llm_settings"]
