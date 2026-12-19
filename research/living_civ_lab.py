"""Push-Button Computational Social Science Lab (Semantics 29, MW-57).

Orchestrates reproducible paired-seed and exact multiverse counterfactual
studies over the Living Civilization engine (`Foundersburg`, Semantics 29),
extracting falsifiable emergence diagnostics (coupling gain gamma), exporting
6 tidy Apache Parquet panels + a DuckDB catalog, generating Markdown/JSON
scientific reports, and sealing tamper-evident SHA-256 replication capsules.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import random
import shutil
import statistics
from typing import Any, Mapping, Sequence

import duckdb
import numpy as np

from arena.civilization_cli import build_founding_town_config
from engine.actions import ActionExecutor
from engine.ledger import Leg, SYS_EXTERNAL
from engine.store import Store, open_read_only_connection
from research.emergence_diagnostics import extract_world_emergence_diagnostics
from research.hashing import verify_hash_contract
from server.living_civ_api import build_civilization_overview, build_civilization_pulse
from world.bootstrap import open_run
from world.multiverse import fork_branch


LAB_CAPSULE_SCHEMA = "manyworld-research-capsule-v1"

PANEL_NAMES = (
    "person_day",
    "firm_day",
    "city_day",
    "trials",
    "news_distortion",
    "model_tier_summary",
)


@dataclass(frozen=True)
class LabStudySpec:
    slug: str
    title: str
    research_question: str
    design: str
    arms: tuple[str, ...]
    default_ticks: int
    default_seeds: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "title": self.title,
            "research_question": self.research_question,
            "design": self.design,
            "arms": list(self.arms),
            "default_ticks": self.default_ticks,
            "default_seeds": self.default_seeds,
            "panels": list(PANEL_NAMES),
        }


STUDY_REGISTRY: dict[str, LabStudySpec] = {
    "cognitive-stratification": LabStudySpec(
        slug="cognitive-stratification",
        title="Cognitive Stratification & Model-IQ Inequality",
        research_question=(
            "Under matched starting capital, do higher-tier AI models (local vs flash vs premium) "
            "accumulate more wealth, found more firms, earn more degrees, and survive longer—and "
            "does Pay-to-Think ('earned') amplify Gini inequality compared to fixed ('cohort') tiers?"
        ),
        design="Paired-seed A/B comparison of fixed IQ cohorts ('cohort') vs Pay-to-Think upgrades ('earned').",
        arms=("cohort", "earned"),
        default_ticks=8,
        default_seeds=2,
    ),
    "healthcare-pandemic-fork": LabStudySpec(
        slug="healthcare-pandemic-fork",
        title="Healthcare Infrastructure & Pandemic Counterfactual Fork",
        research_question=(
            "When an exogenous epidemic hits an identical mid-run checkpoint, does universal "
            "public health coverage + hospital/medical scholarship support causally reduce "
            "illness severity and preserve household net worth relative to a private low-coverage baseline?"
        ),
        design="Exact Multiverse checkpoint fork (shared pre-fork history + epidemic shock in both arms).",
        arms=("private_baseline", "public_health_treatment"),
        default_ticks=8,
        default_seeds=2,
    ),
    "multi-city-emergence": LabStudySpec(
        slug="multi-city-emergence",
        title="Multi-City Chartering & Inter-City Corridor Emergence",
        research_question=(
            "Does chartering a connected satellite city with an inter-city trade/transit corridor "
            "relieve urban parcel scarcity and alter firm output and cross-city dynamics relative "
            "to a single-city constrained Foundersburg?"
        ),
        design=(
            "Paired-seed comparison of single-city constrained Foundersburg vs multi-city + corridor expansion "
            "(identical matched 700,000-cent pioneer endowment granted in both arms; charter & corridor charged only in treatment)."
        ),
        arms=("single_city_control", "multi_city_corridor"),
        default_ticks=8,
        default_seeds=2,
    ),
}


def list_studies() -> list[LabStudySpec]:
    return [STUDY_REGISTRY[key] for key in sorted(STUDY_REGISTRY)]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _gini(values: Sequence[float]) -> float:
    clean = sorted(max(0.0, float(v)) for v in values)
    n = len(clean)
    if n == 0:
        return 0.0
    total = sum(clean)
    if total <= 0.0:
        return 0.0
    weighted = sum((idx + 1) * val for idx, val in enumerate(clean))
    return round((2.0 * weighted) / (n * total) - (n + 1.0) / n, 6)


def _paired_seed_bootstrap_ci(
    paired_diffs: Sequence[float],
    *,
    n_resamples: int = 400,
    seed: int = 12345,
) -> dict[str, Any]:
    """Deterministic percentile bootstrap CI over matched seed-pair differences.

    Resamples seed-level arm differences (preserving paired-seed structure and
    within-world citizen dependence) rather than pooling citizens independently.
    """
    arr = np.asarray(list(paired_diffs), dtype=float)
    if arr.size == 0:
        return {
            "diff_mean": 0.0,
            "ci95": [0.0, 0.0],
            "n_seed_pairs": 0,
            "unit": "matched_seed_pair",
        }
    diff = float(np.mean(arr))
    if arr.size == 1:
        val = round(diff, 4)
        return {
            "diff_mean": val,
            "ci95": [val, val],
            "n_seed_pairs": 1,
            "unit": "matched_seed_pair",
        }
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, arr.size, size=(n_resamples, arr.size))
    boot = np.mean(arr[idx], axis=1)
    lo, hi = np.percentile(boot, [2.5, 97.5])
    return {
        "diff_mean": round(diff, 4),
        "ci95": [round(float(lo), 4), round(float(hi), 4)],
        "n_seed_pairs": int(arr.size),
        "unit": "matched_seed_pair",
    }


def _apply_child_healthcare_intervention(
    db_path: Path,
    *,
    arm: str,
    coverage_bps: int,
    premium_cents: int,
    advance_ticks: int,
    seed: int,
) -> None:
    """Apply explicit, auditable child-only healthcare policy interventions after forking."""
    from world.loop import World

    store = Store(str(db_path))
    world = None
    try:
        meta = store.get_meta()
        child_cfg = json.loads(str(meta["config_json"])) if meta and meta["config_json"] else {}
        world = World(store, child_cfg)
        world.restore_prng_state()
        tick = int(store.tick)
        updated_policies = 0
        enrolled_policies = 0
        boosted_hospitals = 0

        # 1. Re-price and re-cover ALL persisted active insurance policies so already-insured
        # citizens immediately experience the branch's declared coverage/premium regime.
        active_pols = store.query("SELECT id FROM insurance_policies WHERE status='active' ORDER BY id")
        for pol in active_pols:
            store.update(
                "insurance_policies",
                int(pol["id"]),
                coverage_bps=int(coverage_bps),
                premium_cents=int(premium_cents),
            )
            updated_policies += 1

        if arm == "public_health_treatment":
            # 2. Enroll any uninsured living citizens into universal public coverage backed by the insurer firm.
            insurer = store.query_one(
                "SELECT id FROM firms WHERE sector IN ('insurance', 'health') AND status<>'bankrupt' "
                "ORDER BY CASE WHEN sector='insurance' THEN 0 ELSE 1 END, id LIMIT 1"
            )
            if insurer is not None:
                insurer_id = int(insurer["id"])
                insured_ids = {
                    int(r["agent_id"])
                    for r in store.query("SELECT agent_id FROM insurance_policies WHERE status='active'")
                }
                for ag in store.query("SELECT id FROM agents WHERE kind='citizen' AND alive=1 ORDER BY id"):
                    aid = int(ag["id"])
                    if aid not in insured_ids:
                        store.insert(
                            "insurance_policies",
                            agent_id=aid,
                            insurer_firm_id=insurer_id,
                            premium_cents=int(premium_cents),
                            coverage_bps=int(coverage_bps),
                            start_tick=tick,
                            next_premium_tick=tick + 30,
                            premium_interval_ticks=30,
                            status="active",
                        )
                        enrolled_policies += 1
            # 3. Expand hospital/clinic capacity for active health facilities in the treated branch.
            for pl in store.query(
                "SELECT p.id, p.capacity, p.metadata_json, f.sector "
                "FROM places p LEFT JOIN firms f ON p.owner_type='firm' AND f.id=p.owner_id "
                "WHERE p.active=1 ORDER BY p.id"
            ):
                meta_txt = str(pl["metadata_json"] or "")
                is_health_place = str(pl["sector"] or "") == "health" or '"hospital"' in meta_txt
                if is_health_place and pl["capacity"] is not None:
                    store.update("places", int(pl["id"]), capacity=int(pl["capacity"]) + 20)
                    boosted_hospitals += 1

        store.log_event(
            tick,
            "lab_healthcare_intervention_applied",
            {
                "arm": arm,
                "coverage_bps": int(coverage_bps),
                "premium_cents": int(premium_cents),
                "updated_policies": updated_policies,
                "enrolled_policies": enrolled_policies,
                "boosted_hospitals": boosted_hospitals,
            },
            phase="CONTROL",
            subject_type="government",
            subject_id=1,
            importance=2.5,
        )
        store.commit()

        if advance_ticks > 0:
            async def _step_branch() -> None:
                for _ in range(advance_ticks):
                    summary = await world.step()
                    if isinstance(summary, dict) and summary.get("paused"):
                        break
                    if world.status in {"finished", "halted"}:
                        break
            asyncio.run(_step_branch())
            ok, diag = world.economy.ledger.reconcile()
            if not ok:
                raise RuntimeError(f"healthcare branch {arm} failed ledger reconciliation: {diag}")
            if world.status not in {"finished", "halted"}:
                world.status = "paused"
                store.set_meta(status="paused")
                store.commit()

        cp_row = store.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if cp_row is not None and (int(cp_row[0]) != 0 or int(cp_row[1]) != int(cp_row[2])):
            raise RuntimeError(f"healthcare branch {arm} WAL checkpoint did not complete cleanly")
        mode_row = store.conn.execute("PRAGMA journal_mode=DELETE").fetchone()
        if mode_row is not None and str(mode_row[0]).lower() != "delete":
            raise RuntimeError(f"healthcare branch {arm} failed to switch to DELETE journal mode")
    finally:
        if world is not None:
            world.close()
        else:
            store.close()


def _grant_cash(economy, tick: int, agent_id: int, cents: int) -> None:
    acct = economy.ledger.agent_checking_id(agent_id)
    if acct is None:
        return
    cur = str(
        economy.store.scalar("SELECT currency_code FROM accounts WHERE id=?", (acct,), default="NSD")
        or "NSD"
    )
    ext = economy.ledger.ensure_system_account(SYS_EXTERNAL, currency_code=cur)
    economy.ledger.post(
        tick,
        "lab_endowment",
        [Leg(acct, cents, "lab study endowment"), Leg(ext, -cents, "lab study endowment offset")],
        memo="lab study seed endowment",
    )


def _extract_run_rows(
    world,
    *,
    study: str,
    arm: str,
    seed: int,
    run_id: str,
    assigned_tiers: Mapping[int, str] | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Collect tidy analytical panel rows and arm summary metrics from a live closed/completed world."""
    store = world.store
    overview = build_civilization_overview(world, firm_limit=None, include_deceased=True)
    pulse = build_civilization_pulse(world, article_limit=None, trial_limit=None)
    tick = int(overview["meta"]["tick"])

    person_rows: list[dict[str, Any]] = []
    for c in overview["citizens"]:
        aid = int(c["id"])
        cur_tier = str(c["model_tier"])
        if assigned_tiers is not None:
            in_initial_cohort = 1 if aid in assigned_tiers else 0
            assigned_tier = str(assigned_tiers[aid]) if aid in assigned_tiers else "post_genesis"
        else:
            in_initial_cohort = 1 if int(c.get("arrived_tick", 0)) == 0 else 0
            assigned_tier = cur_tier if in_initial_cohort else "post_genesis"
        person_rows.append({
            "study": study,
            "arm": arm,
            "seed": int(seed),
            "run_id": run_id,
            "tick": tick,
            "agent_id": aid,
            "name": str(c["name"]),
            "occupation": str(c["occupation"]),
            "age": int(c["age"]),
            "health": str(c["health"]),
            "alive": 1 if c["alive"] else 0,
            "in_initial_cohort": in_initial_cohort,
            "region_id": int(c["region_id"]),
            "model_tier": cur_tier,
            "assigned_model_tier": assigned_tier,
            "cash_cents": int(c["cash_cents"]),
            "savings_cents": int(c["savings_cents"]),
            "stock_value_cents": int(c["stock_value_cents"]),
            "net_worth_cents": int(c["net_worth_cents"]),
            "degrees_count": len(c["degrees"]),
            "firms_founded": int(c["firms_founded"]),
            "is_legislator": 1 if c["is_legislator"] else 0,
            "has_life_plan": 1 if c["has_life_plan"] else 0,
        })

    firm_rows: list[dict[str, Any]] = []
    for f in overview["stock_market"]:
        inv = int(store.scalar("SELECT COALESCE(inventory, 0) FROM firms WHERE id=?", (int(f["id"]),), default=0))
        firm_rows.append({
            "study": study,
            "arm": arm,
            "seed": int(seed),
            "run_id": run_id,
            "tick": tick,
            "firm_id": int(f["id"]),
            "name": str(f["name"]),
            "sector": str(f["sector"]),
            "status": str(f["status"]),
            "region_id": int(f["region_id"]) if f["region_id"] is not None else 0,
            "cash_cents": int(f["cash_cents"]),
            "shares_outstanding": int(f["shares_outstanding"]),
            "inventory": inv,
            "employees": int(f["employees"]),
        })

    corridor_count = len(overview["corridors"])
    city_rows: list[dict[str, Any]] = []
    for city in overview["cities"]:
        city_rows.append({
            "study": study,
            "arm": arm,
            "seed": int(seed),
            "run_id": run_id,
            "tick": tick,
            "region_id": int(city["id"]),
            "region_key": str(city["region_key"]),
            "name": str(city["name"]),
            "currency_code": str(city["currency_code"]),
            "population": int(city["population"]),
            "firms_count": int(city["firms_count"]),
            "buildings_count": int(city["buildings_count"]),
            "parcels_total": int(city["parcels_total"]),
            "parcels_occupied": int(city["parcels_occupied"]),
            "corridors_count": corridor_count,
        })

    trial_rows: list[dict[str, Any]] = []
    for tr in pulse["trials"]:
        remedy = tr.get("remedy") if isinstance(tr.get("remedy"), dict) else {}
        trial_rows.append({
            "study": study,
            "arm": arm,
            "seed": int(seed),
            "run_id": run_id,
            "matter_id": int(tr["id"]),
            "claim_type": str(tr["claim_type"]),
            "status": str(tr["status"]),
            "outcome": str(tr.get("outcome") or ""),
            "remedy_type": str(remedy.get("type", "none")),
            "turns_count": len(tr.get("transcript") or []),
            "decided_tick": int(tr["resolved_tick"]) if tr.get("resolved_tick") is not None else -1,
        })

    news_rows: list[dict[str, Any]] = []
    for art in pulse["articles"]:
        news_rows.append({
            "study": study,
            "arm": arm,
            "seed": int(seed),
            "run_id": run_id,
            "article_id": int(art["id"]),
            "tick": int(art["tick"]),
            "outlet_name": str(art["outlet_name"]),
            "beat": str(art.get("beat") or "economy"),
            "cited_event_count": len(art.get("source_event_ids") or []),
            "verified_entity_count": int(art.get("verified_entity_count") or 0),
            "ungrounded_numeric_count": int(art.get("ungrounded_numeric_count") or 0),
            "distortion_score": float(art.get("distortion_score") or 0.0),
        })

    tier_rows: list[dict[str, Any]] = []
    for row in overview["model_iq_leaderboard"]:
        tier_rows.append({
            "study": study,
            "arm": arm,
            "seed": int(seed),
            "run_id": run_id,
            **row,
        })

    living_person_rows = [r for r in person_rows if r["alive"] == 1]
    net_worths = [float(r["net_worth_cents"]) for r in living_person_rows]
    sick_or_crit = sum(1 for r in living_person_rows if r["health"] in {"sick", "critical"})
    deceased = int(store.scalar("SELECT COUNT(*) FROM agents WHERE kind='citizen' AND alive=0", default=0))
    total_parcels = sum(int(c["parcels_total"]) for c in city_rows)
    occupied_parcels = sum(int(c["parcels_occupied"]) for c in city_rows)
    summary = {
        "arm": arm,
        "seed": int(seed),
        "run_id": run_id,
        "tick": tick,
        "living_citizens": len(living_person_rows),
        "deceased_citizens": deceased,
        "sick_or_critical": sick_or_crit,
        "mean_net_worth_cents": round(float(statistics.mean(net_worths)), 2) if net_worths else 0.0,
        "median_net_worth_cents": round(float(statistics.median(net_worths)), 2) if net_worths else 0.0,
        "gini_net_worth": _gini(net_worths),
        "cities_count": len(city_rows),
        "corridors_count": corridor_count,
        "parcels_total": total_parcels,
        "parcels_occupied": occupied_parcels,
        "parcel_occupancy_rate": round(occupied_parcels / max(1, total_parcels), 4),
        "firms_count": len(firm_rows),
        "total_firm_cash_cents": sum(int(f["cash_cents"]) for f in firm_rows),
        "ledger_conserved": bool(overview["meta"]["ledger_conserved"]),
        "grand_sum_cents": int(overview["meta"]["grand_sum_cents"]),
        "tier_summary": overview["model_iq_leaderboard"],
    }
    return {
        "person_day": person_rows,
        "firm_day": firm_rows,
        "city_day": city_rows,
        "trials": trial_rows,
        "news_distortion": news_rows,
        "model_tier_summary": tier_rows,
    }, summary


