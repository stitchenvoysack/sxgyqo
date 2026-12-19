# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Progressive bracket taxation, integer rebate apportionment & online Saez estimator (Spec 04 / v039).

Adapted from AI Economist redistribution mechanics with:
- Payroll-only tax base (never total wealth deltas).
- Strictly capped marginal slice widths (prevents stacked >100% rates).
- Exact integer-cent floor/largest-remainder rebate apportionment (zero float coin leakage).
- Deterministic online Saez elasticity estimation (zero RNG warmup, closed-form 2x2 OLS).
- Immutable append-only audit rows in ``fiscal_saez_state`` and ``fiscal_tax_schedules``.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any, Literal, Sequence

from engine.semantics import UnsupportedEngineSemantics, is_external_research_semantics

TaxRegime = Literal["flat", "us_federal_2018_scaled", "fixed_brackets", "saez"]
RebateMode = Literal["none", "equal_floor_gov_retains", "largest_remainder"]

SUPPORTED_REGIMES = frozenset({"flat", "us_federal_2018_scaled", "fixed_brackets", "saez"})
SUPPORTED_REBATE_MODES = frozenset({"none", "equal_floor_gov_retains", "largest_remainder"})
ALLOWED_FISCAL_KEYS = frozenset({
    "regime",
    "brackets",
    "us_fed_scale_factor",
    "saez_ema_alpha",
    "saez_min_samples",
    "saez_min_tau_std",
    "rebate_mode",
})

US_FEDERAL_2018_SINGLE_FILER_BRACKETS: tuple[tuple[int, int], ...] = (
    (0, 1000),
    (970_000, 1200),
    (3_947_500, 2200),
    (8_420_000, 2400),
    (16_072_500, 3200),
    (20_410_000, 3500),
    (51_030_000, 3700),
)


@dataclass(frozen=True)
class TaxBracket:
    cutoff_cents: int
    rate_bps: int


@dataclass(frozen=True)
class SaezEstimate:
    sample_count: int
    tau_std: float
    instant_elasticity: float | None
    ema_elasticity: float
    log_z0: float
    status: Literal["warmup_insufficient_samples", "degenerate_tau_std", "estimated"]
    derived_rates_bps: tuple[int, ...]


