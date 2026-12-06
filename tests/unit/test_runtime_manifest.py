"""R3 Runtime Manifest 测试（RUNTIME-SOT-WIRE）。

核心验收（tasks.md R3 / design P0.5）：
  字段完整（P0.5 清单）/ 绝不记录 API key / config 变化 → hash 变化 /
  providers 各来源/effective hash / write-read roundtrip / launch 端到端落盘。
"""
import json
import os
import subprocess
from pathlib import Path

import pytest

from llm_loop.runtime.identity import compute_identity
from llm_loop.runtime.manifest import (
    build_manifest,
    config_hash,
    health_identity,
    providers_hashes,
    read_manifest,
    write_manifest,
)
from llm_loop.runtime.resolver import resolve_effective

# design P0.5 字段清单（验收断言用，逐项必须存在）
P05_FIELDS = [
    "workspace_root", "git_head", "python_executable", "llm_loop_module", "build_identity",
    "service", "pid", "model_ref", "provider_id", "provider_endpoint_host",
    "history_budget_chars", "max_input_tokens", "max_tokens",
    "data_dir", "config_sources", "config_hash", "semantic_scopes", "semantic_scope_sources",
    "providers_base_hash", "providers_local_hash", "providers_override_hash",
    "providers_env_hash", "providers_effective_hash",
]

_PROVIDERS = {
    "glm": {
        "base_url": "https://open.bigmodel.cn/api/coding/paas/v4",
        "max_input_tokens": 184000,
        "max_tokens": 16000,
        "models": {"glm-5.3": {"context": 1000000}},
    }
}


@pytest.fixture(autouse=True)
def _cold_start_scheduler(monkeypatch):
    """还原真实新服务进程的冷启动事实：F3 闸前不加载 scheduler（实测）。

    pytest 进程内若已加载**真实** ``llm_loop.core.scheduler``，其 import 时冻结根来自
    本进程 env（实测指向仓库 data），会让 launch 端到端用例被 materialized 视图误判为
    写方分裂；显式注入的冻结事实桩（非 ModuleType）保留，不削弱 materialized 负例。
    """
    import sys as _sys
    import types as _types

    loaded = _sys.modules.get("llm_loop.core.scheduler")
    if isinstance(loaded, _types.ModuleType):
        monkeypatch.delitem(_sys.modules, "llm_loop.core.scheduler", raising=False)


def _mk(tmp_path: Path, env_lines: list[str]) -> Path:
    (tmp_path / ".env").write_text("\n".join(env_lines) + "\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='t'\n")
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    (data / "providers.json").write_text(json.dumps(_PROVIDERS))
    return data


def test_manifest_fields_complete_and_no_api_key(tmp_path, monkeypatch):
    """P0.5 字段清单全覆盖 + 密钥绝不入 manifest。"""
    _mk(tmp_path, ["LLM_MODEL=glm/glm-5.3", "HISTORY_MAX_CHARS=150000"])
    monkeypatch.setenv("LFL_WORKSPACE_ROOT", str(tmp_path))
    report = compute_identity()
    ec = resolve_effective("web", env={"LLM_API_KEY": "sk-secret-xyz"},
                           workspace_root=tmp_path)
    m = build_manifest("web", ec, report)
    for f in P05_FIELDS:
        assert f in m, f"缺 P0.5 字段: {f}"
    assert "sk-secret-xyz" not in str(m)  # 密钥明文绝不出现
    assert m["model_ref"] == "glm/glm-5.3"
    assert m["provider_id"] == "glm"
    assert m["provider_endpoint_host"] == "open.bigmodel.cn"
    assert m["history_budget_chars"] == "150000"
    assert m["max_input_tokens"] == 184000
    assert m["max_tokens"] == 16000  # model 缺省时继承 provider 级输出预算


def test_config_hash_changes_on_cli_override(tmp_path, monkeypatch):
    """Effective config override changes the config hash（R3 验收判据）."""
    _mk(tmp_path, ["LLM_MODEL=glm/glm-5.3"])
    monkeypatch.setenv("LFL_WORKSPACE_ROOT", str(tmp_path))
    ec1 = resolve_effective("web", workspace_root=tmp_path)
    ec2 = resolve_effective(
        "web", cli_overrides={"LLM_MODEL": "deepseek/deepseek-v4-flash"},
        workspace_root=tmp_path)
    assert config_hash(ec1) != config_hash(ec2)


