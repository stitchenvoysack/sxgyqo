# free signals: https://194-242-56-10.sslip.io/m/gh
"""Declarative standing-order reflexes & bounded interrupt wake masks (Spec 03 / v038).

Adapted from Concordia's pubsub reflexes and interrupt-driven GameMaster with:
- Zero ``eval()`` or arbitrary expression execution (7-operator static allowlist).
- ``AccessBasis`` deny-by-default topic allowlist (actor-visible signals only).
- Stateful operator windows and ``last_value_num`` ALWAYS advance during cooldown.
- Bounded positive ``timer_tick`` on interrupt subscriptions (no infinite sleep).
- Safety overrides (health shocks, open court matters, civic obligations) bypass masks.
- Full schema ``<= 37`` read-only compatibility via ``sqlite_master`` checks.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import re
from typing import Any

from engine.semantics import is_external_research_semantics

ALLOWED_INPUT_TOPICS = frozenset({
    "self.cash",
    "self.health",
    "self.employment",
    "self.beliefs",
    "self.social_trust",
    "market.quotes",
})

ALLOWED_OPERATORS = frozenset({
    "json_field",
    "threshold",
    "deadband",
    "moving_average",
    "change",
    "scale",
    "every",
})

ALLOWED_EMIT_KINDS = frozenset({"escalate_wake", "action_template"})

_VALID_PATH_SEGMENT = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
_NEUTRAL_TRUST_BPS = 5000


def _strict_int(value: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if not (lo <= value <= hi):
        raise ValueError(f"{name} must be in [{lo}, {hi}]")
    return value


def _strict_float(value: Any, name: str, lo: float | None = None, hi: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be a finite number")
    if lo is not None and out < lo:
        raise ValueError(f"{name} must be >= {lo}")
    if hi is not None and out > hi:
        raise ValueError(f"{name} must be <= {hi}")
    return out


def validate_reflexes_config(config: dict[str, Any] | None) -> dict[str, Any]:
    raw = (config or {}).get("reflexes") or {}
    return {
        "enabled": bool(raw.get("enabled", False)),
        "max_rules_per_agent": _strict_int(
            raw.get("max_rules_per_agent", 8), "reflexes.max_rules_per_agent", 1, 32
        ),
        "max_history_len": _strict_int(
            raw.get("max_history_len", 16), "reflexes.max_history_len", 1, 64
        ),
        "default_cooldown_ticks": _strict_int(
            raw.get("default_cooldown_ticks", 3), "reflexes.default_cooldown_ticks", 0, 365
        ),
    }


def validate_interrupt_config(config: dict[str, Any] | None) -> dict[str, Any]:
    raw = ((config or {}).get("behavior") or {}).get("interrupt_masks") or {}
    return {
        "enabled": bool(raw.get("enabled", False)),
        "max_subscriptions_per_agent": _strict_int(
            raw.get("max_subscriptions_per_agent", 16),
            "behavior.interrupt_masks.max_subscriptions_per_agent", 1, 64,
        ),
        "max_buffered_events": _strict_int(
            raw.get("max_buffered_events", 16),
            "behavior.interrupt_masks.max_buffered_events", 1, 64,
        ),
    }


def _validate_path(path: Any) -> str:
    if not isinstance(path, str) or not path:
        raise ValueError("json_field path must be a non-empty string")
    parts = path.split(".")
    if len(parts) > 6:
        raise ValueError("json_field path depth exceeds maximum of 6")
    for seg in parts:
        if not seg or seg.startswith("_") or "__" in seg or not _VALID_PATH_SEGMENT.match(seg):
            raise ValueError(f"unsafe or invalid json_field path segment: {seg!r}")
    return path


def _validate_stage(stage: Any, *, max_history_len: int) -> dict[str, Any]:
    if not isinstance(stage, dict):
        raise ValueError("reflex pipeline stage must be a mapping")
    op = stage.get("op")
    if op not in ALLOWED_OPERATORS:
        raise ValueError(f"unsupported reflex operator: {op!r}")
    if op == "json_field":
        return {"op": "json_field", "path": _validate_path(stage.get("path"))}
    if op == "threshold":
        has_above = "above" in stage and stage["above"] is not None
        has_below = "below" in stage and stage["below"] is not None
        if not (has_above or has_below):
            raise ValueError("threshold operator requires at least one of 'above' or 'below'")
        out: dict[str, Any] = {"op": "threshold"}
        if has_above:
            out["above"] = _strict_float(stage["above"], "threshold.above")
        if has_below:
            out["below"] = _strict_float(stage["below"], "threshold.below")
        return out
    if op == "deadband":
        return {"op": "deadband", "threshold": _strict_float(stage.get("threshold", 0.0), "deadband.threshold", lo=0.0)}
    if op == "moving_average":
        return {
            "op": "moving_average",
            "n": _strict_int(stage.get("n"), "moving_average.n", 1, max_history_len),
        }
    if op == "change":
        return {"op": "change"}
    if op == "scale":
        return {"op": "scale", "factor": _strict_float(stage.get("factor"), "scale.factor")}
    if op == "every":
        return {"op": "every", "n": _strict_int(stage.get("n"), "every.n", 1, 10_000)}
    raise ValueError(f"unsupported reflex operator: {op!r}")


ALLOWED_TEMPLATE_ACTIONS = frozenset({
    "buy_goods", "do_nothing", "apply_job", "accept_job_offer", "reject_job_offer",
    "counter_job_offer", "place_order", "cancel_orders", "move_deposits",
    "withdraw_savings", "buy_insurance", "cancel_insurance", "set_price",
    "post_job", "transfer", "apply_loan", "study_skill", "enroll_education",
    "buy_compute_plan", "cancel_compute_plan", "set_life_plan",
})


def _validate_action_template(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict) or not payload.get("type"):
        raise ValueError("action_template emit_payload must include an action 'type'")
    action_type = str(payload["type"])
    if action_type not in ALLOWED_TEMPLATE_ACTIONS:
        raise ValueError(f"action_template type not allowed: {action_type!r}")
    for key, val in payload.items():
        if isinstance(val, str) and ("{" in val or "}" in val):
            raise ValueError(f"action_template must be static (no interpolation in {key!r})")
        if isinstance(val, (dict, list)):
            raise ValueError(f"action_template field {key!r} must be a scalar")
        if isinstance(val, int) and not isinstance(val, bool) and abs(val) > 10**15:
            raise ValueError(f"action_template integer field {key!r} out of bounds")
        if isinstance(val, float) and not math.isfinite(val):
            raise ValueError(f"action_template float field {key!r} must be finite")
    return dict(payload)


@dataclass(frozen=True)
class ReflexSpec:
    name: str
    input_topic: str
    pipeline: tuple[dict[str, Any], ...]
    emit_kind: str
    emit_payload: dict[str, Any]
    cooldown_ticks: int = 0

    @classmethod
    def from_dict(
        cls,
        raw: dict[str, Any],
        *,
        max_history_len: int = 16,
        default_cooldown_ticks: int = 0,
    ) -> "ReflexSpec":
        name = str(raw.get("name", "") or "").strip()
        if not (1 <= len(name) <= 64):
            raise ValueError("reflex name must be 1..64 characters")
        topic = str(raw.get("input_topic", "") or "").strip()
        if topic not in ALLOWED_INPUT_TOPICS:
            raise ValueError(f"unauthorized reflex input_topic: {topic!r}")
        raw_pipeline = raw.get("pipeline")
        if not isinstance(raw_pipeline, list) or not raw_pipeline or len(raw_pipeline) > 16:
            raise ValueError("reflex pipeline must be a non-empty list of up to 16 stages")
        pipeline = tuple(_validate_stage(stage, max_history_len=max_history_len) for stage in raw_pipeline)
        emit_kind = str(raw.get("emit_kind", "") or "").strip()
        if emit_kind not in ALLOWED_EMIT_KINDS:
            raise ValueError(f"unsupported reflex emit_kind: {emit_kind!r}")
        emit_payload = raw.get("emit_payload")
        if emit_payload is None:
            emit_payload = {}
        if not isinstance(emit_payload, dict):
            raise ValueError("reflex emit_payload must be a mapping")
        if emit_kind == "action_template":
            emit_payload = _validate_action_template(emit_payload)
        else:
            emit_payload = dict(emit_payload)
        cooldown = _strict_int(
            raw.get("cooldown_ticks", default_cooldown_ticks),
            "reflex.cooldown_ticks", 0, 365,
        )
        return cls(
            name=name,
            input_topic=topic,
            pipeline=pipeline,
            emit_kind=emit_kind,
            emit_payload=emit_payload,
            cooldown_ticks=cooldown,
        )


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _step_operator(stage: dict[str, Any], value: Any, op_state: Any) -> tuple[Any, bool, Any]:
    op = stage["op"]
    if op == "json_field":
        cur: Any = value
        for seg in stage["path"].split("."):
            if isinstance(cur, dict) and seg in cur:
                cur = cur[seg]
            else:
                return None, False, op_state
        return cur, True, op_state
    if op == "threshold":
        if not _is_finite_number(value):
            return value, False, op_state
        num = float(value)
        if "above" in stage and num <= float(stage["above"]):
            return num, False, op_state
        if "below" in stage and num >= float(stage["below"]):
            return num, False, op_state
        return num, True, op_state
    if op == "deadband":
        if not _is_finite_number(value):
            return value, False, op_state
        num = float(value)
        thresh = float(stage["threshold"])
        last = (op_state or {}).get("last_emitted")
        if last is None or abs(num - float(last)) >= thresh:
            return num, True, {"last_emitted": num}
        return num, False, {"last_emitted": float(last)}
    if op == "moving_average":
        if not _is_finite_number(value):
            return value, False, op_state
        n = int(stage["n"])
        window = list((op_state or {}).get("window") or [])
        window.append(float(value))
        if len(window) > n:
            window = window[-n:]
        avg = sum(window) / len(window)
        return avg, True, {"window": window}
    if op == "change":
        if not _is_finite_number(value):
            return value, False, op_state
        num = float(value)
        prev = (op_state or {}).get("prev")
        if prev is None:
            return None, False, {"prev": num}
        return num - float(prev), True, {"prev": num}
    if op == "scale":
        if not _is_finite_number(value):
            return value, False, op_state
        out = float(value) * float(stage["factor"])
        if not math.isfinite(out):
            return None, False, op_state
        return out, True, op_state
    if op == "every":
        n = int(stage["n"])
        count = int((op_state or {}).get("count", 0)) + 1
        passed = (count % n) == 0
        return value, passed, {"count": count}
    raise ValueError(f"unsupported reflex operator: {op!r}")


def evaluate_reflex(
    spec: ReflexSpec,
    state: dict[str, Any],
    payload: dict[str, Any],
    tick: int,
) -> tuple[bool, float | None, dict[str, Any]]:
    """Run allowlisted pipeline; return ``(fired, last_value, next_state)``.

    Stateful operator windows and ``last_value_num`` ALWAYS advance even during cooldown.
    Only emission is suppressed when ``tick - last_fired_tick < cooldown_ticks``.
    """
    value: Any = payload
    raw_states = list(state.get("operator_state") or [])
    op_states = (raw_states + [None] * len(spec.pipeline))[: len(spec.pipeline)]
    passed = True
    last_num: float | None = state.get("last_value_num")
    if last_num is not None and not _is_finite_number(last_num):
        last_num = None
    for idx, stage in enumerate(spec.pipeline):
        # Always step stateful stages while we have a payload value, even if an earlier
        # stateless gate failed? Spec stops on not passed, while cooldown still advances
        # the full pipeline before suppression.
        value, passed, op_states[idx] = _step_operator(stage, value, op_states[idx])
        if _is_finite_number(value):
            last_num = float(value)
        if not passed:
            break
    last_fired = state.get("last_fired_tick")
    in_cooldown = (
        last_fired is not None
        and spec.cooldown_ticks > 0
        and (int(tick) - int(last_fired)) < spec.cooldown_ticks
    )
    fired = bool(passed) and not in_cooldown
    next_state = {
        "operator_state": op_states,
        "last_value_num": last_num,
        "last_fired_tick": int(tick) if fired else last_fired,
        "fire_count": int(state.get("fire_count", 0)) + (1 if fired else 0),
    }
    return fired, last_num, next_state


def match_interrupt_tag(mask_prefixes: list[str], tag: str) -> bool:
    """Return True if ``tag`` matches any prefix in ``mask_prefixes``."""
    for prefix in mask_prefixes:
        if prefix == "" or tag.startswith(prefix):
            return True
    return False


class ReflexService:
    """Persistence and evaluation layer for declarative citizen reflexes & interrupt masks."""

    def __init__(self, economy: Any):
        self.e = economy
        self.store = economy.store
        self.config = getattr(economy, "config", None) or {}
        self.cfg = validate_reflexes_config(self.config)
        self.interrupt_cfg = validate_interrupt_config(self.config)
        self._has_reflex_tables_cache: bool | None = None
        self._has_interrupt_table_cache: bool | None = None
        self._has_trust_table_cache: bool | None = None

    def _active(self) -> bool:
        return bool(self.cfg["enabled"]) and is_external_research_semantics(
            getattr(self.e, "engine_semantics_version", 1)
        )

    def _has_table(self, name: str) -> bool:
        row = self.store.query_one(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        )
        return row is not None

    def has_reflex_tables(self) -> bool:
        if self._has_reflex_tables_cache is None:
            self._has_reflex_tables_cache = (
                self._has_table("agent_reflex_rules") and self._has_table("agent_reflex_state")
            )
        return self._has_reflex_tables_cache

    def has_interrupt_table(self) -> bool:
        if self._has_interrupt_table_cache is None:
            self._has_interrupt_table_cache = self._has_table("agent_interrupt_subscriptions")
        return self._has_interrupt_table_cache

    def _has_trust_table(self) -> bool:
        if self._has_trust_table_cache is None:
            self._has_trust_table_cache = self._has_table("social_trust_edges")
        return self._has_trust_table_cache

    def register_rule(self, agent_id: int, raw_spec: dict[str, Any], tick: int) -> int:
        if not self.has_reflex_tables():
            raise RuntimeError("agent_reflex_rules table missing (requires migration v038)")
        spec = ReflexSpec.from_dict(
            raw_spec,
            max_history_len=self.cfg["max_history_len"],
            default_cooldown_ticks=self.cfg["default_cooldown_ticks"],
        )
        existing = self.store.query_one(
            "SELECT id FROM agent_reflex_rules WHERE agent_id=? AND name=?",
            (int(agent_id), spec.name),
        )
        if existing is None:
            count = int(
                self.store.scalar(
                    "SELECT COUNT(*) FROM agent_reflex_rules WHERE agent_id=?",
                    (int(agent_id),), default=0,
                )
            )
            if count >= self.cfg["max_rules_per_agent"]:
                raise ValueError(
                    f"agent {agent_id} exceeds reflexes.max_rules_per_agent={self.cfg['max_rules_per_agent']}"
                )
        pipeline_json = json.dumps(list(spec.pipeline), sort_keys=True, separators=(",", ":"))
        emit_json = json.dumps(spec.emit_payload, sort_keys=True, separators=(",", ":"))
        if existing is not None:
            rule_id = int(existing["id"])
            self.store.execute(
                "UPDATE agent_reflex_rules SET input_topic=?, pipeline_json=?, emit_kind=?, "
                "emit_json=?, cooldown_ticks=?, enabled=1, updated_tick=? WHERE id=?",
                (spec.input_topic, pipeline_json, spec.emit_kind, emit_json, spec.cooldown_ticks, int(tick), rule_id),
            )
        else:
            rule_id = int(
                self.store.execute(
                    "INSERT INTO agent_reflex_rules("
                    "agent_id, name, input_topic, pipeline_json, emit_kind, emit_json, "
                    "cooldown_ticks, enabled, created_tick, updated_tick"
                    ") VALUES(?,?,?,?,?,?,?,1,?,?)",
                    (int(agent_id), spec.name, spec.input_topic, pipeline_json, spec.emit_kind, emit_json, spec.cooldown_ticks, int(tick), int(tick)),
                ).lastrowid
            )
        self.store.execute(
            "INSERT OR IGNORE INTO agent_reflex_state(rule_id, operator_state_json, updated_tick) "
            "VALUES(?, '[]', ?)",
            (rule_id, int(tick)),
        )
        return rule_id

    def build_topic_payload(self, agent_id: int, topic: str) -> dict[str, Any]:
        if topic not in ALLOWED_INPUT_TOPICS:
            raise ValueError(f"unauthorized reflex input_topic: {topic!r}")
        aid = int(agent_id)
        if topic == "self.cash":
            agent = self.store.query_one("SELECT checking_account_id, savings_account_id FROM agents WHERE id=?", (aid,))
            if not agent:
                return {"checking_cents": 0, "savings_cents": 0, "currency_code": "USD"}
            chk_id = agent["checking_account_id"]
            sav_id = agent["savings_account_id"]
            chk = int(self.e.ledger.balance(int(chk_id))) if chk_id is not None else 0
            sav = int(self.e.ledger.balance(int(sav_id))) if sav_id is not None else 0
            ccy = str(
                self.store.scalar("SELECT currency_code FROM accounts WHERE id=?", (int(chk_id),), default="USD")
                if chk_id is not None else "USD"
            )
            return {"checking_cents": chk, "savings_cents": sav, "currency_code": ccy}
        if topic == "self.health":
            row = self.store.query_one("SELECT health FROM agents WHERE id=?", (aid,))
            health = str((row["health"] if row else "healthy") or "healthy")
            return {"health": health, "sick": 1 if health in {"sick", "critical"} else 0}
        if topic == "self.employment":
            row = self.store.query_one(
                "SELECT wage_cents FROM employments WHERE agent_id=? AND status='active' LIMIT 1", (aid,)
            )
            return {"employed": 1 if row is not None else 0, "wage_cents": int(row["wage_cents"]) if row else 0}
        if topic == "self.beliefs":
            rows = self.store.query("SELECT key, value FROM beliefs WHERE agent_id=?", (aid,))
            return {str(r["key"]): float(r["value"]) for r in rows}
        if topic == "self.social_trust":
            if not self._has_trust_table():
                return {"neutral_bps": _NEUTRAL_TRUST_BPS, "edges": {}}
            rows = self.store.query(
                "SELECT target_agent_id, trust_bps FROM social_trust_edges WHERE source_agent_id=?", (aid,)
            )
            edges = {str(int(r["target_agent_id"])): int(r["trust_bps"]) for r in rows}
            out: dict[str, Any] = {"neutral_bps": _NEUTRAL_TRUST_BPS, "edges": edges}
            if edges:
                out["min_trust_bps"] = min(edges.values())
                out["mean_trust_bps"] = sum(edges.values()) // len(edges)
            else:
                out["min_trust_bps"] = _NEUTRAL_TRUST_BPS
                out["mean_trust_bps"] = _NEUTRAL_TRUST_BPS
            return out
        # market.quotes
        agent = self.store.query_one("SELECT checking_account_id FROM agents WHERE id=?", (aid,))
        ccy = str(
            self.store.scalar("SELECT currency_code FROM accounts WHERE id=?", (int(agent["checking_account_id"]),), default="USD")
            if agent and agent["checking_account_id"] is not None else "USD"
        )
        rows = self.store.query(
            "SELECT id, product_json FROM firms WHERE status='listed' AND currency_code=? ORDER BY id LIMIT 20",
            (ccy,),
        )
        quotes: dict[str, int] = {}
        for row in rows:
            fid = int(row["id"])
            last_price = self.e.exchange.last_price(fid) if getattr(self.e, "exchange", None) is not None else None
            if last_price is not None and int(last_price) > 0:
                quotes[f"firm_{fid}"] = int(last_price)
        return {"currency_code": ccy, "prices": quotes}

    def evaluate_for_agent(
        self,
        agent_id: int,
        tick: int,
        *,
        emit_kind_filter: str | None = None,
        phase: str = "EXECUTION",
    ) -> list[dict[str, Any]]:
        if not self._active() or not self.has_reflex_tables():
            return []
        params: list[Any] = [int(agent_id)]
        sql = (
            "SELECT r.*, s.operator_state_json, s.last_value_num, s.last_fired_tick, s.fire_count "
            "FROM agent_reflex_rules r "
            "LEFT JOIN agent_reflex_state s ON s.rule_id = r.id "
            "WHERE r.agent_id=? AND r.enabled=1"
        )
        if emit_kind_filter is not None:
            sql += " AND r.emit_kind=?"
            params.append(str(emit_kind_filter))
        sql += " ORDER BY r.id"
        rows = self.store.query(sql, tuple(params))
        if not rows:
            return []
        payload_cache: dict[str, dict[str, Any]] = {}
        fired_list: list[dict[str, Any]] = []
        for row in rows:
            topic = str(row["input_topic"])
            if topic not in payload_cache:
                payload_cache[topic] = self.build_topic_payload(int(agent_id), topic)
            spec = ReflexSpec(
                name=str(row["name"]),
                input_topic=topic,
                pipeline=tuple(json.loads(str(row["pipeline_json"] or "[]"))),
                emit_kind=str(row["emit_kind"]),
                emit_payload=dict(json.loads(str(row["emit_json"] or "{}"))),
                cooldown_ticks=int(row["cooldown_ticks"]),
            )
            state = {
                "operator_state": json.loads(str(row["operator_state_json"] or "[]")),
                "last_value_num": row["last_value_num"],
                "last_fired_tick": row["last_fired_tick"],
                "fire_count": int(row["fire_count"] or 0),
            }
            fired, last_num, next_state = evaluate_reflex(spec, state, payload_cache[topic], int(tick))
            self.store.execute(
                "INSERT INTO agent_reflex_state("
                "rule_id, operator_state_json, last_value_num, last_fired_tick, fire_count, updated_tick"
                ") VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(rule_id) DO UPDATE SET "
                "operator_state_json=excluded.operator_state_json, "
                "last_value_num=excluded.last_value_num, "
                "last_fired_tick=excluded.last_fired_tick, "
                "fire_count=excluded.fire_count, "
                "updated_tick=excluded.updated_tick",
                (
                    int(row["id"]),
                    json.dumps(next_state["operator_state"], sort_keys=True, separators=(",", ":")),
                    next_state["last_value_num"],
                    next_state["last_fired_tick"],
                    int(next_state["fire_count"]),
                    int(tick),
                ),
            )
            if fired:
                event_payload = {
                    "rule_id": int(row["id"]),
                    "rule_name": spec.name,
                    "emit_kind": spec.emit_kind,
                    "last_value_num": last_num,
                }
                self.store.log_event(
                    int(tick),
                    "reflex_fired",
                    event_payload,
                    phase=phase,
                    subject_type="agent",
                    subject_id=int(agent_id),
                    importance=0.6,
                )
                fired_list.append({
                    **event_payload,
                    "emit_payload": spec.emit_payload,
                })
        return fired_list

    def set_interrupt_subscription(
        self,
        agent_id: int,
        *,
        mask_prefixes: list[str],
        tags: list[str],
        timer_tick: int,
        current_tick: int,
        timer_reason: str = "periodic_check",
    ) -> None:
        if not self.has_interrupt_table():
            raise RuntimeError("agent_interrupt_subscriptions table missing (requires migration v038)")
        if not isinstance(mask_prefixes, list):
            raise ValueError("mask_prefixes must be a list of strings")
        if len(mask_prefixes) > self.interrupt_cfg["max_subscriptions_per_agent"]:
            raise ValueError("mask_prefixes exceeds max_subscriptions_per_agent")
        if timer_tick is None or isinstance(timer_tick, bool) or not isinstance(timer_tick, int):
            raise ValueError("timer_tick must be a positive integer")
        if timer_tick < int(current_tick) + 1 or timer_tick > int(current_tick) + 365:
            raise ValueError(
                f"timer_tick must be within [{int(current_tick) + 1}, {int(current_tick) + 365}]"
            )
        reason = str(timer_reason or "periodic_check").strip()[:120]
        self.store.execute(
            "INSERT INTO agent_interrupt_subscriptions("
            "agent_id, mask_prefixes_json, tags_json, timer_tick, timer_reason, "
            "buffered_events_json, updated_tick"
            ") VALUES(?,?,?,?,?,'[]',?) "
            "ON CONFLICT(agent_id) DO UPDATE SET "
            "mask_prefixes_json=excluded.mask_prefixes_json, "
            "tags_json=excluded.tags_json, "
            "timer_tick=excluded.timer_tick, "
            "timer_reason=excluded.timer_reason, "
            "updated_tick=excluded.updated_tick",
            (
                int(agent_id),
                json.dumps([str(p) for p in mask_prefixes], separators=(",", ":")),
                json.dumps([str(t) for t in tags], separators=(",", ":")),
                int(timer_tick),
                reason,
                int(current_tick),
            ),
        )
