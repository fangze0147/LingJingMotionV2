from collections import deque
from collections.abc import Sequence
from math import inf, isfinite, nextafter
"""class HandState:
    timestamp: float
    valid: bool
    hand_id: int = 0
    position: Point | None = None  # Index fingertip (landmark 8), independent of mode.
    pinch_position: Point | None = None
    velocity: Point = (0.0, 0.0)
    speed: float = 0.0
    pinch_ratio: float | None = None
    openness: float | None = None
    pose: Pose = Pose.UNKNOWN


@dataclass(frozen=True)
class GestureEvent
    Per-frame pose observation, NOT a debounced interaction event.

    pose: Pose
    timestamp: float
    hand_id: int = 0


class EffectId(str, Enum):
    FREE_LIGHT = "FREE_LIGHT"
    BURST = "BURST"
    SHIELD = "SHIELD"
    LIGHTNING = "LIGHTNING"
    PATRONUS = "PATRONUS"
    DARK_MARK = "DARK_MARK

    利用handState, 输出effectCommand

| 字段 | 含义 |
| --- | --- |
| effect_id | FREE_LIGHT、BURST、SHIELD、LIGHTNING、PATRONUS、DARK_MARK |
| phase | UPDATE 持续参数；START 一次性启动；STOP 停止指定效果；CLEAR 清除所有效果 |
| position | 归一化位置；UPDATE 为 None 时停止该效果的新发射，已有粒子自然衰减 |
| intensity | 0–1，C 将输入归一化后输出 |
| radius | 半径占画布宽度的比例，非负；B 乘 W 转像素，0 表示不指定额外半径 |
| target_id | 可选素材/点云键，由 B 发布可用键清单，未知键报告错误且不启动 |
| event_id | 一次性指令的会话内唯一递增整数；UPDATE 为 None |
    """
from common.contracts import (
    CanvasSpec,
    ControllerSnapshot,
    EffectCommand,
    EffectId,
    EffectSpec,
    HandState,
    InteractionState,
    InteractionTiming,
    Mode,
    PenGeometry,
    Phase,
    Point,
    Pose,
    RenderEvent,
    RenderEventKind,
    UserAction,
)
from dataclasses import replace
from interaction.gather_confirmation import GatherConfirmation
from interaction.free_control import map_free_light
from interaction.pose_confirmation import StablePose, StablePoseDebouncer
from interaction.trajectory_judge import TrajectoryJudge
from interaction.turn_features import TurnMode
from interaction.trajectory_recorder import TrajectoryRecorder
from interaction.stroke_start import StrokeStartGate
from interaction.spell_pen import SpellPenGuard
from interaction.trajectory_templates import TrajectoryTemplate, load_default_templates