def test_manifest_exposes_service_scoped_semantic_values_and_sources(tmp_path, monkeypatch):
    _mk(tmp_path, ["LLM_MODEL=glm/glm-5.3", "SEMANTIC_DOCS_ENABLED=0"])
    (tmp_path / "runtime.toml").write_text(
        """
[llm]
model = "glm/glm-5.3"
[semantic]
memory = true
docs = false
experience = false
[semantic.feishu]
docs = true
""".strip()
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("LFL_WORKSPACE_ROOT", str(tmp_path))
    report = compute_identity()
    ec = resolve_effective("feishu", env={}, workspace_root=tmp_path)
    manifest = build_manifest("feishu", ec, report)

    assert manifest["semantic_scopes"] == {
        "memory": True,
        "archive": False,
        "method": False,
        "docs": True,
        "experience": False,
    }
    assert manifest["semantic_scope_sources"]["memory"] == "runtime_toml"
    assert manifest["semantic_scope_sources"]["docs"] == "runtime_toml_service:feishu"
    assert manifest["semantic_scope_sources"]["experience"] == "runtime_toml"


def test_providers_hashes_legacy_override_is_diagnostic_not_effective(tmp_path, monkeypatch):
    """No runtime Registry consumer reads providers.override.json anymore."""
    _mk(tmp_path, ["LLM_MODEL=glm/glm-5.3"])
    data = tmp_path / "data"
    h1 = providers_hashes(data)
    assert h1["providers_override_hash"] == ""
    assert h1["providers_effective_hash"] == h1["providers_base_hash"]
    (data / "providers.override.json").write_text(
        json.dumps({"glm": {"history_budget_chars": 100000}}))
    h2 = providers_hashes(data)
    assert h2["providers_override_hash"]
    assert h2["providers_effective_hash"] == h2["providers_base_hash"]


def test_providers_hashes_local_overlay_is_effective_snapshot(tmp_path):
    """Web full local snapshot owns the effective registry without rewriting tracked seed."""
    _mk(tmp_path, ["LLM_MODEL=glm/glm-5.3"])
    data = tmp_path / "data"
    local = {
        "local": {
            "base_url": "https://local.example/v1",
            "api_key_env": "",
            "default_model": "m",
            "models": {"m": {"context": 262144}},
        }
    }
    (data / "providers.local.json").write_text(json.dumps(local), encoding="utf-8")
    hashes = providers_hashes(data)
    assert hashes["providers_local_hash"]
    assert hashes["providers_effective_hash"] == hashes["providers_local_hash"]
    assert hashes["providers_effective_hash"] != hashes["providers_base_hash"]

def test_manifest_effective_provider_facts_follow_model_providers_env(tmp_path, monkeypatch):
    """Highest-priority MODEL_PROVIDERS owns manifest facts without exposing contents."""
    import hashlib

    _mk(tmp_path, ["LLM_MODEL=glm/glm-5.3"])
    raw = json.dumps(
        {
            "glm": {
                "base_url": "https://env-provider.example/v1",
                "api_key_env": "ENV_ONLY_SECRET_NAME",
                "max_input_tokens": 77777,
                "max_tokens": 3333,
                "models": {"glm-5.3": {"context": 999999}},
            }
        },
        separators=(",", ":"),
    )
    monkeypatch.setenv("MODEL_PROVIDERS", raw)
    monkeypatch.setenv("LFL_WORKSPACE_ROOT", str(tmp_path))
    report = compute_identity()
    ec = resolve_effective("web", workspace_root=tmp_path)
    manifest = build_manifest("web", ec, report)

    expected = hashlib.sha256(raw.encode()).hexdigest()
    assert manifest["providers_env_hash"] == expected
    assert manifest["providers_effective_hash"] == expected
    assert manifest["provider_endpoint_host"] == "env-provider.example"
    assert manifest["max_input_tokens"] == 77777
    assert manifest["max_tokens"] == 3333
    assert raw not in str(manifest)


def test_manifest_reads_dotenv_model_providers_before_service_load(tmp_path, monkeypatch):
    """runtime.launch and post-load service manifests observe one dotenv source."""
    import hashlib

    raw = json.dumps(
        {
            "glm": {
                "base_url": "http://127.0.0.1:8901/v1",
                "api_key_env": "",
                "models": {"glm-5.3": {"context": 123456}},
            }
        },
        separators=(",", ":"),
    )
    _mk(tmp_path, ["LLM_MODEL=glm/glm-5.3", f"MODEL_PROVIDERS={raw}"])
    monkeypatch.delenv("MODEL_PROVIDERS", raising=False)
    monkeypatch.setenv("LFL_WORKSPACE_ROOT", str(tmp_path))
    report = compute_identity()
    ec = resolve_effective("web", workspace_root=tmp_path)
    manifest = build_manifest("web", ec, report)

    assert manifest["providers_env_hash"] == hashlib.sha256(raw.encode()).hexdigest()
    assert manifest["providers_effective_hash"] == manifest["providers_env_hash"]
    assert manifest["provider_endpoint_host"] == "127.0.0.1:8901"


def test_manifest_malformed_model_providers_does_not_fabricate_lower_source(tmp_path, monkeypatch):
    _mk(tmp_path, ["LLM_MODEL=glm/glm-5.3"])
    monkeypatch.setenv("MODEL_PROVIDERS", "{malformed")
    monkeypatch.setenv("LFL_WORKSPACE_ROOT", str(tmp_path))
    report = compute_identity()
    ec = resolve_effective("web", workspace_root=tmp_path)
    manifest = build_manifest("web", ec, report)

    assert manifest["providers_env_hash"]
    assert manifest["providers_effective_hash"] == ""
    assert manifest["providers_base_hash"]
    assert manifest["provider_endpoint_host"] == ""
    assert manifest["max_input_tokens"] == ""


def test_write_read_roundtrip_and_health_identity(tmp_path, monkeypatch):
    """原子写 + 读回一致 + /health 精简 identity 回读。"""
    _mk(tmp_path, ["LLM_MODEL=glm/glm-5.3"])
    monkeypatch.setenv("LFL_WORKSPACE_ROOT", str(tmp_path))
    report = compute_identity()
    ec = resolve_effective("web", workspace_root=tmp_path)
    m = build_manifest("web", ec, report)
    out = write_manifest(m, report.data_dir)
    assert out.is_file()
    assert read_manifest(report.data_dir) == m
    ident = health_identity(report.data_dir)
    assert ident["model"] == "glm/glm-5.3"
    assert ident["provider"] == "glm"
    assert ident["config_hash"] == m["config_hash"]
    assert ident["build_identity"] == m["build_identity"]


def test_learning_manifest_has_service_specific_live_identity(tmp_path):
    manifest = {"service": "learning", "pid": 12345}
    write_manifest(manifest, tmp_path)
    specific = tmp_path / "runtime" / "runtime_manifest.learning.json"
    assert json.loads(specific.read_text(encoding="utf-8")) == manifest


def test_launch_writes_manifest_end_to_end(tmp_path, monkeypatch, capsys):
    """端到端：launch main() 真实路径（runpy 劫持不真启动）→ manifest 落盘。

    验收：web/feishu 启动后 manifest 存在且字段完整。
    """
    from llm_loop.runtime import launch as launch_mod
    # V12-C4：隔离根必须写进 runtime root 的 .env —— shell 导出的 DATA_DIR/LFL_DATA_DIR
    # 会被 resolver 记入 ignored_shell_env（非权威）。否则身份视图（fixture/data）与
    # 引擎视图（实际加载包根 → 本仓库 data）不一致，launch 按新门禁拒启动。
    _mk(tmp_path, ["LLM_MODEL=glm/glm-5.3", "LLM_API_KEY=sk-dotenv-key",
                   f"DATA_DIR={tmp_path / 'data'}", f"LFL_DATA_DIR={tmp_path / 'data'}"])
    monkeypatch.setenv("LFL_WORKSPACE_ROOT", str(tmp_path))
    # LFL_RUNTIME_ROOT wins over WORKSPACE_ROOT in _default_runtime_root; without
    # this the test reads the real repo's runtime.toml (if present) instead of the
    # tmp .env fixture → config_sources flips to runtime_toml on dev machines.
    monkeypatch.setenv("LFL_RUNTIME_ROOT", str(tmp_path))
    monkeypatch.delenv("PYTHONPATH", raising=False)
    called = {}
    monkeypatch.setattr(launch_mod.runpy, "run_module",
                        lambda mod, run_name: called.setdefault("mod", mod))
    saved = dict(os.environ)
    try:
        rc = launch_mod.main(["web"])
    finally:  # apply_to_environ 会写进程环境，测试后恢复
        os.environ.clear()
        os.environ.update(saved)
    assert rc == 0
    assert called["mod"] == "llm_loop.web"
    m = read_manifest(tmp_path / "data")
    assert m is not None, "launch 后 manifest 未落盘"
    assert m["service"] == "web"
    assert m["config_sources"]["LLM_MODEL"] == "dotenv"
    assert "sk-dotenv-key" not in json.dumps(m)
    # stderr 应有 manifest 路径回显
    err = capsys.readouterr().err
    assert "runtime_manifest.json" in err


@pytest.mark.parametrize("placement", ["inherited_git_dir", "ancestor_repository"])
def test_launch_manifest_stays_in_fixture(tmp_path, monkeypatch, placement):
    """A non-repository fixture must never inherit another repository's data or SHA."""
    from llm_loop.runtime import launch as launch_mod

    repo = tmp_path / "simulated-production"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Fixture", "-c",
         "user.email=fixture@example.invalid", "commit", "--allow-empty", "-qm", "base"],
        check=True,
    )
    fixture = (repo if placement == "ancestor_repository" else tmp_path) / "fixture"
    fixture.mkdir()
    # V12-C4：隔离根写进 fixture 的 .env 才是权威值（下面的 monkeypatch.setenv 仍保留，
    # 用于证明 shell 导出值不改变解析结果）。
    _mk(fixture, ["LLM_MODEL=glm/glm-5.3",
                  f"DATA_DIR={fixture / 'data'}", f"LFL_DATA_DIR={fixture / 'data'}"])
    production_runtime = repo / "data" / "runtime"
    production_runtime.mkdir(parents=True)
    sentinel = '{"sentinel":true}'
    manifests = [production_runtime / name for name in (
        "runtime_manifest.json", "runtime_manifest.web.json",
    )]
    for path in manifests:
        path.write_text(sentinel)
    monkeypatch.setenv("LFL_WORKSPACE_ROOT", str(fixture))
    monkeypatch.setenv("LFL_RUNTIME_ROOT", str(fixture))
    monkeypatch.setenv("DATA_DIR", str(fixture / "data"))
    monkeypatch.setenv("LFL_DATA_DIR", str(fixture / "data"))
    monkeypatch.delenv("LFL_ALLOW_RUNTIME_OVERRIDE", raising=False)
    if placement == "inherited_git_dir":
        monkeypatch.setenv("GIT_DIR", str(repo / ".git"))
    monkeypatch.setattr(launch_mod.runpy, "run_module", lambda *args, **kwargs: None)
    assert launch_mod.main(["web"]) == 0
    assert all(path.read_text() == sentinel for path in manifests)
    manifest = read_manifest(fixture / "data")
    assert manifest is not None
    assert manifest["git_head"] == "unknown"
    assert manifest["build_identity"]["git_available"] is False


