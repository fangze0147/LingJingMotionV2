"""C01 v0.2：A、B、C 共用的数据结构与接口声明。

主程序创建各模块的具体实现对象，再按本文的 Protocol 调用它们：
处理窗口/键盘事件 -> A.read -> C.update -> B.poll_events -> C.tick
-> B.apply -> B.update -> B.draw -> 主程序刷新窗口。

Protocol 只声明方法及用法，具体逻辑由各模块实现。方法的文档字符串说明
调用时机、输入、返回值和结果去向；完整行为约定见 docs/interfaces.md。
"""

from dataclasses import dataclass
from enum import Enum
from math import hypot, isclose, isfinite
from pathlib import Path
from typing import Protocol

SCHEMA_VERSION = "0.2"
Point = tuple[float, float]


def _finite(name: str, value: float, low=None, high=None) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    if not isfinite(value) or (low is not None and value < low):
        raise ValueError(f"{name} is outside its allowed range")
    if high is not None and value > high:
        raise ValueError(f"{name} is outside its allowed range")


def _point(name: str, value: Point, normalized: bool = True) -> None:
    if not isinstance(value, tuple) or len(value) != 2:
        raise ValueError(f"{name} must be a two-number tuple")
    for component in value:
        _finite(name, component, 0 if normalized else None,
                1 if normalized else None)


def _event_id(value: int) -> None:
    if type(value) is not int or value < 1:
        raise ValueError("event_id must be a positive integer")


class Pose(str, Enum):
    """A 对单帧姿态的分类，通过 HandState.pose 交给 C 做稳定确认。"""

    UNKNOWN = "UNKNOWN"
    PINCH = "PINCH"
    OPEN_HAND = "OPEN_HAND"
    FIST = "FIST"
    OTHER = "OTHER"


class Mode(str, Enum):
    """C 当前使用的交互模式；入口通过 TOGGLE_MODE 动作请求切换。"""

    FREE = "FREE"
    SPELL = "SPELL"


class InteractionState(str, Enum):
    """由 C 维护的交互状态；入口通过 snapshot() 读取并显示。"""

    IDLE = "IDLE"
    RECORDING = "RECORDING"
    JUDGING = "JUDGING"
    PLAYING = "PLAYING"
    COOLDOWN = "COOLDOWN"


class EffectId(str, Enum):
    """特效种类：B 通过 EffectSpec 声明支持项，C 在命令中选择。"""

    FREE_LIGHT = "FREE_LIGHT"
    BURST = "BURST"
    SHIELD = "SHIELD"
    LIGHTNING = "LIGHTNING"
    PATRONUS = "PATRONUS"
    DARK_MARK = "DARK_MARK"


class Phase(str, Enum):
    """EffectCommand 的操作种类，由 C 生成并交给 B 执行。"""

    UPDATE = "UPDATE"
    START = "START"
    STOP = "STOP"
    CLEAR = "CLEAR"


class UserAction(str, Enum):
    """入口将按键映射为动作；模式/清屏/暂停交给 C，保存/退出由入口处理。"""

    TOGGLE_MODE = "TOGGLE_MODE"
    CLEAR = "CLEAR"
    TOGGLE_PAUSE = "TOGGLE_PAUSE"
    SAVE = "SAVE"  # The application handles SAVE/EXIT, not Controller.
    EXIT = "EXIT"


class RenderEventKind(str, Enum):
    """B 的播放终止原因；入口取出 RenderEvent 后传给 C.tick。"""

    FINISHED = "FINISHED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class InputKind(str, Enum):
    """本次使用的输入来源，由入口填写到 HudState 中显示。"""

    CAMERA = "CAMERA"
    REPLAY = "REPLAY"
    SYNTHETIC = "SYNTHETIC"


@dataclass(frozen=True)
class CanvasSpec:
    """逻辑画布的像素宽高；入口初始化时创建，统一传给 A、C、B。"""

    width: int = 1280
    height: int = 720

    def __post_init__(self) -> None:
        if any(type(n) is not int or n <= 0 for n in (self.width, self.height)):
            raise ValueError("canvas dimensions must be positive integers")


