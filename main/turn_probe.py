"""检验掌部转动能否预示向下转弯。只作统计，不向控制器反馈。"""

from collections import deque
from math import dist

from common.contracts import PenGeometry
from perception.pen_tracking import palm_motion


class TurnProbe:
    """比较横向运动中，有/无掌部下转信号时随后向下转弯的比例。"""

    def __init__(self):
        self._recent: deque[tuple[float, PenGeometry]] = deque()
        self._counts = {True: [0, 0], False: [0, 0]}
        self._new_stroke = True
        self.strokes = 0

    def interrupt(self) -> None:
        self._recent.clear()
        self._new_stroke = True

    def pause(self) -> None:
        """本笔短暂丢点，打断统计窗口，保留本笔的计数。"""
        self._recent.clear()

    def observe(self, now: float, geometry: PenGeometry | None) -> None:
        if geometry is None or not geometry.tips_visible or geometry.blocked:
            self._recent.clear()
            return
        if self._recent and not 0 < now - self._recent[-1][0] <= .08:
            self._recent.clear()
        self._recent.append((now, geometry))
        while now - self._recent[0][0] > .24:
            self._recent.popleft()
        if now - self._recent[0][0] < .16:
            return

        # 等未来帧到达后才评价中间时刻。信号只用前 100 ms，结果只看后 100 ms。
        t0, start = min(self._recent, key=lambda pair: abs(now - pair[0] - .20))
        t1, mid = min(self._recent, key=lambda pair: abs(now - pair[0] - .10))
        if not (.075 <= t1 - t0 <= .135 and .075 <= now - t1 <= .135):
            return
        minimum = max(.01, .12 * mid.scale)
        travel = dist(start.tip, mid.tip)
        if travel < minimum or abs(mid.tip[1] - start.tip[1]) > .259 * travel:
            return  # 已经在斜着走或基本没动，不算横向起步。

        _, rotation = palm_motion(start, mid)
        if rotation is None:
            return  # 配准失败不能算作“没有下转”。
        cue = rotation[1] >= .08 * mid.scale
        future = dist(mid.tip, geometry.tip)
        down = future >= minimum and geometry.tip[1] - mid.tip[1] >= .5 * future
        self._counts[cue][0] += int(down)
        self._counts[cue][1] += 1
        if self._new_stroke:
            self.strokes += 1
            self._new_stroke = False

    def report(self) -> str:
        lines = [f"掌部下转实验 · {self.strokes} 笔含横向运动。统计约 100 ms 后向下转弯的窗口比例。"]
        for cue, name in ((True, "有下转信号"), (False, "无下转信号")):
            down, total = self._counts[cue]
            result = f"{down}/{total}（{down/total:.1%}）" if total else "暂无样本"
            lines.append(f"{name}  {result}")
        lines.append("相邻窗口有重叠，仅用于观察趋势。")
        return "\n".join(lines)
