"""Point-click occlusion prefilter (EVO-20261128-e9aa6f51 R2 / d3ffc7fa M6).

诚实边界（必须在消费方回执中保留）：

- CGWindowList **没有命中测试语义**（M6.4）：它不回答「点击会落到哪个窗口」。
  本模块只是保守前置过滤——「已知有窗口压在目标点上 → occluded」，不能证明
  「目标就是最前可交互表面」。
- 判定是**投递前瞬时观测**（basis=pre_delivery_observation，§3.5）：从观测到
  HID tap 之间存在时间差（TOCTOU 残余），不是「目标未被遮挡」的证明。
- alpha 是窗口整体不透明度（M6.3），不是逐点合成 alpha：只用于粗筛整体透明
  窗口，不能支持「该点其实可穿透」的判定。
- z_index 是本次枚举序下标（front→back，M6.2 物化）；CG 序官方不保证等于
  z 序，故 occluded 仅在高置信条件全部满足时给出，其余一律 undetermined
  （fail-open + 标注，§3.6），不据低置信信号拒投递。
- 同 app 前置兄弟窗口（如 sheet）判遮挡是**有意的 fail-closed**：拒绝可恢复，
  误点不可恢复（§3.6）。

范围硬边界（§3.1）：仅 do=click 且 target=point 适用。scroll（无光标位置）、
press_key（无窗口级焦点）、ax_ref/type/scroll_into_view/save_document（走 AX，
不经全局 HID tap）一律不在本门范围内——纳入会制造「半覆盖」的假安全感。
"""

from __future__ import annotations

from dataclasses import dataclass

from llm_loop.desktop.models import BoundsPt, WindowInfo

OCCLUSION_BASIS = "pre_delivery_observation"
# 三值判定：clear（无覆盖）/ occluded（高置信覆盖）/ undetermined（元数据缺失
# 或枚举失败——fail-open 放行，但回执必须带 residual=occlusion_unproven，§3.3）。


@dataclass(frozen=True)
class OcclusionVerdict:
    """遮挡判定结果（只读观测，不含窗口标题——标题可能含敏感内容，§5）。"""

    state: str  # "clear" | "occluded" | "undetermined"
    occluder_window_id: int | None = None
    occluder_bundle_id: str | None = None
    basis: str = OCCLUSION_BASIS


def _covers(bounds: BoundsPt, x: float, y: float) -> bool:
    """半开区间包含判定：右/下边界不含，避免相邻窗口贴边互判遮挡。"""
    return (
        bounds.x <= x < bounds.x + bounds.w
        and bounds.y <= y < bounds.y + bounds.h
    )


def assess_point_occlusion(
    windows: list[WindowInfo],
    target_window_id: int,
    x_pt: float,
    y_pt: float,
) -> OcclusionVerdict:
    """判定 (x_pt, y_pt) 是否被目标窗口之前的在屏窗口覆盖（§3.2 判定规则）。

    候选覆盖窗口须同时满足：on_screen、整体 alpha>0（缺失→不参与且记不完整，
    M6.5）、window_id != 目标、bounds 含目标点、枚举序在目标之前（M6.2）。
    全部高置信条件满足 → occluded（附最前遮挡者 id+bundle，不回显标题）；
    有覆盖候选但元数据不全（alpha/z_index 缺失）或候选为**全屏级覆盖**
    （bounds 完全包含目标窗口 bounds——真机教训 2026-11-28：Dock 层全屏
    backdrop alpha=1.0 但内容逐点透明度不可知（M6.3），会系统性误判遮挡；
    无法确证逐点遮挡 → 不可判定）→ undetermined；否则 clear。
    枚举为空/目标不在 on-screen 清单 → undetermined（无法判定，不猜）。
    """
    target: WindowInfo | None = None
    for window in windows:
        if window.window_id == target_window_id:
            target = window
            break
    if target is None or target.z_index is None:
        # 目标不在清单/无 z 序下标：无法建立「谁在目标之前」的序，不猜。
        return OcclusionVerdict("undetermined")

    occluders: list[WindowInfo] = []
    metadata_incomplete = False
    target_bounds = target.bounds_pt
    for window in windows:
        if window.window_id == target_window_id or not window.on_screen:
            continue
        bounds = window.bounds_pt
        if bounds is None or bounds.w <= 0 or bounds.h <= 0:
            continue
        if not _covers(bounds, x_pt, y_pt):
            continue
        # 压在目标点上的窗口（候选遮挡者）：
        if window.alpha is None:
            # M6.5：alpha 未知 → 不判 occluded，但也不能判 clear（不可判定）。
            metadata_incomplete = True
            continue
        if window.alpha <= 0:
            # M6.3：整体透明窗口粗筛排除（alpha 只是粗筛，不是逐点穿透证明）。
            continue
        if window.z_index is None:
            metadata_incomplete = True
            continue
        if window.z_index < target.z_index:
            superset_of_target = (
                target_bounds is not None
                and bounds.x <= target_bounds.x
                and bounds.y <= target_bounds.y
                and bounds.x + bounds.w >= target_bounds.x + target_bounds.w
                and bounds.y + bounds.h >= target_bounds.y + target_bounds.h
            )
            # R3-P2.2（REVISE subagent_3cec3f4079dd）：目标 bounds 缺失时
            # 无法排除「候选是全屏级覆盖」→ 与 superset 同落 undetermined，
            # 不判 occluded（M7.2 同类误判面：宁可放行+residual，不据低置信拒投递）。
            if target_bounds is None or superset_of_target:
                # 全屏级覆盖（2026-11-28 真机 M7.2 核对：Dock layer-20 全屏
                # backdrop）：CGWindowList 无法给出逐点合成 alpha（M6.3），
                # 无法确证该点真被覆盖 → 不可判定（fail-open + residual 标注），
                # 不据低置信信号拒投递（§3.6）。
                metadata_incomplete = True
                continue
            occluders.append(window)

    if occluders:
        # 入列前已滤 z_index=None（L97-99），`or 0` 仅为满足 min key 的
        # SupportsRichComparison 类型约束的不可达兜底。
        front = min(occluders, key=lambda window: window.z_index or 0)
        return OcclusionVerdict(
            "occluded",
            occluder_window_id=front.window_id,
            occluder_bundle_id=front.bundle_id,
        )
    if metadata_incomplete:
        return OcclusionVerdict("undetermined")
    return OcclusionVerdict("clear")