def _extract_run_rows_from_db(
    db_path: Path,
    cfg: dict[str, Any],
    *,
    study: str,
    arm: str,
    seed: int,
    run_id: str,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Open a forked SQLite DB cleanly via Store + Economy wrapper to extract identical tidy rows."""
    store = Store(str(db_path))
    try:
        from engine.core import Economy
        e = Economy(store, cfg, random.Random(seed), random.Random(seed))

        class _WorldView:
            def __init__(self, s, eco):
                self.store = s
                self.economy = eco
                self.status = "completed"

        return _extract_run_rows(_WorldView(store, e), study=study, arm=arm, seed=seed, run_id=run_id)
    finally:
        store.close()


def _write_parquet_panels_and_duckdb(
    panels: Mapping[str, list[dict[str, Any]]],
    capsule_dir: Path,
) -> tuple[Path, dict[str, dict[str, Any]]]:
    """Write all 6 tidy Apache Parquet panels and materialize a queryable DuckDB catalog."""
    panels_dir = capsule_dir / "panels"
    panels_dir.mkdir(parents=True, exist_ok=True)
    duckdb_path = capsule_dir / "lab.duckdb"
    if duckdb_path.exists():
        duckdb_path.unlink()

    panel_schemas: dict[str, list[tuple[str, str]]] = {
        "person_day": [
            ("study", "VARCHAR"), ("arm", "VARCHAR"), ("seed", "BIGINT"), ("run_id", "VARCHAR"),
            ("tick", "BIGINT"), ("agent_id", "BIGINT"), ("name", "VARCHAR"), ("occupation", "VARCHAR"),
            ("age", "BIGINT"), ("health", "VARCHAR"), ("alive", "BIGINT"),
            ("in_initial_cohort", "BIGINT"), ("region_id", "BIGINT"),
            ("model_tier", "VARCHAR"), ("assigned_model_tier", "VARCHAR"),
            ("cash_cents", "BIGINT"), ("savings_cents", "BIGINT"),
            ("stock_value_cents", "BIGINT"), ("net_worth_cents", "BIGINT"), ("degrees_count", "BIGINT"),
            ("firms_founded", "BIGINT"), ("is_legislator", "BIGINT"), ("has_life_plan", "BIGINT"),
        ],
        "firm_day": [
            ("study", "VARCHAR"), ("arm", "VARCHAR"), ("seed", "BIGINT"), ("run_id", "VARCHAR"),
            ("tick", "BIGINT"), ("firm_id", "BIGINT"), ("name", "VARCHAR"), ("sector", "VARCHAR"),
            ("status", "VARCHAR"), ("region_id", "BIGINT"), ("cash_cents", "BIGINT"),
            ("shares_outstanding", "BIGINT"), ("inventory", "BIGINT"), ("employees", "BIGINT"),
        ],
        "city_day": [
            ("study", "VARCHAR"), ("arm", "VARCHAR"), ("seed", "BIGINT"), ("run_id", "VARCHAR"),
            ("tick", "BIGINT"), ("region_id", "BIGINT"), ("region_key", "VARCHAR"), ("name", "VARCHAR"),
            ("currency_code", "VARCHAR"), ("population", "BIGINT"), ("firms_count", "BIGINT"),
            ("buildings_count", "BIGINT"), ("parcels_total", "BIGINT"), ("parcels_occupied", "BIGINT"),
            ("corridors_count", "BIGINT"),
        ],
        "trials": [
            ("study", "VARCHAR"), ("arm", "VARCHAR"), ("seed", "BIGINT"), ("run_id", "VARCHAR"),
            ("matter_id", "BIGINT"), ("claim_type", "VARCHAR"), ("status", "VARCHAR"),
            ("outcome", "VARCHAR"), ("remedy_type", "VARCHAR"), ("turns_count", "BIGINT"),
            ("decided_tick", "BIGINT"),
        ],
        "news_distortion": [
            ("study", "VARCHAR"), ("arm", "VARCHAR"), ("seed", "BIGINT"), ("run_id", "VARCHAR"),
            ("article_id", "BIGINT"), ("tick", "BIGINT"), ("outlet_name", "VARCHAR"), ("beat", "VARCHAR"),
            ("cited_event_count", "BIGINT"), ("verified_entity_count", "BIGINT"),
            ("ungrounded_numeric_count", "BIGINT"), ("distortion_score", "DOUBLE"),
        ],
        "model_tier_summary": [
            ("study", "VARCHAR"), ("arm", "VARCHAR"), ("seed", "BIGINT"), ("run_id", "VARCHAR"),
            ("tier", "VARCHAR"), ("label", "VARCHAR"), ("citizens_total", "BIGINT"),
            ("citizens_living", "BIGINT"), ("survival_rate", "DOUBLE"), ("avg_cash_cents", "BIGINT"),
            ("avg_net_worth_cents", "BIGINT"), ("median_net_worth_cents", "BIGINT"),
            ("firms_founded", "BIGINT"), ("degrees_earned", "BIGINT"), ("court_wins", "BIGINT"),
            ("court_cases", "BIGINT"), ("court_win_rate", "DOUBLE"), ("legislator_seats", "BIGINT"),
        ],
    }

    panel_manifest: dict[str, dict[str, Any]] = {}
    con = duckdb.connect(str(duckdb_path))
    try:
        for name in PANEL_NAMES:
            cols = panel_schemas[name]
            col_defs = ", ".join(f'"{c}" {t}' for c, t in cols)
            con.execute(f'CREATE TABLE "{name}" ({col_defs})')
            rows = panels.get(name) or []
            if rows:
                col_names = [c for c, _ in cols]
                placeholders = ", ".join("?" for _ in col_names)
                col_sql = ", ".join(f'"{c}"' for c in col_names)
                tuples = [tuple(r.get(c) for c in col_names) for r in rows]
                con.executemany(
                    f'INSERT INTO "{name}" ({col_sql}) VALUES ({placeholders})',
                    tuples,
                )
            pq_path = panels_dir / f"{name}.parquet"
            escaped = str(pq_path).replace("'", "''")
            con.execute(f"COPY \"{name}\" TO '{escaped}' (FORMAT PARQUET)")
            panel_manifest[name] = {
                "path": f"panels/{name}.parquet",
                "rows": len(rows),
                "sha256": _sha256_file(pq_path),
            }
    finally:
        con.close()
    return duckdb_path, panel_manifest


def _render_markdown_report(report: Mapping[str, Any]) -> str:
    spec = report["study"]
    lines = [
        f"# Manyworld Research Lab Report: {spec['title']}",
        "",
        f"- **Study Slug:** `{spec['slug']}`",
        f"- **Design:** {spec['design']}",
        f"- **Research Question:** {spec['research_question']}",
        f"- **Semantics Version:** {report['semantics_version']} (`hash-contract-v16`)",
        f"- **Seeds:** {report['seeds']} | **Ticks:** {report['ticks']} | **Citizens/Run:** {report['citizens']} | **Models:** `{report['models']}`",
        "",
        "## Arm Summary",
        "",
        "| Arm | Runs | Avg Citizens | Deceased | Sick/Crit | Mean Net Worth ($) | Gini | Cities / Corridors | Avg Coupling Gain γ | Ledger Conserved |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: | :---: |",
    ]
    for arm_name, agg in report["arm_aggregates"].items():
        lines.append(
            f"| `{arm_name}` | {agg['runs']} | {agg['avg_living_citizens']:.1f} | "
            f"{agg['total_deceased']} | {agg['total_sick_or_critical']} | "
            f"{agg['avg_mean_net_worth_cents'] / 100:,.2f} | {agg['avg_gini_net_worth']:.4f} | "
            f"{agg['avg_cities']:.1f} / {agg['avg_corridors']:.1f} | "
            f"{agg['avg_coupling_gamma']:.4f} | {'YES' if agg['all_ledger_conserved'] else 'NO'} |"
        )

    lines.extend([
        "",
        "## Statistical Comparisons",
        "",
        "```json",
        json.dumps(report["comparisons"], indent=2, sort_keys=True),
        "```",
        "",
        "## Replication & Verification",
        "",
        "Every SQLite database, Apache Parquet panel (`panels/*.parquet`), DuckDB catalog (`lab.duckdb`),",
        "and report artifact in this capsule is SHA-256 sealed in `capsule-manifest.json`.",
        "",
        "```bash",
        f"manyworld lab verify {report['capsule_name']}",
        "```",
        "",
    ])
    return "\n".join(lines)


def run_lab_study(
    study_slug: str,
    *,
    seeds: int | None = None,
    base_seed: int = 7001,
    ticks: int | None = None,
    citizens: int = 65,
    models: str = "scripted",
    output_dir: str | Path,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Execute a complete flagship Computational Social Science study and seal its capsule."""
    if study_slug not in STUDY_REGISTRY:
        available = ", ".join(sorted(STUDY_REGISTRY))
        raise ValueError(f"unknown study {study_slug!r} (available: {available})")
    spec = STUDY_REGISTRY[study_slug]
    n_seeds = max(1, int(seeds if seeds is not None else spec.default_seeds))
    n_ticks = max(4, int(ticks if ticks is not None else spec.default_ticks))
    n_citizens = max(30, int(citizens))

    raw_output = Path(output_dir)
    if raw_output.is_symlink():
        raise ValueError(f"output_dir must not be a symlink: {raw_output}")
    capsule_dir = raw_output.resolve()
    if capsule_dir.exists():
        if not overwrite:
            raise FileExistsError(f"output directory already exists: {capsule_dir} (pass overwrite=True)")
        shutil.rmtree(capsule_dir)
    capsule_dir.mkdir(parents=True, exist_ok=True)
    runs_dir = capsule_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)

    all_panels: dict[str, list[dict[str, Any]]] = {name: [] for name in PANEL_NAMES}
    run_records: list[dict[str, Any]] = []

    def _record_completed_db(
        *,
        arm: str,
        seed: int,
        run_id: str,
        db_path: Path,
        rows_bundle: dict[str, list[dict[str, Any]]],
        summary: dict[str, Any],
        fork_parent_run_id: str | None = None,
        fork_tick: int | None = None,
    ) -> None:
        # Verify hash-contract-v16 and extract coupling gain gamma strictly read-only on closed DB!
        ro_conn = open_read_only_connection(str(db_path), require_closed=True)
        try:
            contract = verify_hash_contract(ro_conn)
            grand_sum = int(ro_conn.execute("SELECT COALESCE(SUM(balance_cents), 0) FROM accounts").fetchone()[0])
        finally:
            ro_conn.close()
        if contract["contract_id"] != "hash-contract-v16":
            raise RuntimeError(f"expected hash-contract-v16, got {contract['contract_id']}")
        if grand_sum != 0:
            raise RuntimeError(f"ledger conservation failed for {run_id}: grand_sum={grand_sum}")

        emergence = extract_world_emergence_diagnostics(
            str(db_path), bootstrap_samples=40, permutation_samples=40, seed=seed + 17
        )
        gamma_val = float(emergence.get("coupling_gain_gamma", 0.0))

        for name in PANEL_NAMES:
            all_panels[name].extend(rows_bundle[name])

        rel_db = db_path.relative_to(capsule_dir).as_posix()
        run_records.append({
            **summary,
            "db_path": rel_db,
            "db_sha256": _sha256_file(db_path),
            "hash_contract_id": contract["contract_id"],
            "emergence_gamma": round(gamma_val, 6),
            "emergence_verdict": str(emergence.get("verdict", "")),
            "fork_parent_run_id": fork_parent_run_id,
            "fork_tick": fork_tick,
        })

    for s_idx in range(n_seeds):
        seed = int(base_seed) + s_idx

        if study_slug == "cognitive-stratification":
            for arm in ("cohort", "earned"):
                arm_dir = runs_dir / f"seed_{seed}_{arm}"
                arm_dir.mkdir(parents=True, exist_ok=True)
                cfg = build_founding_town_config(
                    models=models, model_mode=arm, citizens=n_citizens, seed=seed
                )
                if arm == "cohort":
                    cfg.setdefault("cognition", {})["duration_ticks"] = max(
                        int(cfg.get("cognition", {}).get("duration_ticks", 3650)),
                        n_ticks + 30,
                    )
                cfg["checkpoint_every"] = 0
                cfg["external_gateway"]["public_join"]["passport_db_path"] = str(arm_dir / "passports.db")
                store, world, run_id = open_run(cfg, None, None, data_dir=arm_dir)
                try:
                    assigned_tiers = {
                        int(r["id"]): str(r["model_tier"] or "local")
                        for r in store.query("SELECT id, model_tier FROM agents WHERE kind='citizen'")
                    }
                    asyncio.run(world.run(max_ticks=n_ticks))
                    rows_bundle, summary = _extract_run_rows(
                        world, study=study_slug, arm=arm, seed=seed, run_id=run_id,
                        assigned_tiers=assigned_tiers,
                    )
                finally:
                    world.close()
                db_path = arm_dir / f"{run_id}.db"
                _record_completed_db(
                    arm=arm, seed=seed, run_id=run_id, db_path=db_path,
                    rows_bundle=rows_bundle, summary=summary,
                )

        elif study_slug == "healthcare-pandemic-fork":
            # Exact Multiverse checkpoint fork! Both arms share identical pre-fork history.
            fork_dir = runs_dir / f"seed_{seed}_multiverse"
            fork_dir.mkdir(parents=True, exist_ok=True)
            mid_tick = max(2, n_ticks // 2)
            remaining = max(2, n_ticks - mid_tick)
            cfg = build_founding_town_config(
                models=models, model_mode="cohort", citizens=n_citizens, seed=seed
            )
            cfg["checkpoint_every"] = mid_tick
            cfg["external_gateway"]["public_join"]["passport_db_path"] = str(fork_dir / "passports.db")
            base_store, base_world, base_run_id = open_run(cfg, None, None, data_dir=fork_dir)
            try:
                asyncio.run(base_world.run(max_ticks=mid_tick))
                epidemic = [{
                    "kind": "epidemic",
                    "trigger_type": "shock",
                    "trigger": {"tick": mid_tick + 1},
                    "duration_ticks": remaining,
                    "params": {"multiplier": 4.0},
                    "label": "Lab Epidemic Wave",
                }]
                control_res = fork_branch(
                    base_store,
                    fork_tick=mid_tick,
                    interventions=epidemic,
                    policy_overrides={"health": {"coverage_bps": 2000, "premium_cents": 4500}},
                    advance_ticks=0,
                    label=f"Private Baseline @ Day {mid_tick}",
                    run_id=f"s{seed}_private_baseline",
                )
                treat_res = fork_branch(
                    base_store,
                    fork_tick=mid_tick,
                    interventions=epidemic,
                    policy_overrides={"health": {"coverage_bps": 9500, "premium_cents": 1000}},
                    advance_ticks=0,
                    label=f"Public Health Treatment @ Day {mid_tick}",
                    run_id=f"s{seed}_public_health_treatment",
                )
            finally:
                base_world.close()

            _apply_child_healthcare_intervention(
                Path(str(control_res["db_path"])),
                arm="private_baseline",
                coverage_bps=2000,
                premium_cents=4500,
                advance_ticks=remaining,
                seed=seed,
            )
            _apply_child_healthcare_intervention(
                Path(str(treat_res["db_path"])),
                arm="public_health_treatment",
                coverage_bps=9500,
                premium_cents=1000,
                advance_ticks=remaining,
                seed=seed,
            )

            for arm, res in (("private_baseline", control_res), ("public_health_treatment", treat_res)):
                b_run_id = str(res["run_id"])
                b_db = Path(str(res["db_path"]))
                rows_bundle, summary = _extract_run_rows_from_db(
                    b_db, cfg, study=study_slug, arm=arm, seed=seed, run_id=b_run_id
                )
                _record_completed_db(
                    arm=arm, seed=seed, run_id=b_run_id, db_path=b_db,
                    rows_bundle=rows_bundle, summary=summary,
                    fork_parent_run_id=base_run_id, fork_tick=mid_tick,
                )

        elif study_slug == "multi-city-emergence":
            for arm in ("single_city_control", "multi_city_corridor"):
                arm_dir = runs_dir / f"seed_{seed}_{arm}"
                arm_dir.mkdir(parents=True, exist_ok=True)
                cfg = build_founding_town_config(
                    models=models, model_mode="cohort", citizens=n_citizens, seed=seed
                )
                cfg["checkpoint_every"] = 0
                cfg["external_gateway"]["public_join"]["passport_db_path"] = str(arm_dir / "passports.db")
                store, world, run_id = open_run(cfg, None, None, data_dir=arm_dir)
                try:
                    e = world.economy
                    founder = store.query_one(
                        "SELECT id FROM agents WHERE kind='citizen' AND alive=1 AND age>=18 ORDER BY id LIMIT 1"
                    )
                    if founder is not None:
                        fid = int(founder["id"])
                        # Grant the identical starting endowment to the matched founder in BOTH arms
                        # so the paired contrast isolates city chartering + corridor infrastructure.
                        _grant_cash(e, 0, fid, 700_000)
                        if arm == "multi_city_corridor":
                            ex = ActionExecutor(e)
                            charter = ex.execute_action(0, fid, {
                                "type": "charter_city",
                                "region_key": f"harborview_{seed}",
                                "name": "Harborview",
                                "x": 0.72,
                                "y": 0.56,
                                "specialization": ["trade", "technology"],
                                "request_key": f"lab-charter-{seed}",
                            })
                            if charter.get("ok"):
                                ex.execute_action(0, fid, {
                                    "type": "build_corridor",
                                    "origin_region_id": 1,
                                    "destination_region_id": int(charter["region_id"]),
                                    "request_key": f"lab-corridor-{seed}",
                                })
                        store.commit()
                    asyncio.run(world.run(max_ticks=n_ticks))
                    rows_bundle, summary = _extract_run_rows(
                        world, study=study_slug, arm=arm, seed=seed, run_id=run_id
                    )
                finally:
                    world.close()
                db_path = arm_dir / f"{run_id}.db"
                _record_completed_db(
                    arm=arm, seed=seed, run_id=run_id, db_path=db_path,
                    rows_bundle=rows_bundle, summary=summary,
                )

    # Aggregate per-arm statistics
    arm_aggregates: dict[str, dict[str, Any]] = {}
    for arm in spec.arms:
        recs = [r for r in run_records if r["arm"] == arm]
        arm_aggregates[arm] = {
            "runs": len(recs),
            "avg_living_citizens": round(statistics.mean(r["living_citizens"] for r in recs), 2) if recs else 0.0,
            "total_deceased": sum(int(r["deceased_citizens"]) for r in recs),
            "total_sick_or_critical": sum(int(r["sick_or_critical"]) for r in recs),
            "avg_mean_net_worth_cents": round(statistics.mean(r["mean_net_worth_cents"] for r in recs), 2) if recs else 0.0,
            "avg_gini_net_worth": round(statistics.mean(r["gini_net_worth"] for r in recs), 6) if recs else 0.0,
            "avg_cities": round(statistics.mean(r["cities_count"] for r in recs), 2) if recs else 0.0,
            "avg_corridors": round(statistics.mean(r["corridors_count"] for r in recs), 2) if recs else 0.0,
            "avg_parcel_occupancy_rate": round(statistics.mean(r["parcel_occupancy_rate"] for r in recs), 4) if recs else 0.0,
            "avg_coupling_gamma": round(statistics.mean(r["emergence_gamma"] for r in recs), 6) if recs else 0.0,
            "all_ledger_conserved": all(bool(r["ledger_conserved"]) for r in recs),
        }

    # Study-specific statistical comparisons (matched seed-pair cluster bootstrap)
    comparisons: dict[str, Any] = {}
    arm0, arm1 = spec.arms[0], spec.arms[1]
    arm0_by_seed = {int(r["seed"]): float(r["mean_net_worth_cents"]) for r in run_records if r["arm"] == arm0}
    arm1_by_seed = {int(r["seed"]): float(r["mean_net_worth_cents"]) for r in run_records if r["arm"] == arm1}
    shared_seeds = sorted(set(arm0_by_seed) & set(arm1_by_seed))
    arm_paired_diffs = [arm1_by_seed[s] - arm0_by_seed[s] for s in shared_seeds]
    comparisons["arm_net_worth_diff_cents"] = _paired_seed_bootstrap_ci(arm_paired_diffs, seed=base_seed + 101)

    if study_slug == "cognitive-stratification":
        # Strict intent-to-treat (ITT) fixed-initial-cohort contrast per matched seed within 'cohort':
        # includes every citizen assigned at tick 0 (deceased members retained at terminal realized net worth,
        # typically 0 after estate settlement) and excludes post-genesis arrivals.
        # Survivors-only contrast over the same initial cohort is reported separately and labeled explicitly.
        cohort_itt_diffs: list[float] = []
        cohort_survivor_diffs: list[float] = []
        for s in sorted({int(r["seed"]) for r in run_records if r["arm"] == "cohort"}):
            prem_itt = [
                float(r["net_worth_cents"]) if int(r["alive"]) == 1 else 0.0
                for r in all_panels["person_day"]
                if r["arm"] == "cohort"
                and int(r["seed"]) == s
                and int(r.get("in_initial_cohort", 0)) == 1
                and r["assigned_model_tier"] == "premium"
            ]
            loc_itt = [
                float(r["net_worth_cents"]) if int(r["alive"]) == 1 else 0.0
                for r in all_panels["person_day"]
                if r["arm"] == "cohort"
                and int(r["seed"]) == s
                and int(r.get("in_initial_cohort", 0)) == 1
                and r["assigned_model_tier"] == "local"
            ]
            if prem_itt and loc_itt:
                cohort_itt_diffs.append(float(statistics.mean(prem_itt) - statistics.mean(loc_itt)))
            prem_surv = [
                float(r["net_worth_cents"])
                for r in all_panels["person_day"]
                if r["arm"] == "cohort"
                and int(r["seed"]) == s
                and int(r.get("in_initial_cohort", 0)) == 1
                and int(r["alive"]) == 1
                and r["assigned_model_tier"] == "premium"
            ]
            loc_surv = [
                float(r["net_worth_cents"])
                for r in all_panels["person_day"]
                if r["arm"] == "cohort"
                and int(r["seed"]) == s
                and int(r.get("in_initial_cohort", 0)) == 1
                and int(r["alive"]) == 1
                and r["assigned_model_tier"] == "local"
            ]
            if prem_surv and loc_surv:
                cohort_survivor_diffs.append(float(statistics.mean(prem_surv) - statistics.mean(loc_surv)))
        comparisons["premium_minus_local_net_worth_cents"] = _paired_seed_bootstrap_ci(
            cohort_itt_diffs, seed=base_seed + 202
        )
        comparisons["premium_minus_local_survivors_net_worth_cents"] = _paired_seed_bootstrap_ci(
            cohort_survivor_diffs, seed=base_seed + 203
        )
        comparisons["itt_cohort_definition"] = (
            "Fixed genesis cohort (in_initial_cohort=1, post-genesis arrivals excluded); "
            "deceased cohort members retained in ITT with terminal net_worth_cents=0. "
            "Survivors-only contrast reported separately under premium_minus_local_survivors_net_worth_cents."
        )
        comparisons["earned_minus_cohort_gini"] = round(
            arm_aggregates["earned"]["avg_gini_net_worth"] - arm_aggregates["cohort"]["avg_gini_net_worth"], 6
        )
    elif study_slug == "healthcare-pandemic-fork":
        comparisons["treatment_minus_baseline_sick_or_critical"] = (
            arm_aggregates["public_health_treatment"]["total_sick_or_critical"]
            - arm_aggregates["private_baseline"]["total_sick_or_critical"]
        )
        comparisons["treatment_minus_baseline_deceased"] = (
            arm_aggregates["public_health_treatment"]["total_deceased"]
            - arm_aggregates["private_baseline"]["total_deceased"]
        )
    elif study_slug == "multi-city-emergence":
        comparisons["multi_minus_single_cities"] = round(
            arm_aggregates["multi_city_corridor"]["avg_cities"] - arm_aggregates["single_city_control"]["avg_cities"], 2
        )
        comparisons["multi_minus_single_parcel_occupancy"] = round(
            arm_aggregates["multi_city_corridor"]["avg_parcel_occupancy_rate"]
            - arm_aggregates["single_city_control"]["avg_parcel_occupancy_rate"], 4
        )

    duckdb_path, panel_manifest = _write_parquet_panels_and_duckdb(all_panels, capsule_dir)

    report = {
        "schema": LAB_CAPSULE_SCHEMA,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "capsule_name": capsule_dir.name,
        "study": spec.to_dict(),
        "semantics_version": 29,
        "hash_contract_id": "hash-contract-v16",
        "seeds": n_seeds,
        "base_seed": int(base_seed),
        "ticks": n_ticks,
        "citizens": n_citizens,
        "models": models,
        "runs": run_records,
        "arm_aggregates": arm_aggregates,
        "comparisons": comparisons,
        "panels": panel_manifest,
    }

    report_json_path = capsule_dir / "report.json"
    report_json_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report_md_path = capsule_dir / "report.md"
    report_md_path.write_text(_render_markdown_report(report), encoding="utf-8")

    # Build tamper-evident SHA-256 replication capsule manifest
    artifacts: dict[str, str] = {
        "lab.duckdb": _sha256_file(duckdb_path),
        "report.json": _sha256_file(report_json_path),
        "report.md": _sha256_file(report_md_path),
    }
    for info in panel_manifest.values():
        artifacts[str(info["path"])] = str(info["sha256"])
    for rec in run_records:
        artifacts[str(rec["db_path"])] = str(rec["db_sha256"])

    manifest = {
        "schema": LAB_CAPSULE_SCHEMA,
        "created_at": report["created_at"],
        "study_slug": study_slug,
        "semantics_version": 29,
        "hash_contract_id": "hash-contract-v16",
        "seeds": n_seeds,
        "base_seed": int(base_seed),
        "ticks": n_ticks,
        "citizens": n_citizens,
        "models": models,
        "panels": panel_manifest,
        "runs": [
            {
                "arm": r["arm"],
                "seed": r["seed"],
                "run_id": r["run_id"],
                "db_path": r["db_path"],
                "db_sha256": r["db_sha256"],
                "fork_parent_run_id": r["fork_parent_run_id"],
                "fork_tick": r["fork_tick"],
            }
            for r in run_records
        ],
        "artifacts_sha256": dict(sorted(artifacts.items())),
    }
    manifest_path = capsule_dir / "capsule-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return {
        "capsule_dir": str(capsule_dir),
        "manifest_path": str(manifest_path),
        "report_json_path": str(report_json_path),
        "report_md_path": str(report_md_path),
        "duckdb_path": str(duckdb_path),
        "report": report,
    }


