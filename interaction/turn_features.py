"""从等弧长轨迹提取与绘制方向无关的弯曲特征。"""

from collections.abc import Sequence
from dataclasses import dataclass
from math import atan2, inf, pi, sqrt
from typing import Literal

from common.contracts import Point

TurnMode = Literal["off", "geometry", "dtw"]


def _banded_dtw(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    """两条等长转角序列的 DTW。仅计算主对角线两侧各 6 格，保留两行。"""
    n = len(a)
    previous = [0.] + [inf] * n
    for i, angle in enumerate(a, 1):
        current = [inf] * (n + 1)
        for j in range(max(1, i - 6), min(n, i + 6) + 1):
            delta = angle - b[j - 1]
            # 水平或竖直步额外付出 0.01，限制重复对齐同一个转角。
            current[j] = delta * delta + min(
                previous[j - 1], previous[j] + .01, current[j - 1] + .01,
            )
        previous = current
    return sqrt(previous[n] / n)


@dataclass(frozen=True)
class TurnFeatures:
    paired_peak: float
    concentration: float
    angles: tuple[float, ...]

    def distance(self, other: "TurnFeatures") -> float:
        """两个无量纲特征的平均绝对差，范围为 [0, 1]。"""
        return (abs(self.paired_peak - other.paired_peak)
                + abs(self.concentration - other.concentration)) / 2

    def alignment_distance(self, other: "TurnFeatures") -> float:
        """反画时转角的顺序和符号同时翻转，位置次序保持单调。"""
        backward = tuple(-angle for angle in reversed(other.angles))
        return min(_banded_dtw(self.angles, other.angles), _banded_dtw(self.angles, backward))


def turn_features(samples: Sequence[Point]) -> TurnFeatures:
    """输入为校正画布比例、尚未拉伸到正方形的 64 个等弧长点。"""
    if len(samples) != 64:
        raise ValueError("Turn features require 64 equal arc-length samples")

    # 跨 3 个采样间隔估计方向，减少单点抖动。固定弧长下转角可用于比较局部曲率。
    angles = []
    for i in range(3, len(samples) - 3):
        x, y = samples[i]
        ux, uy = x - samples[i - 3][0], y - samples[i - 3][1]
        vx, vy = samples[i + 3][0] - x, samples[i + 3][1] - y
        if (ux == uy == 0) or (vx == vy == 0):
            angles.append(0.)
        else:
            angles.append(atan2(ux * vy - uy * vx, ux * vx + uy * vy) / pi)

    magnitudes = sorted(map(abs, angles), reverse=True)
    total = sum(magnitudes)
    if total < 1e-9:
        return TurnFeatures(0., 0., (0.,) * len(angles))
    # 两个方向都要有明显转折，单个收笔回勾不能独自抬高峰值。
    peak = max(0., min(max(angles), -min(angles)))
    return TurnFeatures(peak, sum(magnitudes[:10]) / total, tuple(angles))