def test_dry_run_does_not_write_manifest(tmp_path, monkeypatch, capsys):
    """dry-run 只预览不落盘（manifest 属于真实启动事实）。"""
    _mk(tmp_path, ["LLM_MODEL=glm/glm-5.3"])
    monkeypatch.setenv("LFL_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.delenv("PYTHONPATH", raising=False)
    from llm_loop.runtime import launch as launch_mod
    rc = launch_mod.main(["web", "--dry-run"])
    assert rc == 0
    assert not (tmp_path / "data" / "runtime" / "runtime_manifest.json").exists()
    out = capsys.readouterr().out
    assert "config_hash" in out  # 预览内容含指纹


def test_manifest_and_health_identity_expose_knowledge_health(tmp_path, monkeypatch):
    _mk(tmp_path, ["LLM_MODEL=glm/glm-5.3"])
    (tmp_path / "experiences").mkdir()
    (tmp_path / "experiences" / "EXPERIENCE-20260913-known.md").write_text("x", encoding="utf-8")
    (tmp_path / "methods" / "seed").mkdir(parents=True)
    (tmp_path / "methods" / "seed" / "METHOD.md").write_text("x", encoding="utf-8")
    (tmp_path / "skills" / "probe").mkdir(parents=True)
    (tmp_path / "skills" / "probe" / "SKILL.md").write_text("x", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "ai_rules.md").write_text("## RULE-AI-00\nprobe\n", encoding="utf-8")
    # 环境隔离：本测试假定"干净 env + tmp 工作区"。在 LFL 服务运行时内跑套件时，
    # 进程 env 会带重启契约（EXPERIENCES_DIR/LFL_DATA_DIR/LFL_RUNTIME_ROOT 等
    # 指向真实工作区），_knowledge_runtime_paths 从 os.environ 捡走覆盖键，
    # 会把 knowledge_health 统计到真实工作区而非 tmp（曾实测 297 vs 1）。
    for _k in (
        "DATA_DIR", "LFL_DATA_DIR", "EXPERIENCES_DIR", "METHODS_DIR",
        "METHOD_SEED_DIR", "SKILLS_DIR", "DOCS_DIR", "LFL_RUNTIME_ROOT",
    ):
        monkeypatch.delenv(_k, raising=False)
    monkeypatch.setenv("LFL_WORKSPACE_ROOT", str(tmp_path))
    report = compute_identity()
    ec = resolve_effective("web", workspace_root=tmp_path)
    manifest = build_manifest("web", ec, report)
    assert manifest["knowledge_health"]["status"] == "healthy"
    assert manifest["knowledge_health"]["stores"]["experience"]["records"] == 1
    write_manifest(manifest, report.data_dir)
    ident = health_identity(report.data_dir)
    assert ident["knowledge"]["status"] == "healthy"
