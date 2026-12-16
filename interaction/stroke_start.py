"""捏合确认后等待起点停稳，不保存准备动作的坐标。"""

from math import hypot, inf, isfinite, nextafter

from common.contracts import CanvasSpec, Point


class StrokeStartGate:
    def __init__(self, canvas: CanvasSpec, settle_s: float = 0., radius: float = .008):
        for name, value in (("settle_s", settle_s), ("radius", radius)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
                raise ValueError(f"{name} must be finite")
        if settle_s < 0 or radius <= 0:
            raise ValueError("settle_s must be nonnegative and radius must be positive")
        self.settle_s, self.radius = settle_s, radius
        self.aspect = canvas.height / canvas.width
        self.reset()

    def reset(self):
        self.anchor: Point | None = None
        self.since: float | None = None

    def update(self, point: Point, timestamp: float) -> bool:
        """离开当前小范围时重新计时；返回 True 才允许正式落笔。"""
        if self.anchor is None or hypot(
            point[0] - self.anchor[0], (point[1] - self.anchor[1]) * self.aspect,
        ) > self.radius:
            self.anchor, self.since = point, timestamp
        return timestamp >= nextafter(self.since + self.settle_s, -inf)
