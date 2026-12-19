import asyncio
import random
from types import SimpleNamespace

from agents.numeric_grounding import sanitize_model_numeric_narrative
from agents.policies import founder_decision, workforce_recovery_actions
from agents.prompts import NON_GOODS_FIRM_SECTORS
from agents.runtime import (
    AgentRuntime,
    PreparedDecision,
    _decision_numeric_sources,
)
from engine.core import Economy
from engine.semantics import SUPPORTED_ENGINE_SEMANTICS
from engine.store import Store
from llm.gateway import LLMRequest
from tests.conftest import make_agent, make_bank
from world.loop import World


def _base_world_config(
    tmp_path,
    *,
    semantics: int = 20,
    firms_extra: dict | None = None,
    beliefs_extra: dict | None = None,
    supply_recovery: dict | None = None,
) -> dict:
    firms_cfg = {
        "count": 2,
        "listed": 1,
        "target_headcount": 3,
        **(firms_extra or {}),
    }
    cfg: dict = {
        "seed": 42,
        "engine_semantics_version": semantics,
        "population": {"size": 14},
        "banks": {"count": 1},
        "firms": firms_cfg,
        "health": {"hospital": True, "insurer": True},
        "behavior": {"act_every": 1, "run_threshold": 0.35},
        "beliefs": {
            "audit_history": True,
            "enforce_reserved_ranges": True,
            **(beliefs_extra or {}),
        },
        "budget": {
            "cap_usd": 200.0,
            "oracle_reserve_usd": 10.0,
            "conversation_pairs": 0,
        },
        "llm": {
            "default_route": {"provider": "scripted", "model": "scripted"},
            "routes": {},
        },
        "checkpoint_every": 0,
        "checkpoint_dir": str(tmp_path / "checkpoints"),
        "report_dir": str(tmp_path / "reports"),
        "outlets": [
            {"id": 1, "name": "A", "slant": "market"},
            {"id": 2, "name": "B", "slant": "labor"},
        ],
        "central_bank": {"target_inflation": 0.02, "neutral_rate_bps": 500},
    }
    if supply_recovery is not None:
        cfg["supply_recovery"] = supply_recovery
    return cfg


def _init_world(tmp_path, name: str, **kwargs) -> World:
    cfg = _base_world_config(tmp_path, **kwargs)
    store = Store(str(tmp_path / name))
    store.init_run_meta(name, cfg["seed"], cfg)
    world = World(store, cfg)
    world.initialize()
    return world


def _firm_founder(store: Store, sector: str):
    firm = store.query_one(
        "SELECT * FROM firms WHERE lower(sector)=? ORDER BY id LIMIT 1",
        (sector.lower(),),
    )
    assert firm is not None
    founder = store.query_one(
        "SELECT * FROM agents WHERE id=?",
        (int(firm["founder_agent_id"]),),
    )
    assert founder is not None
    return firm, founder


def _section_line(prompt_text: str, prefix: str) -> str:
    for line in prompt_text.splitlines():
        if line.startswith(prefix):
            return line
    raise AssertionError(f"missing section starting with {prefix!r}")


def test_non_goods_sectors_constant():
    assert NON_GOODS_FIRM_SECTORS == frozenset({"health", "insurance"})