class InteractionController:
    """协调输入、录制、窗口动作和效果反馈。

    tick 在 JUDGING 中识别并消费 pending_trajectory，每笔最多启动一次特效。
    """

    def __init__(
        self,
        timing: InteractionTiming | None = None,
        *,
        effect_specs: tuple[EffectSpec, ...] | None = None,
        canvas: CanvasSpec | None = None,
        min_path_length: float = 0.05,
        max_match_distance: float = 0.10,
        min_match_margin: float = 0.0,
        turn_mode: TurnMode = "off",
        pose_grace_s: float = 0.15,
        start_settle_s: float = 0.,
        start_radius: float = .008,
        templates: Sequence[TrajectoryTemplate] | None = None,
    ) -> None:
        if (
            isinstance(pose_grace_s, bool) or not isinstance(pose_grace_s, (int, float))
            or not isfinite(pose_grace_s) or pose_grace_s < 0.0
        ):
            raise ValueError("pose_grace_s must be finite and nonnegative")
        self.pose_grace_s = pose_grace_s
        # 视觉映射的起始参数，后续通过实测调整，不作为 A 的姿态阈值。
        self.speed_reference: float = 1.0
        self.history_ttl: float = 0.5
        self.max_recording_s: float = 10.0
        self.max_trajectory_points: int = 600
        self._timing = timing if timing is not None else InteractionTiming()
        specs = effect_specs if effect_specs is not None else (EffectSpec(EffectId.FREE_LIGHT, None),)
        self.effect_specs = {spec.effect_id: spec for spec in specs}
        if len(self.effect_specs) != len(specs):
            raise ValueError("Effect specifications must have unique effect_id values")
        if EffectId.FREE_LIGHT not in self.effect_specs:
            raise ValueError("The renderer must support FREE_LIGHT")
        self.pose_debouncer = StablePoseDebouncer(self._timing)
        self.recorder = TrajectoryRecorder()
        self.trajectory_judge = TrajectoryJudge(
            canvas, min_path_length=min_path_length, max_match_distance=max_match_distance,
            min_match_margin=min_match_margin, turn_mode=turn_mode,
        )
        self.start_gate = StrokeStartGate(self.trajectory_judge.canvas, start_settle_s, start_radius)
        self.pen_guard = SpellPenGuard()
        self.templates: tuple[TrajectoryTemplate, ...] = (
            load_default_templates(self.trajectory_judge) if templates is None else tuple(templates)
        )
        self.reset_session()

    def reset_session(self) -> None:
        """新会话回到初始状态；普通清屏不应调用它来重置编号。"""
        self.mode = Mode.FREE
        self.state = InteractionState.IDLE
        self.paused = False

        self.gather_confirmation = GatherConfirmation()
        self._gather_mix: float = 0.0
        self._release_started: float | None = None
        self._release_origin: Point | None = None
        self._last_free_position: Point | None = None
        self.last_timestamp: float | None = None
        self.last_hand: HandState | None = None
        self.hand_valid = False
        self.pose = Pose.UNKNOWN
        self.pose_debouncer.reset()
        self._pose_mode = self.mode
        self.pose_transition: StablePose | None = None

        # history 保存近期输入；一笔轨迹由记录器独立保存。
        self.history: deque[HandState] = deque()
        self.recorder.cancel()
        self.pending_trajectory: tuple[Point, ...] | None = None
        self._lost_since: float | None = None
        self._last_pinch_at: float | None = None
        self.pen_guard.reset()
        self._start_armed = False
        self.start_gate.reset()

        self._event_id = 0
        self.active_event_id: int | None = None
        self._active_effect: EffectId | None = None
        self._last_tick: float | None = None
        self._state_elapsed: float = 0.0
        self._skip_elapsed = False
        self._input_stale = False
        self.message = ""

    def snapshot(self) -> ControllerSnapshot:
        """给 HUD 一份只读快照，外部不能借此修改控制器。"""
        cursor = None
        pen_down = False
        if (
            self.mode == Mode.SPELL and not self.paused and self.hand_valid
            and self.last_hand is not None
            and self.state in (InteractionState.IDLE, InteractionState.RECORDING)
        ):
            cursor = self.last_hand.pinch_position
            if cursor is None and self.state == InteractionState.IDLE:
                cursor = self.last_hand.position
            if self.state == InteractionState.RECORDING:
                if self.pen_guard.blocked:
                    cursor = self.pen_guard.held_cursor
                now = self.last_hand.timestamp
                if self._last_tick is not None:
                    now = max(now, self._last_tick)
                pen_down = self._can_sample_recording(self.last_hand, now)
        return ControllerSnapshot(
            mode=self.mode,
            state=self.state,
            paused=self.paused,
            hand_valid=self.hand_valid,
            pose=self.pose,
            trajectory=(
                self.pending_trajectory
                if self.pending_trajectory is not None
                else self.recorder.snapshot()
            ),
            active_event_id=self.active_event_id,
            message=self.message,
            cursor_position=cursor,
            pen_down=pen_down,
        )

    def _prune_history(self, now: float) -> None:
        while (
            self.history
            and now - self.history[0].timestamp >= self.history_ttl
        ):
            self.history.popleft()

    def _classify_pose(self, hand: HandState) -> StablePose | None:
        if not hand.valid or hand.pose == Pose.UNKNOWN:
            return None
        if hand.pose == Pose.PINCH:
            if self.mode == Mode.SPELL and hand.pinch_position is None:
                return None
            return StablePose.PINCHED
        if self.mode == Mode.SPELL:
            # 只有明确张掌才结束一笔，OTHER/FIST 由录制分支限时容错。
            if hand.pose == Pose.OPEN_HAND:
                return StablePose.RELEASED
            return StablePose.OTHER if hand.pinch_position is not None else None
        if hand.pose == Pose.OPEN_HAND:
            return StablePose.OPEN_HAND
        return StablePose.OTHER

    def _start_recording(self, point: Point, timestamp: float) -> None:
        self.recorder.start(point, timestamp)
        self.pending_trajectory = None
        self._lost_since = None
        self._last_pinch_at = timestamp
        self._start_armed = False
        self.start_gate.reset()
        self.state = InteractionState.RECORDING
        self.message = "已落笔：移动绘制，稳定张掌结束。"

    def _finish_recording(self) -> tuple[Point, ...]:
        points = self.recorder.finish()
        self.pending_trajectory = points
        self.pen_guard.reset()
        self._lost_since = None
        self._last_pinch_at = None
        self.state = InteractionState.JUDGING
        self.message = "轨迹已录制，等待识别。"
        rejection = self.trajectory_judge.validate(points)
        if rejection is not None:
            self._cancel_recording(rejection.reason)
        return points

    def _cancel_recording(self, message: str) -> None:
        self.recorder.cancel()
        self.pen_guard.reset()
        self.pending_trajectory = None
        self._lost_since = None
        self._last_pinch_at = None
        self._start_armed = False
        self.start_gate.reset()
        self.state = InteractionState.IDLE
        self.message = message

    def _recording_timeout(self, now: float) -> str | None:
        previous = self.last_timestamp
        started_at = self.recorder.started_at
        if previous is not None and now >= nextafter(previous + self._timing.input_stale_s, -inf):
            return "输入中断，录制已取消。"
        if started_at is not None and now >= nextafter(started_at + self.max_recording_s, -inf):
            return "超过单次录制时限，录制已取消。"
        if self._lost_since is not None and now >= nextafter(
            self._lost_since + self._timing.lost_cancel_s, -inf,
        ):
            return "手部输入持续不可用，录制已取消。"
        return None

    def _pose_grace_active(self, timestamp: float) -> bool:
        """宽限只由可信 PINCH 刷新，连续 OTHER/FIST 不会延长它。"""
        duration = self.pose_grace_s
        if duration > 0 and self.pen_guard.assisted:
            duration += self.pen_guard.EXTRA_GRACE_S
        return (
            self._last_pinch_at is not None
            and timestamp < nextafter(self._last_pinch_at + duration, -inf)
        )

    def _can_sample_recording(self, hand: HandState, timestamp: float) -> bool:
        """只使用当前有效中点；张掌、UNKNOWN 和坐标缺失不参与宽限。"""
        if not hand.valid or hand.pinch_position is None or self.pen_guard.blocked:
            return False
        return hand.pose == Pose.PINCH or (
            hand.pose in (Pose.OTHER, Pose.FIST) and self._pose_grace_active(timestamp)
        )

    def _update_spell_recording(
        self, hand: HandState, observed: StablePose | None, geometry: PenGeometry | None,
    ) -> None:
        point = hand.pinch_position
        if self.state == InteractionState.IDLE:
            if self.pose_transition == StablePose.PINCHED and point is not None:
                self._start_armed = True
                self.start_gate.reset()
            if self._start_armed:
                if observed != StablePose.PINCHED or point is None:
                    self._start_armed = False
                    self.start_gate.reset()
                    self.pose_debouncer.reset(StablePose.RELEASED)
                elif self.start_gate.update(point, hand.timestamp):
                    # 只从停稳后的当前点落笔，不回填捏合收拢和漂移。
                    self.pen_guard.observe(hand, geometry)
                    if self.pen_guard.blocked:
                        self.start_gate.reset()
                        self.message = "请将两个指尖保持在画面内，等待位置稳定。"
                        return
                    self._start_recording(point, hand.timestamp)
                else:
                    self.message = "捏合已确认：保持起点不动，等待光标变绿。"
            elif self.pose_debouncer.candidate_pose == StablePose.PINCHED:
                self.message = "捏合确认中：等待光标变绿后再移动。"
            return
        if self.state != InteractionState.RECORDING:
            return

        timestamp = hand.timestamp
        self.pen_guard.observe(hand, geometry)
        if (observed is None or self.pen_guard.blocked) and self._lost_since is None:
            self._lost_since = timestamp
        reason = self._recording_timeout(timestamp)
        if reason is not None:
            self._cancel_recording(reason)
            return
        if observed is None:
            self._last_pinch_at = None
            self.message = "捏合关键点暂不可用，正在保留本笔轨迹。"
            return
        if self.pen_guard.blocked:
            self.message = "笔尖越界或位置不稳定，暂时保留上一点。"
            return
        self._lost_since = None

        if observed == StablePose.RELEASED:
            # 张掌第一帧即停止加点，确认完成才 finish；不能把收手位移接回轨迹。
            self._last_pinch_at = None
            if self.pose_transition == StablePose.RELEASED:
                self._finish_recording()
            else:
                self.message = "正在确认张掌结束，轨迹采样已暂停。"
            return
        if observed == StablePose.PINCHED:
            self._last_pinch_at = timestamp
        if self._can_sample_recording(hand, timestamp):
            if len(self.recorder) >= self.max_trajectory_points:
                self._cancel_recording("轨迹点数超限，录制已取消。")
                return
            self.recorder.append(point)
            self.message = (
                "已落笔：移动绘制，稳定张掌结束。"
                if observed == StablePose.PINCHED
                else "短暂姿态抖动，继续记录有效坐标。"
            )
        else:
            self.message = "姿态持续不确定，已暂停采样；重新捏合继续。"

    def update(
        self, hand: HandState, *, pen_geometry: PenGeometry | None = None,
    ) -> list[EffectCommand]:
        self.pose_transition = None
        # 1. 忽略重复或过期的输入。
        if (
            self.last_timestamp is not None
            and hand.timestamp <= self.last_timestamp
        ):
            return []

        # 2. 允许自由控光时，交给纯函数计算。
        # 先计算再接受采样，错误配置不会把这一帧误标成已经处理。
        commands: list[EffectCommand] = []
        if self.mode == Mode.FREE and not self.paused:
            mapped = map_free_light(
                hand,
                speed_reference=self.speed_reference,
            )
            self.gather_confirmation.update(hand)
            strength = self.gather_confirmation.strength
            if hand.valid:
                palm = hand.palm_position or hand.position
                dt = 0. if self.last_timestamp is None else hand.timestamp-self.last_timestamp
                if dt >= .3:
                    self._gather_mix = 0.
                    self._release_started = None
                if self.gather_confirmation.opened:
                    self._release_started = hand.timestamp
                    self._release_origin = self._last_free_position or palm
                if strength > 0:
                    self._release_started = None
                dispersion = 0.
                if self._release_started is not None:
                    elapsed = hand.timestamp-self._release_started
                    progress = min(1., max(0., (elapsed-.20)/.50))
                    blend = progress*progress*(3-2*progress)
                    center = tuple(a*(1-blend)+b*blend for a,b in zip(self._release_origin,hand.position))
                    dispersion = max(0., 1-elapsed/.70)
                    self._gather_mix = 0.
                    if elapsed >= .70:
                        self._release_started = None
                else:
                    from math import exp
                    self._gather_mix += (strength-self._gather_mix) * (1-exp(-dt/.06))
                    if strength == 0 and self._gather_mix < .001:
                        self._gather_mix = 0.
                    center = tuple(a*(1-self._gather_mix) + b*self._gather_mix
                                   for a,b in zip(hand.position,palm))
                self._last_free_position = center
                commands.append(replace(mapped, position=center, attraction=strength, dispersion=dispersion))
            else:
                self._reset_gathering()
                commands.append(mapped)
        else:
            self._reset_gathering()

        # 3. 先确认姿态，再处理录制。last_timestamp 此时仍是上一帧时间。
        if self.paused or self.mode != self._pose_mode:
            if self.state in (InteractionState.RECORDING, InteractionState.JUDGING):
                self._cancel_recording("交互已暂停或切换模式，轨迹已清空。")
            initial_pose = StablePose.RELEASED if self.mode == Mode.SPELL else None
            self.pose_debouncer.reset(initial_pose)
            self._pose_mode = self.mode
        if not self.paused:
            observed = self._classify_pose(hand)
            if (
                self.mode == Mode.SPELL and self.state == InteractionState.IDLE
                and self._start_armed and self.last_timestamp is not None
                and hand.timestamp >= nextafter(self.last_timestamp + self._timing.input_stale_s, -inf)
            ):
                self._start_armed = False
                self.start_gate.reset()
                self.pose_debouncer.reset(StablePose.RELEASED)
            if self.mode == Mode.SPELL and self.state not in (
                InteractionState.IDLE, InteractionState.RECORDING,
            ):
                # 忙碌期间不累计候选，避免提前确认并消耗下一笔的捏合转换。
                # 回到 IDLE 后，使用新采样重新完成稳定确认。
                self.pose_debouncer.interrupt()
            else:
                self.pose_transition = self.pose_debouncer.update(observed, hand.timestamp)##只报告状态转移
            if self.mode == Mode.SPELL:
                self._update_spell_recording(hand, observed, pen_geometry)
            elif self.state == InteractionState.IDLE and self.pose_transition == StablePose.OPEN_HAND:
                commands += self._start_effect(EffectId.BURST, hand.position)

        # 4. 保存新输入，并返回本轮指令。
        self.last_timestamp = hand.timestamp
        self._input_stale = False
        self.last_hand = hand
        self.hand_valid = hand.valid
        self.pose = hand.pose
        self.history.append(hand)
        self._prune_history(hand.timestamp)

        return commands
    """ 判断结果	effect_id	phase
        FREE 模式下跟随、聚拢	FREE_LIGHT	UPDATE
        FREE 模式下确认张掌，且允许触发	BURST	START
        轨迹识别为圆	SHIELD	START
        轨迹识别为闪电	LIGHTNING	START
        轨迹识别为内收螺旋	PATRONUS	START
        轨迹识别为 S 形	DARK_MARK	START"""

    def handle_action(self, action: UserAction) -> list[EffectCommand]:
        """处理窗口适配层已经过滤掉按键重复的动作。"""
        if not isinstance(action, UserAction):
            raise ValueError("action must be a UserAction")
        if action in (UserAction.SAVE, UserAction.EXIT):
            raise ValueError("SAVE and EXIT must be handled by the application")
        if action == UserAction.TOGGLE_PAUSE:
            self.paused = not self.paused
            if self.state in (InteractionState.RECORDING, InteractionState.JUDGING):
                self._cancel_recording("录制已取消，请重新捏合开始。")
            self._skip_elapsed = True
            self._reset_input_confirmation()
            return [self._stop_emission()]

        if action == UserAction.TOGGLE_MODE:
            self.mode = Mode.SPELL if self.mode == Mode.FREE else Mode.FREE
        self._cancel_recording("画面已清空。")
        self.active_event_id = None
        self._active_effect = None
        self._state_elapsed = 0.0
        self._reset_input_confirmation()
        return [self._once(EffectId.FREE_LIGHT, Phase.CLEAR)]

    def _reset_gathering(self) -> None:
        """清除握拳确认及释放过渡，防止清屏、暂停或断帧后复用旧动作。"""
        self.gather_confirmation.reset()
        self._gather_mix = 0.0
        self._release_started = None
        self._release_origin = None
        self._last_free_position = None

    def _reset_input_confirmation(self) -> None:
        self._reset_gathering()
        self.pen_guard.reset()
        self._last_pinch_at = None
        self._start_armed = False
        self.start_gate.reset()
        initial_pose = StablePose.RELEASED if self.mode == Mode.SPELL else None
        self.pose_debouncer.reset(initial_pose)
        self._pose_mode = self.mode
        self.pose_transition = None
        self.hand_valid = False
        self.pose = Pose.UNKNOWN

    @staticmethod
    def _stop_emission() -> EffectCommand:
        return EffectCommand(EffectId.FREE_LIGHT, Phase.UPDATE)

    def _once(
        self, effect_id: EffectId, phase: Phase, position: Point | None = None,
    ) -> EffectCommand:
        self._event_id += 1
        return EffectCommand(
            effect_id, phase, position=position, event_id=self._event_id,
            intensity=1.0 if phase == Phase.START else 0.0,
        )

    def _start_effect(self, effect_id: EffectId, position: Point) -> list[EffectCommand]:
        spec = self.effect_specs.get(effect_id)
        if spec is None or spec.max_duration_s is None:
            self.message = "当前渲染器没有提供该有限时长效果。"
            return []
        command = self._once(effect_id, Phase.START, position)
        self.active_event_id = command.event_id
        self._active_effect = effect_id
        self._state_elapsed = 0.0
        self._skip_elapsed = True
        self.state = InteractionState.PLAYING
        self.message = ""
        return [command]

    def tick(self, now: float, events: list[RenderEvent]) -> list[EffectCommand]:
        """即使没有新采样，也推进输入健康检查、播放反馈和冷却。"""
        if (
            isinstance(now, bool) or not isinstance(now, (int, float)) or not isfinite(now)
            or (self._last_tick is not None and now < self._last_tick)
            or (self.last_timestamp is not None and now < self.last_timestamp)
        ):
            raise ValueError("tick must use the same nondecreasing clock as input")
        elapsed = 0.0 if self._last_tick is None else now - self._last_tick
        self._last_tick = now
        ##计时，结束冷却，或避免播放超时
        if self.paused or self._skip_elapsed:
            elapsed = 0.0
        self._skip_elapsed = False
        if self.state in (InteractionState.PLAYING, InteractionState.COOLDOWN):
            self._state_elapsed += elapsed

        commands: list[EffectCommand] = []
        self._prune_history(now)
        if (
            self.last_timestamp is not None and not self._input_stale
            and now >= nextafter(self.last_timestamp + self._timing.input_stale_s, -inf)
        ):
            self._input_stale = True
            self.hand_valid = False
            self.pose = Pose.UNKNOWN
            self.pose_transition = None
            self.pose_debouncer.interrupt()
            self._last_pinch_at = None
            self.pen_guard.reset()
            if self._start_armed:
                self._start_armed = False
                self.start_gate.reset()
                self.pose_debouncer.reset(StablePose.RELEASED)
            self._reset_gathering()
            commands.append(self._stop_emission())
        if self.state == InteractionState.RECORDING:
            reason = self._recording_timeout(now)
            if reason is not None:
                self._cancel_recording(reason)
            elif (
                self.last_hand is not None and self.last_hand.valid
                and self.last_hand.pinch_position is not None
                and self.last_hand.pose in (Pose.OTHER, Pose.FIST)
                and not self._pose_grace_active(now)
            ):
                self.message = "姿态持续不确定，已暂停采样；重新捏合继续。"

        for event in events:
            if self.state != InteractionState.PLAYING or event.source_event_id != self.active_event_id:
                continue
            self.active_event_id = None
            self._active_effect = None
            self._state_elapsed = 0.0
            self.state = (
                InteractionState.COOLDOWN
                if event.kind == RenderEventKind.FINISHED
                else InteractionState.IDLE
            )
            self.message = event.message

        if self.state == InteractionState.PLAYING:
            duration = self.effect_specs[self._active_effect].max_duration_s
            if self._state_elapsed >= nextafter(duration + self._timing.playback_grace_s, -inf):
                commands.append(self._once(self._active_effect, Phase.STOP))
                self.active_event_id = None
                self._active_effect = None
                self._state_elapsed = 0.0
                self.state = InteractionState.IDLE
                self.message = "播放反馈超时，效果已停止。"
        elif self.state == InteractionState.COOLDOWN:
            if self._state_elapsed >= nextafter(self._timing.cooldown_s, -inf):
                self._state_elapsed = 0.0
                self.state = InteractionState.IDLE

        if self.state == InteractionState.JUDGING and not self.paused:
            commands += self.recognize_trajectory()
        return commands

    def recognize_trajectory(self) -> list[EffectCommand]:
        """消费一笔待识别轨迹，成功返回 START，拒识或不支持时回到 IDLE。"""
        if self.state != InteractionState.JUDGING or self.paused:
            return []
        points = self.pending_trajectory
        if not points:
            self._cancel_recording("没有待识别的轨迹。")
            return []
        result = self.trajectory_judge.recognize(points, self.templates)
        if not result.accepted:
            self._cancel_recording(result.reason)
            return []
        spell_effects = {
            "circle": EffectId.SHIELD,
            "lightning": EffectId.LIGHTNING,
            "spiral": EffectId.PATRONUS,
            "s": EffectId.DARK_MARK,
        }
        effect_id = spell_effects.get(result.label)
        if effect_id is None:
            self._cancel_recording(f"未配置该轨迹类别的特效：{result.label}")
            return []
        position: Point = (
            (min(x for x, y in points) + max(x for x, y in points)) / 2,
            (min(y for x, y in points) + max(y for x, y in points)) / 2,
        )
        commands = self._start_effect(effect_id, position)
        if commands:
            self.pending_trajectory = None
            self.message = f"识别成功：{result.label}"
        else:
            self._cancel_recording(self.message)
        return commands
