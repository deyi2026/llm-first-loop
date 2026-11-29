# EVO-20261128-e9aa6f51 R2 + d3ffc7fa M6：point-click 遮挡门可证伪性套件。
"""单测证明「代码按设计运行」；判据对真实环境成立须另证（M7 真机优先）——
本文件的 darwin 用例只覆盖真实 CGWindowList 上纯判定的正/负两向，
端到端 live 投递证据见 artifacts/evo20261128/live_probe_occlusion.py 的运行回执。

z 序语义：z_index=CGWindowList 枚举序下标，0 = 最前（front→back）。

- §3.2 判定规则：on_screen、alpha>0、非目标、bounds 含点、枚举序在目标之前。
- M6.5：alpha 缺失 → 不判 occluded，落 undetermined（未知→不参与判定）。
- M6.3：alpha=0（整体透明）→ 粗筛排除。
- §3.6：同 app 前置兄弟窗口（sheet）判遮挡——有意的 fail-closed。
- §3.3：occluded → 拒投递（point_occluded）；undetermined → 放行 + residual。
- §3.1 范围硬边界：ax_ref click 不经遮挡门（无 occlusion 键）。
- M4：遮挡拒绝不复用 dispatch_state/not_dispatched；经同一派生点 → not_attempted。
- M6.8：遮挡结论不并入 world 指纹/令牌。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import pytest
from test_desktop_operate_actoutcome_v01 import FakeOutcomeBackend, _runner, _window

from llm_loop.desktop.models import ActOutcome, BoundsPt, WindowInfo
from llm_loop.desktop.occlusion import assess_point_occlusion


def _w(window_id, z_index, *, on_screen=True, alpha=1.0, bounds=(0.0, 38.0, 800.0, 600.0),
       bundle_id="com.example.a", layer=0):
    return WindowInfo(
        window_id=window_id, pid=100 + window_id, app=f"App{window_id}",
        bundle_id=bundle_id, title=None, title_available=False, title_redacted=False,
        bounds_pt=BoundsPt(*bounds), layer=layer, on_screen=on_screen,
        is_foreground=False, alpha=alpha, z_index=z_index,
    )


def test_front_window_covering_point_is_occluded_with_occluder_identity():
    # z0=最前（枚举序第一个）；它覆盖目标点 → occluded，指向最前的覆盖者。
    windows = [_w(2, 0, bounds=(0, 0, 400, 400)), _w(1, 1, bounds=(0, 0, 800, 600))]
    verdict = assess_point_occlusion(windows, target_window_id=1, x_pt=100.0, y_pt=100.0)
    assert verdict.state == "occluded"
    assert verdict.occluder_window_id == 2
    assert verdict.occluder_bundle_id == "com.example.a"
    assert verdict.basis == "pre_delivery_observation"  # §3.5 TOCTOU 口径


def test_clear_when_no_window_covers_point():
    windows = [_w(2, 0, bounds=(500, 500, 100, 100)), _w(1, 1)]
    verdict = assess_point_occlusion(windows, 1, 100.0, 100.0)
    assert verdict.state == "clear"
    assert verdict.occluder_window_id is None


def test_alpha_missing_on_coverer_is_undetermined_not_occluded():
    # M6.5：alpha 缺失（None）→ 不参与判定，且不能判 clear。
    windows = [_w(2, 0, alpha=None), _w(1, 1)]
    verdict = assess_point_occlusion(windows, 1, 100.0, 100.0)
    assert verdict.state == "undetermined"


def test_transparent_coverer_is_filtered_out():
    # M6.3：整体 alpha=0 → 粗筛排除（不是逐点穿透证明，只是粗筛）。
    windows = [_w(2, 0, alpha=0.0), _w(1, 1)]
    assert assess_point_occlusion(windows, 1, 100.0, 100.0).state == "clear"


def test_offscreen_and_behind_windows_do_not_occlude():
    windows = [
        _w(3, 5, on_screen=False),          # 离屏：不参与
        _w(2, 3, bounds=(0, 0, 800, 600)),  # 枚举序在目标之后（z 序更低）：不算遮挡
        _w(1, 1),
    ]
    assert assess_point_occlusion(windows, 1, 100.0, 100.0).state == "clear"


def test_same_app_front_sibling_sheet_is_occluded_intentional_fail_closed():
    windows = [
        _w(2, 0, bounds=(0, 0, 400, 300), bundle_id="com.example.a"),  # sheet（同 app，更前）
        _w(1, 1, bundle_id="com.example.a"),
    ]
    verdict = assess_point_occlusion(windows, 1, 100.0, 100.0)
    assert verdict.state == "occluded"  # §3.6：拒绝可恢复，误点不可恢复


def test_half_open_boundary_edges_do_not_count():
    windows = [_w(2, 0, bounds=(0, 0, 100, 100)), _w(1, 1)]
    assert assess_point_occlusion(windows, 1, 100.0, 100.0).state == "clear"   # 右边界不含
    assert assess_point_occlusion(windows, 1, 99.999, 99.999).state == "occluded"


def test_target_missing_or_unordered_is_undetermined():
    assert assess_point_occlusion([], 1, 0.0, 0.0).state == "undetermined"
    no_z = WindowInfo(
        window_id=1, pid=1, app="A", bundle_id="b", title=None, title_available=False,
        title_redacted=False, bounds_pt=BoundsPt(0, 0, 10, 10), layer=0,
        on_screen=True, is_foreground=False,  # z_index 缺省 None（旧构造点/fake）
    )
    verdict = assess_point_occlusion([no_z], 1, 5.0, 5.0)
    assert verdict.state == "undetermined"


def test_fullscreen_backdrop_superset_is_undetermined_not_occluded():
    # M7.2 真机教训（2026-11-28 live probe 实测）：Dock layer-20 全屏 backdrop
    # （alpha=1.0、枚举序在全部应用窗口之前）会把每个应用窗口中心都判成
    # occluded——系统性误报。其内容逐点透明度 CGWindowList 不可知（M6.3），
    # bounds 完全包含目标窗口的覆盖者 → undetermined（fail-open + residual）。
    backdrop = _w(15, 13, bounds=(0, 0, 1512, 982), bundle_id="com.apple.dock", layer=20)
    chrome = _w(143, 15, bounds=(0, 33, 1512, 879), bundle_id="com.google.Chrome")
    windows = [backdrop, chrome]
    verdict = assess_point_occlusion(windows, 143, 756.0, 472.5)
    assert verdict.state == "undetermined"
    assert verdict.occluder_window_id is None
    # 局部真实遮挡者不受影响：sheet（非 superset、确实盖住测试点）仍判 occluded。
    sheet = _w(2, 14, bounds=(600, 300, 400, 300), bundle_id="com.google.Chrome")
    verdict2 = assess_point_occlusion([backdrop, chrome, sheet], 143, 756.0, 472.5)
    # backdrop（superset）不可判定，但 sheet 是确证的局部遮挡者——「该点被遮挡」
    # 仍然确定，优先 occluded（undetermined 只在唯一覆盖者不可判定时给）。
    assert verdict2.state == "occluded" and verdict2.occluder_window_id == 2
    verdict3 = assess_point_occlusion([chrome, sheet], 143, 756.0, 472.5)
    assert verdict3.state == "occluded" and verdict3.occluder_window_id == 2


# ── 工具链：遮挡门拒绝 / undetermined 放行 / 范围硬边界 ───────────────────


class _OcclusionBackend(FakeOutcomeBackend):
    """windows 可配置（目标窗口 id 必须=101）；act 通道返回成功。"""

    def __init__(self, *, windows):
        super().__init__(set_value_outcome=ActOutcome(
            ok=True, dispatch_state="dispatched", dispatch_basis="ax_accepted"))
        self.windows = windows


_POINT_KW = {"do": "click", "window_id": 101, "target": {"point": {"x": 100.0, "y": 300.0}}}


def test_gate_refuses_occluded_point_click_with_point_occluded():
    backend = _OcclusionBackend(windows=[_w(102, 0, bounds=(0, 0, 400, 400)), _w(101, 1, bundle_id="com.google.Chrome")])
    rows: list[dict] = []
    run, _reg = _runner(backend, rows)
    dry = run(**_POINT_KW, dry_run=True)
    # R2-c：dry_run 只提示不拒绝（§3.5），但预判已在回执中。
    assert dry["ok"] is True and dry["occlusion_state"] == "occluded"
    assert dry["occlusion_basis"] == "pre_delivery_observation"
    assert dry["delivery_disposition"] == "not_attempted"
    payload = run(**_POINT_KW, dry_run=False, confirm_token=dry["confirm_token"])
    assert payload["applied"] is False
    assert payload["error_code"] == "point_occluded"
    assert payload["occlusion_state"] == "occluded"
    assert payload["occluder_window_id"] == 102
    # M4/M6.8：不复用 dispatch_state=not_dispatched；经同一派生点 = not_attempted。
    assert "dispatch_state" not in payload
    assert payload["delivery_disposition"] == "not_attempted"
    assert payload["delivery_retry_safe"] is True
    row = rows[-1]
    assert row["error_code"] == "point_occluded"
    assert row["occlusion_state"] == "occluded"


def test_gate_passes_undetermined_with_occlusion_unproven_residual():
    # fake 窗口无 z_index（缺省 None）→ undetermined → 放行 + 标注。
    backend = _OcclusionBackend(windows=[_window()])
    rows: list[dict] = []
    run, _reg = _runner(backend, rows)
    kwargs = {"do": "click", "window_id": 101, "target": {"point": {"x": 100.0, "y": 300.0}}}
    dry = run(**kwargs, dry_run=True)
    assert dry["occlusion_state"] == "undetermined"
    assert dry["residual"] == "occlusion_unproven"
    payload = run(**kwargs, dry_run=False, confirm_token=dry["confirm_token"])
    assert payload["applied"] is True
    assert payload["occlusion_state"] == "undetermined"
    assert payload["residual"] == "occlusion_unproven"
    assert rows[-1]["residual"] == "occlusion_unproven"


def test_gate_scope_hard_boundary_ax_ref_click_has_no_occlusion_keys():
    backend = _OcclusionBackend(windows=[_w(102, 0, bounds=(0, 0, 400, 400)), _w(101, 1, bundle_id="com.google.Chrome")])
    rows: list[dict] = []
    run, _reg = _runner(backend, rows)
    kwargs = {"do": "click", "window_id": 101, "target": {"ax_ref": "0.0"}}
    dry = run(**kwargs, dry_run=True)
    assert "occlusion_state" not in dry  # §3.1：ax_ref 不在门范围内
    payload = run(**kwargs, dry_run=False, confirm_token=dry["confirm_token"])
    assert payload["applied"] is True
    assert "occlusion_state" not in payload


def test_occlusion_never_enters_world_fingerprint():
    # M6.8：遮挡结论不并入 world 指纹/令牌——同一世界下两次 dry_run 的
    # pre_sha256 与 world_version 不因 occluder 配置差异而变化。
    base_windows = [_w(101, 1, bundle_id="com.google.Chrome")]
    occluded_windows = [_w(102, 0, bounds=(0, 0, 400, 400)), _w(101, 1, bundle_id="com.google.Chrome")]
    shas = []
    for windows in (base_windows, occluded_windows):
        backend = _OcclusionBackend(windows=windows)
        rows: list[dict] = []
        run, _reg = _runner(backend, rows)
        dry = run(**_POINT_KW, dry_run=True)
        shas.append((dry["pre_sha256"], dry["world_version"]))
    assert shas[0] == shas[1]


# ── darwin 真机：纯判定正/负两向（M7：判据须在真实 CGWindowList 上验证）────


@pytest.mark.skipif(sys.platform != "darwin", reason="真机 CGWindowList 判据验证")
def test_live_cgwindowlist_positive_and_negative_verdicts():
    from llm_loop.desktop.backend_macos import MacOSDesktopBackend

    backend = MacOSDesktopBackend()
    windows = backend.list_windows()
    assert windows, "真机应至少有一个在屏窗口"
    front = windows[0]  # front→back 序第一个 = 枚举序最靠前
    b = front.bounds_pt
    px, py = b.x + b.w / 2, b.y + b.h / 2
    positive = assess_point_occlusion(windows, front.window_id, px, py)
    # 正向：最前窗口中心不应被判遮挡（clear；若有系统浮层覆盖则 undetermined——
    # 两者都不构成「最前窗口被挡」的误报）。
    assert positive.state in ("clear", "undetermined"), positive
    negative_seen = False
    for lower in windows[1:]:
        lb = lower.bounds_pt
        if lb.w <= 0 or lb.h <= 0:
            continue
        lx, ly = lb.x + lb.w / 2, lb.y + lb.h / 2
        verdict = assess_point_occlusion(windows, lower.window_id, lx, ly)
        if verdict.state == "occluded":
            negative_seen = True
            # 负向交叉核对：遮挡者必须是枚举序在目标之前的窗口。
            assert verdict.occluder_window_id is not None
            occluder = next(w for w in windows if w.window_id == verdict.occluder_window_id)
            assert occluder.z_index < lower.z_index
            break
    # 至少在真实多窗口环境下能观察到一次负向；单窗口环境如实跳过（不外推）。
    if not negative_seen:
        pytest.skip("真机单窗口/无覆盖场景，负向不可观测（不外推）")


def test_target_bounds_missing_coverer_is_undetermined_not_occluded():
    """P2.2：目标窗口 bounds 缺失 → 无法排除「候选是全屏级覆盖」。

    不得把候选当确证遮挡者（M7.2 同类误判面）：落 undetermined
    （fail-open + residual），不判 occluded。
    """
    target = WindowInfo(
        window_id=1, pid=101, app="App1", bundle_id="com.example.a",
        title=None, title_available=False, title_redacted=False,
        bounds_pt=None, layer=0, on_screen=True, is_foreground=False, z_index=1,
    )
    backdrop = _w(15, 0, bounds=(0, 0, 1512, 982))
    verdict = assess_point_occlusion([backdrop, target], 1, 100.0, 100.0)
    assert verdict.state == "undetermined"
    assert verdict.occluder_window_id is None
