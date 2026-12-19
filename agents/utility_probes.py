"""Quantized dry-run CRRA/CARA/Linear utility probes (Spec 03 / Doxa adapted).

Strictly read-only advisory math operating over integer-cent balances:
- Guards Doxa's -1e9 cliff when wealth <= 0 via ``max(1, wealth_cents)``.
- Handles CRRA ``eta == 1.0`` via ``math.log(w)``.
- Overflow-safe CARA exponent clamped to ``[-700, 700]`` on dollars scale.
- Deterministic integer milli-util delta (zero float drift in DecisionMenu JSON).
"""
from __future__ import annotations

import math
from typing import Any

SUPPORTED_UTILITY_MODELS = frozenset({"linear", "crra", "cara"})


def validate_utility_probes_config(config: dict[str, Any] | None) -> dict[str, Any]:
    raw = ((config or {}).get("cognition") or {}).get("utility_probes") or {}
    enabled = bool(raw.get("enabled", False))
    model = str(raw.get("default_model", "crra") or "crra").strip().lower()
    if model not in SUPPORTED_UTILITY_MODELS:
        raise ValueError(f"unsupported cognition.utility_probes.default_model: {model!r}")
    eta = raw.get("default_eta", 1.5)
    if isinstance(eta, bool) or not isinstance(eta, (int, float)) or not math.isfinite(float(eta)) or not (0.0 <= float(eta) <= 10.0):
        raise ValueError("cognition.utility_probes.default_eta must be finite in [0.0, 10.0]")
    rho = raw.get("default_rho", 0.0001)
    if isinstance(rho, bool) or not isinstance(rho, (int, float)) or not math.isfinite(float(rho)) or not (1e-7 <= float(rho) <= 1.0):
        raise ValueError("cognition.utility_probes.default_rho must be finite in [1e-7, 1.0]")
    buf = raw.get("reserve_buffer_months", 3)
    if isinstance(buf, bool) or not isinstance(buf, int) or not (0 <= buf <= 24):
        raise ValueError("cognition.utility_probes.reserve_buffer_months must be int in [0, 24]")
    return {
        "enabled": enabled,
        "default_model": model,
        "default_eta": float(eta),
        "default_rho": float(rho),
        "reserve_buffer_months": buf,
    }


def compute_utility_dollars(
    wealth_cents: int,
    *,
    model: str = "crra",
    eta: float = 1.5,
    rho: float = 0.0001,
) -> float:
    """Compute scalar utility over positive integer-cent wealth (dollars scale)."""
    w = max(1, int(wealth_cents)) / 100.0
    if model == "linear":
        return w
    if model == "crra":
        if abs(float(eta) - 1.0) < 1e-6:
            return math.log(w)
        return (w ** (1.0 - float(eta))) / (1.0 - float(eta))
    if model == "cara":
        exponent = max(-700.0, min(700.0, -float(rho) * w))
        return -math.exp(exponent) / max(1e-9, float(rho))
    raise ValueError(f"unsupported utility model: {model}")


def evaluate_candidate_utility_delta_milli(
    wealth_cents: int,
    delta_cents: int,
    *,
    model: str = "crra",
    eta: float = 1.5,
    rho: float = 0.0001,
) -> dict[str, Any]:
    """Return quantized integer milli-util delta and floor status."""
    post_cents = int(wealth_cents) + int(delta_cents)
    u0 = compute_utility_dollars(wealth_cents, model=model, eta=eta, rho=rho)
    u1 = compute_utility_dollars(post_cents, model=model, eta=eta, rho=rho)
    raw_delta = u1 - u0
    delta_milli = int(round(raw_delta * 1000.0)) if math.isfinite(raw_delta) else 0
    return {
        "utility_model": model,
        "utility_delta_milli": delta_milli,
        "post_wealth_below_floor": post_cents <= 0,
        "risk_label": "CONSERVATIVE" if eta >= 2.0 else ("MODERATE" if eta >= 1.0 else "AGGRESSIVE"),
    }


def liquidity_advisory(
    remaining_cash_cents: int,
    reserve_floor_cents: int,
    *,
    monthly_spend_estimate_cents: int = 0,
    reserve_buffer_months: int = 3,
) -> str:
    """Classify post-action cash liquidity relative to reserve floor and buffer."""
    rem = int(remaining_cash_cents)
    floor = max(0, int(reserve_floor_cents))
    buffer_target = max(floor, int(monthly_spend_estimate_cents) * max(0, int(reserve_buffer_months)))
    if rem <= 0:
        return "BANKRUPT_FLOOR"
    if rem < floor:
        return "BELOW_RESERVE_FLOOR"
    if buffer_target > 0 and rem < buffer_target:
        return "THIN_BUFFER"
    return "COMFORTABLE"
