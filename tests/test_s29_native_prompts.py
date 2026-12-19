# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Tests verifying Semantics 29 Living Civilization native LLM prompt surfaces and S28 isolation."""
from __future__ import annotations

import asyncio
from pathlib import Path

from agents.prompt_slices import LIVING_CIVILIZATION_ACTIONS_SUFFIX
from agents.prompts import ContextBuilder
from arena.civilization_cli import build_founding_town_config
from run_config import load_config
from world.bootstrap import open_run
from world.replay_verify import verify_replay

EXPECTED_S29_ACTIONS = (
    "set_life_plan",
    "construct_building",
    "found_university",
    "fund_scholarship",
    "charter_city",
    "build_corridor",
    "conduct_trial",
    "publish_article",
    "run_for_office",
    "make_campaign_promise",
)


def test_s29_native_prompts_expose_all_living_civilization_actions_and_context(tmp_path: Path, caplog):
    cfg = build_founding_town_config(models="scripted", model_mode="cohort", citizens=32, seed=8201)
    cfg["checkpoint_every"] = 0
    cfg["external_gateway"]["public_join"]["passport_db_path"] = str(tmp_path / "passports.db")
    store, world, _ = open_run(cfg, None, None, data_dir=tmp_path)
    try:
        asyncio.run(world.step())
        assert "agent.decision.failed" not in caplog.text
        citizen = store.query_one(
            "SELECT * FROM agents WHERE kind='citizen' AND alive=1 ORDER BY id LIMIT 1"
        )
        assert citizen is not None
        cb = world.runtime.ctx
        ctx = cb.build(citizen, tick=1)

        assert "living_civilization" in ctx
        lc = ctx["living_civilization"]
        assert set(lc["universities"]["majors"]) == {
            "medicine", "law", "engineering", "finance", "journalism", "governance",
        }
        assert len(lc["cities"]["regions"]) >= 1
        assert lc["cities"]["charter_cost_cents"] > 0
        assert lc["cities"]["corridor_cost_cents"] > 0
        assert len(lc["press"]["recent_source_events"]) >= 1
        assert len(lc["urban"]["templates"]) == 8

        system_prompt, user_prompt = cb.render_prompt(ctx)
        assert LIVING_CIVILIZATION_ACTIONS_SUFFIX.strip() in system_prompt
        for action_name in EXPECTED_S29_ACTIONS:
            assert action_name in system_prompt, f"missing {action_name} from S29 system prompt"
        for tpl in ("hospital", "university", "courthouse", "media_house", "transit_hub"):
            assert tpl in system_prompt
        assert "[LIVING CIVILIZATION - LIFE PLAN, UNIVERSITIES, CITIES, COURTS, PRESS & OFFICE]" in user_prompt
    finally:
        world.close()


def test_s28_native_prompts_remain_completely_unchanged(tmp_path: Path):
    cfg = load_config("runs/base.yaml")
    cfg["engine_semantics_version"] = 28
    cfg["checkpoint_every"] = 0
    store, world, _ = open_run(cfg, None, None, data_dir=tmp_path)
    try:
        citizen = store.query_one(
            "SELECT * FROM agents WHERE kind='citizen' AND alive=1 ORDER BY id LIMIT 1"
        )
        assert citizen is not None
        cb = world.runtime.ctx
        ctx = cb.build(citizen, tick=0)

        assert "living_civilization" not in ctx
        system_prompt, user_prompt = cb.render_prompt(ctx)
        assert "Semantics 29 Living Civilization actions" not in system_prompt
        assert "set_life_plan" not in system_prompt
        assert "charter_city" not in system_prompt
        assert "[LIVING CIVILIZATION" not in user_prompt
    finally:
        world.close()


def test_s29_native_prompt_context_preserves_exact_offline_replay(tmp_path: Path):
    src_dir = tmp_path / "src"
    rep_dir = tmp_path / "rep"
    src_dir.mkdir()
    rep_dir.mkdir()
    cfg = build_founding_town_config(models="scripted", model_mode="cohort", citizens=32, seed=8202)
    cfg["checkpoint_every"] = 0
    cfg["external_gateway"]["public_join"]["passport_db_path"] = str(tmp_path / "passports.db")
    _, src_world, run_id = open_run(cfg, None, None, data_dir=src_dir)
    src_db = src_dir / f"{run_id}.db"
    try:
        for _ in range(2):
            asyncio.run(src_world.step())
    finally:
        src_world.close()

    _, rep_world, rep_run_id = open_run(
        cfg, None, run_id, data_dir=rep_dir, replay_source_dir=src_dir
    )
    rep_db = rep_dir / f"{rep_run_id}.db"
    try:
        for _ in range(2):
            asyncio.run(rep_world.step())
    finally:
        rep_world.close()

    proof = verify_replay(src_db, rep_db)
    assert proof["exact"], proof["differences"]