def _strict_int(value: Any, name: str, lo: int | None = None, hi: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if lo is not None and value < lo:
        raise ValueError(f"{name} must be >= {lo}")
    if hi is not None and value > hi:
        raise ValueError(f"{name} must be <= {hi}")
    return value


def _strict_float(value: Any, name: str, lo: float | None = None, hi: float | None = None, *, strict_lo: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be a finite number")
    if lo is not None and (out <= lo if strict_lo else out < lo):
        op = ">" if strict_lo else ">="
        raise ValueError(f"{name} must be {op} {lo}")
    if hi is not None and out > hi:
        raise ValueError(f"{name} must be <= {hi}")
    return out


def validate_fiscal_policy_config(
    raw: dict[str, Any] | None,
    *,
    engine_semantics_version: int = 30,
) -> dict[str, Any]:
    cfg = raw or {}
    if not isinstance(cfg, dict):
        raise ValueError("fiscal_policy must be a mapping")
    unknown = set(cfg.keys()) - ALLOWED_FISCAL_KEYS
    if unknown:
        raise ValueError(f"unknown fiscal_policy keys: {sorted(unknown)}")
    regime = str(cfg.get("regime", "flat") or "flat").strip()
    if regime not in SUPPORTED_REGIMES:
        raise ValueError(f"unsupported fiscal_policy.regime: {regime!r}")
    rebate_mode = str(cfg.get("rebate_mode", "none") or "none").strip()
    if rebate_mode not in SUPPORTED_REBATE_MODES:
        raise ValueError(f"unsupported fiscal_policy.rebate_mode: {rebate_mode!r}")
    scale_factor = _strict_float(cfg.get("us_fed_scale_factor", 1.0), "fiscal_policy.us_fed_scale_factor", lo=0.0, strict_lo=True)
    ema_alpha = _strict_float(cfg.get("saez_ema_alpha", 0.02), "fiscal_policy.saez_ema_alpha", lo=0.0, hi=1.0, strict_lo=True)
    min_samples = _strict_int(cfg.get("saez_min_samples", 10), "fiscal_policy.saez_min_samples", lo=10)
    min_tau_std = _strict_float(cfg.get("saez_min_tau_std", 1e-6), "fiscal_policy.saez_min_tau_std", lo=0.0, strict_lo=True)

    raw_brackets = cfg.get("brackets") or []
    brackets: list[TaxBracket] = []
    if not isinstance(raw_brackets, list):
        raise ValueError("fiscal_policy.brackets must be a list")
    if regime == "fixed_brackets":
        if not raw_brackets:
            raise ValueError("fiscal_policy.brackets must be non-empty when regime='fixed_brackets'")
        prev_cutoff = -1
        for idx, item in enumerate(raw_brackets):
            if not isinstance(item, dict):
                raise ValueError(f"fiscal_policy.brackets[{idx}] must be a mapping")
            cutoff = _strict_int(item.get("cutoff_cents"), f"brackets[{idx}].cutoff_cents", lo=0)
            rate = _strict_int(item.get("rate_bps"), f"brackets[{idx}].rate_bps", lo=0, hi=10_000)
            if idx == 0 and cutoff != 0:
                raise ValueError("fiscal_policy.brackets[0].cutoff_cents must be 0")
            if cutoff <= prev_cutoff:
                raise ValueError("fiscal_policy.brackets cutoff_cents must be strictly ascending")
            prev_cutoff = cutoff
            brackets.append(TaxBracket(cutoff_cents=cutoff, rate_bps=rate))

    if (regime != "flat" or rebate_mode != "none") and not is_external_research_semantics(engine_semantics_version):
        raise UnsupportedEngineSemantics(
            f"fiscal_policy regime={regime!r} / rebate_mode={rebate_mode!r} requires engine_semantics_version >= 30"
        )

    return {
        "regime": regime,
        "brackets": tuple(brackets),
        "us_fed_scale_factor": scale_factor,
        "saez_ema_alpha": ema_alpha,
        "saez_min_samples": min_samples,
        "saez_min_tau_std": min_tau_std,
        "rebate_mode": rebate_mode,
    }


def scale_us_federal_2018_brackets(scale_factor: float) -> tuple[TaxBracket, ...]:
    factor = _strict_float(scale_factor, "us_fed_scale_factor", lo=0.0, strict_lo=True)
    out: list[TaxBracket] = []
    prev = -1
    for idx, (cutoff, rate) in enumerate(US_FEDERAL_2018_SINGLE_FILER_BRACKETS):
        scaled = 0 if idx == 0 else max(prev + 1, int(round(cutoff / factor)))
        prev = scaled
        out.append(TaxBracket(cutoff_cents=scaled, rate_bps=rate))
    return tuple(out)


def compute_progressive_tax_cents(
    gross_cents: int,
    brackets: Sequence[TaxBracket],
) -> tuple[int, int]:
    """Return ``(tax_cents, marginal_rate_bps)`` strictly in integer arithmetic."""
    gross = _strict_int(gross_cents, "gross_cents")
    if gross <= 0 or not brackets:
        return 0, brackets[0].rate_bps if brackets else 0
    total_tax = 0
    marginal_bps = brackets[0].rate_bps
    for idx, b in enumerate(brackets):
        if gross <= b.cutoff_cents:
            break
        upper = brackets[idx + 1].cutoff_cents if idx + 1 < len(brackets) else gross
        slice_cents = min(upper, gross) - b.cutoff_cents
        if slice_cents > 0:
            total_tax += (slice_cents * b.rate_bps) // 10_000
            marginal_bps = b.rate_bps
    return min(gross, total_tax), marginal_bps


def apportion_rebate_cents(
    revenue_cents: int,
    recipient_agent_ids: Sequence[int],
    mode: RebateMode,
) -> tuple[dict[int, int], int]:
    """Allocate collected tax pool deterministically; returns ``(payouts, retained_gov_cents)``."""
    pool = max(0, int(revenue_cents))
    ids = sorted({int(aid) for aid in recipient_agent_ids})
    if mode == "none" or pool == 0 or not ids:
        return {}, pool
    if mode not in {"equal_floor_gov_retains", "largest_remainder"}:
        raise ValueError(f"unsupported rebate mode: {mode!r}")
    n = len(ids)
    base, rem = divmod(pool, n)
    payouts = {aid: base for aid in ids}
    if mode == "equal_floor_gov_retains":
        return payouts, rem
    # largest_remainder: equal shares -> identical remainders -> ascending agent_id gets +1 cent.
    for aid in ids[:rem]:
        payouts[aid] += 1
    return payouts, 0


def estimate_saez_schedule(
    observations: Sequence[tuple[int, int]],
    cutoffs_cents: Sequence[int],
    *,
    prev_ema_elasticity: float = 0.25,
    prev_rates_bps: Sequence[int] | None = None,
    alpha: float = 0.02,
    min_samples: int = 10,
    min_tau_std: float = 1e-6,
    min_bps: int = 0,
    max_bps: int = 6000,
) -> SaezEstimate:
    """Deterministic online Saez elasticity OLS & optimal marginal schedule estimator."""
    valid = [(int(z), int(tau)) for z, tau in observations if int(z) > 0 and 0 <= int(tau) < 10_000]
    fallback_rates = tuple(
        int(r) for r in (prev_rates_bps if prev_rates_bps is not None else [b[1] for b in US_FEDERAL_2018_SINGLE_FILER_BRACKETS[: len(cutoffs_cents)]])
    )
    if len(valid) < min_samples:
        return SaezEstimate(
            sample_count=len(valid),
            tau_std=0.0,
            instant_elasticity=None,
            ema_elasticity=float(prev_ema_elasticity),
            log_z0=0.0,
            status="warmup_insufficient_samples",
            derived_rates_bps=fallback_rates,
        )
    tau_decs = [tau / 10_000.0 for _, tau in valid]
    mean_tau = sum(tau_decs) / len(tau_decs)
    tau_std = math.sqrt(sum((t - mean_tau) ** 2 for t in tau_decs) / len(tau_decs))
    if tau_std < min_tau_std:
        return SaezEstimate(
            sample_count=len(valid),
            tau_std=tau_std,
            instant_elasticity=None,
            ema_elasticity=float(prev_ema_elasticity),
            log_z0=0.0,
            status="degenerate_tau_std",
            derived_rates_bps=fallback_rates,
        )

    # Closed-form 2x2 OLS: Y = log(z_dollars), X = [log(1 - tau), 1.0]
    xs = [math.log(max(1.0 - t, 1e-9)) for t in tau_decs]
    ys = [math.log(max(z / 100.0, 1e-9)) for z, _ in valid]
    n = float(len(xs))
    s_xx = sum(x * x for x in xs)
    s_x = sum(xs)
    s_xy = sum(x * y for x, y in zip(xs, ys))
    s_y = sum(ys)
    det = s_xx * n - s_x * s_x
    if abs(det) < 1e-12 or not math.isfinite(det):
        return SaezEstimate(
            sample_count=len(valid),
            tau_std=tau_std,
            instant_elasticity=None,
            ema_elasticity=float(prev_ema_elasticity),
            log_z0=0.0,
            status="degenerate_tau_std",
            derived_rates_bps=fallback_rates,
        )
    slope = (n * s_xy - s_x * s_y) / det
    intercept = (s_xx * s_y - s_x * s_xy) / det
    if not (math.isfinite(slope) and math.isfinite(intercept)):
        return SaezEstimate(
            sample_count=len(valid),
            tau_std=tau_std,
            instant_elasticity=None,
            ema_elasticity=float(prev_ema_elasticity),
            log_z0=0.0,
            status="degenerate_tau_std",
            derived_rates_bps=fallback_rates,
        )
    instant_elas = max(0.0, float(slope))
    ema_elas = float(alpha) * instant_elas + (1.0 - float(alpha)) * float(prev_ema_elasticity)

    incomes = sorted(z for z, _ in valid)
    total_n = len(incomes)
    inv_weights = [1.0 / max(1.0, float(z)) for z in incomes]
    mean_inv_w = sum(inv_weights) / total_n
    derived: list[int] = []
    for idx, c in enumerate(cutoffs_cents):
        above = [z for z in incomes if z >= c]
        if not above:
            g_z = 0.0
            a_z = 1.0
        else:
            p_ge = len(above) / total_n
            g_z = (sum(1.0 / max(1.0, float(z)) for z in above) / len(above)) / max(mean_inv_w, 1e-12)
            if idx + 1 < len(cutoffs_cents):
                upper = cutoffs_cents[idx + 1]
                width = max(1, upper - c)
                in_bin = [z for z in incomes if c <= z < upper]
                p_bin = len(in_bin) / total_n
                a_z = (max(1.0, float(c)) * p_bin) / max(p_ge * width, 1e-9)
            else:
                z_mean = sum(above) / len(above)
                a_z = z_mean / max(z_mean - float(c), 1e-9)
        num = max(0.0, 1.0 - g_z)
        denom = num + a_z * ema_elas + 1e-9
        tau = num / denom
        rate = max(int(min_bps), min(int(max_bps), int(round(tau * 10_000.0))))
        derived.append(rate)

    return SaezEstimate(
        sample_count=len(valid),
        tau_std=tau_std,
        instant_elasticity=instant_elas,
        ema_elasticity=ema_elas,
        log_z0=float(intercept),
        status="estimated",
        derived_rates_bps=tuple(derived),
    )


def _sha256_json(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class FiscalPolicyService:
    """Manage active progressive tax schedules & immutable Saez snapshots."""

    def __init__(self, store: Any, raw_config: dict[str, Any] | None = None, *, engine_semantics_version: int = 30):
        self.store = store
        self.engine_semantics_version = int(engine_semantics_version)
        self.cfg = validate_fiscal_policy_config(raw_config, engine_semantics_version=self.engine_semantics_version)
        self._base_cfg = dict(self.cfg)
        self._has_tables_cache: bool | None = None
        self._has_rule_revisions_cache: bool | None = None

    def _has_rule_revisions_table(self) -> bool:
        if self._has_rule_revisions_cache is None:
            row = self.store.query_one(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rule_revisions'"
            )
            self._has_rule_revisions_cache = row is not None
        return self._has_rule_revisions_cache

    def _effective_governed_float(self, rule_key: str, cfg_key: str) -> float:
        """Read governed fiscal parameter from active SQLite rule_revisions (rollback-safe)."""
        if self._has_rule_revisions_table():
            row = self.store.query_one(
                "SELECT new_value_json FROM rule_revisions "
                "WHERE rule_key=? AND status='active' "
                "ORDER BY applied_tick DESC, effective_tick DESC, id DESC LIMIT 1",
                (rule_key,),
            )
            if row is not None:
                try:
                    val = float(json.loads(str(row["new_value_json"])))
                    if math.isfinite(val) and val > 0.0:
                        return val
                except (TypeError, ValueError, json.JSONDecodeError):
                    pass
            return float(self._base_cfg[cfg_key])
        return float(self.cfg[cfg_key])

    def has_tables(self) -> bool:
        if self._has_tables_cache is None:
            r1 = self.store.query_one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fiscal_tax_schedules'")
            r2 = self.store.query_one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fiscal_saez_state'")
            self._has_tables_cache = r1 is not None and r2 is not None
        return self._has_tables_cache

    def active_brackets(self) -> tuple[TaxBracket, ...]:
        regime = self.cfg["regime"]
        if regime == "flat":
            return ()
        if self.has_tables():
            row = self.store.query_one(
                "SELECT cutoffs_cents_json, rates_bps_json FROM fiscal_tax_schedules "
                "ORDER BY effective_tick DESC, id DESC LIMIT 1"
            )
            if row is not None:
                cutoffs = json.loads(str(row["cutoffs_cents_json"]))
                rates = json.loads(str(row["rates_bps_json"]))
                return tuple(TaxBracket(int(c), int(r)) for c, r in zip(cutoffs, rates))
        if regime == "fixed_brackets":
            return self.cfg["brackets"]
        scale_factor = self._effective_governed_float("fiscal_policy.us_fed_scale_factor", "us_fed_scale_factor")
        return scale_us_federal_2018_brackets(scale_factor)

    def brackets_at(self, tick: int) -> tuple[TaxBracket, ...]:
        regime = self.cfg["regime"]
        if regime == "flat":
            return ()
        if self.has_tables():
            row = self.store.query_one(
                "SELECT cutoffs_cents_json, rates_bps_json FROM fiscal_tax_schedules "
                "WHERE effective_tick <= ? ORDER BY effective_tick DESC, id DESC LIMIT 1",
                (int(tick),),
            )
            if row is not None:
                cutoffs = json.loads(str(row["cutoffs_cents_json"]))
                rates = json.loads(str(row["rates_bps_json"]))
                return tuple(TaxBracket(int(c), int(r)) for c, r in zip(cutoffs, rates))
        if regime == "fixed_brackets":
            return self.cfg["brackets"]
        scale_factor = self._effective_governed_float("fiscal_policy.us_fed_scale_factor", "us_fed_scale_factor")
        return scale_us_federal_2018_brackets(scale_factor)

    def marginal_rate_bps_at(self, tick: int, gross_cents: int) -> int:
        brackets = self.brackets_at(tick)
        if not brackets:
            return max(0, min(10_000, int(self.store.metric_latest("tax_rate_bps", 0))))
        _tax, marginal_bps = compute_progressive_tax_cents(gross_cents, brackets)
        return marginal_bps

    def compute_withholding(self, gross_cents: int) -> tuple[int, int]:
        brackets = self.active_brackets()
        if not brackets:
            rate = max(0, min(10_000, int(self.store.metric_latest("tax_rate_bps", 0))))
            return (max(0, int(gross_cents)) * rate) // 10_000, rate
        return compute_progressive_tax_cents(gross_cents, brackets)

    def persist_saez_update(
        self,
        tick: int,
        observations: Sequence[tuple[int, int]],
    ) -> dict[str, Any]:
        if not self.has_tables():
            raise RuntimeError("fiscal_tax_schedules / fiscal_saez_state missing (requires migration v039)")
        scale_factor = self._effective_governed_float("fiscal_policy.us_fed_scale_factor", "us_fed_scale_factor")
        ema_alpha = self._effective_governed_float("fiscal_policy.saez_ema_alpha", "saez_ema_alpha")
        base_brackets = scale_us_federal_2018_brackets(scale_factor)
        cutoffs = [b.cutoff_cents for b in base_brackets]
        prev_row = self.store.query_one(
            "SELECT ema_elasticity, derived_rates_json FROM fiscal_saez_state ORDER BY tick DESC, id DESC LIMIT 1"
        )
        prev_ema = float(prev_row["ema_elasticity"]) if prev_row else 0.25
        prev_rates = json.loads(str(prev_row["derived_rates_json"])) if prev_row else [b.rate_bps for b in base_brackets]
        est = estimate_saez_schedule(
            observations,
            cutoffs,
            prev_ema_elasticity=prev_ema,
            prev_rates_bps=prev_rates,
            alpha=ema_alpha,
            min_samples=self.cfg["saez_min_samples"],
            min_tau_std=self.cfg["saez_min_tau_std"],
        )
        obs_buf = [[int(z), int(t)] for z, t in list(observations)[-500:]]
        saez_payload = {
            "tick": int(tick),
            "sample_count": est.sample_count,
            "tau_std": est.tau_std,
            "instant_elasticity": est.instant_elasticity,
            "ema_elasticity": est.ema_elasticity,
            "log_z0": est.log_z0,
            "estimation_status": est.status,
            "derived_rates_bps": list(est.derived_rates_bps),
        }
        state_sha = _sha256_json(saez_payload)
        saez_id = int(
            self.store.execute(
                "INSERT INTO fiscal_saez_state("
                "tick, sample_count, tau_std, instant_elasticity, ema_elasticity, log_z0, "
                "estimation_status, observations_json, derived_rates_json, state_sha256"
                ") VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    int(tick), est.sample_count, est.tau_std, est.instant_elasticity,
                    est.ema_elasticity, est.log_z0, est.status,
                    json.dumps(obs_buf, separators=(",", ":")),
                    json.dumps(list(est.derived_rates_bps), separators=(",", ":")),
                    state_sha,
                ),
            ).lastrowid
        )
        ev_id = self.store.log_event(
            int(tick),
            "fiscal_schedule_updated",
            {"regime": "saez", "status": est.status, "saez_id": saez_id, "rates_bps": list(est.derived_rates_bps)},
            phase="NIGHT_CLOSE",
        )
        sched_payload = {
            "effective_tick": int(tick),
            "regime": "saez",
            "cutoffs_cents": cutoffs,
            "rates_bps": list(est.derived_rates_bps),
            "scale_factor": scale_factor,
            "rebate_mode": self.cfg["rebate_mode"],
            "source_saez_id": saez_id,
        }
        sched_sha = _sha256_json(sched_payload)
        sched_id = int(
            self.store.execute(
                "INSERT INTO fiscal_tax_schedules("
                "effective_tick, regime, cutoffs_cents_json, rates_bps_json, scale_factor, "
                "rebate_mode, schedule_sha256, source_saez_id, created_event_id"
                ") VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    int(tick), "saez",
                    json.dumps(cutoffs, separators=(",", ":")),
                    json.dumps(list(est.derived_rates_bps), separators=(",", ":")),
                    float(scale_factor),
                    self.cfg["rebate_mode"],
                    sched_sha,
                    saez_id,
                    ev_id,
                ),
            ).lastrowid
        )
        return {"saez_id": saez_id, "schedule_id": sched_id, "estimate": est, "state_sha256": state_sha, "schedule_sha256": sched_sha}
