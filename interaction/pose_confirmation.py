"""用连续采样确认姿态变化，供 FREE 和 SPELL 共用。"""

from enum import Enum
from math import inf, nextafter

from common.contracts import InteractionTiming


class StablePose(Enum):
    PINCHED = "PINCHED"
    OPEN_HAND = "OPEN_HAND"
    OTHER = "OTHER"
    RELEASED = "RELEASED"


class StablePoseDebouncer:
    def __init__(self, timing: InteractionTiming | None = None) -> None:
        timing = timing if timing is not None else InteractionTiming()
        self.threshold_s = timing.pinch_confirm_s
        self.release_threshold_s = timing.release_confirm_s
        self.max_gap_s = timing.input_stale_s
        self.reset()

    def reset(self, initial_pose: StablePose | None = None) -> None:
        self.stable_pose = initial_pose
        self.stable_since: float | None = None
        self.candidate_pose: StablePose | None = None
        self.candidate_since: float | None = None
        self._last_sample_at: float | None = None

    def interrupt(self) -> None:
        """输入中断时清空候选，保留已确认姿态以等待实际的姿态变化。"""
        self.candidate_pose = None
        self.candidate_since = None

    def update(self, observed: StablePose | None, timestamp: float) -> StablePose | None:
        """接收采样时间和归类后的姿态。只在稳定状态改变时返回新姿态。"""
        previous = self._last_sample_at
        if previous is not None and timestamp <= previous:
            return None
        self._last_sample_at = timestamp

        if observed is None or observed == self.stable_pose:
            self.interrupt()
            return None

        # 允许截止时间相加时的一步浮点舍入，例如 1.1 + 0.1。
        gap_too_long = (
            previous is not None and timestamp >= nextafter(previous + self.max_gap_s, -inf)
        )
        since = self.candidate_since
        if observed != self.candidate_pose or since is None or gap_too_long:
            self.candidate_pose = observed
            self.candidate_since = timestamp
            return None

        threshold = self.release_threshold_s if observed == StablePose.RELEASED else self.threshold_s
        if timestamp < nextafter(since + threshold, -inf):
            return None

        self.stable_pose = observed
        self.stable_since = timestamp
        self.interrupt()
        return observed
