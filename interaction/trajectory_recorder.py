"""保存一次录制的捏合坐标，供 Controller 取出或丢弃。"""

from common.contracts import Point


class TrajectoryRecorder:
    def __init__(self) -> None:
        self._points: list[Point] = []
        self._started_at: float | None = None

    @property
    def started_at(self) -> float | None:
        """记录第一点的采样时间。空闲时为 None。"""
        return self._started_at

    def __len__(self) -> int:
        return len(self._points)

    def start(self, point: Point, timestamp: float) -> None:
        """开始一笔新轨迹，记录第一个捏合中点。"""
        self._points = [point]
        self._started_at = timestamp

    def append(self, point: Point) -> None:
        """按采样顺序添加一个有效的捏合中点。"""
        if self._started_at is None:
            raise RuntimeError("Call start() before appending a point")
        self._points.append(point)

    def snapshot(self) -> tuple[Point, ...]:
        """返回当前坐标的只读副本，供界面显示。"""
        return tuple(self._points)

    def finish(self) -> tuple[Point, ...]:
        """取出完整轨迹，再清空本次录制。"""
        if self._started_at is None:
            raise RuntimeError("There is no active trajectory to finish")
        points = self.snapshot()
        self.cancel()
        return points

    def cancel(self) -> None:
        """丢弃轨迹以及开始时间。空闲时也可以调用。"""
        self._points.clear()
        self._started_at = None