@dataclass(frozen=True)
class InteractionTiming:
    """C 使用的时间参数，单位为秒。

    入口可在创建 Controller 时传入；max_animation_dt_s 也用于限制 B 的
    单轮动画步长。默认数值是待标定的起始配置。
    """

    pinch_confirm_s: float = 0.2
    open_confirm_s: float = 0.2
    release_confirm_s: float = 0.1
    cooldown_s: float = 0.8
    lost_cancel_s: float = 0.3
    input_stale_s: float = 0.3
    playback_grace_s: float = 0.5
    max_animation_dt_s: float = 0.1

    def __post_init__(self) -> None:
        for name, value in vars(self).items():
            _finite(name, value, 0)
            if value == 0:
                raise ValueError(f"{name} must be positive")


@dataclass(frozen=True)
class PenGeometry:
    """相机同帧的可选辅助量。二维距离和坐标统一以画面宽度为单位，仅用于检查。"""

    palm: tuple[Point, ...]  # 腕点 0 和指根 5、9、13、17
    tip: Point  # 未裁剪、未平滑的捏合中点
    scale: float
    gap: float  # 指尖距离 / 修正后的掌宽
    world_gap: float | None  # 三维指尖距离 / 三维掌宽
    tips_visible: bool
    blocked: bool = False  # 原始指尖越界或位置跳变，禁止作为新笔迹


@dataclass(frozen=True)
class HandState:
    """A 输出的一次手部采样，是 C.update(hand) 的输入。

    入口从 source.read() 获取后传给 C，valid=False 的新采样也要传入。
    位置按画布宽高分别归一化，timestamp 使用本次会话的单调时钟秒。
    """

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
    gather_ratio: float | None = None  # Legacy geometry, not a fist classifier.
    palm_position: Point | None = None
    gesture: str | None = None  # MediaPipe canned category, e.g. Closed_Fist.
    gesture_score: float = 0.0

    def __post_init__(self) -> None:
        _finite("timestamp", self.timestamp)
        if type(self.valid) is not bool or type(self.hand_id) is not int:
            raise ValueError("valid must be bool and hand_id must be int")
        if self.hand_id != 0 or not isinstance(self.pose, Pose):
            raise ValueError("only hand_id=0 and Pose enum values are supported")
        _point("velocity", self.velocity, normalized=False)
        _finite("speed", self.speed, 0)
        if not isclose(self.speed, hypot(*self.velocity), rel_tol=1e-6, abs_tol=1e-6):
            raise ValueError("speed must equal the magnitude of velocity")
        _finite("gesture_score", self.gesture_score, 0, 1)
        if self.gesture is not None and (not isinstance(self.gesture, str) or not self.gesture):
            raise ValueError("gesture must be a nonempty label or None")
        if self.gesture is None and self.gesture_score != 0:
            raise ValueError("gesture_score requires a gesture label")
        if self.valid:
            if self.palm_position is not None:
                _point("palm_position", self.palm_position)
            _point("position", self.position)
            if self.pinch_position is not None:
                _point("pinch_position", self.pinch_position)
            if self.pinch_ratio is not None:
                _finite("pinch_ratio", self.pinch_ratio, 0)
            if self.openness is not None:
                _finite("openness", self.openness, 0, 1)
            if self.gather_ratio is not None:
                _finite("gather_ratio", self.gather_ratio, 0)
        elif (any(v is not None for v in (
                self.position, self.pinch_position, self.pinch_ratio, self.openness, self.gather_ratio, self.palm_position, self.gesture))
                or self.velocity != (0.0, 0.0) or self.speed != 0
                or self.pose != Pose.UNKNOWN or self.gesture_score != 0):
            raise ValueError("invalid hand samples must clear positions, pose and motion")


