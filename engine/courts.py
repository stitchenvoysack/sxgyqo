# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Bounded multi-turn adversarial courtroom trials and searchable judicial precedent (Semantics 29+).

Orchestrates structured 3-turn proceedings (plaintiff counsel -> defense counsel
-> judicial opinion) grounded in admitted ledger/event evidence and prior
`legal_precedents`, settling all enforceable remedies atomically through
`LegalInstitution.issue_decision` and `engine/ledger.py`.
"""
from __future__ import annotations

import json
from typing import Any

from .legal import DECISION_ROLES
from .semantics import LIVING_CIVILIZATION_SEMANTICS_VERSION


class CourtSystem:
    """Adversarial courtroom docket, trial transcripts, and precedent index."""

    def __init__(self, economy: Any):
        self.e = economy
        self.store = economy.store

    def enabled(self) -> bool:
        return (
            int(self.e.engine_semantics_version) >= LIVING_CIVILIZATION_SEMANTICS_VERSION
            and bool(self.e.legal.enabled)
        )

    def query_precedents(self, claim_type: str | None = None, *, limit: int = 10) -> list[dict[str, Any]]:
        bounded = max(1, min(int(limit), 50))
        if claim_type:
            rows = self.store.query(
                "SELECT * FROM legal_precedents WHERE claim_type=? ORDER BY decided_tick DESC, id DESC LIMIT ?",
                (str(claim_type), bounded),
            )
        else:
            rows = self.store.query(
                "SELECT * FROM legal_precedents ORDER BY decided_tick DESC, id DESC LIMIT ?",
                (bounded,),
            )
        return [dict(r) for r in rows]

    def trial_transcript(self, matter_id: int) -> list[dict[str, Any]]:
        rows = self.store.query(
            "SELECT t.*, a.name AS speaker_name, a.occupation AS speaker_occupation "
            "FROM court_trial_turns t JOIN agents a ON a.id=t.speaker_agent_id "
            "WHERE t.matter_id=? ORDER BY t.turn_index ASC",
            (int(matter_id),),
        )
        out = []
        for row in rows:
            item = dict(row)
            item["cited_event_ids"] = json.loads(str(item.pop("cited_event_ids_json", "[]") or "[]"))
            item["precedent_ids"] = json.loads(str(item.pop("precedent_ids_json", "[]") or "[]"))
            out.append(item)
        return out

    def _pick_lawyer(self, exclude_ids: set[int]) -> int | None:
        # Prefer citizens with a major_law university credential, then occupation='lawyer'.
        placeholders = ",".join("?" for _ in exclude_ids) if exclude_ids else "0"
        params = tuple(sorted(exclude_ids)) if exclude_ids else ()
        where_excl = f"AND a.id NOT IN ({placeholders})" if exclude_ids else ""
        md_row = self.store.query_one(
            f"SELECT a.id FROM agents a "
            f"JOIN education_credentials ec ON ec.student_id=a.id "
            f"JOIN education_curricula c ON c.id=ec.curriculum_id "
            f"WHERE a.alive=1 AND c.curriculum_key='major_law' {where_excl} ORDER BY a.id LIMIT 1",
            params,
        )
        if md_row is not None:
            return int(md_row["id"])
        lawyer_row = self.store.query_one(
            f"SELECT a.id FROM agents a WHERE a.alive=1 "
            f"AND (lower(COALESCE(a.occupation,''))='lawyer' OR a.role='lawyer') "
            f"{where_excl} ORDER BY a.id LIMIT 1",
            params,
        )
        return int(lawyer_row["id"]) if lawyer_row is not None else None

    def _pick_judge(self, tick: int, actor_id: int, matter: Any) -> int | None:
        authority = getattr(self.e.legal, "authority", None)

        def _eligible(candidate_id: int) -> bool:
            if authority is None or not bool(authority.enabled):
                return True
            return bool(authority.assess(tick, candidate_id, matter).get("eligible"))

        actor = self.store.query_one("SELECT id, role, alive FROM agents WHERE id=?", (int(actor_id),))
        if actor and actor["alive"] and str(actor["role"] or "") in DECISION_ROLES:
            if _eligible(int(actor["id"])):
                return int(actor["id"])
        role_list = ",".join(f"'{r}'" for r in sorted(DECISION_ROLES))
        rows = self.store.query(
            f"SELECT id FROM agents WHERE alive=1 AND role IN ({role_list}) "
            f"ORDER BY CASE role WHEN 'judge' THEN 0 WHEN 'regulator' THEN 1 ELSE 2 END, id"
        )
        for row in rows:
            cid = int(row["id"])
            if _eligible(cid):
                return cid
        return None

    def _party_actor_id(self, party_type: str, party_id: int) -> int | None:
        if party_type == "agent":
            row = self.store.query_one("SELECT id FROM agents WHERE id=? AND alive=1", (party_id,))
            return int(row["id"]) if row else None
        if party_type == "firm":
            row = self.store.query_one("SELECT founder_agent_id FROM firms WHERE id=?", (party_id,))
            return int(row["founder_agent_id"]) if row and row["founder_agent_id"] else None
        return None

    def conduct_trial(self, tick: int, actor_id: int, action: dict[str, Any]) -> dict[str, Any]:
        """Run a bounded 3-turn adversarial court trial, settle remedies, and record precedent."""
        if not self.enabled():
            return {"ok": False, "reason": "conduct_trial requires Semantics 29 and enabled legal institution"}
        matter_id = int(action["matter_id"])
        matter = self.store.query_one("SELECT * FROM legal_matters WHERE id=?", (matter_id,))
        if not matter:
            return {"ok": False, "reason": "legal matter not found"}
        if matter["status"] in {"decided", "dismissed", "settled"}:
            existing_dec = self.store.query_one("SELECT * FROM legal_decisions WHERE matter_id=?", (matter_id,))
            if existing_dec:
                return {
                    "ok": True,
                    "matter_id": matter_id,
                    "decision_id": int(existing_dec["id"]),
                    "outcome": str(existing_dec["outcome"]),
                    "transcript": self.trial_transcript(matter_id),
                    "idempotent_retry": True,
                }
            return {"ok": False, "reason": "matter is already closed"}

        # Ensure authorized actor (judge/regulator, party, or counsel).
        claimant_agent = self._party_actor_id(str(matter["claimant_type"]), int(matter["claimant_id"]))
        respondent_agent = self._party_actor_id(str(matter["respondent_type"]), int(matter["respondent_id"]))
        actor_row = self.store.query_one("SELECT id, role, occupation, alive FROM agents WHERE id=?", (int(actor_id),))
        if not actor_row or not actor_row["alive"]:
            return {"ok": False, "reason": "living actor required"}
        is_decision_official = str(actor_row["role"] or "") in DECISION_ROLES
        is_party = int(actor_id) in {claimant_agent, respondent_agent}
        is_lawyer = str(actor_row["occupation"] or "").lower() == "lawyer" or str(actor_row["role"] or "") == "lawyer"
        if not (is_decision_official or is_party or is_lawyer):
            return {"ok": False, "reason": "only a judge, regulator, party, or counsel may convene a trial"}

        judge_id = self._pick_judge(tick, actor_id, matter)
        if judge_id is None:
            return {"ok": False, "reason": "no living judge or authorized magistrate available"}

        used_ids = {judge_id}
        plaintiff_counsel = self._pick_lawyer(used_ids) or claimant_agent or int(actor_id)
        used_ids.add(plaintiff_counsel)
        defense_counsel = self._pick_lawyer(used_ids) or respondent_agent or int(actor_id)

        # Gather admitted evidence and validate any newly cited event IDs before entering the savepoint.
        admitted = set(self.e.legal._admitted_evidence(matter_id))
        supplied_evidence = [int(eid) for eid in (action.get("evidence_event_ids") or []) if int(eid) > 0]
        new_eids: list[int] = []
        if supplied_evidence:
            placeholders = ",".join("?" for _ in supplied_evidence)
            valid_events = {
                int(r["id"])
                for r in self.store.query(f"SELECT id FROM events WHERE id IN ({placeholders})", tuple(supplied_evidence))
            }
            if valid_events != set(supplied_evidence):
                return {"ok": False, "reason": "trial cites missing evidence_event_ids"}
            new_eids = sorted(valid_events - admitted)
            admitted |= set(new_eids)

        prior_precedents = self.query_precedents(str(matter["claim_type"]), limit=3)
        precedent_ids = [int(p["id"]) for p in prior_precedents]
        cited_sorted = sorted(admitted)

        # Determine outcome and remedy deterministically from admitted evidence + requested remedy.
        requested_remedy = json.loads(str(matter["requested_remedy_json"] or "{}"))
        requested_outcome = action.get("outcome")
        if requested_outcome in {"claimant", "respondent", "dismissed"}:
            outcome = str(requested_outcome)
        else:
            outcome = "claimant" if cited_sorted else "dismissed"
        if outcome == "claimant" and not cited_sorted:
            return {"ok": False, "reason": "claimant verdict requires admitted evidence"}

        if outcome == "claimant":
            remedy = dict(action.get("remedy") or requested_remedy or {"type": "none"})
        else:
            remedy = {"type": "dismissal" if outcome == "dismissed" else "none"}

        plaintiff_arg = str(
            action.get("plaintiff_argument")
            or f"Counsel for {matter['claimant_type']} #{matter['claimant_id']} asserts {matter['claim_type']} "
               f"supported by {len(cited_sorted)} admitted record(s) and {len(precedent_ids)} prior precedent(s)."
        )[:2000]
        defense_arg = str(
            action.get("defense_argument")
            or f"Counsel for {matter['respondent_type']} #{matter['respondent_id']} contests liability on "
               f"{matter['claim_type']} and asks the court to limit remedies strictly to proven ledger harm."
        )[:2000]
        holding = str(
            action.get("judge_opinion")
            or f"After hearing both counsel and reviewing {len(cited_sorted)} admitted event(s) and "
               f"{len(precedent_ids)} precedent(s), the court rules for {outcome} "
               f"(remedy: {remedy.get('type', 'none')})."
        )[:2000]

        turns_spec = (
            (1, "plaintiff_counsel", plaintiff_counsel, plaintiff_arg),
            (2, "defense_counsel", defense_counsel, defense_arg),
            (3, "judge", judge_id, holding),
        )
        try:
            with self.store.savepoint("conduct_adversarial_trial"):
                if new_eids:
                    self.store.insert(
                        "legal_filings",
                        matter_id=matter_id,
                        tick=tick,
                        filer_type=str(matter["claimant_type"]),
                        filer_id=int(matter["claimant_id"]),
                        filing_type="evidence",
                        body="Evidence admitted during adversarial trial proceedings.",
                        evidence_event_ids_json=json.dumps(new_eids),
                        admitted=1,
                        model_call_id=None,
                        rationale_summary="trial evidence admission",
                    )
                if matter["status"] == "filed":
                    self.store.update("legal_matters", matter_id, status="hearing")
                for idx, role, speaker_id, arg_text in turns_spec:
                    ev_id = self.store.log_event(
                        tick,
                        "court_trial_turn_recorded",
                        {
                            "matter_id": matter_id,
                            "turn_index": idx,
                            "role": role,
                            "speaker_agent_id": speaker_id,
                            "cited_event_count": len(cited_sorted),
                            "precedent_ids": precedent_ids,
                        },
                        phase="EXECUTION",
                        subject_type="legal_matter",
                        subject_id=matter_id,
                        importance=1.6,
                    )
                    self.store.insert(
                        "court_trial_turns",
                        matter_id=matter_id,
                        turn_index=idx,
                        role=role,
                        speaker_agent_id=speaker_id,
                        argument_text=arg_text,
                        cited_event_ids_json=json.dumps(cited_sorted),
                        precedent_ids_json=json.dumps(precedent_ids),
                        tick=tick,
                        created_event_id=ev_id,
                    )

                decision_res = self.e.legal.issue_decision(
                    tick,
                    judge_id,
                    {
                        "matter_id": matter_id,
                        "outcome": outcome,
                        "findings": [holding],
                        "evidence_event_ids": cited_sorted,
                        "remedy": remedy,
                        "rationale_summary": holding[:500],
                    },
                )
                if not decision_res.get("ok"):
                    raise ValueError(str(decision_res.get("reason") or "legal decision failed"))

                decision_id = int(decision_res["decision_id"])
                precedent_id = self.store.insert(
                    "legal_precedents",
                    matter_id=matter_id,
                    decision_id=decision_id,
                    claim_type=str(matter["claim_type"]),
                    holding_summary=holding[:500],
                    outcome=outcome,
                    remedy_type=str(remedy.get("type", "none")),
                    judge_agent_id=judge_id,
                    decided_tick=tick,
                )
                self.store.log_event(
                    tick,
                    "legal_precedent_established",
                    {
                        "precedent_id": precedent_id,
                        "matter_id": matter_id,
                        "decision_id": decision_id,
                        "claim_type": str(matter["claim_type"]),
                        "outcome": outcome,
                        "remedy_type": str(remedy.get("type", "none")),
                        "judge_agent_id": judge_id,
                    },
                    phase="EXECUTION",
                    subject_type="legal_matter",
                    subject_id=matter_id,
                    importance=2.4,
                )
        except ValueError as exc:
            return {"ok": False, "reason": str(exc)}

        return {
            "ok": True,
            "matter_id": matter_id,
            "decision_id": decision_id,
            "precedent_id": precedent_id,
            "outcome": outcome,
            "remedy": remedy,
            "enforcement": decision_res.get("enforcement"),
            "transcript": self.trial_transcript(matter_id),
        }
