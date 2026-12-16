"""SPELL 录制中用 CV 手形决定能否继续采样。"""

from common.contracts import HandState, PenGeometry, Point, Pose


class SpellPenGuard:
    """只辅助当前一笔，既不改写姿态，也不生成推测的轨迹点。"""

    EXTRA_GRACE_S = .20

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.assisted = self.blocked = False
        self.held_cursor: Point | None = None

    def observe(self, hand: HandState, geometry: PenGeometry | None) -> None:
        if (geometry is None or not hand.valid or hand.pinch_position is None
                or hand.pose not in (Pose.PINCH, Pose.OTHER, Pose.FIST)):
            self.reset()
            return

        self.blocked = geometry.blocked or not geometry.tips_visible
        self.assisted = False
        if self.blocked:
            return
        self.held_cursor = hand.pinch_position
        # 二维指尖仍需接近。有三维数据时用它排除图像上重叠、实际已分开的情况。
        proximity = geometry.world_gap if geometry.world_gap is not None else geometry.gap
        self.assisted = hand.pose == Pose.OTHER and geometry.gap <= .45 and proximity <= .32
