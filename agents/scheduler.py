"""Wakeup scheduler (TECH-SPEC §3).

Every agent acts *only when scheduled* — the single biggest cost lever. Citizens
act on personal cadences (shop ~daily-ish, portfolio weekly, career monthly) plus
event-triggered wakeups (your bank is in the news, you got fired, someone told you
something alarming). Institutional agents act every tick. The governor's cadence
multiplier stretches citizen cadences under budget pressure.
"""
from __future__ import annotations

import json

from engine.semantics import is_external_research_semantics, semantics_version
from engine.store import Store, load_json


class Scheduler:
    def __init__(self, store: Store, config: dict):
        self.store = store
        self.config = config
        self.base_act_every = int(config.get("behavior", {}).get("act_every", 3))
        self.event_wake_importance = float(config.get("behavior", {}).get("event_wake_importance", 2.0))
        self.institutional_role_purposes = bool(
            config.get("llm", {}).get("institutional_role_purposes", False))
        self.engine_semantics_version = semantics_version(config, default=1)
        self.periphery_cadence_multiplier = max(1, int(
            config.get("behavior", {}).get("periphery_cadence_multiplier", 2)))
        self.institutional_act_every = max(1, int(
            config.get("behavior", {}).get("institutional_act_every", 1)))
        self.retired_news_every = max(1, int(
            config.get("lifecycle", {}).get("retired_news_every", 1)))
        self.residence = None
        self._has_interrupt_table_cache: bool | None = None
        from engine.reflexes import validate_interrupt_config
        im_cfg = validate_interrupt_config(config)
        self.interrupt_masks_enabled = bool(im_cfg["enabled"])
        self.interrupt_max_buffered = int(im_cfg["max_buffered_events"])

    def _has_interrupt_table(self) -> bool:
        if self._has_interrupt_table_cache is None:
            self._has_interrupt_table_cache = self.store.query_one(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_interrupt_subscriptions'"
            ) is not None
        return self._has_interrupt_table_cache

    def _safety_override_reason(self, agent, tick: int) -> str | None:
        if str(agent["health"] or "healthy") in {"sick", "critical"}:
            return "health_shock"
        aid = int(agent["id"])
        if self.store.query_one(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='legal_matters'"
        ) is not None:
            open_matter = self.store.query_one(
                "SELECT 1 FROM legal_matters WHERE status IN ('filed','pleading','hearing','settlement_offered') "
                "AND ((claimant_type='agent' AND claimant_id=?) OR (respondent_type='agent' AND respondent_id=?)) LIMIT 1",
                (aid, aid),
            )
            if open_matter is not None:
                return "active_court_matter"
        return None

    def _interrupt_gate(self, agent, tick: int, event_tags: list[str]) -> str:
        """Return 'wake' | 'allow' | 'suppress' for agent under its interrupt subscription."""
        if not (self.interrupt_masks_enabled and is_external_research_semantics(self.engine_semantics_version)):
            return "allow"
        if not self._has_interrupt_table():
            return "allow"
        aid = int(agent["id"])
        sub = self.store.query_one(
            "SELECT mask_prefixes_json, timer_tick, buffered_events_json "
            "FROM agent_interrupt_subscriptions WHERE agent_id=?",
            (aid,),
        )
        if sub is None:
            return "allow"
        readonly = bool(getattr(self.store, "read_only", False))
        if self._safety_override_reason(agent, tick) is not None:
            return "allow"
        timer_tick = int(sub["timer_tick"])
        if int(tick) >= timer_tick:
            # Timer fired: clear buffer and rotate timer deterministically.
            if not readonly:
                self.store.execute(
                    "UPDATE agent_interrupt_subscriptions SET buffered_events_json='[]', "
                    "timer_tick=?, updated_tick=? WHERE agent_id=?",
                    (int(tick) + max(1, self.base_act_every), int(tick), aid),
                )
            return "wake"
        from engine.reflexes import match_interrupt_tag
        prefixes = json.loads(str(sub["mask_prefixes_json"] or '[""]'))
        if any(match_interrupt_tag(prefixes, str(tag)) for tag in event_tags):
            if not readonly:
                self.store.execute(
                    "UPDATE agent_interrupt_subscriptions SET buffered_events_json='[]', updated_tick=? WHERE agent_id=?",
                    (int(tick), aid),
                )
            return "wake"
        if event_tags and not readonly:
            buf = list(json.loads(str(sub["buffered_events_json"] or "[]")))
            buf.extend(str(tag) for tag in event_tags)
            if len(buf) > self.interrupt_max_buffered:
                buf = buf[-self.interrupt_max_buffered:]
            self.store.execute(
                "UPDATE agent_interrupt_subscriptions SET buffered_events_json=?, updated_tick=? WHERE agent_id=?",
                (json.dumps(buf, separators=(",", ":")), int(tick), aid),
            )
        return "suppress"

    def scheduled_agents(self, tick: int, cadence_multiplier: int = 1, citizens_enabled: bool = True) -> list:
        sem_ver = semantics_version(self.config, default=1)
        if sem_ver >= 7:
            # Semantics 11 separates scheduling from cognition: population tier
            # controls wake frequency, while the compute subscription controls
            # the live model. Semantics 7-10 retain their recorded behavior.
            agents = self.store.query(
                "SELECT * FROM agents WHERE alive=1 ORDER BY id")
        elif sem_ver >= 5:
            # Preserve the recorded Semantics-5/6 scheduling contract.
            agents = self.store.query(
                "SELECT * FROM agents WHERE alive=1 AND population_tier='core' ORDER BY id")
        else:
            agents = self.store.query("SELECT * FROM agents WHERE alive=1 ORDER BY id")
        # Resolve wake-up state in three bounded queries.  At flagship scale the
        # former per-citizen probes caused up to three extra SQLite queries for
        # every living agent on every tick.
        if self.residence is not None:
            agents = [person for person in agents if self.residence.is_living_resident(int(person["id"]), tick)]
        wake_state = self._wake_state(tick)
        interrupt_tags_by_agent = (
            self._interrupt_event_tags_by_agent(tick)
            if (self.interrupt_masks_enabled and is_external_research_semantics(sem_ver))
            else {}
        )
        out = []
        civic_enabled = (
            sem_ver >= 12
            and bool(self.config.get("city", {}).get("enabled", False))
        )
        meeting_interval = int(self.config.get("central_bank", {}).get("meeting_interval_ticks", 7))
        liquidity_decision_due = (
            sem_ver >= 6
            and self._has_pending_liquidity_request())
        for a in agents:
            if sem_ver >= 15 and int(a["age"]) < 18:
                # Children have deterministic needs; adult decision seats start
                # at majority without conferring employment or a compute grant.
                continue
            if (self.institutional_role_purposes
                    and a["role"] in {"editor", "reporter"}):
                # The Newsroom owns these seats and already records role-bound
                # reporter/newsroom calls. A second generic strategic turn
                # collides with the reporter response contract.
                continue
            if a["role"] == "central_banker":
                # Regular rate meetings retain their cadence, but an unresolved
                # lender-of-last-resort request is an immediate policy wakeup.
                if liquidity_decision_due or tick % max(1, meeting_interval) == 0:
                    out.append(a)
                continue
            if a["role"] == "permit_clerk":
                if civic_enabled and self._civic_wake(
                        int(a["id"]), str(a["role"]), tick):
                    out.append(a)
                continue
            if a["role"]:
                # Phase institutional wakes by stable agent id so a reduced
                # cadence remains deterministic and replayable.
                phase = int(a["id"]) % self.institutional_act_every
                if tick % self.institutional_act_every == phase:
                    out.append(a)
                continue
            if civic_enabled and self._civic_wake(
                    int(a["id"]), "", tick):
                out.append(a)
                continue
            if not citizens_enabled:
                if int(a["id"]) in wake_state["event_triggered"]:
                    out.append(a)
                continue
            if self.interrupt_masks_enabled and is_external_research_semantics(sem_ver):
                aid_int = int(a["id"])
                tags = list(interrupt_tags_by_agent.get(aid_int, ()))
                if not tags and aid_int in wake_state["event_triggered"]:
                    tags = ["observation.salient"]
                gate = self._interrupt_gate(a, tick, tags)
                if gate == "suppress":
                    continue
                if gate == "wake":
                    out.append(a)
                    continue
            agent_cadence_multiplier = max(1, cadence_multiplier)
            if (sem_ver >= 11
                    and str(a["population_tier"] or "periphery") != "core"):
                agent_cadence_multiplier *= self.periphery_cadence_multiplier
            if self._citizen_wakes(
                    a, tick, agent_cadence_multiplier,
                    employed_ids=wake_state["employed"],
                    event_triggered_ids=wake_state["event_triggered"],
                    unpriced_holder_ids=wake_state["unpriced_holders"]):
                out.append(a)
        return out

    def _wake_state(self, tick: int) -> dict[str, set[int]]:
        employed = {
            int(row["agent_id"])
            for row in self.store.query(
                "SELECT agent_id FROM employments WHERE status='active'")
        }
        event_triggered = {
            int(row["agent_id"])
            for row in self.store.query(
                "SELECT DISTINCT agent_id FROM memories "
                "WHERE tick>=? AND kind='observation' AND importance>=?",
                (tick - 1, self.event_wake_importance))
        }
        unpriced_holders: set[int] = set()
        if self.engine_semantics_version >= 7:
            unpriced_holders = {
                int(row["agent_id"])
                for row in self.store.query(
                    "SELECT DISTINCT s.holder_id AS agent_id FROM shares s "
                    "JOIN firms f ON f.id=s.firm_id "
                    "WHERE s.holder_type='agent' AND s.qty>0 "
                    "AND f.status='listed' "
                    "AND NOT EXISTS (SELECT 1 FROM trades t WHERE t.firm_id=f.id) "
                    "AND NOT EXISTS (SELECT 1 FROM metrics m "
                    " WHERE m.name='stock:' || f.id)")
            }
        return {
            "employed": employed,
            "event_triggered": event_triggered,
            "unpriced_holders": unpriced_holders,
        }

    def _interrupt_event_tags_by_agent(self, tick: int) -> dict[int, list[str]]:
        """Derive actor-visible domain event tags for selective interrupt mask matching."""
        tags_map: dict[int, set[str]] = {}
        min_tick = max(0, int(tick) - 1)
        obs_rows = self.store.query(
            "SELECT agent_id, entities_json, text FROM memories "
            "WHERE tick>=? AND kind='observation' AND importance>=?",
            (min_tick, self.event_wake_importance),
        )
        entity_prefix_map = {
            "bank:": "bank.observation",
            "firm:": "market.observation",
            "job:": "labor.observation",
            "gov:": "civic.observation",
            "court:": "legal.observation",
            "legal:": "legal.observation",
            "commons:": "social.observation",
        }
        keyword_domains = (
            ("bank.observation", ("bank", "deposit", "loan", "insolv", "run", "interest", "credit")),
            ("labor.observation", ("wage", "job", "hired", "fired", "payroll", "unemploy", "layoff", "work")),
            ("market.observation", ("price", "stock", "trade", "market", "auction", "goods", "share")),
            ("legal.observation", ("court", "trial", "lawsuit", "ruling", "verdict", "contract")),
            ("social.observation", ("commons", "post", "article", "rumor", "election", "vote")),
        )
        for row in obs_rows:
            aid = int(row["agent_id"])
            bucket = tags_map.setdefault(aid, set())
            bucket.add("observation.salient")
            raw_entities = load_json(row["entities_json"], []) or []
            if isinstance(raw_entities, list):
                for ent in raw_entities:
                    ent_s = str(ent or "").lower()
                    for prefix, tag in entity_prefix_map.items():
                        if ent_s.startswith(prefix):
                            bucket.add(tag)
            txt = str(row["text"] or "").lower()
            for tag, words in keyword_domains:
                if any(w in txt for w in words):
                    bucket.add(tag)

        ev_rows = self.store.query(
            "SELECT subject_id, kind FROM events "
            "WHERE tick>=? AND subject_type='agent' AND subject_id IS NOT NULL",
            (min_tick,),
        )
        for row in ev_rows:
            aid = int(row["subject_id"])
            kind = str(row["kind"] or "").strip().lower()
            if not kind:
                continue
            bucket = tags_map.setdefault(aid, set())
            bucket.add(f"event.{kind}")
            if any(k in kind for k in ("bank", "loan", "deposit", "liquidity")):
                bucket.add(f"bank.{kind}")
            if any(k in kind for k in ("wage", "job", "hire", "fire", "employ", "payroll")):
                bucket.add(f"labor.{kind}")
            if any(k in kind for k in ("trade", "goods", "order", "stock", "price", "auction", "market")):
                bucket.add(f"market.{kind}")
            if any(k in kind for k in ("legal", "court", "trial", "filing", "ruling")):
                bucket.add(f"legal.{kind}")
            if any(k in kind for k in ("commons", "comm_", "article", "election", "vote")):
                bucket.add(f"social.{kind}")

        return {aid: sorted(tag_set) for aid, tag_set in tags_map.items()}

    def _civic_wake(self, agent_id: int, role: str, tick: int) -> bool:
        if role == "permit_clerk":
            if self.store.query_one(
                "SELECT 1 FROM institution_tasks "
                "WHERE assigned_agent_id=? AND status='assigned' LIMIT 1",
                (int(agent_id),),
            ) is not None:
                return True
            if self.engine_semantics_version < 13:
                return False
            return self.store.query_one(
                "SELECT 1 FROM construction_permit_cases c "
                "JOIN agency_staff s ON s.agency_id=c.agency_id "
                "WHERE s.agent_id=? AND s.active=1 "
                "AND s.role_key='permit_clerk' "
                "AND s.region_id=c.region_id AND c.status='submitted' "
                "LIMIT 1",
                (int(agent_id),),
            ) is not None
        if self.store.query_one(
            "SELECT 1 FROM service_appointments "
            "WHERE applicant_agent_id=? AND scheduled_tick=? "
            "AND status='scheduled' LIMIT 1",
            (int(agent_id), int(tick)),
        ) is not None:
            return True
        if self.store.query_one(
            "SELECT 1 FROM service_cases WHERE applicant_agent_id=? "
            "AND outcome_event_id IS NOT NULL AND updated_tick BETWEEN ? AND ? "
            "LIMIT 1",
            (int(agent_id), max(0, int(tick) - 1), int(tick)),
        ) is not None:
            return True
        return self.store.query_one(
            "SELECT 1 FROM civic_authorizations "
            "WHERE holder_agent_id=? AND status='active' AND expiry_tick>=? "
            "LIMIT 1",
            (int(agent_id), int(tick)),
        ) is not None

    def _has_pending_liquidity_request(self) -> bool:
        return self.store.query_one(
            "SELECT 1 FROM liquidity_support_requests r "
            "JOIN banks b ON b.id=r.bank_id "
            "WHERE r.status='pending' AND b.status='open' "
            "ORDER BY r.request_event_id LIMIT 1") is not None

    def _citizen_wakes(
        self,
        a,
        tick: int,
        cadence_multiplier: int,
        *,
        employed_ids: set[int] | None = None,
        event_triggered_ids: set[int] | None = None,
        unpriced_holder_ids: set[int] | None = None,
    ) -> bool:
        agent_id = int(a["id"])
        # A listing cannot form its first price unless at least two holders see
        # the same book in the same session. Wake every holder while any of
        # their listed positions is still genuinely unpriced; the actors still
        # choose the bid/ask and therefore determine the price.
        if self.engine_semantics_version >= 7:
            holds_unpriced = (
                agent_id in unpriced_holder_ids
                if unpriced_holder_ids is not None
                else self._holds_unpriced_listing(agent_id)
            )
            if holds_unpriced:
                return True
        cadence = load_json(a["cadence_json"], {}) or {}
        act_every = max(1, int(cadence.get("act", self.base_act_every)) * max(1, cadence_multiplier))
        portfolio_every = max(1, int(cadence.get("portfolio", 7)) * max(1, cadence_multiplier))
        career_every = max(1, int(cadence.get("career", 30)) * max(1, cadence_multiplier))
        if self.engine_semantics_version >= 7 and bool(a["retired"]):
            news_every = max(1, int(cadence.get("news", self.retired_news_every))
                             * max(1, cadence_multiplier))
            if tick % news_every == agent_id % news_every:
                return True
        # Concern-specific cadences are independent wakeups, not annotations
        # that only matter when they happen to coincide with the base cadence.
        if tick % portfolio_every == agent_id % portfolio_every:
            return True
        if (not (self.engine_semantics_version >= 7 and bool(a["retired"]))
                and tick % career_every == agent_id % career_every):
            return True
        # Deterministic phase offset so wakeups spread evenly across ticks.
        if tick % act_every == agent_id % act_every:
            return True
        # Unemployed working-age agents search more actively.
        if not a["retired"] and a["health"] == "healthy":
            employed = (
                agent_id in employed_ids
                if employed_ids is not None
                else self.store.query_one(
                    "SELECT 1 FROM employments WHERE agent_id=? AND status='active'",
                    (agent_id,)) is not None
            )
            if not employed and tick % 2 == agent_id % 2:
                return True
        if event_triggered_ids is not None:
            return agent_id in event_triggered_ids
        return self._event_triggered(agent_id, tick)

    def _holds_unpriced_listing(self, agent_id: int) -> bool:
        return self.store.query_one(
            "SELECT 1 FROM shares s JOIN firms f ON f.id=s.firm_id "
            "WHERE s.holder_type='agent' AND s.holder_id=? AND s.qty>0 "
            "AND f.status='listed' "
            "AND NOT EXISTS (SELECT 1 FROM trades t WHERE t.firm_id=f.id) "
            "AND NOT EXISTS (SELECT 1 FROM metrics m WHERE m.name='stock:' || f.id) "
            "ORDER BY f.id LIMIT 1", (agent_id,)) is not None

    def _event_triggered(self, agent_id: int, tick: int) -> bool:
        row = self.store.query_one(
            "SELECT 1 FROM memories WHERE agent_id=? AND tick>=? AND kind='observation' "
            "AND importance >= ? LIMIT 1", (agent_id, tick - 1, self.event_wake_importance))
        return row is not None
