"""36h11 解码（B3 v0）：按 ctp_gen 钉定的位序取 36 个数据位，四个取向取最小汉明距离。

纠错纪律（SPEC §5 C-2b、C-3b）：只有在纠错能力内且候选唯一时才输出 ID；
否则一律 unknown_version，绝不输出"最近的那个"。不完整落在图像内的数据位当未知位（erasure）处理：
设未知位 e、已知位上的错误 t，码字最小距离 d = 11，唯一解码要求 2t + e ≤ d − 1 = 10，
因此纠错预算 t = ⌊(10 − e) / 2⌋；e > 10 时直接拒解。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ctp_gen import tag36h11_table as table

from .errors import UNKNOWN_VERSION, ReaderError
from .image import CellGrid

CORRECTION_CAPABILITY = table.MIN_HAMMING // 2  # 36h11：无未知位时可纠正 ≤5 位（码族事实）
MAX_ERASURES = table.MIN_HAMMING - 1  # 10：2t + e ≤ d − 1 的右端
MIN_KNOWN_BITS = table.NBITS - MAX_ERASURES  # 26：未知位超过 10 个就无法保证唯一解码


@dataclass(frozen=True)
class DecodeResult:
    target_index: int
    hamming_distance: int
    quarter_turns: int  # 为把码字摆正而对格阵施加的 90° 旋转次数
    known_bits: int


def sample_cells(image: np.ndarray, grid: CellGrid) -> tuple[np.ndarray, np.ndarray]:
    """返回 10×10 的（是否为暗, 是否已知）。未知 = 单元格不完整落在图像内。"""
    dark = np.zeros((table.TOTAL_WIDTH, table.TOTAL_WIDTH), dtype=bool)
    known = np.zeros((table.TOTAL_WIDTH, table.TOTAL_WIDTH), dtype=bool)
    for cy in range(table.TOTAL_WIDTH):
        for cx in range(table.TOTAL_WIDTH):
            value = grid.median(image, cx, cy)
            if value is None:
                continue
            known[cy, cx] = True
            dark[cy, cx] = value <= grid.threshold
    return dark, known


AMBIGUITY_MARGIN_GRAY = 30  # v1：单元中位灰落在黑白两类代表灰度中点 ±此裕度 → 未知位（erasure）。
# 歧义带锚点是两类中位灰的中点，不是 Otsu 阈值（阈值在双峰图上是平台 argmax，不能作距离
# 基准，见 sample_cells_with_ambiguity）。工程常量。条纹缺损/模糊退化格的强行黑白判定是
# 假 ID 主通道；擦除把裁决权交还 2t+e ≤ 10 预算：要么唯一解码，要么诚实拒读。


def sample_cells_with_ambiguity(
    image: np.ndarray, grid: CellGrid, *, margin: int = AMBIGUITY_MARGIN_GRAY
) -> tuple[np.ndarray, np.ndarray]:
    """同 sample_cells，但中位灰落在黑白两类中点歧义带内的单元按未知位处理（known=False）。

    v1 反假 ID：贴中点格的"非黑即白"是错误码字的主要来源；擦除后预算自动收紧（2t + e ≤ 10），
    损坏越重预算越紧，宁可拒读不输出赌出来的 ID。
    margin：歧义带半宽（灰度级）。生产链路用默认值；诊断探针可收紧/放宽以做归因，
    放宽单副本判定不放松 2t + e ≤ 10 预算本身。
    """
    dark_values = image[image <= grid.threshold]
    light_values = image[image > grid.threshold]
    if dark_values.size == 0 or light_values.size == 0:
        return sample_cells(image, grid)  # 全黑/全白退化图：无歧义带可言，按原口径
    # 歧义带以黑白两类代表灰度的中点为基准（阈值在双峰图上是平台 argmax，不能作距离基准）
    midpoint = (float(np.median(dark_values)) + float(np.median(light_values))) / 2.0
    dark = np.zeros((table.TOTAL_WIDTH, table.TOTAL_WIDTH), dtype=bool)
    known = np.zeros((table.TOTAL_WIDTH, table.TOTAL_WIDTH), dtype=bool)
    for cy in range(table.TOTAL_WIDTH):
        for cx in range(table.TOTAL_WIDTH):
            value = grid.median(image, cx, cy)
            if value is None:
                continue
            if abs(value - midpoint) <= margin:
                continue  # 歧义：按擦除处理，不参与黑白判定
            known[cy, cx] = True
            dark[cy, cx] = value <= grid.threshold
    return dark, known


def decode_diagnostic(dark: np.ndarray, known: np.ndarray) -> dict:
    """诊断专用（不参与生产判读）：四取向逐项统计距离，不抛错、不裁决。

    只回答"离可解码有多远"：每个取向的已知位数/擦除数/预算、最小距离与次小距离、
    将撞哪堵墙——wall 仅在该取向会拒读时标注："known_bits_floor"（已知位低于
    MIN_KNOWN_BITS，擦除数超 d−1）、"budget"（已知位达标但 minimum > budget）或
    "uniqueness"（minimum ≤ budget 但次小 ≤ budget，候选 ≥ 2）；会唯一解码的取向
    wall=None。供真实照片逐层归因用；绝不能把它的统计当读数。
    """
    per_orientation = []
    ranked = []  # 每个 usable 取向的 (min_distance, second_distance, turns)
    for turns in range(4):
        turned_dark = np.rot90(dark, turns)
        turned_known = np.rot90(known, turns)
        word, mask = _word_and_mask(turned_dark, turned_known)
        known_bits = bin(mask).count("1")
        erasures = table.NBITS - known_bits
        budget = (MAX_ERASURES - erasures) // 2
        if known_bits < MIN_KNOWN_BITS or budget < 0:
            per_orientation.append(
                {
                    "turns": turns,
                    "known_bits": known_bits,
                    "erasures": erasures,
                    "budget": budget,
                    "usable": False,
                    "wall": "known_bits_floor",
                }
            )
            continue
        distances = sorted(bin((word ^ code) & mask).count("1") for code in table.CODES)
        if distances[0] > budget:
            wall = "budget"
        elif distances[1] <= budget:
            wall = "uniqueness"
        else:
            wall = None  # 会唯一解码的取向，无墙
        per_orientation.append(
            {
                "turns": turns,
                "known_bits": known_bits,
                "erasures": erasures,
                "budget": budget,
                "usable": True,
                "min_distance": distances[0],
                "second_distance": distances[1],
                "wall": wall,
            }
        )
        ranked.append((distances[0], distances[1], turns))
    # 平局感知：按 (min_distance, turns) 全排序取前两名——最小距离持平的取向都保留，
    # 不因严格小于比较把并列者丢掉。
    ranked.sort(key=lambda item: (item[0], item[2]))
    best = ranked[0] if ranked else None
    second = ranked[1] if len(ranked) > 1 else None
    return {"per_orientation": per_orientation, "best": best, "second": second}


def _word_and_mask(dark: np.ndarray, known: np.ndarray) -> tuple[int, int]:
    word = 0
    mask = 0
    for index in range(table.NBITS):
        x = table.BIT_X[index] + 1
        y = table.BIT_Y[index] + 1
        word |= (1 if dark[y, x] else 0) << (table.NBITS - 1 - index)
        mask |= (1 if known[y, x] else 0) << (table.NBITS - 1 - index)
    return word, mask


def decode(dark: np.ndarray, known: np.ndarray) -> DecodeResult:
    """四取向解码。成功返回 DecodeResult；否则抛 unknown_version。"""
    best: DecodeResult | None = None
    for turns in range(4):
        turned_dark = np.rot90(dark, turns)
        turned_known = np.rot90(known, turns)
        word, mask = _word_and_mask(turned_dark, turned_known)
        known_bits = bin(mask).count("1")
        budget = (MAX_ERASURES - (table.NBITS - known_bits)) // 2  # 2t + e ≤ d − 1
        if known_bits < MIN_KNOWN_BITS or budget < 0:
            continue
        distances = [bin((word ^ code) & mask).count("1") for code in table.CODES]
        minimum = min(distances)
        candidates = [index for index, distance in enumerate(distances) if distance == minimum]
        if minimum <= budget and len(candidates) == 1:
            if best is None or minimum < best.hamming_distance:
                best = DecodeResult(candidates[0], minimum, turns, known_bits)
    if best is None:
        raise ReaderError(
            UNKNOWN_VERSION,
            "data_bits",
            "no unique 36h11 codeword within the correction budget "
            f"(2t + e <= {MAX_ERASURES}; t = errors over known bits, e = unknown bits; 4 orientations)",
        )
    return best
