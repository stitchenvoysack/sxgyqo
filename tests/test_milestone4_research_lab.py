# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""End-to-end tests for Milestone 4 Push-Button Computational Social Science Lab (MW-57)."""
from __future__ import annotations

import json
from pathlib import Path

import duckdb

from arena.cli import main as cli_main
from research.living_civ_lab import (
    PANEL_NAMES,
    list_studies,
    run_lab_study,
    verify_lab_capsule,
)


def test_lab_registry_and_cli_list(capsys):
    studies = list_studies()
    slugs = {s.slug for s in studies}
    assert slugs == {
        "cognitive-stratification",
        "healthcare-pandemic-fork",
        "multi-city-emergence",
    }
    rc = cli_main(["lab", "list", "--json"])
    assert rc == 0
    captured = json.loads(capsys.readouterr().out)
    assert len(captured) == 3
    assert {item["slug"] for item in captured} == slugs


def test_cognitive_stratification_study_parquet_duckdb_and_tamper_rejection(tmp_path: Path):
    out_dir = tmp_path / "cog_strat.world-lab"
    result = run_lab_study(
        "cognitive-stratification",
        seeds=1,
        base_seed=7101,
        ticks=4,
        citizens=40,
        models="scripted",
        output_dir=out_dir,
    )
    report = result["report"]
    assert report["semantics_version"] == 29
    assert report["hash_contract_id"] == "hash-contract-v16"
    assert set(report["arm_aggregates"]) == {"cohort", "earned"}
    assert report["arm_aggregates"]["cohort"]["all_ledger_conserved"] is True
    assert report["arm_aggregates"]["earned"]["all_ledger_conserved"] is True
    assert "premium_minus_local_net_worth_cents" in report["comparisons"]
    assert "earned_minus_cohort_gini" in report["comparisons"]
    assert Path(result["report_md_path"]).is_file()
    assert Path(result["manifest_path"]).is_file()

    # Verify all 6 Parquet panels and DuckDB catalog are directly queryable.
    con = duckdb.connect(str(result["duckdb_path"]), read_only=True)
    try:
        for panel in PANEL_NAMES:
            pq_path = out_dir / "panels" / f"{panel}.parquet"
            assert pq_path.is_file()
            table_cnt = int(con.execute(f'SELECT COUNT(*) FROM "{panel}"').fetchone()[0])
            pq_cnt = int(con.execute(f"SELECT COUNT(*) FROM read_parquet('{pq_path}')").fetchone()[0])
            assert table_cnt == pq_cnt
        person_cnt = int(con.execute("SELECT COUNT(*) FROM person_day").fetchone()[0])
        assert person_cnt >= 70  # 2 arms x ~40 citizens
        tier_cnt = int(con.execute("SELECT COUNT(*) FROM model_tier_summary").fetchone()[0])
        assert tier_cnt == 6  # 2 arms x 3 tiers
    finally:
        con.close()

    # Capsule verification passes cleanly.
    ver = verify_lab_capsule(out_dir)
    assert ver["ok"] is True, ver
    assert ver["verified_dbs"] == 2
    assert ver["verified_panels"] == len(PANEL_NAMES)

    # Tamper-evidence: mutating a single byte in report.md fails verification closed!
    md_path = Path(result["report_md_path"])
    md_path.write_text(md_path.read_text(encoding="utf-8") + "\n<!-- tampered -->\n", encoding="utf-8")
    tampered = verify_lab_capsule(out_dir)
    assert tampered["ok"] is False
    assert any("sha256 mismatch for report.md" in err for err in tampered["errors"])


def test_healthcare_pandemic_multiverse_fork_study(tmp_path: Path):
    out_dir = tmp_path / "pandemic_fork.world-lab"
    result = run_lab_study(
        "healthcare-pandemic-fork",
        seeds=1,
        base_seed=7201,
        ticks=4,
        citizens=40,
        models="scripted",
        output_dir=out_dir,
    )
    report = result["report"]
    assert set(report["arm_aggregates"]) == {"private_baseline", "public_health_treatment"}
    assert len(report["runs"]) == 2
    # Both counterfactual branches share the exact same pre-fork parent & fork_tick!
    parents = {r["fork_parent_run_id"] for r in report["runs"]}
    fork_ticks = {r["fork_tick"] for r in report["runs"]}
    assert len(parents) == 1 and None not in parents
    assert fork_ticks == {2}
    assert all(r["ledger_conserved"] for r in report["runs"])
    assert "treatment_minus_baseline_sick_or_critical" in report["comparisons"]

    ver = verify_lab_capsule(out_dir)
    assert ver["ok"] is True, ver
    assert ver["verified_dbs"] == 2


def test_multi_city_emergence_study_and_cli_run_verify(tmp_path: Path, capsys):
    out_dir = tmp_path / "multicity.world-lab"
    rc_run = cli_main([
        "lab", "run", "multi-city-emergence",
        "--seeds", "1", "--base-seed", "7301", "--ticks", "4", "--citizens", "40",
        "--output", str(out_dir), "--json",
    ])
    assert rc_run == 0
    payload = json.loads(capsys.readouterr().out)
    agg = payload["report"]["arm_aggregates"]
    assert agg["single_city_control"]["avg_cities"] == 1.0
    assert agg["single_city_control"]["avg_corridors"] == 0.0
    assert agg["multi_city_corridor"]["avg_cities"] == 2.0
    assert agg["multi_city_corridor"]["avg_corridors"] == 1.0
    assert payload["report"]["comparisons"]["multi_minus_single_cities"] == 1.0

    rc_ver = cli_main(["lab", "verify", str(out_dir), "--json"])
    assert rc_ver == 0
    ver = json.loads(capsys.readouterr().out)
    assert ver["ok"] is True, ver
    assert ver["verified_dbs"] == 2
    assert ver["verified_panels"] == len(PANEL_NAMES)