@dataclass(frozen=True)
class GestureEvent:
    """可选的单帧姿态观测数据，尚未经过稳定确认。

    默认主循环使用 HandState 调用 C.update，无需再投递 GestureEvent。
    """

    pose: Pose
    timestamp: float
    hand_id: int = 0

    def __post_init__(self) -> None:
        _finite("timestamp", self.timestamp)
        if (not isinstance(self.pose, Pose)
                or type(self.hand_id) is not int or self.hand_id != 0):
            raise ValueError("GestureEvent requires Pose and hand_id=0")


@dataclass(frozen=True)
class EffectCommand:
    """C 返回给入口的特效命令，最终作为列表元素交给 B.apply(commands)。

    入口按生成顺序收集 handle_action/update/tick 的返回列表；一次性命令
    的 event_id 由 C 分配。位置是归一化坐标，B 负责换算为像素。
    """

    effect_id: EffectId
    phase: Phase
    position: Point | None = None
    intensity: float = 0.0
    radius: float = 0.0  # Fraction of canvas width, not pixels.
    target_id: str | None = None
    event_id: int | None = None
    attraction: float = 0.0
    hue: float | None = None
    dispersion: float = 0.0  # FREE_LIGHT release envelope; rising edge scatters existing particles.

    def __post_init__(self) -> None:
        if not isinstance(self.effect_id, EffectId) or not isinstance(self.phase, Phase):
            raise ValueError("effect_id and phase must be enum members")
        if self.position is not None:
            _point("position", self.position)
        _finite("intensity", self.intensity, 0, 1)
        _finite("radius", self.radius, 0)
        _finite("attraction", self.attraction, 0, 1)
        _finite("dispersion", self.dispersion, 0, 1)
        if self.hue is not None:
            _finite("hue", self.hue, 0, 1)
        if self.target_id is not None and (
                not isinstance(self.target_id, str) or not self.target_id.strip()):
            raise ValueError("target_id must be a nonempty string or None")
        if self.phase == Phase.UPDATE:
            if self.event_id is not None:
                raise ValueError("UPDATE must not carry an event_id")
        else:
            _event_id(self.event_id)
        if self.phase == Phase.START and self.position is None:
            raise ValueError("START requires an anchor position")


@dataclass(frozen=True)
class EffectSpec:
    """B 提供的一种特效的能力说明，包含播放时长和可用素材键。

    入口在启动时调用 renderer.get_effect_specs()，检查所需能力，并将
    返回的整组规格传入 Controller 的 effect_specs 参数。
    """

    effect_id: EffectId
    max_duration_s: float | None  # None only for continuous FREE_LIGHT.
    target_ids: tuple[str, ...] = ()
    default_target_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.effect_id, EffectId):
            raise ValueError("effect_id must be an EffectId")
        if self.max_duration_s is None:
            if self.effect_id != EffectId.FREE_LIGHT:
                raise ValueError("finite effects require a maximum duration")
        else:
            _finite("max_duration_s", self.max_duration_s, 0)
            if self.max_duration_s == 0:
                raise ValueError("max_duration_s must be positive")
        if (not isinstance(self.target_ids, tuple)
                or any(not isinstance(key, str) or not key.strip() for key in self.target_ids)
                or len(set(self.target_ids)) != len(self.target_ids)):
            raise ValueError("target_ids must be a tuple of unique nonempty strings")
        if self.default_target_id is not None and self.default_target_id not in self.target_ids:
            raise ValueError("default_target_id must be present in target_ids")


@dataclass(frozen=True)
class RenderEvent:
    """B 的播放终止反馈，由入口从 poll_events() 取出后交给 C.tick。

    source_event_id 对应原 START 命令的编号，供 C 判断反馈属于哪次播放。
    """

    source_event_id: int  # Always refers to the original START.
    kind: RenderEventKind
    message: str = ""

    def __post_init__(self) -> None:
        _event_id(self.source_event_id)
        if not isinstance(self.kind, RenderEventKind) or not isinstance(self.message, str):
            raise ValueError("RenderEvent requires an enum kind and a text message")


