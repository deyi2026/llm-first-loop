"""B8 v1 · 几何矫正层：v0 零回归、斜拍/旋转+前缩/低墨自我补全、应拦输入仍拦（RULE-AI-35）。"""

from __future__ import annotations

import math

import numpy as np
import pytest
from PIL import Image

from ctp_conformance.synth import SCALE, foreign_grid, min_hamming, render_grid, render_tag
from ctp_reader.decode36h11 import CORRECTION_CAPABILITY, sample_cells_with_ambiguity
from ctp_reader.errors import NO_TAG_FOUND, UNKNOWN_VERSION, ReaderError
from ctp_reader.image import locate_tag
from ctp_reader.rectify import locate_tag_auto
from reader_testkit import TIMESTAMP, expected_depth, make_reader


def _stretch(image: np.ndarray, factor: float) -> np.ndarray:
    """竖向前缩（模拟拍摄方向不完全垂直板面）：高度 × factor，宽度不变。"""
    height = int(round(image.shape[0] * factor))
    return np.asarray(Image.fromarray(image).resize((image.shape[1], height), Image.BICUBIC))


def _missing_ink_columns(image: np.ndarray, period: int, width: int) -> np.ndarray:
    """低墨模拟：整幅图每隔 period 像素挖掉 width 像素宽的竖直墨条（黑模块内出现白条纹）。"""
    out = image.copy()
    for start in range(0, out.shape[1], period):
        out[:, start : start + width] = 255
    return out


def test_axis_aligned_input_takes_the_v0_path_unchanged():
    """正方形合格输入走 v0 原路径：零回归（定位结果与直接调用 locate_tag 完全一致）。"""
    image = render_tag(100)
    located = locate_tag_auto(image)
    reference = locate_tag(image)
    assert located.rectified is False
    assert located.corners_image is None
    assert (located.grid.x0, located.grid.y0, located.grid.cell) == (
        reference.x0,
        reference.y0,
        reference.cell,
    )
    observation = make_reader().read(image, timestamp=TIMESTAMP)
    assert observation.target_index == 100
    assert observation.pose.position_m.z == pytest.approx(expected_depth(), rel=1e-6)
    # v0 路径的不确定度声明带 v0 来源标签（R2 审查 P1-1：来源可区分）
    assert observation.uncertainty.model == "reader-v0-pixel-first-order"


def test_foreshortened_photo_decodes_and_v0_would_reject():
    """竖向 ×1.12 前缩：v0 正对性门拒读；v1 矫正后解码，位姿为真实四角 PnP 的合法拟合。"""
    image = render_tag(100)
    tilted = _stretch(image, 1.12)
    with pytest.raises(ReaderError) as excinfo:
        locate_tag(tilted)
    assert excinfo.value.code == NO_TAG_FOUND

    located = locate_tag_auto(tilted)
    assert located.rectified is True
    assert located.corners_image is not None
    # 真实四角 = 拉伸后的暗区外沿（render_tag：暗区 x ∈ [60, 156]，y ∈ [60, 156] × 1.12）
    np.testing.assert_allclose(
        located.corners_image,
        [[60.0, 67.0], [156.0, 67.0], [156.0, 175.0], [60.0, 175.0]],
        atol=3.0,
    )
    observation = make_reader(width=tilted.shape[1], height=tilted.shape[0]).read(
        tilted, timestamp=TIMESTAMP
    )
    assert observation.target_index == 100
    # 均匀竖向拉伸与"方形靶标绕竖直轴倾斜 ~27°"在投影上几乎不可分：PnP 在真实四角下给出
    # 合法的倾斜解（旋转不必为 0）；这里只断言位姿是完整解（单位四元数 + 有限正深度）。
    quaternion = observation.pose.quaternion
    norm = math.sqrt(
        quaternion.x**2 + quaternion.y**2 + quaternion.z**2 + quaternion.w**2
    )
    assert norm == pytest.approx(1.0, abs=1e-6)
    assert 0.2 < observation.pose.position_m.z < 0.8
    # 矫正路径的不确定度声明带矫正来源标签（R2 审查 P1-1：不许沿用 v0 标签冒充）
    assert observation.uncertainty.model == "reader-v1-rectified-pixel-first-order"


@pytest.mark.parametrize("angle", [8, 20])
def test_rotated_and_foreshortened_photo_decodes(angle):
    """旋转 + 前缩组合（真实斜拍形态，bbox 非正方形）：v1 角点矫正后解码同码。

    纯面内旋转（bbox 仍正方形）不进矫正支路——见 rectify.py 已知限制，B8 后续范围。
    33° 以上重旋转 + 重采样振铃 + 前缩的叠加是 v1 取角精度边界（两组角点估计都失败），
    如实不测——真实照片无此三重叠加。
    """
    image = render_tag(100)
    rotated = np.asarray(
        Image.fromarray(image).rotate(angle, expand=True, fillcolor=255, resample=Image.BICUBIC)
    )
    tilted = _stretch(rotated, 1.08)
    observation = make_reader(width=tilted.shape[1], height=tilted.shape[0]).read(
        tilted, timestamp=TIMESTAMP
    )
    assert observation.target_index == 100


