"""V12-B8：web 直接入口启动隔离 P0 的定向回归（F1 顺序 / F2 授权写 / F3 拒绝处置）。

硬约束：全部在临时目录或纯桩层面进行——**不启动任何实例、不碰生产 data/manifest、
不写生产身份文件**。``main()`` 的顺序断言走真实入口代码路径，只用 monkeypatch 把外部
副作用（identity / env / settings / manifest 写 / proc_versions / engine）换成记录桩。

F3（第二写方分裂/未知 → 拒绝）的**判定**由 C6 ``writer_root_gate`` 在
``write_runtime_manifest_checked`` 内执行（先于其任何生产数据副作用）；本文件只钉住
B 侧的接线义务：它必须先于任何其它持久写与 engine，且其 reasons 与授权拒绝同路处置。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import llm_loop.introspection.proc_version as proc_version_mod
import llm_loop.runtime.identity as identity_mod
import llm_loop.runtime.manifest as manifest_mod
import llm_loop.runtime.resolver as resolver_mod
import llm_loop.web as web
import llm_loop.web.runtime_isolation as ri


class _ReachedError(Exception):
    """engine 构造哨兵：到达即抛，证明入口已越过全部前置闸。"""


class _Outcome:
    """C6 ``RuntimeManifestOutcome`` 的契约形状（2 值解包 + ``failure`` 属性）。"""

    def __init__(self, path=None, reasons=(), failure=None):
        self.path = path
        self.reasons = tuple(reasons)
        self.failure = failure

    def __iter__(self):
        yield self.path
        yield self.reasons


def _ok_gate(data_dir: Path) -> dict:
    return {"ok": True, "reasons": [], "facts": {"data_dir": str(data_dir), "production_root": ""}}


def _deny_gate(reason: str) -> dict:
    return {"ok": False, "reasons": [reason], "facts": {"data_dir": "", "production_root": ""}}


def _patch_main(
    monkeypatch,
    *,
    data_dir: Path,
    gate1: dict | None = None,
    gate2: dict | None = None,
    binding_error: BaseException | None = None,
    settings_error: BaseException | None = None,
    checked=None,
    checked_absent: bool = False,
) -> list[str]:
    calls: list[str] = []
    gate_results = [gate1 or _ok_gate(data_dir), gate2 or _ok_gate(data_dir)]
    gate_calls = {"n": 0}

    def _gate(**kwargs):
        calls.append("verify_startup_isolation")
        idx = min(gate_calls["n"], 1)
        gate_calls["n"] += 1
        return gate_results[idx]

    def _rec(name: str, result=None, exc: BaseException | None = None):
        def inner(*args, **kwargs):
            calls.append(name)
            if exc is not None:
                raise exc
            return result

        return inner

    monkeypatch.setenv("WEB_HOST", "127.0.0.1")
    monkeypatch.setenv("WEB_PORT", "8917")
    monkeypatch.setenv("LFL_ENV_FILE", str(data_dir.parent / ".env"))
    monkeypatch.setenv("LFL_ROUTE", "web")
    monkeypatch.setattr(
        identity_mod, "enforce_identity", _rec("enforce_identity", SimpleNamespace(ok=True))
    )
    monkeypatch.setattr(resolver_mod, "legacy_env_snapshot", _rec("legacy_env_snapshot", {}))
    monkeypatch.setattr(web, "load_env_file", _rec("load_env_file"))
    monkeypatch.setattr(ri, "verify_startup_isolation", _gate)

    def _validator(name: str):
        def inner(*args, **kwargs):
            calls.append(name)
            if name == "validate_binding" and binding_error is not None:
                raise binding_error

        return inner

    monkeypatch.setattr(web, "validate_binding", _validator("validate_binding"))
    monkeypatch.setattr(web, "validate_auth_require", _validator("validate_auth_require"))
    monkeypatch.setattr(web, "validate_origin_allowlist", _validator("validate_origin_allowlist"))

    def _load_settings(*args, **kwargs):
        calls.append("load_settings")
        if settings_error is not None:
            raise settings_error
        return SimpleNamespace(data_dir=str(data_dir))

    monkeypatch.setattr(web, "load_settings", _load_settings)

    if checked_absent:
        monkeypatch.delattr(manifest_mod, "write_runtime_manifest_checked", raising=False)
    else:

        def _checked(*args, **kwargs):
            calls.append("write_runtime_manifest_checked")
            if isinstance(checked, BaseException):
                raise checked
            return checked

        monkeypatch.setattr(
            manifest_mod, "write_runtime_manifest_checked", _checked, raising=False
        )

    monkeypatch.setattr(proc_version_mod, "record_process_start", _rec("record_process_start"))
    monkeypatch.setattr(web, "_register_stack_dump_signal", _rec("_register_stack_dump_signal"))
    monkeypatch.setattr(web, "build_engine", _rec("build_engine", exc=_ReachedError()))
    return calls


def _run_main() -> tuple[str, object]:
    try:
        web.main()
    except SystemExit as exc:
        return "exit", exc.code
    except _ReachedError:
        return "reached_engine", None
    return "returned", None


_WRITES = ("write_runtime_manifest_checked", "record_process_start")
_CHECKS = (
    "enforce_identity",
    "verify_startup_isolation",
    "validate_binding",
    "validate_auth_require",
    "validate_origin_allowlist",
    "load_settings",
)


def test_main_happy_path_all_checks_precede_first_write(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    calls = _patch_main(
        monkeypatch,
        data_dir=data,
        checked=_Outcome(data / "runtime" / "runtime_manifest.json", ()),
    )
    outcome, code = _run_main()
    assert outcome == "reached_engine", (outcome, code, calls)
    assert calls[0] == "enforce_identity"
    assert calls[-1] == "build_engine"
    first_write = min(calls.index(name) for name in _WRITES)
    for check in _CHECKS:
        assert calls.index(check) < first_write, (check, calls)
    # 首个持久写必须是 manifest 授权写；proc_versions 在其后。
    assert calls.index("write_runtime_manifest_checked") < calls.index("record_process_start")
    # gate1 → 绑定/授权 → load_settings → gate2 的相对顺序保持。
    assert calls.index("validate_binding") < calls.index("load_settings")
    assert calls.index("load_settings") < calls.index("write_runtime_manifest_checked")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"gate1": _deny_gate("identity_not_ok")},
        {"binding_error": RuntimeError("远程监听须先配置鉴权")},
        {"settings_error": ValueError("缺少必填环境变量: LLM_API_KEY")},
        {"gate2": _deny_gate("settings_data_dir_mismatch")},
    ],
)
def test_main_readonly_denial_has_zero_writes_and_zero_engine(tmp_path, monkeypatch, kwargs):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    calls = _patch_main(monkeypatch, data_dir=data, checked=_Outcome(data / "m.json", ()), **kwargs)
    outcome, code = _run_main()
    assert outcome == "exit" and code == 2, (outcome, code, calls)
    assert not any(name in calls for name in _WRITES), calls
    assert "build_engine" not in calls


def test_main_manifest_authorization_denied_stops_before_proc_versions_and_engine(
    tmp_path, monkeypatch
):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    calls = _patch_main(
        monkeypatch,
        data_dir=data,
        checked=_Outcome(
            None,
            ("live_holder_conflict file=runtime_manifest.web.json pid=4242 state=alive_llm_loop",),
        ),
    )
    outcome, code = _run_main()
    assert outcome == "exit" and code == 2
    assert "write_runtime_manifest_checked" in calls
    assert "record_process_start" not in calls
    assert "build_engine" not in calls


def test_main_writer_root_split_reason_is_denied_like_authorization(tmp_path, monkeypatch):
    """F3：第二写方分裂（C6 ``writer_root_gate`` 的 reasons）必须拒启动、零 engine。"""

    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    calls = _patch_main(
        monkeypatch,
        data_dir=data,
        checked=_Outcome(
            None,
            (
                "writer_root_mismatch view=lfl_data_dir_env root=/prod/data "
                "authorized=/cand/data source=web/routes.py:3028",
            ),
        ),
    )
    outcome, code = _run_main()
    assert outcome == "exit" and code == 2
    assert "record_process_start" not in calls
    assert "build_engine" not in calls


def test_main_manifest_checked_entry_absent_is_fail_closed(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    calls = _patch_main(monkeypatch, data_dir=data, checked_absent=True)
    outcome, code = _run_main()
    assert outcome == "exit" and code == 2
    assert not any(name in calls for name in _WRITES), calls
    assert "build_engine" not in calls


def test_main_manifest_not_persisted_without_reasons_is_r3_fail_open(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    calls = _patch_main(monkeypatch, data_dir=data, checked=_Outcome(None, ()))
    outcome, _ = _run_main()
    assert outcome == "reached_engine", calls
    assert calls.index("write_runtime_manifest_checked") < calls.index("record_process_start")


def test_main_manifest_observation_failure_is_r3_fail_open(tmp_path, monkeypatch):
    """``failure`` 非空（授权之后的观测/落盘故障）→ 继续启动，不拒。"""

    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    calls = _patch_main(
        monkeypatch,
        data_dir=data,
        checked=_Outcome(data / "m.json", (), failure="audit_probe err=OSError"),
    )
    outcome, _ = _run_main()
    assert outcome == "reached_engine", calls


def test_main_manifest_oserror_is_r3_fail_open(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    calls = _patch_main(monkeypatch, data_dir=data, checked=OSError("disk full"))
    outcome, _ = _run_main()
    assert outcome == "reached_engine", calls


def test_main_manifest_unexpected_exception_is_fail_closed(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    calls = _patch_main(monkeypatch, data_dir=data, checked=RuntimeError("authorization internal error"))
    outcome, code = _run_main()
    assert outcome == "exit" and code == 2
    assert "record_process_start" not in calls
    assert "build_engine" not in calls


@pytest.mark.parametrize("checked", ["not-a-tuple", (None, "reasons-as-string"), (None, None)])
def test_main_manifest_contract_mismatch_is_fail_closed(tmp_path, monkeypatch, checked):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    calls = _patch_main(monkeypatch, data_dir=data, checked=checked)
    outcome, code = _run_main()
    assert outcome == "exit" and code == 2
    assert "record_process_start" not in calls
    assert "build_engine" not in calls