def test_service_sector_prompts_hospital_and_insurer_omit_goods_fields_and_guidance(
    tmp_path,
):
    world = _init_world(
        tmp_path,
        "service-prompts-on.db",
        semantics=20,
        firms_extra={"service_sector_prompts": True},
        supply_recovery={
            "enabled": True,
            "activation_tick": 0,
            "wage_floor_cents": 250_000,
        },
    )
    try:
        ctx_builder = world.runtime.ctx
        hospital, dr_osei = _firm_founder(world.store, "health")
        insurer, ines = _firm_founder(world.store, "insurance")
        goods_firm = world.store.query_one(
            "SELECT * FROM firms WHERE lower(sector) NOT IN ('health','insurance') "
            "ORDER BY id LIMIT 1"
        )
        assert goods_firm is not None
        goods_founder = world.store.query_one(
            "SELECT * FROM agents WHERE id=?",
            (int(goods_firm["founder_agent_id"]),),
        )
        assert goods_founder is not None

        # Seed health ledger visits (1 insured visit split across 2 txns + 1 uninsured visit)
        # and an older out-of-window visit at tick 1 that must be excluded at tick 6.
        bank_id = int(world.store.scalar("SELECT id FROM banks ORDER BY id LIMIT 1"))
        patient1, p1_acct = make_agent(world.economy, bank_id, name="Patient One", cash=50_000)
        patient2, p2_acct = make_agent(world.economy, bank_id, name="Patient Two", cash=50_000)
        hosp_acct = int(hospital["account_id"])
        ins_acct = int(insurer["account_id"])
        ledger = getattr(world.economy, "ledger")
        ledger.transfer(
            1, p1_acct, hosp_acct, 5_000,
            kind="medical_cost", memo=f"medical out-of-pocket agent {patient1}",
        )
        ledger.transfer(
            5, ins_acct, hosp_acct, 3_500,
            kind="insurance_claim", memo=f"claim agent {patient1}",
        )
        ledger.transfer(
            5, p1_acct, hosp_acct, 1_500,
            kind="medical_cost", memo=f"medical out-of-pocket agent {patient1}",
        )
        ledger.transfer(
            5, p2_acct, hosp_acct, 5_000,
            kind="medical_cost", memo=f"medical out-of-pocket agent {patient2}",
        )

        # Seed insurance policy + premium receipts + claims paid in [3, 6]
        world.store.insert(
            "insurance_policies",
            agent_id=patient1,
            insurer_firm_id=int(insurer["id"]),
            premium_cents=3_000,
            coverage_bps=7_000,
            start_tick=4,
            next_premium_tick=34,
            premium_interval_ticks=30,
            status="active",
        )
        world.store.insert(
            "insurance_policies",
            agent_id=patient2,
            insurer_firm_id=int(insurer["id"]),
            premium_cents=3_000,
            coverage_bps=7_000,
            start_tick=1,
            next_premium_tick=31,
            premium_interval_ticks=30,
            status="cancelled",
            end_tick=2,
        )
        ledger.transfer(
            4, p1_acct, ins_acct, 3_000,
            kind="insurance_premium", memo=f"premium agent {patient1}",
        )
        ledger.transfer(
            1, p2_acct, ins_acct, 3_000,
            kind="insurance_premium", memo=f"premium agent {patient2}",
        )

        tick = 6
        hosp_ctx = ctx_builder.build(dr_osei, tick)
        hosp_firm_view = hosp_ctx["my_firm"]
        assert hosp_firm_view["service_firm"] is True
        assert "inventory" not in hosp_firm_view
        assert "unit_cost" not in hosp_firm_view
        assert "recent_sales" not in hosp_firm_view
        assert "recovery" not in hosp_firm_view
        # Two txns for patient1 on tick 5 count as 1 visit + patient2 on tick 5 = 2 visits
        assert hosp_firm_view["recent_medical_visits"] == 2
        assert hosp_firm_view["recent_revenue"] == 10_000

        _, hosp_user = ctx_builder.render_prompt(hosp_ctx)
        hosp_firm_line = _section_line(hosp_user, "[YOUR FIRM")
        hosp_task_line = _section_line(hosp_user, "[TASK]")
        for forbidden in ("inventory", "unit_cost", "recent_sales"):
            assert forbidden not in hosp_firm_line
        for forbidden in ("unit cost", "inventory", "recent sales", "liquidating inventory"):
            assert forbidden not in hosp_task_line.lower()
        assert "recent_medical_visits" in hosp_task_line
        assert "recent_revenue" in hosp_task_line
        assert "set_price" in hosp_task_line

        ins_ctx = ctx_builder.build(ines, tick)
        ins_firm_view = ins_ctx["my_firm"]
        assert ins_firm_view["service_firm"] is True
        assert "inventory" not in ins_firm_view
        assert "unit_cost" not in ins_firm_view
        assert "recent_sales" not in ins_firm_view
        assert "recovery" not in ins_firm_view
        assert ins_firm_view["active_policies"] == 1
        assert ins_firm_view["recent_premium_receipts"] == 3_000
        assert ins_firm_view["recent_claims_paid"] == 3_500

        _, ins_user = ctx_builder.render_prompt(ins_ctx)
        ins_firm_line = _section_line(ins_user, "[YOUR FIRM")
        ins_task_line = _section_line(ins_user, "[TASK]")
        for forbidden in ("inventory", "unit_cost", "recent_sales"):
            assert forbidden not in ins_firm_line
        for forbidden in ("unit cost", "inventory", "recent sales", "liquidating inventory"):
            assert forbidden not in ins_task_line.lower()
        assert "active_policies" in ins_task_line
        assert "recent_premium_receipts" in ins_task_line
        assert "recent_claims_paid" in ins_task_line
        assert "set_price" in ins_task_line

        # Communication goal-driven action uses service-sector wording
        comm_tick = int(insurer["founder_agent_id"])  # tick % 7 == agent_id % 7
        comm_action = ctx_builder._goal_driven_communication_action(
            ins_ctx, ines, comm_tick, [{"agent_id": int(dr_osei["id"])}],
        )
        assert comm_action is not None
        assert "operations, staffing, and service capacity" in comm_action["body"]
        assert "inventory, staffing, and growth" not in comm_action["body"]

        # Goods / manufacturing firm retains full goods fields and recovery view
        goods_ctx = ctx_builder.build(goods_founder, tick)
        goods_view = goods_ctx["my_firm"]
        assert "service_firm" not in goods_view
        assert "inventory" in goods_view
        assert "unit_cost" in goods_view
        assert "recent_sales" in goods_view
        assert goods_view["recovery"]["active"] is True
        _, goods_user = ctx_builder.render_prompt(goods_ctx)
        goods_task_line = _section_line(goods_user, "[TASK]")
        assert "unit cost, inventory, recent sales" in goods_task_line
        assert "liquidating inventory" in goods_task_line
        goods_comm_tick = int(goods_firm["founder_agent_id"])
        goods_comm = ctx_builder._goal_driven_communication_action(
            goods_ctx, goods_founder, goods_comm_tick, [{"agent_id": int(dr_osei["id"])}],
        )
        assert goods_comm is not None
        assert "inventory, staffing, and growth" in goods_comm["body"]
    finally:
        world.close()


