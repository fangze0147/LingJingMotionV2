"""Time-aware position smoothing, motion and basic pose observations."""

from dataclasses import dataclass, replace
import json
from math import expm1, hypot, isfinite
from pathlib import Path
from collections import deque
from statistics import median

from common.contracts import CanvasSpec, HandState, Pose
from perception.features import HandQuality

# Dense-region estimate, see index_tip_is_crowded().
CROWD_HOLD_S = .15
CROWD_MIN_SAMPLES = 2
# A confirmed jump is real but was not predicted, so spread the correction.
CONFIRMED_JUMP_TAU_S = .03
# Below this speed a rejected frame has no motion to glide along.
GLIDE_MIN_SPEED = .2
# Time constant of the velocity estimate used to predict the next sample.
TRACK_VELOCITY_TAU_S = .05
# How much a candidate step may grow compared with the previous one.
CANDIDATE_GROWTH = 2.


@dataclass(frozen=True)
class PerceptionConfig:
    smoothing_tau_s: float = 0.045
    smoothing_min_tau_s: float = 0.015
    smoothing_speed_gain: float = 3.0
    spike_jump: float = 0.04
    spike_speed: float = 2.0
    reset_gap_s: float = 0.3
    min_dt_s: float = 0.001
    position_deadzone: float = 0.0015
    max_speed: float = 4.0
    pinch_enter: float = 0.25
    pinch_exit: float = 0.35
    open_enter: float = 0.85
    open_exit: float = 0.70
    min_palm_width: float = 0.005
    detection_confidence: float = 0.5
    presence_confidence: float = 0.5
    tracking_confidence: float = 0.5
    capture_fps: float = 30.0
    capture_width: int = 640
    capture_height: int = 360
    # Jump rejection. The gate is applied to the innovation (the distance from
    # the predicted next position), not to the raw step: a steady or smoothly
    # accelerating stroke keeps predicting itself, while occlusion jumps do not.
    spike_palm_ratio: float = 0.5
    spike_confirm_frames: int = 3
    spike_dt_cap_s: float = 0.10
    hold_frames: int = 3
    teleport_palm_ratio: float = 1.5
    crowd_window_s: float = 0.12

    def __post_init__(self):
        if any(type(n) is not int or n <= 0 for n in (self.capture_width, self.capture_height)):
            raise ValueError('Capture dimensions must be positive integers')
        for name, value in vars(self).items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
                raise ValueError(f'{name} must be finite')
        if not (0 < self.smoothing_min_tau_s <= self.smoothing_tau_s
                and self.smoothing_speed_gain >= 0 and self.spike_jump >= 0 and self.spike_speed > 0):
            raise ValueError('Invalid adaptive smoothing/spike configuration')
        if not (0 < self.min_dt_s < self.reset_gap_s and self.smoothing_tau_s > 0
                and self.max_speed > 0 and 1 <= self.capture_fps <= 120
                and 0 <= self.position_deadzone < 0.1
                and 0 < self.min_palm_width < 1):
            raise ValueError('Invalid smoothing/motion configuration')
        if not (0 <= self.pinch_enter < self.pinch_exit
                and 0 <= self.open_exit < self.open_enter <= 1):
            raise ValueError('Invalid pose hysteresis thresholds')
        for name in ('detection_confidence', 'presence_confidence', 'tracking_confidence'):
            if not 0 <= getattr(self, name) <= 1:
                raise ValueError(f'{name} must be in [0,1]')
        if type(self.spike_confirm_frames) is not int or type(self.hold_frames) is not int:
            raise ValueError('Confirmation and hold frame counts must be integers')
        if not (self.spike_palm_ratio >= 0 and 1 <= self.spike_confirm_frames <= 8
                and self.spike_dt_cap_s > 0 and self.hold_frames >= 1
                and self.teleport_palm_ratio > 0 and self.crowd_window_s > 0):
            raise ValueError('Invalid jump rejection/dense region configuration')

    @classmethod
    def load(cls, path: Path | None):
        if path is None:
            return cls()
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        if not isinstance(data, dict):
            raise ValueError('Configuration must be an object')
        try:
            return cls(**data)
        except TypeError as error:
            raise ValueError(f'Unknown configuration field: {error}') from error