def test_low_ink_stripes_still_decode():
    """低墨条纹（每 17px 挖 2px 竖条）：median 采样吸收，正常解码（物理常态自我补全）。"""
    image = _missing_ink_columns(render_tag(100), period=SCALE + 5, width=2)
    observation = make_reader().read(image, timestamp=TIMESTAMP)
    assert observation.target_index == 100


def test_severe_missing_ink_fails_closed():
    """重度缺墨（每 17px 挖 9px 竖条，超采样窗一半）：fail-closed 拒读，绝无错误 ID。

    宽度算术（实测）：render_tag(100)=216px，新公式 w=5（旧公式 w=3），9px 条纹均不
    桥接 → 拒读结论与极性修复无关、保持不变。
    """
    image = _missing_ink_columns(render_tag(100), period=SCALE + 5, width=9)
    with pytest.raises(ReaderError) as excinfo:
        make_reader().read(image, timestamp=TIMESTAMP)
    assert excinfo.value.code in (NO_TAG_FOUND, UNKNOWN_VERSION)


def _photo_scale_stripes(width_px: int) -> np.ndarray:
    """L3 真实照片比例的缺墨复现：×3 放大（render_tag(100)=216px → 648px，cell≈36px）
    + 指定宽度竖条（约 cell 的 28%）。"""
    base = render_tag(100)
    factor = 3
    image = np.asarray(
        Image.fromarray(base).resize(
            (base.shape[1] * factor, base.shape[0] * factor), Image.BICUBIC
        )
    )
    return _missing_ink_columns(image, period=SCALE * factor + 5, width=width_px)


def test_photo_scale_ink_stripes_decode_after_bridging():
    """照片级缺墨竖条（cell≈36px 内 10px 白条，L3 实测比例）：开运算桥接后解码。

    极性回归锁（实证 2026-11-28，同一构造三对照）：旧单 max（亮区膨胀）→ no_tag_found@border
    拒读；无滤波 → 同样拒读（median 采样吸收不了 10/36 条纹，不存在绕过滤波的解码旁路）；
    仅 min→max 开运算（w=11，648px 图幅按公式求得）→ 解码同码。
    执行路径：方形 bbox 使 v0 先行，边框环拒读触发矫正兜底，滤波在矫正支路生效。
    """
    striped = _photo_scale_stripes(width_px=10)
    observation = make_reader(
        width=striped.shape[1], height=striped.shape[0]
    ).read(striped, timestamp=TIMESTAMP)
    assert observation.target_index == 100


def test_photo_scale_extreme_stripes_fail_closed():
    """照片级条纹超过桥接能力（12px > w−1=10）：fail-closed 拒读，开运算不无限修复。"""
    striped = _photo_scale_stripes(width_px=12)
    with pytest.raises(ReaderError) as excinfo:
        make_reader(width=striped.shape[1], height=striped.shape[0]).read(
            striped, timestamp=TIMESTAMP
        )
    assert excinfo.value.code in (NO_TAG_FOUND, UNKNOWN_VERSION)


def test_elongated_dark_region_rejected_by_quad_gate():
    """3:1 实心横条（边长比越界）：四边形门槛拒读——应拦输入仍拦（RULE-AI-35）。"""
    canvas = np.full((300, 300), 255, dtype=np.uint8)
    canvas[110:190, 30:270] = 0  # 240×80
    with pytest.raises(ReaderError) as excinfo:
        locate_tag_auto(canvas)
    assert excinfo.value.code == NO_TAG_FOUND
    assert "side ratio" in excinfo.value.detail


def test_tilted_foreign_pattern_still_rejected():
    """斜置的"非 36h11 码字"图案：矫正后解码层仍拒——矫正不引入错读通道。"""
    foreign = render_grid(foreign_grid(100))
    tilted = _stretch(foreign, 1.12)
    with pytest.raises(ReaderError) as excinfo:
        make_reader(width=tilted.shape[1], height=tilted.shape[0]).read(tilted, timestamp=TIMESTAMP)
    assert excinfo.value.code == UNKNOWN_VERSION


def test_ambiguous_cells_become_erasures():
    """v1 反假 ID：中位灰贴阈值的格按擦除处理，不再强行黑白判定。"""
    image = render_tag(100)
    grid = locate_tag(image)
    patched = image.copy()
    left, top, right, bottom = grid.block(4, 4)  # 核坐标 (4,4) = 数据格（与格网同坐标系）
    patched[int(top) : int(bottom), int(left) : int(right)] = 128  # 黑白类中点灰 → 歧义
    dark, known = sample_cells_with_ambiguity(patched, grid)
    assert not known[4, 4] and not dark[4, 4]  # 歧义格：擦除
    assert known[5, 5]  # 健康格照常判定


def test_family_has_no_solid_codeword_nearby():
    """码族事实（支撑负样本判定）：全暗码字距最近 36h11 码的距离超出纠错能力。"""
    assert min_hamming((1 << 36) - 1) > CORRECTION_CAPABILITY