def test_service_sector_prompts_gate_semantics28_and_legacy_parity(tmp_path):
    world = _init_world(
        tmp_path,
        "service-prompts-legacy.db",
        semantics=20,
        firms_extra=None,
    )
    try:
        ctx_builder = world.runtime.ctx
        hospital, dr_osei = _firm_founder(world.store, "health")
        insurer, ines = _firm_founder(world.store, "insurance")

        # Semantics 20 without opt-in preserves legacy goods fields & wording
        legacy_hosp_ctx = ctx_builder.build(dr_osei, 2)
        legacy_view = legacy_hosp_ctx["my_firm"]
        assert "service_firm" not in legacy_view
        assert "inventory" in legacy_view
        assert "unit_cost" in legacy_view
        assert "recent_sales" in legacy_view
        _, legacy_user = ctx_builder.render_prompt(legacy_hosp_ctx)
        assert "unit cost, inventory, recent sales" in _section_line(legacy_user, "[TASK]")
        legacy_comm = ctx_builder._goal_driven_communication_action(
            legacy_hosp_ctx, dr_osei, int(dr_osei["id"]), [{"agent_id": int(ines["id"])}],
        )
        assert legacy_comm is not None
        assert "inventory, staffing, and growth" in legacy_comm["body"]

        # Semantics >= 28 activates service-sector prompts without explicit config flag
        ctx_builder.engine_semantics_version = 28
        v28_hosp_ctx = ctx_builder.build(dr_osei, 2)
        v28_view = v28_hosp_ctx["my_firm"]
        assert v28_view["service_firm"] is True
        assert "inventory" not in v28_view
        assert "unit_cost" not in v28_view
        assert "recent_sales" not in v28_view
        _, v28_user = ctx_builder.render_prompt(v28_hosp_ctx)
        v28_task = _section_line(v28_user, "[TASK]")
        assert "unit cost" not in v28_task.lower()
        assert "inventory" not in v28_task.lower()
        assert "recent sales" not in v28_task.lower()
        assert "recent_medical_visits" in v28_task
        v28_comm = ctx_builder._goal_driven_communication_action(
            v28_hosp_ctx, dr_osei, int(dr_osei["id"]), [{"agent_id": int(ines["id"])}],
        )
        assert v28_comm is not None
        assert "operations, staffing, and service capacity" in v28_comm["body"]
        assert hospital["sector"] == "health"
        assert insurer["sector"] == "insurance"
    finally:
        world.close()