class HandProcessor:
    def __init__(self, canvas=CanvasSpec(), config=PerceptionConfig()):
        self.canvas, self.config = canvas, config
        self.reset()

    def reset(self):
        self._last_time = None
        self._last_valid_time = None
        self._previous = None
        self._pose = Pose.OTHER
        self._accepted_tip = None
        self._accepted_time = None
        self._track_velocity = None
        self._raw_palm = None
        self._pending = deque()
        self._held = 0
        self._catchup = False
        self.last_tip_rejected = False
        self.last_tip_crowded = False
        self.last_out_of_frame = False
        self.last_discontinuity = False
        self._relative_tips = deque(maxlen=3)
        self._crowded_until = -1.

    @property
    def aspect(self):
        return self.canvas.height / self.canvas.width

    def _distance(self, a, b):
        return hypot(a[0] - b[0], (a[1] - b[1]) * self.aspect)

    def _pending_velocity(self):
        if len(self._pending) < 2:
            return (0., 0.)
        (start, first), (end, second) = self._pending[0], self._pending[-1]
        span = end - start
        if span <= 0:
            return (0., 0.)
        return ((second[0] - first[0]) / span,
                (second[1] - first[1]) * self.aspect / span)

    def _accept(self, tip, timestamp):
        elapsed = 0. if self._accepted_time is None else timestamp - self._accepted_time
        if elapsed > 0 and self._accepted_tip is not None:
            step = ((tip[0] - self._accepted_tip[0]) / elapsed,
                    (tip[1] - self._accepted_tip[1]) * self.aspect / elapsed)
            if self._track_velocity is None:
                self._track_velocity = step
            else:
                alpha = -expm1(-elapsed / TRACK_VELOCITY_TAU_S)
                self._track_velocity = tuple(a + alpha * (b - a)
                                             for a, b in zip(self._track_velocity, step))
        self._accepted_tip, self._accepted_time = tip, timestamp
        self._pending.clear()
        self._held = 0

    def _predicted_tip(self, gap):
        if self._track_velocity is None:
            return self._accepted_tip
        return (self._accepted_tip[0] + self._track_velocity[0] * gap,
                self._accepted_tip[1] + self._track_velocity[1] * gap / self.aspect)

    def _cap(self, vx, vy):
        magnitude = hypot(vx, vy)
        limit = self.config.max_speed
        if magnitude <= limit or magnitude == 0:
            return (vx, vy)
        scale = limit / magnitude
        return (vx * scale, vy * scale)

    def _smooth(self, old, new, dt, adaptive=False):
        cfg = self.config
        moved = self._distance(old, new)
        if moved <= cfg.position_deadzone:
            return old
        tau = cfg.smoothing_tau_s
        if adaptive and self.last_tip_crowded:
            tau = max(tau, .08)
        elif self._catchup:
            tau = max(tau, CONFIRMED_JUMP_TAU_S)
        elif adaptive:
            motion = moved / max(dt, cfg.min_dt_s)
            tau = max(cfg.smoothing_min_tau_s, tau / (1 + cfg.smoothing_speed_gain * motion))
        alpha = -expm1(-dt / tau)
        return tuple(a + alpha * (b - a) for a, b in zip(old, new))

    def process(self, raw: HandState, *, tip_crowded: bool = False,
                quality: HandQuality | None = None, pen_blocked: bool = False) -> HandState:
        """Smooth one sample. Invalid input stays invalid; state survives short gaps."""
        if self._last_time is not None and raw.timestamp <= self._last_time:
            raise ValueError('Input timestamps must strictly increase')
        self._last_time = raw.timestamp
        self.last_tip_rejected = False
        self.last_tip_crowded = False
        self.last_discontinuity = False
        palm_width = None if quality is None else quality.palm_width
        self.last_out_of_frame = bool(quality is not None and quality.out_of_frame)
        if not raw.valid:
            # A short detection gap must not throw the estimate away. The caller
            # still receives an invalid sample: the contract forbids positions,
            # velocity or pose on invalid samples.
            return HandState(raw.timestamp, False)
        cfg = self.config
        gap = None if self._last_valid_time is None else raw.timestamp - self._last_valid_time
        fresh = self._previous is None or gap is None or gap >= cfg.reset_gap_s
        gate = cfg.spike_jump
        if palm_width is not None and isfinite(palm_width) and palm_width > 0:
            gate = max(gate, cfg.spike_palm_ratio * palm_width)
        if gap is not None:
            # A longer gap makes the prediction less certain, but never let the
            # gate grow with the gap beyond a few frames.
            gate = max(gate, cfg.spike_speed * min(gap, cfg.spike_dt_cap_s))
        innovation = None
        if not fresh:
            # Predict from the last accepted sample's own time: after a run of
            # rejected frames the anchor is older than one frame, and predicting
            # by the frame gap alone would keep the anchor behind the hand.
            innovation = self._distance(
                raw.position, self._predicted_tip(raw.timestamp - self._accepted_time))
            previous_palm = self._raw_palm
            if (raw.palm_position is not None and previous_palm is not None
                    and palm_width is not None and isfinite(palm_width) and palm_width > 0
                    and self._distance(raw.palm_position, previous_palm) / max(gap, cfg.min_dt_s)
                    > cfg.teleport_palm_ratio * palm_width * cfg.capture_fps
                    and innovation > gate):
                # The detector found a different hand or lost the box: re-anchor
                # instead of dragging the old track across the screen. Compare
                # raw palms so that held output during rejections is not itself
                # mistaken for a jump of the whole hand.
                fresh = True
                self.last_discontinuity = True
        self._raw_palm = raw.palm_position
        if self.last_discontinuity:
            # Propagate a real track break to C/B; a preview-only flag cannot
            # stop them joining the old and new positions with a long segment.
            self._previous = None
            self._pending.clear()
            self._relative_tips.clear()
            return HandState(raw.timestamp, False)
        if fresh:
            self._pose = Pose.OTHER
            self._accepted_tip, self._accepted_time = raw.position, raw.timestamp
            self._track_velocity = None
            self._pending.clear()
            self._relative_tips.clear()
            self._crowded_until = -1.
            self._held = 0
            self._catchup = False
        self._last_valid_time = raw.timestamp
        pinch_limit = cfg.pinch_exit if self._pose == Pose.PINCH else cfg.pinch_enter
        open_limit = cfg.open_exit if self._pose == Pose.OPEN_HAND else cfg.open_enter
        # PINCH is the SPELL observation; FREE gather consumes gesture separately.
        if raw.pinch_ratio is not None and raw.pinch_ratio <= pinch_limit:
            pose = Pose.PINCH
        elif raw.gesture == 'Closed_Fist' and raw.gesture_score >= .55:
            pose = Pose.FIST
        elif raw.gesture == 'Open_Palm' and raw.gesture_score >= .55:
            pose = Pose.OPEN_HAND
        elif raw.gesture is None and raw.openness is not None and raw.openness >= open_limit:
            pose = Pose.OPEN_HAND
        else:
            pose = Pose.OTHER
        tip, pen = raw.position, raw.pinch_position
        palm = raw.palm_position
        if tip_crowded and not self.last_out_of_frame:
            self._crowded_until = raw.timestamp + CROWD_HOLD_S
        self.last_tip_crowded = raw.timestamp <= self._crowded_until and not self.last_out_of_frame
        if palm is not None and not self.last_out_of_frame:
            # Positions are clipped to the frame, so offsets are only comparable
            # while the whole hand is inside the image.
            offset = (raw.position[0] - palm[0], raw.position[1] - palm[1])
            self._relative_tips.append((raw.timestamp, offset))
            while self._relative_tips and raw.timestamp - self._relative_tips[0][0] > cfg.crowd_window_s:
                self._relative_tips.popleft()
            if self.last_tip_crowded and len(self._relative_tips) >= CROWD_MIN_SAMPLES:
                relative = tuple(median(item[1][axis] for item in self._relative_tips) for axis in (0, 1))
                tip = tuple(max(0., min(1., a + b)) for a, b in zip(palm, relative))
        else:
            self._relative_tips.clear()
        rejected = False
        if not fresh and self.last_tip_crowded:
            # Prediction and acceptance must use the same (stabilised) signal.
            innovation = self._distance(tip, self._predicted_tip(raw.timestamp-self._accepted_time))
        if not fresh and cfg.spike_jump:
            if innovation <= gate:
                self._accept(tip, raw.timestamp)
            else:
                # The candidate run must stay internally consistent: every new
                # sample has to continue the previous step instead of jumping
                # elsewhere. Only the first candidate may arrive from an
                # arbitrary distance, because that is the jump under test.
                if len(self._pending) >= 2:
                    step = self._distance(tip, self._pending[-1][1])
                    previous_step = self._distance(self._pending[-2][1], self._pending[-1][1])
                    if step > max(gate, CANDIDATE_GROWTH * previous_step):
                        self._pending.clear()
                self._pending.append((raw.timestamp, tip))
                if len(self._pending) >= cfg.spike_confirm_frames:
                    # Persistent and internally consistent: real motion or a
                    # lasting model error. Accept it, then correct smoothly.
                    self._accept(tip, raw.timestamp)
                    self._catchup = True
                else:
                    rejected = True
                    self._held += 1
                    self.last_tip_rejected = True
        elif not fresh:
            self._accepted_tip, self._accepted_time = tip, raw.timestamp
        velocity = (0., 0.)
        if not fresh:
            previous = self._previous
            if rejected:
                # Keep gliding along the established motion instead of freezing,
                # then decay to a stop. Report the extrapolation velocity so
                # speed-based rendering stays consistent with the output motion.
                glide = self._track_velocity
                if glide is None or hypot(*glide) < GLIDE_MIN_SPEED:
                    # Rejected candidates are not evidence of hand velocity.
                    # Particularly around a stationary fist, extrapolating their
                    # jumps creates motion that the accepted track never had.
                    glide = (0., 0.) if self.last_tip_crowded else self._pending_velocity()
                decay = max(0., 1. - (self._held - 1) / cfg.hold_frames)
                vx, vy = glide[0] * decay, glide[1] * decay
                if (tip[0] - previous.position[0]) * vx + \
                        (tip[1] - previous.position[1]) * self.aspect * vy <= 0.:
                    # The candidate contradicts the motion (a return or a sharp
                    # corner): hold still rather than overshoot through it.
                    vx = vy = 0.
                velocity = self._cap(vx, vy)
                step_dt = min(gap, cfg.spike_dt_cap_s)
                tip = (previous.position[0] + velocity[0] * step_dt,
                       previous.position[1] + velocity[1] / self.aspect * step_dt)
                tip = (max(0., min(1., tip[0])), max(0., min(1., tip[1])))
                palm = previous.palm_position
            else:
                if palm is not None and previous.palm_position is not None:
                    palm = self._smooth(previous.palm_position, palm, gap)
                tip = self._smooth(previous.position, tip, gap, adaptive=True)
                if gap >= cfg.min_dt_s:
                    velocity = self._cap((tip[0] - previous.position[0]) / gap,
                                         (tip[1] - previous.position[1]) * self.aspect / gap)
                self._catchup = False
        if pen_blocked and pen is not None:
            # 不让单帧飞点进入平滑历史。C 同时收到 blocked，不会把停留点画第二次。
            pen = None if fresh else self._previous.pinch_position
        elif not fresh and pen is not None and self._previous.pinch_position is not None:
            pen = self._smooth(self._previous.pinch_position, pen, gap)
        result = replace(raw, position=tip, pinch_position=pen, palm_position=palm,
                         velocity=velocity, speed=hypot(*velocity), pose=pose)
        self._previous, self._pose = result, pose
        return result
