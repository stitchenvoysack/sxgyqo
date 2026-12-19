# free signals: https://194-242-56-10.sslip.io/m/gh
"""Pre-registered replication locks & crash-safe batch coordination (Spec 07 / AgentSociety adapted).

Guarantees:
- Immutable ``plan.json`` + ``plan.sha256`` verified before/after runs.
- Crash-safe SQLite ``BEGIN IMMEDIATE`` lock (``timeout=0`` by default, auto-released by OS on crash).
- Rejects symlinks and tampered plans.
- Disqualifies attempts containing ``run_manifest.resume.json`` from strict completion claims.
- Enforces identical ``code_identity_sha256`` across every seed.
- Never bypasses ``SpendApprovalRequiredError``.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import re
import sqlite3
import subprocess
from typing import Any, Iterator

from research.artifacts import code_identity, digest_json, file_sha256, publish_json

_ATTEMPT_RE = re.compile(r"^attempt-[1-9][0-9]*$")
_VOLATILE_OR_SECRET_KEYS = frozenset({
    "seed", "pythonhashseed", "run_id", "checkpoint_dir", "report_dir",
    "data_dir", "replay_source_path", "api_key", "apikey", "secret",
    "token", "password", "auth", "authorization", "credential",
    "credentials", "private_key", "access_key", "base_url",
})
_SECRET_KEY_SUBSTRINGS = (
    "secret", "api_key", "apikey", "password", "private_key", "access_key",
    "auth_token", "access_token", "refresh_token", "bearer_token",
    "session_token", "id_token", "csrf_token", "api_token", "oauth_token",
)


@dataclass(frozen=True)
class StrictPlan:
    schema_version: int
    registered_at: str
    configuration_sha256: str
    code_identity_sha256: str
    seeds: tuple[int, ...]
    arms: tuple[str, ...]
    ticks: int
    max_run_attempts: int
    require_gates: bool
    llm_temperatures: dict[str, float]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "registered_at": self.registered_at,
            "configuration_sha256": self.configuration_sha256,
            "code_identity_sha256": self.code_identity_sha256,
            "seeds": list(self.seeds),
            "arms": list(self.arms),
            "ticks": self.ticks,
            "max_run_attempts": self.max_run_attempts,
            "require_gates": self.require_gates,
            "llm_temperatures": dict(sorted(self.llm_temperatures.items())),
        }


def _sha256_canonical(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _reject_symlink(path: Path, label: str) -> None:
    if path.is_symlink():
        raise ValueError(f"{label} must not be a symbolic link: {path}")


def _validate_seeds(seeds: list[int] | tuple[int, ...]) -> tuple[int, ...]:
    if not seeds:
        raise ValueError("seeds must be non-empty")
    out: list[int] = []
    for s in seeds:
        if isinstance(s, bool) or not isinstance(s, int) or not (0 <= s <= 2**32 - 1):
            raise ValueError(f"seed must be uint32 integer: {s!r}")
        out.append(s)
    if len(set(out)) != len(out):
        raise ValueError("seeds must be distinct")
    return tuple(out)


def _current_code_identity_sha(exclude_dir: str | Path | None = None) -> str:
    if exclude_dir is None:
        return _sha256_canonical(code_identity())
    root = Path(__file__).resolve().parents[1].resolve()
    excl = Path(exclude_dir).resolve()
    try:
        excl.relative_to(root)
    except ValueError:
        return _sha256_canonical(code_identity())
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=root, stderr=subprocess.DEVNULL
        ).decode().strip()
        paths = subprocess.check_output(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=root, stderr=subprocess.DEVNULL
        ).decode().split("\0")
    except (OSError, subprocess.CalledProcessError, UnicodeError):
        raise RuntimeError("research execution requires a readable Git source identity") from None
    files: dict[str, str] = {}
    for name in sorted(set(paths)):
        if not name:
            continue
        p = (root / name).resolve()
        try:
            p.relative_to(excl)
            continue
        except ValueError:
            pass
        if p.is_file():
            files[name] = file_sha256(p)
    return _sha256_canonical({"git_commit": commit, "source_tree_sha256": digest_json(files)})


def _strip_volatile_and_secrets(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if (
                lk in _VOLATILE_OR_SECRET_KEYS
                or lk.endswith("_token")
                or any(tok in lk for tok in _SECRET_KEY_SUBSTRINGS)
            ):
                continue
            out[str(k)] = _strip_volatile_and_secrets(v)
        return out
    if isinstance(obj, list):
        return [_strip_volatile_and_secrets(x) for x in obj]
    return obj


def assert_code_identity_matches(
    expected_sha256: str,
    *,
    exclude_dir: str | Path | None = None,
) -> str:
    """Verify the executing checkout matches ``expected_sha256`` before an attempt starts."""
    measured = _current_code_identity_sha(exclude_dir=exclude_dir)
    if measured != str(expected_sha256):
        raise ValueError(
            f"executing checkout code_identity_sha256 {measured!r} does not match "
            f"registered plan {expected_sha256!r}"
        )
    return measured


def build_runtime_provenance(
    config: dict[str, Any] | None = None,
    *,
    exclude_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Build seed-independent provenance for strict cross-seed equality verification."""
    cfg = config if isinstance(config, dict) else {}
    llm_raw = cfg.get("llm") if isinstance(cfg.get("llm"), dict) else {}
    llm_settings = _strip_volatile_and_secrets(llm_raw)
    exec_keys = (
        "engine_semantics_version",
        "population",
        "behavior",
        "memory",
        "reflexes",
        "fiscal_policy",
        "exchange",
        "social",
        "central_bank",
        "government",
        "cognition",
        "research",
    )
    execution_settings = {
        k: _strip_volatile_and_secrets(cfg[k])
        for k in exec_keys
        if k in cfg
    }
    runtime_fingerprint = {
        "python_version": platform.python_version(),
        "platform": platform.system().lower(),
        "machine": platform.machine().lower(),
        "sqlite_version": sqlite3.sqlite_version,
    }
    return {
        "code_identity_sha256": _current_code_identity_sha(exclude_dir=exclude_dir),
        "llm_settings": llm_settings,
        "execution_settings": execution_settings,
        "runtime_fingerprint": runtime_fingerprint,
    }