def test_decision_numeric_sources_gates_civic_attention_keys():
    context = {
        "state": {"checking_balance": 10_000},
        "metrics": {"cpi": 1.0},
        "banks": [{"id": 1}],
        "prices": [{"firm_id": 2, "price": 500}],
        "jobs": [{"job_id": 3, "wage": 250_000}],
        "my_firm": {"firm_id": 5},
        "estate_securities": [],
        "estate_property_market": [],
        "estate_unlisted_market": [],
        "attention": {
            "mentions": [
                {
                    "title": "Business permit appointment",
                    "summary": "Attend Northstar Federation Permit Office on tick 3.",
                    "action": {"type": "attend_civic_appointment", "appointment_id": 3},
                }
            ],
            "needs_action": [],
            "activity": [],
        },
        "civic_required_action": {"type": "attend_civic_appointment", "appointment_id": 4},
        "memories": ["Historical fact 999"],
        "news": [{"headline": "News 888"}],
    }

    legacy = _decision_numeric_sources(context)
    assert set(legacy.keys()) == {
        "state",
        "metrics",
        "banks",
        "prices",
        "jobs",
        "my_firm",
        "estate_securities",
        "estate_property_market",
        "estate_unlisted_market",
    }
    assert "attention" not in legacy
    assert "civic_required_action" not in legacy

    grounded = _decision_numeric_sources(context, include_civic_attention=True)
    assert "attention" in grounded
    assert "civic_required_action" in grounded
    assert "memories" not in grounded
    assert "news" not in grounded


def test_sanitize_model_numeric_narrative_allows_grounded_permit_appointment_ticks():
    # Modeled directly on calls 40/75/78/81 from data/runs/a09fa18fda.db
    context = {
        "state": {"checking_balance": 50_000, "bank_id": 1, "debt": 0, "net_worth": 50_000},
        "prices": [{"firm_id": 2, "product": "goods", "price": 500, "inventory": 10}],
        "attention": {
            "mentions": [
                {
                    "source_event_id": 368,
                    "event_kind": "civic_appointment_scheduled",
                    "subject_type": "service_appointment",
                    "subject_id": 3,
                    "title": "Business permit appointment",
                    "summary": "Attend Northstar Federation Permit Office on tick 3.",
                    "action": {"type": "attend_civic_appointment", "appointment_id": 3},
                    "occurred_tick": 2,
                }
            ],
            "needs_action": [],
            "activity": [],
        },
        "civic_required_action": {"type": "attend_civic_appointment", "appointment_id": 7},
    }
    reasoning = (
        "I'll pick up a retail good today and keep my savings untouched while I'm out of work. "
        "My permit appointment is on tick 3, so I'll keep that day clear."
    )
    fallback = "I used the current structured engine facts to choose this action."

    assert sanitize_model_numeric_narrative(
        reasoning,
        grounding_enabled=True,
        fallback=fallback,
        sources=_decision_numeric_sources(context, include_civic_attention=True),
    ) == reasoning

    assert sanitize_model_numeric_narrative(
        "I must attend appointment 7 now.",
        grounding_enabled=True,
        fallback=fallback,
        sources=_decision_numeric_sources(context, include_civic_attention=True),
    ) == "I must attend appointment 7 now."

    # Default legacy sources omit attention & civic_required_action -> redacted
    assert sanitize_model_numeric_narrative(
        reasoning,
        grounding_enabled=True,
        fallback=fallback,
        sources=_decision_numeric_sources(context),
    ) == fallback

    # Ungrounded numbers still get redacted even when civic attention is included
    assert sanitize_model_numeric_narrative(
        "My permit appointment is on tick 99.",
        grounding_enabled=True,
        fallback=fallback,
        sources=_decision_numeric_sources(context, include_civic_attention=True),
    ) == fallback