@dataclass(frozen=True)
class ControllerSnapshot:
    """C 当前状态的只读快照，由 controller.snapshot() 返回。

    入口读取 paused 计算动画步长，并将同一份快照放入 HudState；保存图片
    元信息时也使用这份快照，保证信息与本轮绘制的画面对应。
    """

    mode: Mode = Mode.FREE
    state: InteractionState = InteractionState.IDLE
    paused: bool = False
    hand_valid: bool = False
    pose: Pose = Pose.UNKNOWN
    trajectory: tuple[Point, ...] = ()
    active_event_id: int | None = None
    message: str = ""
    cursor_position: Point | None = None  # SPELL 定位光标；None 表示隐藏，不属于轨迹。
    pen_down: bool = False  # SPELL 正在采样（含姿态误判宽限），供 HUD 决定绿/黄光标。


@dataclass(frozen=True)
class RenderStats:
    """B 最近一次完成绘制的帧统计，由 renderer.get_stats() 返回。

    入口在 draw 后读取，可用于显示统计或记录截图元信息。
    """

    frame_id: int = 0  # 0 before first draw; describes the last completed frame.
    particle_count: int = 0
    active_effects: tuple[EffectId, ...] = ()


@dataclass(frozen=True)
class HudState:
    """入口组装后传给 renderer.draw(hud) 的界面信息。

    controller 来自 C.snapshot()，fps 由入口测量，input_kind 表明输入来源。
    创建该对象只是准备数据，实际绘制由 B.draw 完成。
    """

    controller: ControllerSnapshot
    fps: float = 0.0  # Measured by the application, including while paused.
    input_kind: InputKind = InputKind.CAMERA
    manual_trigger: bool = False


class PerceptionSource(Protocol):
    """A 的输入源接口，主程序使用具体的摄像头、回放或模拟输入对象。

    每轮先处理窗口/键盘事件，再调用 source.read()；有新采样才调用
    controller.update(hand)。读取后再取本轮 now，保证不早于采样时间。
    退出、回放结束或异常时，入口在 finally 中调用 source.close()。
    """

    def read(self) -> HandState | None:
        """非阻塞轮询本轮最新采样，每轮主循环调用一次。

        返回 HandState：交给 C.update，valid=False 表示本次未检测到可用手。
        返回 None：暂无新采样，跳过 C.update，仍然执行 C.tick 和画面更新。
        回放耗尽抛 EOFError；设备失败抛 RuntimeError，由入口报告并清理资源。
        """
        ...

    def close(self) -> None:
        """返回 None；入口在 finally 中释放输入资源，可重复调用。

        清理失败也应继续执行 B 和窗口的清理，并报告错误。
        """
        ...


class Controller(Protocol):
    """C 的交互控制接口，入口创建具体的 InteractionController 对象。

    启动时把 B.get_effect_specs() 的返回值传给 C 的具体实现。
    每轮依次调用 handle_action（有相应按键时）、update（有新采样时）、
    tick（每轮都调用）。三者会更新 C 的内部状态，并返回命令列表。
    入口使用 commands.extend(返回值) 按顺序合并，最后交给 B.apply；
    返回空列表 [] 表示本次没有新命令。
    """

    def update(
        self, hand: HandState, *, pen_geometry: PenGeometry | None = None,
    ) -> list[EffectCommand]:
        """处理 A.read 返回的新 HandState，包括 valid=False 的采样。

        摄像头可额外传入同帧 pen_geometry，回放可以省略。
        每份新采样调用一次；None 不传入，重复或过期时间戳返回 []。
        返回本次输入产生的命令列表，入口追加到本轮 commands。
        """
        ...

    def handle_action(self, action: UserAction) -> list[EffectCommand]:
        """入口处理窗口/键盘事件时调用，先过滤按键重复。

        接收 TOGGLE_MODE、CLEAR、TOGGLE_PAUSE；返回命令列表，追加到本轮
        commands。SAVE/EXIT 由入口直接处理，传入本方法会抛 ValueError。
        """
        ...

    def tick(self, now: float, events: list[RenderEvent]) -> list[EffectCommand]:
        """每轮在输入处理后调用，即使 A.read 返回 None 也要调用。

        now 为读取输入后的单调时间秒，与 HandState.timestamp 使用同一
        时钟且不可倒退；events 为本轮 B.poll_events() 返回的反馈列表。
        推进识别、超时、播放反馈和冷却，返回命令列表，追加到 commands。
        """
        ...

    def snapshot(self) -> ControllerSnapshot:
        """返回当前状态的只读快照，不产生特效命令。

        入口在本轮 tick 之后读取，使用 paused 计算动画步长，并用快照
        构造 HudState 交给 B.draw。快照不能用于修改 C 内部状态。
        """
        ...

    def reset_session(self) -> None:
        """返回 None；仅在开始新会话或重开回放时重置 C 的状态与编号。

        入口先停止旧输入/反馈，再依次重置 C、B 并重建输入源和时间基准。
        普通清屏和模式切换通过 handle_action 处理。
        """
        ...


