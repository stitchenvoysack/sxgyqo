# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""CLI subcommands for `manyworld lab` (`list`, `run`, `verify`) (MW-57)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


def _import_lab_module():
    try:
        from research import living_civ_lab
    except ImportError as exc:
        print(
            f"Research lab dependencies are missing ({exc}). "
            "Install optional research extras with: pip install -e '.[research]'",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc
    return living_civ_lab


def _cmd_lab_list(args: argparse.Namespace) -> int:
    lab = _import_lab_module()
    studies = lab.list_studies()
    if args.json:
        print(json.dumps([s.to_dict() for s in studies], indent=2, sort_keys=True))
        return 0
    for s in studies:
        print(f"{s.slug:28s}  arms={','.join(s.arms)}  ({s.default_seeds} seeds x {s.default_ticks} ticks)")
        print(f"  {s.title}: {s.research_question}")
    return 0


def _cmd_lab_run(args: argparse.Namespace) -> int:
    lab = _import_lab_module()
    output = Path(args.output) if args.output else Path.cwd() / f"lab_{args.study}.world-lab"
    res = lab.run_lab_study(
        args.study,
        seeds=args.seeds,
        base_seed=args.base_seed,
        ticks=args.ticks,
        citizens=args.citizens,
        models=args.models,
        output_dir=output,
        overwrite=bool(args.overwrite),
    )
    if args.json:
        print(json.dumps(res, indent=2, sort_keys=True))
        return 0
    report = res["report"]
    print(f"[manyworld lab] Completed study: {report['study']['title']} ({args.study})")
    print(f"  Capsule: {res['capsule_dir']}")
    print(f"  Report:  {res['report_md_path']}")
    print(f"  DuckDB:  {res['duckdb_path']}")
    for arm, agg in report["arm_aggregates"].items():
        print(
            f"  - {arm:24s}: avg_nw=${agg['avg_mean_net_worth_cents']/100:,.2f} "
            f"gini={agg['avg_gini_net_worth']:.4f} cities={agg['avg_cities']:.1f} "
            f"gamma={agg['avg_coupling_gamma']:.4f} ledger_ok={agg['all_ledger_conserved']}"
        )
    return 0


def _cmd_lab_verify(args: argparse.Namespace) -> int:
    lab = _import_lab_module()
    ver = lab.verify_lab_capsule(args.capsule)
    if args.json:
        print(json.dumps(ver, indent=2, sort_keys=True))
    else:
        status = "VERIFIED" if ver["ok"] else "FAILED"
        print(
            f"[manyworld lab verify] {status} | study={ver.get('study_slug')} "
            f"| files={ver.get('verified_files', 0)} dbs={ver.get('verified_dbs', 0)} "
            f"panels={ver.get('verified_panels', 0)}"
        )
        for err in ver.get("errors") or []:
            print(f"  ERROR: {err}", file=sys.stderr)
    return 0 if ver["ok"] else 1


def register_lab_commands(subparsers: argparse._SubParsersAction) -> None:
    lab_parser = subparsers.add_parser(
        "lab",
        help="Push-button Computational Social Science Lab (paired studies, Parquet/DuckDB, replication capsules)",
    )
    lab_sub = lab_parser.add_subparsers(dest="lab_command", required=True)

    list_p = lab_sub.add_parser("list", help="List built-in computational social science studies")
    list_p.add_argument("--json", action="store_true", help="Emit JSON output")
    list_p.set_defaults(func=_cmd_lab_list)

    run_p = lab_sub.add_parser("run", help="Run a paired-seed or multiverse study and seal a replication capsule")
    run_p.add_argument("study", help="Study slug (e.g. cognitive-stratification, healthcare-pandemic-fork, multi-city-emergence)")
    run_p.add_argument("--seeds", type=int, default=None, help="Number of paired seeds to run")
    run_p.add_argument("--base-seed", type=int, default=7001, help="Base deterministic PRNG seed")
    run_p.add_argument("--ticks", type=int, default=None, help="Simulation ticks per arm")
    run_p.add_argument("--citizens", type=int, default=65, help="Founding town citizen count")
    run_p.add_argument("--models", choices=("scripted", "local", "mixed"), default="scripted", help="Model tier preset")
    run_p.add_argument("--output", default=None, help="Capsule output directory")
    run_p.add_argument("--overwrite", action="store_true", help="Overwrite existing output directory")
    run_p.add_argument("--json", action="store_true", help="Emit JSON output")
    run_p.set_defaults(func=_cmd_lab_run)

    ver_p = lab_sub.add_parser("verify", help="Verify SHA-256 checksums, hash-contract-v16, ledger, and Parquet panels of a lab capsule")
    ver_p.add_argument("capsule", help="Path to a .world-lab capsule directory")
    ver_p.add_argument("--json", action="store_true", help="Emit JSON output")
    ver_p.set_defaults(func=_cmd_lab_verify)