class _StubGateway:
    max_in_flight = 1

    def __init__(self, reasoning: str):
        self.reasoning = reasoning
        self.scripted = SimpleNamespace(register=lambda *args, **kwargs: None)

    async def complete(self, request):
        return SimpleNamespace(
            ok=True,
            call_id=1,
            parsed={
                "reasoning": self.reasoning,
                "actions": [{"type": "do_nothing"}],
                "belief_updates": [],
            },
        )


def _run_complete_prepared_decision(
    tmp_path,
    db_name: str,
    *,
    semantics: int,
    beliefs_cfg: dict,
    reasoning: str,
    override_runtime_semantics: int | None = None,
) -> dict:
    cfg = {
        "seed": 7,
        "engine_semantics_version": semantics,
        "beliefs": {"model_grounding_from_tick": 0, **beliefs_cfg},
        "llm": {
            "default_route": {"provider": "scripted", "model": "scripted"},
            "routes": {},
        },
        "central_bank": {"max_step_bps": 50, "min_rate_bps": 0, "max_rate_bps": 2000},
    }
    store = Store(str(tmp_path / db_name))
    store.init_run_meta(db_name, 7, cfg)
    try:
        economy = Economy(store, cfg, random.Random(1), random.Random(2))
        economy.ensure_system_accounts()
        bank_id = make_bank(economy)
        agent_id, _ = make_agent(economy, bank_id, name="Applicant", cash=50_000)
        if override_runtime_semantics is not None:
            economy.engine_semantics_version = override_runtime_semantics
        runtime = AgentRuntime(economy, _StubGateway(reasoning), cfg)  # type: ignore[arg-type]
        context = {
            "tick": 2,
            "purpose": "decision",
            "state": {"checking_balance": 50_000, "bank_id": bank_id},
            "attention": {
                "mentions": [
                    {
                        "title": "Business permit appointment",
                        "summary": "Attend Northstar Federation Permit Office on tick 3.",
                        "action": {"type": "attend_civic_appointment", "appointment_id": 3},
                    }
                ],
                "needs_action": [],
                "activity": [],
            },
        }
        prepared = PreparedDecision(
            agent_id=agent_id,
            purpose="decision",
            context=context,
            request=LLMRequest(
                role="citizen",
                purpose="decision",
                system="sys",
                user="usr",
                context=context,
                agent_id=agent_id,
                tick=2,
                max_tokens=200,
            ),
            scripted_envelope=None,
            attention_context_key="",
            attention_source_event_ids=[],
            typed_menu=None,
        )
        return asyncio.run(runtime._complete_prepared_decision(prepared)) or {}
    finally:
        store.close()


def test_runtime_complete_prepared_decision_civic_grounding_gate(tmp_path):
    valid_reasoning = "My permit appointment is on tick 3, so I will prepare."
    ungrounded_reasoning = "My permit appointment is on tick 99, so I will wait."

    # 1. Opt-in config flag under Semantics 20: grounded
    opted_in = _run_complete_prepared_decision(
        tmp_path,
        "runtime-optin.db",
        semantics=20,
        beliefs_cfg={"ground_civic_attention_numbers": True},
        reasoning=valid_reasoning,
    )
    assert opted_in["numeric_claims_redacted"] is False
    assert opted_in["reasoning"] == valid_reasoning

    # 2. Semantics >= 28 without explicit flag: grounded
    v28_sem = 28 if 28 in SUPPORTED_ENGINE_SEMANTICS else 20
    v28 = _run_complete_prepared_decision(
        tmp_path,
        "runtime-v28.db",
        semantics=v28_sem,
        beliefs_cfg={},
        reasoning=valid_reasoning,
        override_runtime_semantics=28,
    )
    assert v28["numeric_claims_redacted"] is False
    assert v28["reasoning"] == valid_reasoning

    # 3. Semantics 20 without opt-in: legacy parity redacts tick 3
    legacy = _run_complete_prepared_decision(
        tmp_path,
        "runtime-legacy.db",
        semantics=20,
        beliefs_cfg={},
        reasoning=valid_reasoning,
    )
    assert legacy["numeric_claims_redacted"] is True
    assert legacy["reasoning"] != valid_reasoning

    # 4. Ungrounded number still redacted even with opt-in
    ungrounded = _run_complete_prepared_decision(
        tmp_path,
        "runtime-ungrounded.db",
        semantics=20,
        beliefs_cfg={"ground_civic_attention_numbers": True},
        reasoning=ungrounded_reasoning,
    )
    assert ungrounded["numeric_claims_redacted"] is True
    assert ungrounded["reasoning"] != ungrounded_reasoning


