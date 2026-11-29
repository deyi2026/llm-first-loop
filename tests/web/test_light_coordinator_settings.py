"""Production loader must support opt-in coordinator access without leaking secrets."""

from llm_loop.config import load_settings
from llm_loop.web.coordinator_light import verify_coordinator_access


def _settings(env):
    return load_settings(env={"LLM_API_KEY": "test-key", "LLM_BASE_URL": "http://localhost:1/v1", **env})


def test_light_coordinator_settings_default_closed():
    settings = _settings({})
    assert not verify_coordinator_access(settings, "test-token")["allowed"]


def test_light_coordinator_settings_explicit_opt_in():
    token = "unit-test-only-coordinator-token"
    settings = _settings({
        "LFL_COORDINATOR_LIGHT_ROLE": "orchestrator",
        "LFL_COORDINATOR_LIGHT_TOKEN": token,
    })
    assert settings.coordinator_light_role == "orchestrator"
    assert verify_coordinator_access(settings, token)["allowed"]
    assert not verify_coordinator_access(settings, "wrong-token")["allowed"]
    assert token not in repr(settings)


def test_light_coordinator_settings_incomplete_opt_in_closed():
    for env in (
        {"LFL_COORDINATOR_LIGHT_ROLE": "orchestrator"},
        {"LFL_COORDINATOR_LIGHT_TOKEN": "unit-test-only"},
        {"LFL_COORDINATOR_LIGHT_ROLE": "invalid", "LFL_COORDINATOR_LIGHT_TOKEN": "unit-test-only"},
    ):
        assert not verify_coordinator_access(_settings(env), "unit-test-only")["allowed"]


def test_light_coordinator_managed_runtime_web_only(tmp_path):
    from llm_loop.runtime.resolver import resolve_effective

    token = "unit-test-runtime-coordinator-token"
    (tmp_path / "runtime.toml").write_text(
        '[web]\ncoordinator_light_role = "orchestrator"\n', encoding="utf-8"
    )
    env = {"LFL_COORDINATOR_LIGHT_TOKEN": token}
    web = resolve_effective("web", env=env, workspace_root=tmp_path)
    assert verify_coordinator_access(_settings(web.values), token)["allowed"]
    assert token not in repr(web.to_summary())
    assert token not in repr(web)
    for service in ("feishu", "learning", "wecom", "cli"):
        effective = resolve_effective(service, env=env, workspace_root=tmp_path)
        assert "LFL_COORDINATOR_LIGHT_TOKEN" not in effective.values
        assert not verify_coordinator_access(_settings(effective.values), token)["allowed"]


def test_light_coordinator_token_rejected_in_toml(tmp_path):
    import pytest

    from llm_loop.runtime.resolver import parse_runtime_toml

    path = tmp_path / "runtime.toml"
    path.write_text('[web]\ncoordinator_light_token = "unit-test-only"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="禁止存放凭证"):
        parse_runtime_toml(path)
