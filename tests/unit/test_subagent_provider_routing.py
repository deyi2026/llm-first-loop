from __future__ import annotations

from llm_loop.core.run_context import current_model_label, current_session_id
from llm_loop.llm.client import LLMResponse
from llm_loop.subagent.runner import SubAgentRunner


def test_subagent_defaults_to_parent_current_model(build_test_engine) -> None:
    engine, default = build_test_engine([])
    _engine2, child = build_test_engine([])
    child._responses = [LLMResponse(content="child-via-minimax", tool_calls=[], provider="minimax")]
    seen: list[str | None] = []

    def resolve(model_ref: str | None):
        seen.append(model_ref)
        assert model_ref == "minimax/MiniMax-M3"
        return child

    runner = SubAgentRunner(
        llm=default,
        registry=engine.registry,
        session_store=engine.session,
        llm_resolver=resolve,
    )
    sid_tok = current_session_id.set("parent-route-inherit")
    model_tok = current_model_label.set("minimax/MiniMax-M3")
    try:
        result = runner.run(task="route me")
    finally:
        current_model_label.reset(model_tok)
        current_session_id.reset(sid_tok)
    assert result.final_answer == "child-via-minimax"
    assert seen == ["minimax/MiniMax-M3"]
    assert child.calls and not default.calls


def test_subagent_explicit_model_overrides_parent_without_program_selection(build_test_engine) -> None:
    engine, default = build_test_engine([])
    _engine2, child = build_test_engine([])
    child._responses = [LLMResponse(content="child-via-deepseek", tool_calls=[], provider="deepseek")]
    seen: list[str | None] = []

    def resolve(model_ref: str | None):
        seen.append(model_ref)
        if model_ref != "deepseek/deepseek-v4-flash":
            raise ValueError("unexpected model")
        return child

    runner = SubAgentRunner(
        llm=default,
        registry=engine.registry,
        session_store=engine.session,
        llm_resolver=resolve,
    )
    sid_tok = current_session_id.set("parent-route-explicit")
    model_tok = current_model_label.set("glm/glm-5.3")
    try:
        result = runner.run(task="route me", model="deepseek/deepseek-v4-flash")
    finally:
        current_model_label.reset(model_tok)
        current_session_id.reset(sid_tok)
    assert result.final_answer == "child-via-deepseek"
    assert seen == ["deepseek/deepseek-v4-flash"]
    assert child.calls and not default.calls


def test_subagent_invalid_explicit_model_refuses_before_child_execution(build_test_engine) -> None:
    engine, default = build_test_engine([])

    def reject(_model_ref: str | None):
        raise ValueError("unknown model")

    runner = SubAgentRunner(
        llm=default,
        registry=engine.registry,
        session_store=engine.session,
        llm_resolver=reject,
    )
    sid_tok = current_session_id.set("parent-route-invalid")
    model_tok = current_model_label.set("glm/glm-5.3")
    try:
        result = runner.run(task="do not start", model="nope/missing")
    finally:
        current_model_label.reset(model_tok)
        current_session_id.reset(sid_tok)
    assert result.outcome == "refused"
    assert default.calls == []
    assert runner.active_children("parent-route-invalid") == []


def test_automatic_child_429_fallback_same_round(build_test_engine, monkeypatch):
    from llm_loop.core.run_context import current_model_fallback_allowed
    from llm_loop.llm.errors import LLMHTTPError
    from llm_loop.resources.provider_settlement import ProviderAttemptKind
    from llm_loop.subagent import runner as runner_module

    def busy(_calls):
        raise LLMHTTPError("busy", status_code=429, provider="glm", provider_code="1305")

    engine, primary = build_test_engine([busy])
    _, secondary = build_test_engine([LLMResponse(content="fallback-ok", tool_calls=[], provider="other")])
    attempts = []
    original = runner_module.subagent_provider_chat

    def observe(*args, **kwargs):
        attempts.append((kwargs["attempt_kind"], kwargs["site_index"], kwargs["owner_ref"]))
        return original(*args, **kwargs)

    monkeypatch.setattr(runner_module, "subagent_provider_chat", observe)
    runner = SubAgentRunner(llm=primary, registry=engine.registry, session_store=engine.session,
                            llm_resolver=lambda _: primary,
                            fallback_clients_resolver=lambda: (("other/backup", secondary),))
    sid = current_session_id.set("parent-auto-fallback")
    model = current_model_label.set("glm/glm-5.3-flash")
    policy = current_model_fallback_allowed.set(True)
    try:
        result = runner.run(task="bounded fallback", max_rounds=1)
        assert current_model_label.get() == "glm/glm-5.3-flash"
        assert current_model_fallback_allowed.get() is True
    finally:
        current_model_fallback_allowed.reset(policy)
        current_model_label.reset(model)
        current_session_id.reset(sid)
    assert result.outcome == "completed"
    assert result.final_answer == "fallback-ok"
    assert result.rounds == 1
    assert len(primary.calls) == len(secondary.calls) == 1
    assert [a[:2] for a in attempts] == [(ProviderAttemptKind.PRIMARY, 0), (ProviderAttemptKind.FALLBACK, 1)]
    assert attempts[0][2] == attempts[1][2]


def test_child_strict_or_noneligible_errors_never_use_fallback(build_test_engine):
    from llm_loop.core.run_context import current_model_fallback_allowed
    from llm_loop.llm.errors import LLMHTTPError

    for allowed, explicit, status in ((False, "", 429), (True, "glm/locked", 429), (True, "", 400)):
        def reject(_calls, code=status):
            raise LLMHTTPError("rejected", status_code=code, provider="glm")
        engine, primary = build_test_engine([reject])
        consulted = []
        def forbidden(seen=consulted):
            seen.append(True)
            return ()
        runner = SubAgentRunner(llm=primary, registry=engine.registry, session_store=engine.session,
                                llm_resolver=lambda _, client=primary: client, fallback_clients_resolver=forbidden)
        sid = current_session_id.set("parent-strict-fallback")
        label = current_model_label.set("glm/locked")
        policy = current_model_fallback_allowed.set(allowed)
        try:
            result = runner.run(task="strict", model=explicit, max_rounds=1)
        finally:
            current_model_fallback_allowed.reset(policy)
            current_model_label.reset(label)
            current_session_id.reset(sid)
        assert len(primary.calls) == 1
        assert not consulted
        assert result.outcome != "completed"


def test_child_429_exhaustion_does_not_repeat_failed_routes(build_test_engine):
    from llm_loop.core.run_context import current_model_fallback_allowed
    from llm_loop.llm.errors import LLMHTTPError

    def reject(_calls):
        raise LLMHTTPError("limited", status_code=429, provider="fake")
    engine, primary = build_test_engine([reject, reject, reject])
    _, secondary = build_test_engine([reject, reject, reject])
    runner = SubAgentRunner(llm=primary, registry=engine.registry, session_store=engine.session,
                            llm_resolver=lambda _: primary,
                            fallback_clients_resolver=lambda: (("glm/primary", primary), ("other/backup", secondary), ("other/backup", secondary)))
    sid = current_session_id.set("parent-exhausted-fallback")
    label = current_model_label.set("glm/primary")
    policy = current_model_fallback_allowed.set(True)
    try:
        result = runner.run(task="exhaust", max_rounds=5)
    finally:
        current_model_fallback_allowed.reset(policy)
        current_model_label.reset(label)
        current_session_id.reset(sid)
    assert result.outcome == "failed"
    assert len(primary.calls) == len(secondary.calls) == 1
    assert "无可用的配置替补模型" in result.final_answer