def test_configurable_firm_default_wage_and_multiplier_preserve_legacy_omission(
    tmp_path,
):
    # Omitted keys: context omits firm_default_wage_cents / firm_wage_price_multiplier
    legacy_world = _init_world(tmp_path, "wage-legacy.db", semantics=20)
    try:
        goods_firm = legacy_world.store.query_one(
            "SELECT * FROM firms WHERE lower(sector) NOT IN ('health','insurance') "
            "ORDER BY id LIMIT 1"
        )
        assert goods_firm is not None
        founder = legacy_world.store.query_one(
            "SELECT * FROM agents WHERE id=?",
            (int(goods_firm["founder_agent_id"]),),
        )
        assert founder is not None
        legacy_ctx = legacy_world.runtime.ctx.build(founder, 1)
        assert "firm_default_wage_cents" not in legacy_ctx
        assert "firm_wage_price_multiplier" not in legacy_ctx
    finally:
        legacy_world.close()

    # Present keys: context exposes them and policies honor them
    tuned_world = _init_world(
        tmp_path,
        "wage-tuned.db",
        semantics=20,
        firms_extra={
            "default_wage_cents": 80_000,
            "wage_price_multiplier": 100,
        },
    )
    try:
        goods_firm = tuned_world.store.query_one(
            "SELECT * FROM firms WHERE lower(sector) NOT IN ('health','insurance') "
            "ORDER BY id LIMIT 1"
        )
        assert goods_firm is not None
        founder = tuned_world.store.query_one(
            "SELECT * FROM agents WHERE id=?",
            (int(goods_firm["founder_agent_id"]),),
        )
        assert founder is not None
        tuned_ctx = tuned_world.runtime.ctx.build(founder, 1)
        assert tuned_ctx["firm_default_wage_cents"] == 80_000
        assert tuned_ctx["firm_wage_price_multiplier"] == 100
    finally:
        tuned_world.close()

    # Policy functions honor configured values and fall back to 250_000 / 400 when omitted
    base_firm = {
        "firm_id": 1,
        "cash": 5_000_000,
        "payroll": 0,
        "price": 500,
        "unit_cost": 180,
        "inventory": 10,
        "recent_sales": 5,
        "employees": 0,
        "target_headcount": 3,
        "open_jobs": 0,
    }
    default_rec = workforce_recovery_actions({
        "my_firm": base_firm,
        "workforce_recovery_enabled": True,
        "workforce_recovery_operational_enabled": True,
    })
    assert default_rec[0]["wage"] == 250_000

    tuned_rec = workforce_recovery_actions({
        "my_firm": base_firm,
        "workforce_recovery_enabled": True,
        "workforce_recovery_operational_enabled": True,
        "firm_default_wage_cents": 80_000,
        "firm_wage_price_multiplier": 100,
    })
    assert tuned_rec[0]["wage"] == 80_000

    tuned_fd = founder_decision({
        "my_firm": base_firm,
        "workforce_recovery_enabled": True,
        "firm_default_wage_cents": 80_000,
        "firm_wage_price_multiplier": 100,
    })
    post_actions = [a for a in tuned_fd["actions"] if a["type"] == "post_job"]
    assert post_actions and post_actions[0]["wage"] == 80_000