def create_strict_plan(
    batch_dir: str | Path,
    spec: dict[str, Any],
    *,
    max_run_attempts: int = 1,
    require_gates: bool = False,
) -> StrictPlan:
    if isinstance(max_run_attempts, bool) or not isinstance(max_run_attempts, int) or not (1 <= max_run_attempts <= 10):
        raise ValueError("max_run_attempts must be an integer in [1, 10]")
    target = Path(batch_dir)
    _reject_symlink(target, "batch_dir")
    target.mkdir(parents=True, exist_ok=True)
    plan_path = target / "plan.json"
    sha_path = target / "plan.sha256"
    _reject_symlink(plan_path, "plan.json")
    _reject_symlink(sha_path, "plan.sha256")
    seeds = _validate_seeds(spec.get("seeds") or [])
    arms = tuple(str(a) for a in (spec.get("arms") or ["default"]))
    ticks = spec.get("ticks", 1)
    if isinstance(ticks, bool) or not isinstance(ticks, int) or ticks < 1:
        raise ValueError("ticks must be an integer >= 1")
    temps_raw = spec.get("llm_temperatures") or {}
    temps = {str(k): float(v) for k, v in temps_raw.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    measured_code_id = _current_code_identity_sha(exclude_dir=target)
    supplied_code_id = spec.get("code_identity_sha256")
    if supplied_code_id is not None and str(supplied_code_id) != measured_code_id:
        raise ValueError(
            f"spec code_identity_sha256 {supplied_code_id!r} does not match "
            f"executing checkout {measured_code_id!r}"
        )
    plan = StrictPlan(
        schema_version=1,
        registered_at=datetime.now(timezone.utc).isoformat(),
        configuration_sha256=_sha256_canonical(spec),
        code_identity_sha256=measured_code_id,
        seeds=seeds,
        arms=arms,
        ticks=ticks,
        max_run_attempts=max_run_attempts,
        require_gates=bool(require_gates),
        llm_temperatures=temps,
    )
    publish_json(plan_path, plan.to_dict())
    digest = file_sha256(plan_path)
    sha_path.write_text(digest + "\n", encoding="utf-8")
    return plan


def verify_strict_plan(batch_dir: str | Path) -> StrictPlan:
    target = Path(batch_dir)
    _reject_symlink(target, "batch_dir")
    plan_path = target / "plan.json"
    sha_path = target / "plan.sha256"
    _reject_symlink(plan_path, "plan.json")
    _reject_symlink(sha_path, "plan.sha256")
    if not plan_path.exists() or not sha_path.exists():
        raise ValueError("missing plan.json or plan.sha256")
    expected = sha_path.read_text(encoding="utf-8").strip()
    actual = file_sha256(plan_path)
    if actual != expected:
        raise ValueError(f"plan.json sha256 mismatch: expected {expected}, got {actual}")
    data = json.loads(plan_path.read_text(encoding="utf-8"))
    return StrictPlan(
        schema_version=int(data["schema_version"]),
        registered_at=str(data["registered_at"]),
        configuration_sha256=str(data["configuration_sha256"]),
        code_identity_sha256=str(data["code_identity_sha256"]),
        seeds=tuple(int(s) for s in data["seeds"]),
        arms=tuple(str(a) for a in data["arms"]),
        ticks=int(data["ticks"]),
        max_run_attempts=int(data["max_run_attempts"]),
        require_gates=bool(data["require_gates"]),
        llm_temperatures={str(k): float(v) for k, v in (data.get("llm_temperatures") or {}).items()},
    )


@contextmanager
def acquire_batch_lock(batch_dir: str | Path, *, timeout_s: float = 0.0) -> Iterator[sqlite3.Connection]:
    """Process-scoped SQLite ``BEGIN IMMEDIATE`` lock; OS releases automatically on crash."""
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s < 0.0 or timeout_s > 300.0:
        raise ValueError("lock_timeout_s must be finite in [0.0, 300.0]")
    target = Path(batch_dir)
    _reject_symlink(target, "batch_dir")
    target.mkdir(parents=True, exist_ok=True)
    lock_path = target.resolve() / "execution.lock.sqlite3"
    _reject_symlink(lock_path, "execution.lock.sqlite3")
    conn = sqlite3.connect(str(lock_path), timeout=float(timeout_s), isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
    finally:
        try:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
        finally:
            conn.close()


def verify_completed_runs(batch_dir: str | Path) -> list[Path]:
    """Verify every seed slot under strict replication invariants."""
    plan = verify_strict_plan(batch_dir)
    target = Path(batch_dir)
    runs_dir = target / "runs"
    _reject_symlink(runs_dir, "runs")
    verified: list[Path] = []
    baseline_provenance: dict[str, str] | None = None
    for seed in plan.seeds:
        seed_dir = runs_dir / str(seed)
        _reject_symlink(seed_dir, f"runs/{seed}")
        completed_path = seed_dir / "completed.json"
        _reject_symlink(completed_path, f"runs/{seed}/completed.json")
        if not completed_path.exists():
            raise ValueError(f"missing completed.json for seed {seed}")
        comp = json.loads(completed_path.read_text(encoding="utf-8"))
        attempt_name = str(comp.get("attempt", ""))
        if not _ATTEMPT_RE.match(attempt_name):
            raise ValueError(f"invalid attempt name for seed {seed}: {attempt_name!r}")
        attempt_num = int(attempt_name.split("-", 1)[1])
        if attempt_num > plan.max_run_attempts:
            raise ValueError(
                f"attempt {attempt_name!r} exceeds max_run_attempts={plan.max_run_attempts} for seed {seed}"
            )
        attempt_dir = seed_dir / attempt_name
        _reject_symlink(attempt_dir, f"runs/{seed}/{attempt_name}")
        if not attempt_dir.is_dir():
            raise ValueError(f"missing attempt directory for seed {seed}: {attempt_name}")
        # Resumed attempts cannot silently satisfy a strict replication claim.
        if (attempt_dir / "run_manifest.resume.json").exists():
            raise ValueError(f"resumed attempt disqualified from strict batch: seed={seed} attempt={attempt_name}")
        if str(comp.get("code_identity_sha256", "")) != plan.code_identity_sha256:
            raise ValueError(f"code_identity_sha256 mismatch for seed {seed}")
        llm_settings = comp.get("llm_settings")
        execution_settings = comp.get("execution_settings")
        runtime_fp = comp.get("runtime_fingerprint")
        if not isinstance(llm_settings, dict):
            raise ValueError(f"missing or invalid llm_settings for seed {seed}")
        if not isinstance(execution_settings, dict):
            raise ValueError(f"missing or invalid execution_settings for seed {seed}")
        if not isinstance(runtime_fp, dict) or not runtime_fp:
            raise ValueError(f"missing or invalid runtime_fingerprint for seed {seed}")
        seed_prov = {
            "llm_settings": _sha256_canonical(_strip_volatile_and_secrets(llm_settings)),
            "execution_settings": _sha256_canonical(_strip_volatile_and_secrets(execution_settings)),
            "runtime_fingerprint": _sha256_canonical(_strip_volatile_and_secrets(runtime_fp)),
        }
        if baseline_provenance is None:
            baseline_provenance = seed_prov
        else:
            for field_name in ("llm_settings", "execution_settings", "runtime_fingerprint"):
                if seed_prov[field_name] != baseline_provenance[field_name]:
                    raise ValueError(f"{field_name} mismatch across seeds (seed {seed})")
        arms_record = comp.get("arms")
        if isinstance(arms_record, dict):
            for arm_name in plan.arms:
                arm_info = arms_record.get(arm_name)
                if not isinstance(arm_info, dict) or arm_info.get("execution_status") != "completed":
                    raise ValueError(f"incomplete arm {arm_name!r} for seed {seed}")
        if plan.require_gates:
            from research.analysis_gates import PHASE_ORDER

            gates_path = attempt_dir / "analysis_gates.json"
            _reject_symlink(gates_path, f"runs/{seed}/{attempt_name}/analysis_gates.json")
            if not gates_path.is_file():
                raise ValueError(f"missing required analysis_gates.json for seed {seed}")
            try:
                gates_doc = json.loads(gates_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                raise ValueError(f"invalid analysis_gates.json for seed {seed}") from exc
            gates_map = gates_doc.get("gates") if isinstance(gates_doc, dict) else None
            if not isinstance(gates_map, dict):
                raise ValueError(f"analysis_gates.json missing gates map for seed {seed}")
            for phase in PHASE_ORDER:
                cp = gates_map.get(phase)
                if not (
                    isinstance(cp, dict)
                    and cp.get("structural_pass") is True
                    and cp.get("attestation_pass") is True
                    and cp.get("gate_pass") is True
                ):
                    raise ValueError(
                        f"required analysis gate failed or missing for seed {seed}: phase={phase}"
                    )
        verified.append(attempt_dir)
    return verified
