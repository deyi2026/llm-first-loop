"""本地运行时注册表同步：缺省不得写入未经核验的显式输出预算（v1.2 §11.2 L02.1/L02.3）.

已核缺陷：_model_defaults 无条件写 max_tokens=16000；同步进注册表后该值被
providers.client_params 标成 model 级显式预算（max_tokens_source=model），client 按
explicit 硬发 payload.max_tokens —— 未经核验的模型输出能力成为普通任务硬边界，
且与 L02.1「未知能力保守且可见」相悖。

修复口径：
- 缺省不写该键：声明层无显式值时，请求层按协议/物理窗口/保守未知能力解析。
- 运维已写的显式值原样保留（merged 既有优先，不改写）。
- 既有注册表条目不被本修复隐式迁移（历史已写入的 16000 需属主另行裁决）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import llm_loop.web.local_runtime_admin as lra
from llm_loop.web import build_app

_STATUS = {
    "launchd": {"state": "running", "pid": 63923},
    "process": {"pid": 63923, "rss_mb": 55500},
    "server": {
        "port_listening": True,
        "health": True,
        "model_ids": ["qwen3.8-flash-next"],
        "model_count": 1,
    },
    "config": {
        "backend": "llama",
        "model_path": "/m/Qwen3.8-Flash-Next-00001-of-00003.gguf",
        "alias": "qwen3.8-flash-next",
        "ctx": 65536,
        "port": 8901,
    },
}


@pytest.fixture
def client(build_test_engine, fake_settings, monkeypatch) -> TestClient:
    engine, _ = build_test_engine([])
    monkeypatch.setattr(lra, "_lfrt_path", lambda _engine: "/fake/lfrt")
    monkeypatch.setattr(lra, "_stashed_backends", lambda _engine: ["mlx"])

    def fake_run(_engine, argv_tail, timeout_s):
        if argv_tail[:2] == ["status", "--json"]:
            return 0, json.dumps({"ok": True, "data": _STATUS})
        return 0, json.dumps({"ok": True, "data": {}})

    monkeypatch.setattr(lra, "_run_lfrt", fake_run)
    return TestClient(build_app(engine=engine))


def _create_provider(client: TestClient, model: dict) -> None:
    created = client.post(
        "/api/v1/providers",
        json={
            "expected_version": "missing",
            "provider": {
                "id": "cognilocal",
                "enabled": True,
                "base_url": "http://localhost:8901/v1",
                "api_key_env": "",
                "default_model": "",
                "timeout_s": 600,
                "models": [model],
            },
        },
    )
    assert created.status_code == 201, created.text


def _spec(fake_settings) -> dict:
    local = json.loads(
        (Path(fake_settings.data_dir) / "providers.local.json").read_text()
    )
    return local["cognilocal"]["models"]["qwen3.8-flash-next"]


def test_model_defaults_do_not_declare_unverified_max_tokens():
    defaults = lra._model_defaults({"ctx": 65536})
    assert "max_tokens" not in defaults
    # 其它缺省补齐行为不变（零回归）
    assert defaults["context"] == 65536
    assert defaults["wire_protocol"] == "openai"


def test_sync_does_not_write_max_tokens_when_operator_did_not(client, fake_settings):
    _create_provider(
        client,
        {
            "id": "qwen3.8-flash-next",
            "enabled": True,
            "context": 65536,
            "cost_tier": "free",
            "wire_protocol": "openai",
        },
    )
    # 基线：创建入口本身不写 max_tokens（缺陷只在 sync 缺省里）
    assert "max_tokens" not in _spec(fake_settings)
    result = lra.sync_provider_model(client.app.state.engine)
    assert result["registry_synced"] is True
    spec = _spec(fake_settings)
    assert "max_tokens" not in spec
    assert spec["wire_protocol"] == "openai"
    assert spec["send_tool_choice"] is True


def test_sync_preserves_operator_explicit_max_tokens(client, fake_settings):
    _create_provider(
        client,
        {
            "id": "qwen3.8-flash-next",
            "enabled": True,
            "context": 65536,
            "max_tokens": 4096,
            "cost_tier": "free",
            "wire_protocol": "openai",
        },
    )
    result = lra.sync_provider_model(client.app.state.engine)
    assert result["registry_synced"] is True
    assert _spec(fake_settings)["max_tokens"] == 4096
