# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Public-event boundary shared by news, external agents, and end-of-run reporting.

The event spine also contains private beliefs, participant-control audit rows,
provider diagnostics, and other operational state.  Those records are valid
for local audit and replay, but they are never suitable inputs to a public
writer.  A positive allowlist keeps that boundary explicit as new event kinds
are added.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .semantics import PUBLIC_DISCLOSURE_AND_LABOR_SEMANTICS_VERSION


PUBLIC_REPORTABLE_EVENT_KINDS = frozenset({
    # World and exogenous public state.
    "genesis", "regions_initialized", "political_institutions_created",
    "institution_created", "quiet_day", "shock_fired", "shock_ended",
    "epidemic_started", "epidemic_ended",
    # Real-economy and firm outcomes.
    "production", "inventory_spoilage", "company_founded", "bankruptcy",
    "firm_bankruptcy", "firm_scandal", "firm_disclosure_published",
    "wage_missed", "benefits_paid", "death", "arrival",
    # Banking, credit, monetary policy, and markets.
    "bank_failure", "bank_run", "loan_default", "policy_rate_set",
    "liquidity_support_requested", "lolr_granted", "lolr_denied",
    "ipo", "ipo_book_opened", "ipo_book_closed", "ipo_listing_failed",
    "circuit_breaker", "currency_crisis", "fx_intervention",
    # Public law, politics, disclosure, and capital formation.
    "contract_executed", "obligation_breached", "legal_matter_filed",
    "legal_filing_submitted", "legal_decision_enforced", "matter_settled",
    "legal_notice_issued", "settlement_offered", "election_held",
    "federal_election_held", "bill_introduced", "bill_passed",
    "bill_enacted", "bill_vetoed", "lobbying_disclosed",
    "information_published", "claim_created", "rumor", "slant_directive",
    "vc_funded", "vc_writeoff", "merger_proposed", "merger_cleared",
    "merger_blocked",
})

PUBLIC_DISCLOSURE_EXTRA_EVENT_KINDS = frozenset({
    "bill_vote_passed",
})

PUBLIC_EVENT_PAYLOAD_KEYS = frozenset({
    "amount_cents", "awarded_cents", "bank_id", "bill_id", "candidate_id",
    "clearing_price_cents", "contract_id", "damages_cents", "disclosure_id",
    "duration_ticks", "election_id", "election_type", "equity_bps",
    "firm_id", "firm_name", "filing_id", "haircut_rate", "kind",
    "law_id", "matter_id", "multiplier", "notice_id", "offering_id",
    "outcome", "outlet", "outlet_id", "rate_bps", "remedy_type",
    "shares_issued", "shares_offered", "shares_sold", "shock_id", "status",
    "summary", "turnout", "units", "wage_cents", "winner_id",
    "winner_party_id",
})

PUBLIC_DISCLOSURE_EXTRA_KEYS = frozenset({
    # Policy rate numbers.
    "old_bps", "new_bps", "requested_bps", "via",
    # Bill details & summaries.
    "bill_key", "title", "origin_chamber", "chamber", "action_type",
    "effective_tick", "yes", "seats", "electorate", "next_status", "version",
    # Lobbyist disclosure identities.
    "activity_id", "lobbyist_agent_id", "lobbyist_name", "sponsor_type",
    "sponsor_id", "target_agent_id", "activity_type", "position",
})


def _expose_public_details(
    *,
    semantics_version: int | None = None,
    config: Mapping[str, Any] | None = None,
) -> bool:
    raw_version = semantics_version
    if raw_version is None and isinstance(config, Mapping):
        raw_version = config.get("engine_semantics_version")
    if raw_version is not None and not isinstance(raw_version, bool):
        try:
            if int(raw_version) >= PUBLIC_DISCLOSURE_AND_LABOR_SEMANTICS_VERSION:
                return True
        except (TypeError, ValueError):
            pass
    if isinstance(config, Mapping):
        info = config.get("information")
        if isinstance(info, Mapping) and bool(info.get("public_event_details", False)):
            return True
    return False


def public_reportable_event_kinds(
    *,
    semantics_version: int | None = None,
    config: Mapping[str, Any] | None = None,
) -> frozenset[str]:
    if _expose_public_details(semantics_version=semantics_version, config=config):
        return PUBLIC_REPORTABLE_EVENT_KINDS | PUBLIC_DISCLOSURE_EXTRA_EVENT_KINDS
    return PUBLIC_REPORTABLE_EVENT_KINDS


def is_public_reportable_event(
    kind: str,
    *,
    semantics_version: int | None = None,
    config: Mapping[str, Any] | None = None,
) -> bool:
    return str(kind) in public_reportable_event_kinds(
        semantics_version=semantics_version, config=config
    )


def public_event_payload(
    kind: str,
    payload: Any,
    *,
    semantics_version: int | None = None,
    config: Mapping[str, Any] | None = None,
) -> dict:
    """Return a bounded public projection for an allowlisted event payload."""
    if not is_public_reportable_event(
        kind, semantics_version=semantics_version, config=config
    ) or not isinstance(payload, dict):
        return {}
    allowed_keys = (
        PUBLIC_EVENT_PAYLOAD_KEYS | PUBLIC_DISCLOSURE_EXTRA_KEYS
        if _expose_public_details(semantics_version=semantics_version, config=config)
        else PUBLIC_EVENT_PAYLOAD_KEYS
    )
    out: dict[str, Any] = {}
    for key in sorted(allowed_keys):
        if key not in payload:
            continue
        value = payload[key]
        if value is None or isinstance(value, (bool, int, float)):
            out[key] = value
        elif isinstance(value, str):
            out[key] = value.replace("\x00", "")[:160]
    return out
