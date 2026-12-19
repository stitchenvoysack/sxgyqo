# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import asyncio
from pathlib import Path
import sys

import httpx
import pytest

from llm.adapters import AdapterHTTPError, AnthropicAdapter, OpenAICompatAdapter, _is_loopback_url
from llm.readiness import validate_llm_config
from run_config import load_config

_SDK_SRC = Path(__file__).resolve().parents[1] / "clients" / "python" / "src"
if str(_SDK_SRC) not in sys.path:
    sys.path.insert(0, str(_SDK_SRC))

from agent_economy.cohort import CitizenSpec, DirectApiBackend, ModelRoute  # noqa: E402


class _FakeResp:
    def __init__(self, payload: dict, *, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code
        self.text = str(payload)
        self.headers: dict[str, str] = {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            req = httpx.Request("GET", "https://example.test")
            resp = httpx.Response(self.status_code, request=req, text=self.text)
            raise httpx.HTTPStatusError("err", request=req, response=resp)

    def json(self) -> dict:
        return self._payload


def test_is_loopback_url_detection():
    assert _is_loopback_url("http://127.0.0.1:11435/v1") is True
    assert _is_loopback_url("http://localhost:11434/v1") is True
    assert _is_loopback_url("http://[::1]:11435/v1") is True
    assert _is_loopback_url("https://api.openai.com/v1") is False
    assert _is_loopback_url("https://api.anthropic.com") is False
    assert _is_loopback_url("not-a-url") is False


@pytest.mark.parametrize(
    ("base_url", "expected_trust_env"),
    [
        ("http://127.0.0.1:11435/v1", False),
        ("http://localhost:11435/v1", False),
        ("https://api.openai.com/v1", True),
    ],
)
def test_openai_compat_adapter_trust_env_loopback_guard(
    monkeypatch, base_url: str, expected_trust_env: bool
):
    seen_trust_env: list[bool | None] = []

    class RecordingClient:
        def __init__(self, *args, **kwargs):
            seen_trust_env.append(kwargs.get("trust_env"))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, endpoint, *, headers, json):
            if endpoint.endswith("/responses"):
                return _FakeResp({
                    "output_text": '{"actions":[]}',
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                })
            return _FakeResp({
                "choices": [{"message": {"content": '{"actions":[]}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            })

        async def get(self, endpoint, *, headers):
            return _FakeResp({"data": [{"id": "inkling-2-mini:latest"}]})

    monkeypatch.setattr(httpx, "AsyncClient", RecordingClient)
    monkeypatch.setenv("TEST_OPENAI_KEY", "sk-test")

    chat_adapter = OpenAICompatAdapter({
        "base_url": base_url,
        "api_key_env": "TEST_OPENAI_KEY",
    })
    asyncio.run(chat_adapter.complete("inkling-2-mini:latest", [{"role": "user", "content": "hi"}]))
    health = asyncio.run(chat_adapter.healthcheck("inkling-2-mini:latest"))
    assert health["ok"] is True

    responses_adapter = OpenAICompatAdapter({
        "base_url": base_url,
        "api_key_env": "TEST_OPENAI_KEY",
        "api_mode": "responses",
    })
    asyncio.run(
        responses_adapter.complete("inkling-2-mini:latest", [{"role": "user", "content": "hi"}])
    )

    assert seen_trust_env == [expected_trust_env, expected_trust_env, expected_trust_env]


def test_anthropic_adapter_healthcheck_and_endpoint_normalization(monkeypatch):
    monkeypatch.setenv("TEST_ANTHROPIC_KEY", "sk-ant-test")
    calls: list[tuple[str, dict, dict | None, bool | None]] = []

    class RecordingClient:
        def __init__(self, *args, **kwargs):
            self._trust_env = kwargs.get("trust_env")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, endpoint, *, headers, params=None):
            calls.append((endpoint, dict(headers), dict(params) if params else None, self._trust_env))
            # Direct retrieve resolves aliases to canonical snapshot IDs.
            if endpoint.endswith("/models/claude-sonnet-4-6"):
                return _FakeResp({"id": "claude-sonnet-4-6-20260201", "type": "model"})
            if endpoint.endswith("/models/claude-legacy-p2"):
                return _FakeResp({"error": {"type": "not_found_error"}}, status_code=404)
            if endpoint.endswith("/models/claude-sonnet-4-9"):
                return _FakeResp({"error": {"type": "not_found_error"}}, status_code=404)
            # Paginated catalog list fallback.
            if params and params.get("after_id") == "cursor-page-1":
                return _FakeResp({
                    "data": [{"id": "claude-legacy-p2"}],
                    "has_more": False,
                    "last_id": "claude-legacy-p2",
                })
            return _FakeResp({
                "data": [
                    {"id": "claude-sonnet-4-6-20260201"},
                    {"id": "claude-haiku-4-5"},
                ],
                "has_more": True,
                "last_id": "cursor-page-1",
            })

    monkeypatch.setattr(httpx, "AsyncClient", RecordingClient)

    adapter = AnthropicAdapter({
        "api_key_env": "TEST_ANTHROPIC_KEY",
        "base_url": "https://api.anthropic.com",
    })
    ok_res = asyncio.run(adapter.healthcheck("claude-sonnet-4-6"))
    assert ok_res == {
        "ok": True,
        "model": "claude-sonnet-4-6",
        "resolved_model": "claude-sonnet-4-6-20260201",
        "model_available": True,
        "live": True,
        "models_returned": 1,
        "suggested_models": [],
    }
    assert calls[-1][0] == "https://api.anthropic.com/v1/models/claude-sonnet-4-6"
    assert calls[-1][1]["x-api-key"] == "sk-ant-test"
    assert calls[-1][3] is True

    # Model found on page 2 via cursor pagination when retrieve returns 404.
    page2_res = asyncio.run(adapter.healthcheck("claude-legacy-p2"))
    assert page2_res["ok"] is True
    assert page2_res["model_available"] is True
    assert page2_res["models_returned"] == 3

    missing_res = asyncio.run(adapter.healthcheck("claude-sonnet-4-9"))
    assert missing_res["ok"] is False
    assert missing_res["model_available"] is False
    assert missing_res["models_returned"] == 3
    assert "claude-sonnet-4-6-20260201" in missing_res["suggested_models"]

    bearer_local = AnthropicAdapter({
        "api_key_env": "TEST_ANTHROPIC_KEY",
        "base_url": "http://127.0.0.1:8080/v1/messages",
        "auth_mode": "bearer",
    })
    asyncio.run(bearer_local.healthcheck("claude-sonnet-4-6"))
    assert calls[-1][0] == "http://127.0.0.1:8080/v1/models/claude-sonnet-4-6"
    assert calls[-1][1]["Authorization"] == "Bearer sk-ant-test"
    assert "x-api-key" not in calls[-1][1]
    assert calls[-1][3] is False

    class UnauthorizedClient(RecordingClient):
        async def get(self, endpoint, *, headers, params=None):
            return _FakeResp({"error": {"type": "authentication_error"}}, status_code=401)

    monkeypatch.setattr(httpx, "AsyncClient", UnauthorizedClient)
    with pytest.raises(AdapterHTTPError) as exc_info:
        asyncio.run(adapter.healthcheck("claude-sonnet-4-6"))
    assert exc_info.value.status_code == 401


def test_direct_api_backend_disables_proxy_env_on_loopback(monkeypatch):
    seen_trust_env: list[bool | None] = []

    class RecordingClient:
        def __init__(self, *args, **kwargs):
            seen_trust_env.append(kwargs.get("trust_env"))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, endpoint, *, headers, json):
            return _FakeResp({
                "choices": [{"message": {"content": '{"action":{"type":"do_nothing"}}'}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8},
            })

    monkeypatch.setattr(httpx, "AsyncClient", RecordingClient)
    monkeypatch.setenv("TEST_REMOTE_KEY", "sk-remote")
    citizen = CitizenSpec(name="Test", token="tok-1", persona="Steady worker")

    local_backend = DirectApiBackend(
        ModelRoute(
            provider="openai_compat",
            model="inkling-2-mini:latest",
            base_url="http://127.0.0.1:11435/v1",
        )
    )
    asyncio.run(
        local_backend.complete(
            system_prompt="sys", user_prompt="usr", citizen=citizen, target_tick=1, attempt=1
        )
    )

    remote_backend = DirectApiBackend(
        ModelRoute(
            provider="openai_compat",
            model="gpt-4o-mini",
            base_url="https://api.openai.com/v1",
            api_key_env="TEST_REMOTE_KEY",
        )
    )
    asyncio.run(
        remote_backend.complete(
            system_prompt="sys", user_prompt="usr", citizen=citizen, target_tick=1, attempt=1
        )
    )

    assert seen_trust_env == [False, True]


def test_local_inkling_360d_profile_validates_keyless():
    cfg = load_config("runs/local-inkling-360d.yaml")
    report = validate_llm_config(cfg, environ={}, raise_on_error=False)
    assert report["ready"] is True, report["errors"]
    assert cfg["llm"]["default_route"]["provider"] == "scripted"
    for role in (
        "persona",
        "central_banker",
        "credit_officer",
        "vc_partner",
        "lawyer",
        "oracle",
        "report_narrative",
    ):
        assert cfg["llm"]["routes"][role]["provider"] == "ollama_local"
    assert cfg["llm"]["providers"]["ollama_local"]["auth"] == "none"
    assert cfg["llm"]["providers"]["ollama_local"]["base_url"] == "http://127.0.0.1:11435/v1"
    assert cfg["llm"]["providers"]["ollama_local"]["preflight_max_tokens"] == 1024
    assert cfg["llm"]["providers"]["ollama_local"]["request_defaults"]["reasoning_effort"] == "minimal"
    assert cfg["behavior"]["institutional_act_every"] == 30
    assert cfg["central_bank"]["meeting_interval_ticks"] == 30
    assert cfg["reports"]["narrative_timeout_s"] == 300


def test_mixed_local_api_profile_requires_openai_and_anthropic_keys():
    cfg = load_config("runs/mixed-local-api.yaml")

    missing = validate_llm_config(cfg, environ={}, raise_on_error=False)
    assert missing["ready"] is False
    joined_errors = " ".join(missing["errors"])
    assert "OPENAI_API_KEY" in joined_errors
    assert "ANTHROPIC_API_KEY" in joined_errors

    ready = validate_llm_config(
        cfg,
        environ={"OPENAI_API_KEY": "sk-test", "ANTHROPIC_API_KEY": "sk-ant-test"},
        raise_on_error=False,
    )
    assert ready["ready"] is True, ready["errors"]
    assert cfg["llm"]["providers"]["openai"]["prompt_cache_mode"] == "openai_key"
    assert cfg["llm"]["providers"]["openai"]["max_tokens_field"] == "max_completion_tokens"
    assert cfg["llm"]["providers"]["anthropic"]["prompt_cache_mode"] == "anthropic_ephemeral"
    assert cfg["llm"]["providers"]["ollama_local"]["auth"] == "none"
    assert cfg["llm"]["routes"]["report_narrative"]["provider"] == "anthropic"


def test_typed_policy_does_not_hijack_explicitly_routed_llm_institutional_seats(tmp_path):
    from agents.typed_policy import TypedDecisionPolicy
    from engine.store import Store
    from llm.gateway import Gateway

    cfg = load_config("runs/local-inkling-360d.yaml")
    st = Store(str(tmp_path / "routing.db"))
    try:
        st.init_run_meta("routing-test", 42, cfg)
        gw = Gateway(st, cfg)
        policy = TypedDecisionPolicy(gw, cfg)

        cb_ctx = {
            "tick": 30,
            "purpose": "central_banker",
            "agent": {"id": 1, "name": "Governor Vale", "role": "central_banker"},
            "compute_plan": {"tier": "local"},
            "communications": {"inbox": [], "reply_candidates": []},
        }
        assert policy.prepare(cb_ctx, tick=30) is None

        # Scripted everyday citizens still receive their bounded decision menu.
        citizen_ctx = {
            "tick": 30,
            "purpose": "decision",
            "agent": {"id": 25, "name": "Quinn Tan", "role": None},
            "compute_plan": {"tier": "local"},
            "communications": {"inbox": [], "reply_candidates": []},
        }
        assert policy.prepare(citizen_ctx, tick=30) is not None

        # Pre-change persisted configs without skip_routed_live_purposes retain
        # legacy typed-policy behavior so exact replay never breaks.
        legacy_cfg = load_config("runs/local-inkling-360d.yaml")
        legacy_cfg["llm"]["decision_policy"].pop("skip_routed_live_purposes", None)
        legacy_policy = TypedDecisionPolicy(gw, legacy_cfg)
        assert legacy_policy.prepare(cb_ctx, tick=30) is not None
    finally:
        st.close()


def test_explicit_report_narrative_route_overrides_scripted_reporter(tmp_path):
    from engine.store import Store
    from llm.adapters import Adapter, AdapterResult
    from reports.generate import generate_report_async
    from world.loop import World

    class NarrativeAdapter(Adapter):
        name = "openai_compat"

        async def complete(
            self,
            model,
            messages,
            *,
            purpose="",
            context=None,
            max_tokens=700,
            temperature=0.7,
            cache_key="",
        ) -> AdapterResult:
            return AdapterResult(
                text='{"narrative":"Aggregate output held steady across 1 simulated day with balanced ledgers."}',
                in_tokens=90,
                out_tokens=25,
                raw={"fake": True},
            )

    cfg = load_config("runs/local-inkling-360d.yaml")
    cfg["checkpoint_every"] = 0
    cfg["report_dir"] = str(tmp_path / "reports")
    cfg["llm"]["routes"]["reporter"] = {"provider": "scripted", "model": "scripted"}
    st = Store(str(tmp_path / "narrative.db"))
    try:
        st.init_run_meta("narr-test", 42, cfg)
        w = World(st, cfg)
        w.initialize()
        w.gateway.adapters["ollama_local"] = NarrativeAdapter()
        out_path = asyncio.run(generate_report_async(st, w, out_dir=str(tmp_path / "reports")))
        html = Path(out_path).read_text(encoding="utf-8")
        assert "LLM narrative · ollama_local/inkling-2-mini:latest" in html
        assert "Aggregate output held steady across 1 simulated day" in html
    finally:
        st.close()


def test_non_tiered_direct_routes_record_llm_attempts_and_runtime_status(tmp_path):
    from engine.store import Store
    from llm.adapters import Adapter, AdapterResult
    from llm.gateway import Gateway, LLMRequest

    class FakeLocalAdapter(Adapter):
        name = "openai_compat"

        async def complete(
            self,
            model,
            messages,
            *,
            purpose="",
            context=None,
            max_tokens=700,
            temperature=0.7,
            cache_key="",
        ) -> AdapterResult:
            return AdapterResult(
                text='{"reasoning":"hold","actions":[{"type":"do_nothing"}]}',
                in_tokens=120,
                out_tokens=20,
                raw={"fake": True},
            )

    cfg = load_config("runs/local-inkling-360d.yaml")
    st = Store(str(tmp_path / "runtime.db"))
    try:
        st.init_run_meta("runtime-test", 42, cfg)
        gw = Gateway(st, cfg)
        gw.adapters["ollama_local"] = FakeLocalAdapter()

        resp = asyncio.run(
            gw.complete(
                LLMRequest(
                    role="central_banker",
                    purpose="central_banker",
                    system="Return JSON",
                    user="Decide policy rate",
                    agent_id=1,
                    tick=30,
                    max_tokens=300,
                )
            )
        )
        assert resp.ok is True
        assert resp.provider == "ollama_local"

        # Scripted calls stay excluded from llm_attempts.
        scripted_resp = asyncio.run(
            gw.complete(
                LLMRequest(
                    role="citizen",
                    purpose="decision",
                    system="Return JSON",
                    user="Act",
                    agent_id=25,
                    tick=30,
                    max_tokens=300,
                )
            )
        )
        assert scripted_resp.provider == "scripted"

        attempts = st.query("SELECT provider, outcome, llm_call_id FROM llm_attempts")
        assert len(attempts) == 1
        assert attempts[0]["provider"] == "ollama_local"
        assert attempts[0]["outcome"] == "success"
        assert int(attempts[0]["llm_call_id"]) == int(resp.call_id)

        runtime = gw.runtime_status()
        local_row = next(p for p in runtime["providers"] if p["provider"] == "ollama_local")
        assert local_row["attempts"] == 1
        assert local_row["failures"] == 0
        assert local_row["peak_in_flight"] >= 1
        assert local_row["p50_response_ms"] is not None
        assert runtime["global"]["peak_in_flight"] >= 1
    finally:
        st.close()


def test_openai_compat_adapter_omits_temperature_when_disabled_or_null(monkeypatch):
    seen_bodies: list[tuple[str, dict]] = []

    class RecordingClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, endpoint, *, headers, json):
            seen_bodies.append((endpoint, dict(json)))
            if endpoint.endswith("/responses"):
                return _FakeResp({
                    "output_text": '{"ok":true}',
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                })
            return _FakeResp({
                "choices": [{"message": {"content": '{"ok":true}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            })

    monkeypatch.setattr(httpx, "AsyncClient", RecordingClient)
    monkeypatch.setenv("TEST_OPENAI_KEY", "sk-test")

    chat_disabled = OpenAICompatAdapter({
        "base_url": "https://api.openai.com/v1",
        "api_key_env": "TEST_OPENAI_KEY",
        "send_temperature": False,
        "max_tokens_field": "max_completion_tokens",
        "request_defaults": {"reasoning_effort": "low"},
    })
    asyncio.run(
        chat_disabled.complete(
            "gpt-6.2-sol",
            [{"role": "user", "content": "hi"}],
            max_tokens=512,
            temperature=0.2,
        )
    )

    chat_null_default = OpenAICompatAdapter({
        "base_url": "https://api.openai.com/v1",
        "api_key_env": "TEST_OPENAI_KEY",
        "request_defaults": {"temperature": None},
    })
    asyncio.run(
        chat_null_default.complete(
            "gpt-6.2-sol",
            [{"role": "user", "content": "hi"}],
            temperature=0.7,
        )
    )

    responses_disabled = OpenAICompatAdapter({
        "base_url": "https://api.openai.com/v1",
        "api_key_env": "TEST_OPENAI_KEY",
        "api_mode": "responses",
        "send_temperature": False,
    })
    asyncio.run(
        responses_disabled.complete(
            "gpt-6.2-sol",
            [{"role": "user", "content": "hi"}],
            temperature=0.2,
        )
    )

    chat_default = OpenAICompatAdapter({
        "base_url": "https://api.openai.com/v1",
        "api_key_env": "TEST_OPENAI_KEY",
    })
    asyncio.run(
        chat_default.complete(
            "gpt-4o-mini",
            [{"role": "user", "content": "hi"}],
            temperature=0.2,
        )
    )

    assert "temperature" not in seen_bodies[0][1]
    assert seen_bodies[0][1]["reasoning_effort"] == "low"
    assert seen_bodies[0][1]["max_completion_tokens"] == 512
    assert "temperature" not in seen_bodies[1][1]
    assert seen_bodies[2][0].endswith("/responses")
    assert "temperature" not in seen_bodies[2][1]
    assert seen_bodies[3][1]["temperature"] == 0.2


def test_mixed_openai_local_30d_profile_routes_every_role_live(tmp_path, monkeypatch):
    from agents.typed_policy import TypedDecisionPolicy
    from engine.store import Store
    from llm.gateway import Gateway

    cfg = load_config("runs/mixed-openai-local-30d.yaml")

    missing = validate_llm_config(cfg, environ={}, raise_on_error=False)
    assert missing["ready"] is False
    assert "OPENAI_API_KEY" in " ".join(missing["errors"])

    ready = validate_llm_config(
        cfg,
        environ={"OPENAI_API_KEY": "sk-test"},
        raise_on_error=False,
    )
    assert ready["ready"] is True, ready["errors"]
    assert ready["routed_providers"] == ["ollama_local", "openai"]
    assert cfg["llm"]["decision_policy"] is None
    assert cfg["llm"]["providers"]["openai"]["send_temperature"] is False
    assert cfg["llm"]["providers"]["openai"]["request_defaults"]["reasoning_effort"] == "low"
    assert cfg["llm"]["providers"]["ollama_local"]["auth"] == "none"

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    st = Store(str(tmp_path / "mixed30.db"))
    try:
        st.init_run_meta("mixed30-test", 42, cfg)
        gw = Gateway(st, cfg)
        policy = TypedDecisionPolicy(gw, cfg)

        openai_pairs = [
            ("citizen", "decision"),
            ("citizen", "founder"),
            ("citizen", "memory"),
            ("citizen", "conversation"),
            ("permit_clerk", "permit_clerk"),
            ("reporter", "reporter"),
            ("editor", "newsroom"),
            ("central_banker", "central_banker"),
            ("vc_partner", "vc_partner"),
            ("exchange", "exchange"),
            ("gov_official", "gov_official"),
            ("legislator_house", "legislator_house"),
            ("legislator_senate", "legislator_senate"),
            ("regulator", "regulator"),
            ("competition_regulator", "competition_regulator"),
            ("labor_regulator", "labor_regulator"),
            ("executive", "executive"),
            ("lobbyist", "lobbyist"),
            ("oracle", "oracle"),
            ("report_narrative", "report_narrative"),
        ]
        for role, purpose in openai_pairs:
            provider, model = gw.route(role, purpose)
            assert (provider, model) == ("openai", "gpt-6.2-sol"), (role, purpose, provider, model)

        local_pairs = [
            ("credit_officer", "credit_officer"),
            ("lawyer", "lawyer"),
            ("persona", "persona"),
        ]
        for role, purpose in local_pairs:
            provider, model = gw.route(role, purpose)
            assert (provider, model) == ("ollama_local", "inkling-2-mini:latest"), (
                role, purpose, provider, model
            )

        # Neither citizens nor institutional roles are hijacked by scripted decision_policy.
        for role, purpose in [("citizen", "decision"), ("central_banker", "central_banker"), ("credit_officer", "credit_officer")]:
            ctx = {
                "tick": 1,
                "purpose": purpose,
                "agent": {"id": 1, "name": "Test Agent", "role": None if role == "citizen" else role},
                "compute_plan": {"tier": "local"},
                "communications": {"inbox": [], "reply_candidates": []},
            }
            assert policy.prepare(ctx, tick=1) is None, (role, purpose)
    finally:
        st.close()