def verify_lab_capsule(capsule_dir: str | Path) -> dict[str, Any]:
    """Independently verify SHA-256 digests, hash-contract-v16, ledger conservation, and Parquet panels."""
    root = Path(capsule_dir).resolve()
    errors: list[str] = []
    manifest_path = root / "capsule-manifest.json"
    if not manifest_path.is_file():
        return {"ok": False, "capsule_dir": str(root), "errors": ["missing capsule-manifest.json"]}
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "capsule_dir": str(root), "errors": [f"invalid manifest json: {exc}"]}

    if manifest.get("schema") != LAB_CAPSULE_SCHEMA:
        errors.append(f"unexpected capsule schema: {manifest.get('schema')}")

    # 1. Verify required inventory + every sealed artifact SHA-256 digest (fail closed on missing/tampered file).
    artifacts = manifest.get("artifacts_sha256")
    if not isinstance(artifacts, dict) or not artifacts:
        errors.append("missing or empty artifacts_sha256 inventory")
        artifacts = {}
    for req_artifact in ("report.json", "report.md", "lab.duckdb"):
        if req_artifact not in artifacts:
            errors.append(f"missing required artifact entry in manifest: {req_artifact}")
    verified_files = 0
    for rel_path, expected_sha in sorted(artifacts.items()):
        target = (root / str(rel_path)).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            errors.append(f"path escape in manifest: {rel_path}")
            continue
        if not target.is_file():
            errors.append(f"missing artifact: {rel_path}")
            continue
        actual_sha = _sha256_file(target)
        if actual_sha != str(expected_sha):
            errors.append(f"sha256 mismatch for {rel_path}: expected {str(expected_sha)[:12]}, got {actual_sha[:12]}")
            continue
        verified_files += 1

    # 2. Verify every archived SQLite database against hash-contract-v16 + ledger conservation.
    runs_manifest = manifest.get("runs")
    if not isinstance(runs_manifest, list) or not runs_manifest:
        errors.append("missing or empty runs inventory")
        runs_manifest = []
    if manifest.get("hash_contract_id") != "hash-contract-v16":
        errors.append(f"unexpected manifest hash_contract_id: {manifest.get('hash_contract_id')}")
    verified_dbs = 0
    for run in runs_manifest:
        rel_db = str((run or {}).get("db_path") or "")
        if not rel_db:
            errors.append("run entry missing db_path")
            continue
        if rel_db not in artifacts:
            errors.append(f"run db_path missing from artifacts_sha256: {rel_db}")
        db_file = (root / rel_db).resolve()
        try:
            db_file.relative_to(root)
        except ValueError:
            errors.append(f"path escape in run db_path: {rel_db}")
            continue
        if not db_file.is_file():
            errors.append(f"missing run database: {rel_db}")
            continue
        try:
            conn = open_read_only_connection(str(db_file), require_closed=True)
            try:
                contract = verify_hash_contract(conn)
                if contract["contract_id"] != "hash-contract-v16":
                    errors.append(f"{rel_db}: contract mismatch ({contract['contract_id']})")
                grand_sum = int(conn.execute("SELECT COALESCE(SUM(balance_cents), 0) FROM accounts").fetchone()[0])
                if grand_sum != 0:
                    errors.append(f"{rel_db}: ledger not conserved (grand_sum={grand_sum})")
                verified_dbs += 1
            finally:
                conn.close()
        except Exception as exc:
            errors.append(f"{rel_db}: sqlite verification error: {exc}")

    # 3. Verify every Apache Parquet panel is readable via DuckDB with matching row count.
    panels_manifest = manifest.get("panels")
    if not isinstance(panels_manifest, dict):
        errors.append("missing panels inventory")
        panels_manifest = {}
    for expected_panel in PANEL_NAMES:
        if expected_panel not in panels_manifest:
            errors.append(f"missing required panel in manifest: {expected_panel}")
    verified_panels = 0
    con = duckdb.connect(":memory:")
    try:
        for panel_name, info in sorted(panels_manifest.items()):
            rel_pq = str((info or {}).get("path") or "")
            if not rel_pq:
                errors.append(f"panel {panel_name}: missing path")
                continue
            if rel_pq not in artifacts:
                errors.append(f"panel {panel_name}: path missing from artifacts_sha256: {rel_pq}")
            pq_file = (root / rel_pq).resolve()
            try:
                pq_file.relative_to(root)
            except ValueError:
                errors.append(f"panel {panel_name}: path escape: {rel_pq}")
                continue
            if not pq_file.is_file():
                errors.append(f"panel {panel_name}: missing parquet file: {rel_pq}")
                continue
            try:
                escaped = str(pq_file).replace("'", "''")
                row = con.execute(f"SELECT COUNT(*) FROM read_parquet('{escaped}')").fetchone()
                row_count = int(row[0]) if row is not None else -1
                if row_count != int(info["rows"]):
                    errors.append(f"panel {panel_name}: row count mismatch ({row_count} != {info['rows']})")
                else:
                    verified_panels += 1
            except Exception as exc:
                errors.append(f"panel {panel_name}: parquet read error: {exc}")
    finally:
        con.close()

    return {
        "ok": len(errors) == 0,
        "capsule_dir": str(root),
        "study_slug": manifest.get("study_slug"),
        "verified_files": verified_files,
        "verified_dbs": verified_dbs,
        "verified_panels": verified_panels,
        "errors": errors,
    }
