"""在 A 平滑之前用手掌的实际运动检查笔尖位置。"""

from dataclasses import replace
from math import dist, hypot
from statistics import median

from common.contracts import PenGeometry, Point


def _center(points: tuple[Point, ...]) -> Point:
    return sum(x for x, _ in points) / len(points), sum(y for _, y in points) / len(points)


def palm_motion(before: PenGeometry, after: PenGeometry) -> tuple[Point, Point | None]:
    """用腕点与四个指根拟合两帧间的平移和旋转，返回随掌移动的笔尖位置和旋转引起的位移。"""
    px, py = _center(before.palm)
    qx, qy = _center(after.palm)
    pairs = [(x - px, y - py, u - qx, v - qy)
             for (x, y), (u, v) in zip(before.palm, after.palm)]
    # 最小二乘二维刚体配准。角度由五对中心化向量的点积和叉积共同决定。
    dot = sum(x * u + y * v for x, y, u, v in pairs)
    cross = sum(x * v - y * u for x, y, u, v in pairs)
    norm = hypot(dot, cross)
    if norm > 1e-10:
        c, s = dot / norm, cross / norm
        error = max(hypot(c*x - s*y - u, s*x + c*y - v) for x, y, u, v in pairs)
        if error <= .15 * min(before.scale, after.scale):
            x, y = before.tip[0] - px, before.tip[1] - py
            rx, ry = c*x - s*y, s*x + c*y
            return (qx + rx, qy + ry), (rx - x, ry - y)

    # 掌宽压缩、局部遮挡或单个关节跳动时，仅采用多数关节支持的平移。
    dx, dy = (median(b[i] - a[i] for a, b in zip(before.palm, after.palm)) for i in (0, 1))
    return (before.tip[0] + dx, before.tip[1] + dy), None


class PenTracker:
    """只检验当前测量。两帧互相印证后，可在新位置恢复。"""

    MAX_GAP_S = .12

    def __init__(self):
        self._last: tuple[float, PenGeometry] | None = None
        self._pending: tuple[float, PenGeometry] | None = None

    def _consistent(self, previous: tuple[float, PenGeometry], now: float, current: PenGeometry) -> bool:
        timestamp, before = previous
        dt = now - timestamp
        if not 0 < dt <= self.MAX_GAP_S:
            return False
        expected, _ = palm_motion(before, current)
        scale = min(before.scale, current.scale)
        limit = max(.012, .22 * scale) * min(2., max(1., dt * 30))
        return dist(expected, current.tip) <= limit

    def update(self, now: float, current: PenGeometry | None) -> PenGeometry | None:
        if current is None:
            self._last = self._pending = None
            return None
        if not current.tips_visible:
            self._pending = None
            return replace(current, blocked=True)

        reference = self._pending or self._last
        if reference and now - reference[0] <= self.MAX_GAP_S:
            confirmed = self._last and self._consistent(self._last, now, current)
            if not confirmed and self._pending:
                confirmed = self._consistent(self._pending, now, current)
            if not confirmed:
                self._pending = now, current
                return replace(current, blocked=True)

        self._pending = None
        self._last = now, current
        return current
