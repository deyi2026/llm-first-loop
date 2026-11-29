"""几何矫正层（B8 v1）：v0 拒读的未截断单靶暗区 → 角点估计 + 单应矫正 → 原样走 v0 定位链。

背景（receipts/20261128-b3-print-decode.md）：真实打印件照片常见轻度倾斜/离轴（拍摄方向
不完全垂直板面），暗区轴对齐包围盒不再是正方形，v0 在 SQUARE_TOLERANCE_PX 处拒读；且低墨
打印的竖向白缝会撕裂黑模块。上一阶段已在探针侧用"极值角点单应校正"读通部分照片；真实照片
复验（L3）表明极值单点取角对边缘缺角/毛边脆弱——角点取偏会歪斜整幅矫正图，既造成拒读，也
可能把采样错位"纠"成错误码字（假 ID 通道）。

口径与边界（如实，不外推）：
- 定位假设不变：画面暗像素 = 单枚靶标（干净窗口；reader-v0-notes §4.4/§4.6 不变）；
- 分流：无暗区/截断输入一律原样走 v0（行为不变）。未截断时——(a) 包围盒非正方形（v0 必拒）
  直接进矫正；(b) 包围盒正方形则先走 v0，仅当 v0 以 border 拒读（几何错位的信号）时进矫正
  兜底：此时两种角点估计都 ≈ 包围盒四角，矫正 ≈ 恒等，对轴对齐合格输入与外来方形图案的
  判定结论与 v0 一致，不漂移错误码语义；
- 角点估计两组、fail-closed 双尝试：四边边界像素二次曲线拟合（真实镜头畸变会让直边微弯，
  中段直线外推到角部会内收——L3 实测角部边框格因此落空）为首选，直线拟合为兜底；先试曲线
  组，v0 链路拒读再试直线组。两组都是同一暗区的几何估计，每次尝试都完整走过 v0 fail-closed
  链路（正对门/边框环/解码预算），重试不引入任何放水通道；
- 缺墨补偿：矫正前对图像做水平灰度开运算（min 后 max，宽度按图幅自适应 ≈ cell/3），桥接
  ≤ w−1px 的竖向白缝；开运算对直边边界无净增长（v1.0 误用单 max 与意图相反，已修正）；
- fail-closed 分层：四边形门槛（凸性/内角/边长比/最小边）只拦"荒谬"几何；真正的错读拦截
  仍由 v0 下游承担——边框环全暗、2t + e ≤ 10 唯一解码（含歧义擦除）、读出闸门证据；
- 已知限制（如实）：边缘拟合要求每条边有足够完整的可见段（大面积缺角/遮挡仍会拒读）；角点
  带像素级量化噪声，矫正路径位姿用真实四角 PnP（见 pose.solve_pose corners_image），运营者
  应按输入类别声明 sigma_px；整板照片直接送入（含背景暗带）仍会拒读——多靶场景是 B8 后续
  范围，v1 只解决"单靶窗口内的几何退化与边缘缺陷"。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .errors import NO_TAG_FOUND, ReaderError
from .image import BORDER_CELLS, SQUARE_TOLERANCE_PX, CellGrid, locate_tag, otsu_threshold

# 矫正候选四边形的合理性门槛（工程常量，不是门槛数值；真实样本实测最大边长比 1.18）
QUAD_SIDE_RATIO_MAX = 2.0  # 最长/最短边比上限：超过则按"不是正方形靶标的合理投影"拒读
QUAD_ANGLE_DEG_MIN = 50.0  # 内角下限（度）
QUAD_ANGLE_DEG_MAX = 130.0  # 内角上限（度）
QUAD_MIN_SIDE_PX = 2.0 * BORDER_CELLS  # 暗区最长边低于 2·BORDER_CELLS 像素（=2 格×每格 2px）：太小无法可靠提取角点，不值得矫正（矫正后 cell 尺寸另由 warp 画布决定）
RECTIFY_MARGIN_FRACTION = 0.15  # 矫正画布四周静区边距（相对边长；探针 v5 实测参数）
_EDGE_FIT_BAND = 0.2  # 每条边取中间 (1−2×0.2)=60% 段采样边界点，避开角部混叠
_EDGE_FIT_MIN_POINTS = 12  # 边界拟合所需最少采样点（低于此视为边不可见）


@dataclass(frozen=True)
class LocatedTag:
    """定位结果：格阵 + 格阵所在图像 + 矫正信息。

    - v0 路径（rectified=False）：image = 原图，corners_image = None；
    - 矫正路径（rectified=True）：image = 矫正图（格阵坐标所在），corners_image = 原图中
      的暗区四角（左上/右上/右下/左下）——位姿 PnP 用真实角点而不是轴对齐包围盒角点。
    """

    grid: CellGrid
    image: np.ndarray
    corners_image: np.ndarray | None
    rectified: bool


def locate_tag_auto(image: np.ndarray) -> LocatedTag:
    """v1 定位入口：截断/无暗区原样走 v0；未截断时非正方形 bbox 直接矫正，正方形 bbox
    先走 v0、仅 border 拒读后矫正兜底。

    兜底的安全性：正方形 bbox 下两种角点估计都 ≈ bbox 四角，矫正 ≈ 恒等——轴对齐合格输入
    结论不变（v0 行为零回退），外来方形图案仍被边框环校验/解码拒绝（错误码不漂移）。
    """
    threshold = otsu_threshold(image)
    dark = image <= threshold
    rows = np.flatnonzero(dark.any(axis=1))
    cols = np.flatnonzero(dark.any(axis=0))
    if rows.size == 0 or cols.size == 0:
        return LocatedTag(locate_tag(image), image, None, False)  # v0 原样抛 no dark region
    x0, x1 = int(cols[0]), int(cols[-1])
    y0, y1 = int(rows[0]), int(rows[-1])
    width_px = x1 - x0 + 1
    height_px = y1 - y0 + 1
    cut_x = x0 == 0 or x1 == image.shape[1] - 1
    cut_y = y0 == 0 or y1 == image.shape[0] - 1
    if cut_x or cut_y:
        return LocatedTag(locate_tag(image), image, None, False)  # 截断类：v0 语义原样
    if abs(width_px - height_px) > SQUARE_TOLERANCE_PX:
        return _locate_rectified(image, dark, (x0, y0, x1, y1))
    try:
        return LocatedTag(locate_tag(image), image, None, False)
    except ReaderError as error:
        if error.code != NO_TAG_FOUND or error.path != "border":
            raise  # 非 border 拒读（解码层等）不属于几何错位信号，原样上抛
    return _locate_rectified(image, dark, (x0, y0, x1, y1))


def _boundary_points(dark: np.ndarray, bbox: tuple[int, int, int, int]):
    """暗区四边的边界采样点：左右边按行取最左/最右沿，上下边按列取最上/最下沿。"""
    x0, y0, x1, y1 = bbox
    height = y1 - y0 + 1
    width = x1 - x0 + 1
    left = []
    right = []
    top = []
    bottom = []
    for y in range(y0 + int(height * _EDGE_FIT_BAND), y0 + int(height * (1.0 - _EDGE_FIT_BAND)) + 1):
        columns = np.flatnonzero(dark[y, x0 : x1 + 1])
        if columns.size:
            left.append((float(columns[0] + x0), float(y)))
            right.append((float(columns[-1] + x0), float(y)))
    for x in range(x0 + int(width * _EDGE_FIT_BAND), x0 + int(width * (1.0 - _EDGE_FIT_BAND)) + 1):
        boundary = np.flatnonzero(dark[y0 : y1 + 1, x])
        if boundary.size:
            top.append((float(x), float(boundary[0] + y0)))
            bottom.append((float(x), float(boundary[-1] + y0)))
    return left, right, top, bottom


def _fit_curve(points, *, vertical: bool):
    """边界点稳健二次曲线拟合。vertical=True 拟合 x(y)，否则拟合 y(x)，返回 (c2, c1, c0)。

    真实镜头有桶形/枕形畸变，靶标直边在照片里是微弯的：中段直线外推到角部会内收（L3 实测
    角部边框格因此落空，内收约 5px）。保留一轮残差剔除（|残差| ≤ max(2px, 3×中位残差)）
    抗条纹/毛边离群点。
    """
    array = np.asarray(points, dtype=np.float64)
    coeffs = (0.0, 0.0, 0.0)
    for _ in range(2):
        if vertical:
            coeffs = tuple(np.polyfit(array[:, 1], array[:, 0], 2))
            residuals = np.abs(array[:, 0] - np.polyval(coeffs, array[:, 1]))
        else:
            coeffs = tuple(np.polyfit(array[:, 0], array[:, 1], 2))
            residuals = np.abs(array[:, 1] - np.polyval(coeffs, array[:, 0]))
        keep = residuals <= max(2.0, float(np.median(residuals)) * 3.0)
        if keep.all() or int(keep.sum()) < _EDGE_FIT_MIN_POINTS:
            break
        array = array[keep]
    return float(coeffs[0]), float(coeffs[1]), float(coeffs[2])


def _tangent_vertical(curve, y: float):
    """x(y) 二次曲线在 y 处的切线，写成 x = m·y + b。"""
    c2, c1, c0 = curve
    slope = 2.0 * c2 * y + c1
    return slope, c2 * y * y + c1 * y + c0 - slope * y


def _tangent_horizontal(curve, x: float):
    """y(x) 二次曲线在 x 处的切线，写成 y = s·x + t。"""
    c2, c1, c0 = curve
    slope = 2.0 * c2 * x + c1
    return slope, c2 * x * x + c1 * x + c0 - slope * x


def _intersect(vertical, horizontal):
    """竖线 x = a_v·y + b_v 与横线 y = a_h·x + b_h 的交点。"""
    a_v, b_v = vertical
    a_h, b_h = horizontal
    denominator = 1.0 - a_v * a_h
    if abs(denominator) < 1e-6:
        raise ReaderError(NO_TAG_FOUND, "rectify", "degenerate corner: fitted edges are near-parallel")
    x = (a_v * b_h + b_v) / denominator
    return x, a_h * x + b_h


def _corners_from_curves(dark: np.ndarray, bbox):
    """首选角点估计：四边二次曲线拟合 → 采样端部切线求交（镜头畸变鲁棒）。"""
    left_points, right_points, top_points, bottom_points = _boundary_points(dark, bbox)
    if min(len(left_points), len(right_points), len(top_points), len(bottom_points)) < _EDGE_FIT_MIN_POINTS:
        raise ReaderError(NO_TAG_FOUND, "rectify", "dark region edges too sparse to fit corner lines")
    left = _fit_curve(left_points, vertical=True)
    right = _fit_curve(right_points, vertical=True)
    top = _fit_curve(top_points, vertical=False)
    bottom = _fit_curve(bottom_points, vertical=False)
    y_top = min(point[1] for point in left_points)
    y_bottom = max(point[1] for point in left_points)
    x_left = min(point[0] for point in top_points)
    x_right = max(point[0] for point in top_points)
    top_left = _intersect(_tangent_vertical(left, y_top), _tangent_horizontal(top, x_left))
    top_right = _intersect(_tangent_vertical(right, y_top), _tangent_horizontal(top, x_right))
    bottom_right = _intersect(_tangent_vertical(right, y_bottom), _tangent_horizontal(bottom, x_right))
    bottom_left = _intersect(_tangent_vertical(left, y_bottom), _tangent_horizontal(bottom, x_left))
    return np.array([top_left, top_right, bottom_right, bottom_left], dtype=np.float64)


def _fit_line(points, *, vertical: bool):
    """边界点稳健直线拟合（兜底）：vertical=True 拟合 x = a·y + b，否则 y = a·x + b。"""
    array = np.asarray(points, dtype=np.float64)
    for _ in range(2):
        if vertical:
            fitted = np.polyfit(array[:, 1], array[:, 0], 1)
            residuals = np.abs(array[:, 0] - np.polyval(fitted, array[:, 1]))
        else:
            fitted = np.polyfit(array[:, 0], array[:, 1], 1)
            residuals = np.abs(array[:, 1] - np.polyval(fitted, array[:, 0]))
        keep = residuals <= max(2.0, float(np.median(residuals)) * 3.0)
        if keep.all() or int(keep.sum()) < _EDGE_FIT_MIN_POINTS:
            break
        array = array[keep]
    return float(fitted[0]), float(fitted[1])


def _corners_from_lines(dark: np.ndarray, bbox):
    """兜底角点估计：四边直线拟合 → 相邻边直线求交（边缘平直时与曲线组几乎重合）。"""
    left_points, right_points, top_points, bottom_points = _boundary_points(dark, bbox)
    if min(len(left_points), len(right_points), len(top_points), len(bottom_points)) < _EDGE_FIT_MIN_POINTS:
        raise ReaderError(NO_TAG_FOUND, "rectify", "dark region edges too sparse to fit corner lines")
    left = _fit_line(left_points, vertical=True)
    right = _fit_line(right_points, vertical=True)
    top = _fit_line(top_points, vertical=False)
    bottom = _fit_line(bottom_points, vertical=False)
    top_left = _intersect(left, top)
    top_right = _intersect(right, top)
    bottom_right = _intersect(right, bottom)
    bottom_left = _intersect(left, bottom)
    return np.array([top_left, top_right, bottom_right, bottom_left], dtype=np.float64)


def _check_quad(quad: np.ndarray) -> None:
    """四边形合理性门槛（fail-closed）：不合理的几何不值得矫正，按 v0 语义报 no_tag_found。"""
    edges = np.roll(quad, -1, axis=0) - quad  # 第 i 条边：角 i → 角 i+1
    lengths = np.hypot(edges[:, 0], edges[:, 1])
    longest, shortest = float(lengths.max()), float(lengths.min())
    if shortest <= 0.0 or longest < QUAD_MIN_SIDE_PX:
        raise ReaderError(
            NO_TAG_FOUND,
            "rectify",
            f"dark region too small to rectify: sides={np.round(lengths, 1).tolist()}",
        )
    if longest / shortest > QUAD_SIDE_RATIO_MAX:
        raise ReaderError(
            NO_TAG_FOUND,
            "rectify",
            f"dark region side ratio {longest / shortest:.2f} exceeds "
            f"{QUAD_SIDE_RATIO_MAX}: not a plausible square tag",
        )
    crosses = np.array(
        [edges[i - 1][0] * edges[i][1] - edges[i - 1][1] * edges[i][0] for i in range(4)]
    )
    if not (np.all(crosses > 0.0) or np.all(crosses < 0.0)):
        raise ReaderError(NO_TAG_FOUND, "rectify", "dark region corners do not form a convex quadrilateral")
    for i in range(4):
        to_prev = quad[i - 1] - quad[i]
        to_next = quad[(i + 1) % 4] - quad[i]
        cosine = float(np.dot(to_prev, to_next)) / (
            float(np.hypot(to_prev[0], to_prev[1])) * float(np.hypot(to_next[0], to_next[1]))
        )
        angle = math.degrees(math.acos(max(-1.0, min(1.0, cosine))))
        if not QUAD_ANGLE_DEG_MIN <= angle <= QUAD_ANGLE_DEG_MAX:
            raise ReaderError(
                NO_TAG_FOUND,
                "rectify",
                f"corner angle {angle:.1f}deg outside [{QUAD_ANGLE_DEG_MIN}, "
                f"{QUAD_ANGLE_DEG_MAX}]: not a plausible square tag",
            )


def _homography_canvas_to_source(dst: np.ndarray, src: np.ndarray) -> np.ndarray:
    """解 8 自由度单应 H：矫正画布坐标 → 原图坐标（双线性逆映射所需方向）。"""
    matrix_rows = []
    rhs = []
    for (u, v), (px, py) in zip(dst, src):
        matrix_rows.append([u, v, 1.0, 0.0, 0.0, 0.0, -px * u, -px * v])
        rhs.append(px)
        matrix_rows.append([0.0, 0.0, 0.0, u, v, 1.0, -py * u, -py * v])
        rhs.append(py)
    try:
        solution = np.linalg.solve(
            np.asarray(matrix_rows, dtype=np.float64), np.asarray(rhs, dtype=np.float64)
        )
    except np.linalg.LinAlgError as exc:
        raise ReaderError(NO_TAG_FOUND, "rectify", f"degenerate quadrilateral: {exc}") from exc
    return np.array(
        [
            [solution[0], solution[1], solution[2]],
            [solution[3], solution[4], solution[5]],
            [solution[6], solution[7], 1.0],
        ]
    )


def _warp_bilinear(image: np.ndarray, canvas_to_source: np.ndarray, out_size: int) -> np.ndarray:
    """双线性逆映射矫正。落在原图外的采样点填白（255），不引入新的暗像素。"""
    coords = np.arange(out_size, dtype=np.float64)
    grid_x, grid_y = np.meshgrid(coords, coords)  # grid_x[i, j] = 列 j，grid_y[i, j] = 行 i
    mapped = canvas_to_source @ np.stack([grid_x.ravel(), grid_y.ravel(), np.ones(out_size * out_size)])
    denominator = mapped[2]
    safe = np.where(denominator == 0.0, 1.0, denominator)
    source_x = mapped[0] / safe
    source_y = mapped[1] / safe
    height, width = image.shape
    valid = (
        (denominator != 0.0)
        & (source_x >= 0.0)
        & (source_y >= 0.0)
        & (source_x <= width - 1)
        & (source_y <= height - 1)
    )
    clipped_x = np.clip(source_x, 0.0, width - 1)
    clipped_y = np.clip(source_y, 0.0, height - 1)
    x0 = np.floor(clipped_x).astype(np.int64)
    y0 = np.floor(clipped_y).astype(np.int64)
    x1 = np.minimum(x0 + 1, width - 1)
    y1 = np.minimum(y0 + 1, height - 1)
    fraction_x = clipped_x - x0
    fraction_y = clipped_y - y0
    top = image[y0, x0] * (1.0 - fraction_x) + image[y0, x1] * fraction_x
    bottom = image[y1, x0] * (1.0 - fraction_x) + image[y1, x1] * fraction_x
    sampled = top * (1.0 - fraction_y) + bottom * fraction_y
    out = np.where(valid, sampled, 255.0)
    return np.clip(np.rint(out), 0, 255).astype(np.uint8).reshape(out_size, out_size)


def _suppress_ink_stripes(image: np.ndarray) -> np.ndarray:
    """水平灰度开运算（min 后 max）：桥接缺墨造成的竖向白缝，直边边界不动。

    本代码亮度约定黑=低值白=高值。缺墨在黑模块内部留下亮竖条（L3 真实照片实测条宽
    3–10px），把黑格撕碎、使逐格中位数翻白。要"暗"桥接亮缝必须 min 先行（暗区吞掉
    ≤ w−1px 的亮段）再 max（直边边界原样推回）——开运算不扩张任何一侧，无净增长。
    v1.0 曾用单 max（亮区膨胀）：白缝变宽、黑区被吃，与意图相反，L3 实测 24/24 全灭
    （环单元中位灰被抬到 210–255）；修复后同批照片 9/24 解码、0 假 ID 信号——生产链路
    默认歧义裕度 30 直接复现。证据 = 工作区冻结跑批回执（探针源码不入库）：
    ctp/probe/runs/l3_consensus/results.json（2026-11-28 全量配置矩阵：滤波 × 裕度
    {0,12,30}；裕度不敏感）与 ctp/probe/runs/l3_v1/results.json（b8_l3_v1 生产重跑）。
    极性/宽度的合成回归锁见 test_reader_rectify.py 照片比例条纹两用例（含旧极性/无滤波
    双对照实证）。
    宽度 w：桥接 ≤ w−1px 亮段，按图幅估计 cell ≈ min 边/12，w ≈ cell/3（L3 实测条纹
    最宽 10px ≈ cell 的 29%，白数据模块整格 ≈ cell 不会误吞），夹取 [3,11] 取奇。
    只用于矫正支路，v0 轴对齐路径字节级不变。
    """
    size = min(image.shape)
    width = max(3, min(11, ((size // 12 // 3) - 1) | 1))  # w ≈ cell/3：条纹统计 + 白模块安全边界
    pad = width // 2

    def _shift(stack_fn, array):
        padded = np.pad(array, ((0, 0), (pad, pad)), mode="edge")
        windows = [padded[:, offset : offset + array.shape[1]] for offset in range(width)]
        return stack_fn(np.stack(windows), axis=0).astype(np.uint8)

    eroded = _shift(np.min, image)
    return _shift(np.max, eroded)


def _locate_rectified(image: np.ndarray, dark: np.ndarray, bbox):
    """矫正支路：缺墨补偿 → 两组角点估计（二次曲线优先、直线兜底）→ 合理性门槛 → 单应矫正
    → 矫正图上原样执行 v0 locate_tag。

    两组角点是同一暗区的两种几何估计：镜头畸变明显时曲线组更准（角部不内收），边缘平直时
    两组几乎重合。先试曲线组，v0 链路拒读再试直线组；两次都拒才拒读。每次尝试都完整走过
    v0 fail-closed 链路（正对门/边框环/解码预算），重试不引入任何放水通道。入参 dark/bbox
    只用于分流结论；矫正链在缺墨补偿后的图像上重算暗区与包围盒（补偿会改变暗区行程，几何
    与采样必须同一口径）。
    """
    image = _suppress_ink_stripes(image)
    threshold = otsu_threshold(image)
    dark = image <= threshold
    rows = np.flatnonzero(dark.any(axis=1))
    cols = np.flatnonzero(dark.any(axis=0))
    if rows.size == 0 or cols.size == 0:
        raise ReaderError(NO_TAG_FOUND, "image", "no dark region: tag not found")
    extent = (int(cols[0]), int(rows[0]), int(cols[-1]), int(rows[-1]))
    last_error = None
    # 两组角点估计惰性逐个尝试：估计器自身抛错（如边缘过稀无法拟合）也必须落到兜底组，
    # 不能因急切求值让曲线组的异常直接传播、跳过文档承诺的直线组兜底。
    for estimator in (_corners_from_curves, _corners_from_lines):
        try:
            quad = estimator(dark, extent)
            _check_quad(quad)
            edges = np.roll(quad, -1, axis=0) - quad
            canvas_side = int(round(float(np.hypot(edges[:, 0], edges[:, 1]).max())))
            margin = max(2, int(round(canvas_side * RECTIFY_MARGIN_FRACTION)))
            out_size = canvas_side + 2 * margin
            dst = np.array(
                [
                    [margin, margin],
                    [margin + canvas_side, margin],
                    [margin + canvas_side, margin + canvas_side],
                    [margin, margin + canvas_side],
                ],
                dtype=np.float64,
            )
            canvas_to_source = _homography_canvas_to_source(dst, quad)
            warped = _warp_bilinear(image, canvas_to_source, out_size)
            # 画布卫生：靶标在画布中的位置由构造已知（[margin, margin+canvas_side]）；该范围
            # 外的任何暗像素都是采样链自身的振铃/毛边（如 bicubic undershoot 削波成黑点），
            # 不属于靶标——按单靶窗口假设清白，否则会撑出"截断"bbox 被 v0 拒读。
            guard = 1  # 保留 1px 过渡，不切到靶标自身的抗锯齿边缘
            warped[: max(0, margin - guard), :] = 255
            warped[margin + canvas_side + guard :, :] = 255
            warped[:, : max(0, margin - guard)] = 255
            warped[:, margin + canvas_side + guard :] = 255
            grid = locate_tag(warped)  # v0 全链路：Otsu、正对性门、边框环校验、格阵
            return LocatedTag(grid=grid, image=warped, corners_image=quad, rectified=True)
        except ReaderError as error:
            last_error = error
    assert last_error is not None  # 两组角点都试过才会到这里
    raise last_error