class Renderer(Protocol):
    """B 的渲染接口，主程序使用具体的 PygameRenderer 等实现对象。

    初始化时读取 get_effect_specs()，将能力说明传给 C。每轮取出反馈交给
    C.tick，再将 C 产生的命令依次送入 apply -> update -> draw。
    窗口事件处理、刷新显示和限制帧率由入口负责；退出时调用 close。
    """

    def apply(self, commands: list[EffectCommand]) -> None:
        """接收本轮按生成顺序合并的命令列表，执行特效操作，返回 None。

        在 C.handle_action/update/tick 之后调用。产生的播放反馈由入口
        下一轮通过 poll_events() 读取，无需用变量接收 apply 的返回值。
        """
        ...

    def update(self, dt: float) -> None:
        """推进 B 的动画，返回 None；在 apply 后、draw 前调用。

        dt 为本轮动画经过的秒数，由入口计算并限制到配置上限；暂停或
        本轮切换暂停状态时传 0。新播放反馈留给下一轮 poll_events()。
        """
        ...

    def draw(self, hud: HudState | None = None) -> None:
        """绘制当前画面和可选 HUD，返回 None；在 B.update 后调用。

        hud 由入口使用 C.snapshot() 等数据构造。窗口刷新由入口在绘制后
        执行；需要截图时，也在本次 draw 完成后调用 capture。
        """
        ...

    def poll_events(self) -> list[RenderEvent]:
        """每轮在 C.tick 前调用，将返回的反馈列表直接作为 tick 的 events。

        取走并清空当前待处理反馈；无反馈时返回 []，连续调用不会重复交付。
        本轮后续 apply/update 产生的新反馈在下一轮读取。
        """
        ...

    def get_effect_specs(self) -> tuple[EffectSpec, ...]:
        """返回 B 支持的特效规格元组，每个元素是一个 EffectSpec。

        入口在初始化 Controller 前读取，检查所需能力，并将整组结果传给
        C 的 effect_specs 参数；通常无需在每轮循环重新读取。
        """
        ...

    def get_stats(self) -> RenderStats:
        """返回最近一次完成绘制的帧统计，包含帧编号、粒子数和活跃效果。

        入口在 draw 后读取，用于显示统计或保存与截图对应的元信息。
        """
        ...

    def capture(self, path: Path, include_hud: bool = False) -> Path:
        """入口收到保存操作后，在本轮 draw 完成时调用。

        path 是入口准备好的不冲突 .png 路径，父目录由入口创建；
        include_hud 控制图片是否包含 HUD。成功返回文件的绝对 Path。
        不覆盖已有文件；失败抛异常，由入口显示真实结果。无图像能力的
        实现可以抛 NotImplementedError。
        """
        ...

    def reset_session(self) -> None:
        """返回 None；开始新会话时清除播放、旧反馈和命令编号去重状态。

        必须由入口与 C.reset_session 及输入源重建一起协调，避免新编号被
        当作旧命令。普通清屏使用 C 生成的 CLEAR 命令。
        """
        ...

    def close(self) -> None:
        """返回 None；入口在 finally 中释放 B 的资源，可重复调用。

        输入源或 B 的清理报错时仍应完成其他资源清理；窗口由入口关闭。
        """
        ...
