"""Event-Driven Level-of-Detail (LOD) Minds & persistent citizen LifePlans (Semantics 29+).

Separates strategic LLM cognition (triggered on salient life events and periodic
reviews) from habitual daily execution (<1ms deterministic compilation of the
agent's own authored LifePlan). Also powers offline Autopilot fallback for
external agents when their owner's harness disconnects.
"""
from __future__ import annotations

import json
from typing import Any

from engine.semantics import LIVING_CIVILIZATION_SEMANTICS_VERSION, is_external_research_semantics


VALID_CAREER_GOALS = frozenset({
    "steady_work",
    "entrepreneur",
    "finance",
    "medicine",
    "law",
    "journalism",
    "governance",
    "retired",
})
VALID_CIVIC_PRIORITIES = frozenset({
    "balanced",
    "health",
    "education",
    "growth",
    "justice",
    "civic",
})
VALID_MAJORS = frozenset({
    "medicine",
    "law",
    "engineering",
    "finance",
    "journalism",
    "governance",
})


class LifePlanService:
    """Persist citizen LifePlans and deterministically compile routine daily habits."""

    def __init__(self, economy: Any):
        self.e = economy
        self.store = economy.store

    def enabled(self) -> bool:
        return int(self.e.engine_semantics_version) >= LIVING_CIVILIZATION_SEMANTICS_VERSION

    def get(self, agent_id: int) -> dict[str, Any] | None:
        row = self.store.query_one(
            "SELECT * FROM agent_life_plans WHERE agent_id=?", (int(agent_id),)
        )
        if row is None:
            return None
        doc = dict(row)
        doc["autopilot_enabled"] = bool(doc["autopilot_enabled"])
        try:
            doc["plan"] = json.loads(str(doc.get("plan_json") or "{}"))
        except (TypeError, ValueError):
            doc["plan"] = {}
        return doc

    def upsert(self, tick: int, agent_id: int, data: dict[str, Any], *, phase: str = "EXECUTION") -> dict[str, Any]:
        if not self.enabled():
            return {"ok": False, "reason": "set_life_plan requires Semantics 29"}
        agent = self.store.query_one("SELECT id, alive, kind FROM agents WHERE id=?", (int(agent_id),))
        if not agent or not agent["alive"]:
            return {"ok": False, "reason": "living agent required"}
        career_goal = str(data.get("career_goal", "steady_work")).strip().lower()
        if career_goal not in VALID_CAREER_GOALS:
            return {"ok": False, "reason": f"invalid career_goal: {career_goal}"}
        civic_priority = str(data.get("civic_priority", "balanced")).strip().lower()
        if civic_priority not in VALID_CIVIC_PRIORITIES:
            return {"ok": False, "reason": f"invalid civic_priority: {civic_priority}"}
        raw_major = data.get("education_target_major")
        major = str(raw_major).strip().lower() if raw_major else None
        if major is not None and major not in VALID_MAJORS:
            return {"ok": False, "reason": f"invalid education_target_major: {major}"}
        savings_target_bps = max(0, min(10_000, int(data.get("savings_target_bps", 3000))))
        risk = max(0.0, min(1.0, float(data.get("invest_risk_tolerance", 0.35))))
        shopping_budget = max(0, min(100_000_000, int(data.get("shopping_budget_cents", 1500))))
        autopilot = 1 if bool(data.get("autopilot_enabled", True)) else 0
        review_interval = max(1, min(365, int(data.get("review_interval_ticks", 14))))
        notes = str(data.get("notes", "")).strip()[:500]
        plan_json = json.dumps({"notes": notes}, sort_keys=True, separators=(",", ":"))
        self.store.execute(
            "INSERT INTO agent_life_plans("
            "agent_id, updated_tick, career_goal, savings_target_bps, invest_risk_tolerance, "
            "education_target_major, civic_priority, shopping_budget_cents, autopilot_enabled, "
            "review_interval_ticks, plan_json"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(agent_id) DO UPDATE SET "
            "updated_tick=excluded.updated_tick, career_goal=excluded.career_goal, "
            "savings_target_bps=excluded.savings_target_bps, "
            "invest_risk_tolerance=excluded.invest_risk_tolerance, "
            "education_target_major=excluded.education_target_major, "
            "civic_priority=excluded.civic_priority, "
            "shopping_budget_cents=excluded.shopping_budget_cents, "
            "autopilot_enabled=excluded.autopilot_enabled, "
            "review_interval_ticks=excluded.review_interval_ticks, "
            "plan_json=excluded.plan_json",
            (
                int(agent_id), int(tick), career_goal, savings_target_bps, risk,
                major, civic_priority, shopping_budget, autopilot, review_interval, plan_json,
            ),
        )
        self.store.log_event(
            tick,
            "life_plan_updated",
            {
                "agent_id": int(agent_id),
                "career_goal": career_goal,
                "savings_target_bps": savings_target_bps,
                "invest_risk_tolerance": risk,
                "education_target_major": major,
                "civic_priority": civic_priority,
                "shopping_budget_cents": shopping_budget,
                "autopilot_enabled": bool(autopilot),
                "review_interval_ticks": review_interval,
                "notes": notes,
            },
            phase=phase,
            subject_type="agent",
            subject_id=int(agent_id),
            importance=0.9,
        )
        return {
            "ok": True,
            "life_plan": self.get(agent_id),
        }

    def ensure_baseline_reviewed(self, tick: int, agent: Any, *, review_interval_ticks: int = 14) -> None:
        """Persist or refresh a deterministic baseline LifePlan after a strategic review wake."""
        if not self.enabled():
            return
        agent_id = int(agent["id"])
        existing = self.get(agent_id)
        if existing is not None:
            self.store.execute(
                "UPDATE agent_life_plans SET updated_tick=? WHERE agent_id=?",
                (int(tick), agent_id),
            )
            return
        occ = str(agent["occupation"] or "").lower()
        career_goal = (
            "medicine" if "doctor" in occ or "nurse" in occ or "health" in occ else
            "law" if "lawyer" in occ or "judge" in occ else
            "journalism" if "journalist" in occ or "reporter" in occ or "editor" in occ else
            "finance" if "banker" in occ or "analyst" in occ or "trader" in occ else
            "entrepreneur" if "founder" in occ or "entrepreneur" in occ else
            "retired" if bool(agent["retired"]) else
            "steady_work"
        )
        major = (
            career_goal if career_goal in VALID_MAJORS else
            "engineering" if "engineer" in occ or "tech" in occ else None
        )
        risk = max(0.0, min(1.0, float(agent["risk_tolerance"] or 0.35)))
        interval = max(1, min(365, int(review_interval_ticks)))
        self.store.execute(
            "INSERT OR IGNORE INTO agent_life_plans("
            "agent_id, updated_tick, career_goal, savings_target_bps, invest_risk_tolerance, "
            "education_target_major, civic_priority, shopping_budget_cents, autopilot_enabled, "
            "review_interval_ticks, plan_json"
            ") VALUES(?,?,?,?,?,?,?,?,1,?,?)",
            (
                agent_id, int(tick), career_goal, 3000, risk,
                major, "balanced", 1500, interval, '{"notes":"baseline_strategic_review"}',
            ),
        )

    def is_salient_wake(
        self,
        agent: Any,
        tick: int,
        *,
        event_triggered_ids: set[int] | None = None,
        unpriced_holder_ids: set[int] | None = None,
    ) -> tuple[bool, str]:
        """Decide whether a citizen needs full strategic LLM cognition vs fast habit execution."""
        agent_id = int(agent["id"])
        plan = self.get(agent_id)
        if plan is None:
            return True, "initial_life_plan"
        if str(agent["health"] or "healthy") in {"sick", "critical"}:
            return True, "health_shock"
        if event_triggered_ids and agent_id in event_triggered_ids:
            return True, "salient_observation"
        if unpriced_holder_ids and agent_id in unpriced_holder_ids:
            return True, "unpriced_listing"
        # Active open legal matter involving this citizen warrants full reasoning.
        open_matter = self.store.query_one(
            "SELECT 1 FROM legal_matters WHERE status IN ('filed','pleading','hearing','settlement_offered') "
            "AND ((claimant_type='agent' AND claimant_id=?) OR (respondent_type='agent' AND respondent_id=?)) LIMIT 1",
            (agent_id, agent_id),
        )
        if open_matter is not None:
            return True, "active_court_matter"
        if is_external_research_semantics(self.e.engine_semantics_version):
            from engine.reflexes import ReflexService
            svc = getattr(self.e, "reflexes", None) or ReflexService(self.e)
            fired = svc.evaluate_for_agent(agent_id, int(tick), emit_kind_filter="escalate_wake", phase="MORNING")
            if fired:
                return True, f"reflex:{fired[0]['rule_name']}"
        interval = max(1, int(plan.get("review_interval_ticks", 14)))
        last_update = int(plan.get("updated_tick", 0))
        if int(tick) - last_update >= interval:
            return True, "periodic_strategic_review"
        return False, "routine_habit"

    def compile_habit_actions(
        self,
        agent_id: int,
        tick: int,
        *,
        max_actions: int = 2,
    ) -> list[dict[str, Any]]:
        """Compile up to `max_actions` deterministic, ledger-safe actions from an agent's LifePlan."""
        agent = self.store.query_one("SELECT * FROM agents WHERE id=?", (int(agent_id),))
        if not agent or not agent["alive"]:
            return [{"type": "do_nothing"}]
        plan = self.get(agent_id)
        if plan is None:
            plan = {
                "career_goal": "steady_work",
                "savings_target_bps": 3000,
                "invest_risk_tolerance": 0.35,
                "education_target_major": None,
                "civic_priority": "balanced",
                "shopping_budget_cents": 1500,
                "autopilot_enabled": True,
            }
        checking_id = agent["checking_account_id"]
        if checking_id is None:
            return [{"type": "do_nothing"}]
        cash = int(self.e.ledger.balance(int(checking_id)))
        currency = str(
            self.store.scalar("SELECT currency_code FROM accounts WHERE id=?", (int(checking_id),), default="USD")
            or "USD"
        )
        region_id = agent["region_id"]
        actions: list[dict[str, Any]] = []
        if is_external_research_semantics(self.e.engine_semantics_version):
            from engine.reflexes import ReflexService
            svc = getattr(self.e, "reflexes", None) or ReflexService(self.e)
            fired = svc.evaluate_for_agent(int(agent_id), int(tick), emit_kind_filter="action_template", phase="EXECUTION")
            for item in fired:
                if len(actions) >= max_actions:
                    break
                tpl = dict(item.get("emit_payload") or {})
                if tpl.get("type"):
                    actions.append(tpl)

        # 1. Job search when unemployed, healthy, non-retired adult.
        if (
            len(actions) < max_actions
            and not bool(agent["retired"])
            and int(agent["age"] or 0) >= 18
            and str(agent["health"] or "healthy") == "healthy"
            and plan["career_goal"] != "retired"
        ):
            employed = self.store.query_one(
                "SELECT 1 FROM employments WHERE agent_id=? AND status='active' LIMIT 1",
                (int(agent_id),),
            )
            if employed is None:
                job = self.store.query_one(
                    "SELECT j.id FROM jobs j JOIN firms f ON f.id=j.firm_id "
                    "WHERE j.status='open' AND f.status IN ('private','listed') "
                    "AND f.currency_code=? "
                    "AND (? IS NULL OR f.region_id=?) "
                    "AND NOT EXISTS(SELECT 1 FROM applications a WHERE a.job_id=j.id AND a.agent_id=? "
                    " AND a.state IN ('pending','negotiating')) "
                    "AND NOT EXISTS("
                    "  SELECT 1 FROM job_education_requirements q WHERE q.job_id=j.id "
                    "  AND NOT EXISTS(SELECT 1 FROM education_credentials ec "
                    "    WHERE ec.student_id=? AND ec.curriculum_id=q.curriculum_id)"
                    ") "
                    "ORDER BY j.wage_cents DESC, j.id LIMIT 1",
                    (currency, region_id, region_id, int(agent_id), int(agent_id)),
                )
                if job is not None:
                    actions.append({"type": "apply_job", "job_id": int(job["id"])})

        # 2. Target university enrollment if major set, uncredentialed, and affordable (with scholarships).
        target_major = plan.get("education_target_major")
        if (
            len(actions) < max_actions
            and target_major
            and self.e.education.enabled
            and int(agent["age"] or 0) >= 18
        ):
            enrolled = self.store.query_one(
                "SELECT 1 FROM education_enrollments WHERE student_id=? AND status='active' LIMIT 1",
                (int(agent_id),),
            )
            if enrolled is None:
                curr_key = f"major_{target_major}"
                prog = self.store.query_one(
                    "SELECT p.id, p.fee_per_session_cents, c.required_minutes, c.session_minutes "
                    "FROM education_programs p "
                    "JOIN education_schools s ON s.id=p.school_id "
                    "JOIN education_curricula c ON c.id=p.curriculum_id "
                    "JOIN firms f ON f.id=s.firm_id "
                    "WHERE c.curriculum_key=? AND s.closed_tick IS NULL AND p.last_tick>=? "
                    "AND (? IS NULL OR f.region_id=?) AND p.currency_code=? "
                    "AND NOT EXISTS(SELECT 1 FROM education_credentials ec WHERE ec.student_id=? AND ec.curriculum_id=c.id) "
                    "ORDER BY p.fee_per_session_cents ASC, p.id LIMIT 1",
                    (curr_key, int(tick) + 1, region_id, region_id, currency, int(agent_id)),
                )
                if prog is not None:
                    tuition = (int(prog["required_minutes"]) // int(prog["session_minutes"])) * int(prog["fee_per_session_cents"])
                    sch_avail = int(
                        self.store.scalar(
                            "SELECT COALESCE(SUM(MIN("
                            "MAX(0, s.grant_per_student_cents - COALESCE(("
                            "SELECT SUM(a.granted_cents - a.returned_cents) "
                            "FROM education_scholarship_awards a "
                            "WHERE a.scholarship_id=s.id AND a.student_id=?), 0)), "
                            "s.remaining_cents)), 0) "
                            "FROM education_scholarships s "
                            "WHERE s.program_id=? AND s.status='active' AND s.remaining_cents>0 AND s.currency_code=?",
                            (int(agent_id), int(prog["id"]), currency),
                            default=0,
                        )
                    )
                    if cash + sch_avail >= tuition:
                        actions.append({
                            "type": "enroll_education",
                            "student_id": int(agent_id),
                            "program_id": int(prog["id"]),
                            "request_key": f"habit-enr-{agent_id}-{prog['id']}-{tick}",
                        })

        # 3. Health insurance if health-focused and uninsured.
        if len(actions) < max_actions and plan["civic_priority"] == "health":
            has_policy = self.store.query_one(
                "SELECT 1 FROM insurance_policies WHERE agent_id=? AND status='active' LIMIT 1",
                (int(agent_id),),
            )
            if has_policy is None:
                insurer = self.store.query_one(
                    "SELECT id FROM firms WHERE sector='insurance' AND status IN ('private','listed') "
                    "AND currency_code=? ORDER BY id LIMIT 1",
                    (currency,),
                )
                if insurer is not None and cash >= 15_000:
                    actions.append({"type": "buy_insurance", "insurer_firm_id": int(insurer["id"])})

        # 4. Routine essential shopping within budget (check up to 5 local sellers).
        planned_spend = 0
        budget = int(plan.get("shopping_budget_cents", 1500))
        if len(actions) < max_actions and budget > 0 and cash >= 500:
            sellers = self.store.query(
                "SELECT id, product_json FROM firms WHERE status IN ('private','listed') "
                "AND inventory > 0 AND sector NOT IN ('health','insurance') "
                "AND currency_code=? AND (? IS NULL OR region_id=?) "
                "ORDER BY id LIMIT 5",
                (currency, region_id, region_id),
            )
            max_price = min(budget, cash // 2)
            for firm in sellers:
                try:
                    prod = json.loads(str(firm["product_json"] or "{}"))
                except (TypeError, ValueError):
                    prod = {}
                price = int(prod.get("unit_price_cents", 500))
                if 0 < price <= max_price:
                    actions.append({"type": "buy_goods", "firm_id": int(firm["id"]), "qty": 1})
                    planned_spend += price
                    break

        # 5. Stock investing only when an observed market price exists and cash exceeds savings cushion.
        remaining_cash = cash - planned_spend
        if len(actions) < max_actions and float(plan.get("invest_risk_tolerance", 0.35)) >= 0.45 and remaining_cash >= 50_000:
            listed = self.store.query_one(
                "SELECT id FROM firms WHERE status='listed' AND currency_code=? ORDER BY id LIMIT 1",
                (currency,),
            )
            if listed is not None:
                observed_price = self.e.exchange.last_price(int(listed["id"]))
                if observed_price is not None and int(observed_price) > 0:
                    price = int(observed_price)
                    savings_floor = cash * int(plan.get("savings_target_bps", 3000)) // 10_000
                    if remaining_cash - price >= savings_floor:
                        actions.append({
                            "type": "place_order",
                            "firm_id": int(listed["id"]),
                            "side": "buy",
                            "qty": 1,
                            "limit_price": price,
                        })

        return actions if actions else [{"type": "do_nothing"}]
