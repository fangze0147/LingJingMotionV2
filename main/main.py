from datetime import datetime
import json
from pathlib import Path
import time
from uuid import uuid4

import pygame

from common.contracts import (
    SCHEMA_VERSION, CanvasSpec, UserAction, EffectCommand, RenderEvent,
    HudState, InputKind, ControllerSnapshot,
)
from rendering.pygame_renderer import PygameRenderer
from interaction.controller import InteractionController
from interaction.camera_profile import (
    CAMERA_TIMING, CAMERA_MATCH_DISTANCE, CAMERA_MATCH_MARGIN, CAMERA_TURN_MODE,
    CAMERA_START_SETTLE_S, CAMERA_START_RADIUS,
)
from perception.camera import CameraSource

"""实现流程：1.	创建窗口、Renderer、Controller、CameraSource；将 B 的特效规格传给 Controller
2.每次循环	处理键盘 → 读取手部数据 → 调用 C → 将命令交给 B → 更新画面
3.结束循环，关闭摄像头、Renderer以及窗口"""

"""启动时读取 B 的 EffectSpec，检查入口所需能力，给 C、B 配置同一 CanvasSpec。没有摄像头或缺少必要资源时明确报告；模拟输入由用户显式选择。

每轮按以下顺序执行，所有命令保持生成顺序：

1. 处理窗口事件；过滤按键重复；模式、清屏、暂停交给 handle_action；SAVE 设保存标志，EXIT 结束循环。
2. 摄像头每轮只调用一次 source.read_sample()。新样本的状态与手形一起交给 update，随后读取本轮单调时间 now。
3. 将 renderer.poll_events() 的结果交给 controller.tick(now, events)，将返回指令追加到本轮命令列表。
4. renderer.apply(commands)；按实际间隔计算动画 dt 并限制上限，暂停或切换暂停状态时使用 0；调用 renderer.update(dt)。
5. 构造 HudState 并 renderer.draw(hud)；有保存标志时再 capture 和读取 get_stats，使用刚才绘制的同一份控制快照。
6. 更新时钟基准。无新输入也重复这些步骤，窗口和超时处理不能停下来。

`update()` 或 `apply()` 产生的新渲染反馈在下一轮 poll 时接收。回放到 EOF 后，本期默认退出并关闭资源；循环回放应显式启动新会话。打开或运行设备时发生错误，由主程序显示错误并进入资源清理流程。

新会话/重开回放时：停止接入旧输入和旧反馈，清空传输队列，依次调用 C、B 的 reset_session，重置/重建 A 的输入源及滤波历史，再建立新回放时间基准。不得只把 C 的编号归零而保留 B 的去重状态。普通清屏、切换模式不启动新会话。

由创建方在 finally 中关闭输入和渲染资源，close 可重复调用。窗口关闭、异常退出、EOF 均须释放资源。
"""
def save_frame(renderer: PygameRenderer, hud: HudState) -> Path:
    """保存刚完成的画面及同一帧的元信息，返回图片路径。"""
    directory = Path(__file__).resolve().parents[1] / "outputs"
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = directory / f"capture-{stamp}-{uuid4().hex[:8]}.png"
    saved_path = renderer.capture(path, include_hud=True)
    stats = renderer.get_stats()
    snapshot = hud.controller
    info = {
        "schema_version": SCHEMA_VERSION,
        "frame_id": stats.frame_id,
        "input_kind": hud.input_kind.value,
        "manual_trigger": hud.manual_trigger,
        "mode": snapshot.mode.value,
        "state": snapshot.state.value,
        "paused": snapshot.paused,
        "particle_count": stats.particle_count,
    }
    with saved_path.with_suffix(".json").open("x", encoding="utf-8") as stream:
        json.dump(info, stream, ensure_ascii=False, indent=2)
    return saved_path


# 三个模块共用画布配置
canvas = CanvasSpec(width=1280, height=720)
source=None
renderer=None
try:
# 创建窗口
    pygame.display.init()
    screen = pygame.display.set_mode((canvas.width, canvas.height))

    # 创建 B：渲染器
    renderer = PygameRenderer(canvas, surface=screen)

    # 读取 B 支持的特效规格，交给 C
    effect_specs = renderer.get_effect_specs()

    # 创建 C：交互控制器
    timing = CAMERA_TIMING
    controller = InteractionController(
        timing=timing,
        canvas=canvas,
        effect_specs=effect_specs,
        max_match_distance=CAMERA_MATCH_DISTANCE,
        min_match_margin=CAMERA_MATCH_MARGIN,
        turn_mode=CAMERA_TURN_MODE,
        start_settle_s=CAMERA_START_SETTLE_S,
        start_radius=CAMERA_START_RADIUS,
    )

    # 创建 A：摄像头输入源
    source = CameraSource(canvas=canvas)
    running=True
    clock = pygame.time.Clock()
    previous_time = time.monotonic()
    held_keys:set[int]=set()
    while running:
        commands: list[EffectCommand] = []
        paused_change=False
        save_requested = False
        ##处理事件
        events = pygame.event.get()
        for event in events:
            if event.type == pygame.QUIT:
                running = False
                break
            if event.type == pygame.KEYUP:
                held_keys.discard(event.key)
            elif event.type == pygame.KEYDOWN:
                if event.key in held_keys:
                    continue
                held_keys.add(event.key)
                if event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_c:       # C 键：清屏
                        action = UserAction.CLEAR
                    elif event.key == pygame.K_TAB:   # Tab：切换模式
                        action = UserAction.TOGGLE_MODE
                    elif event.key == pygame.K_SPACE: # 空格：暂停/恢复
                        action = UserAction.TOGGLE_PAUSE
                    elif event.key == pygame.K_s:     # S 键：保存
                        action = UserAction.SAVE
                    elif event.key == pygame.K_ESCAPE: # Esc 键：退出
                        action = UserAction.EXIT
                    else:
                        action = None
                    if action == UserAction.EXIT:
                        running = False
                        break  # 跳出事件循环

                    elif action == UserAction.SAVE:
                        save_requested = True
                    elif action is not None:
                        action_commands = controller.handle_action(action)
                        if action == UserAction.TOGGLE_PAUSE:
                            paused_change=True
                        commands.extend(action_commands)
        ##读取手部数据
        if not running:
            break
        sample = source.read_sample()
        if sample is not None:
            update_commands: list[EffectCommand] = controller.update(
                sample.state, pen_geometry=sample.pen_geometry,
            )
            commands.extend(update_commands)

        ##B->C,

        now = time.monotonic()
        """B 的播放终止反馈，由入口从 poll_events() 取出后交给 C.tick"""
        feedback: list[RenderEvent] = renderer.poll_events()
        update_commands:list[EffectCommand]=controller.tick(now, feedback)
        commands.extend(update_commands)

        ###将命令交给 B
        renderer.apply(commands)

        ### 6.推进动画
        snapshot:ControllerSnapshot=controller.snapshot()
        dt=min(now-previous_time, timing.max_animation_dt_s) if not snapshot.paused else 0
        if paused_change:
            dt=0
        renderer.update(dt)
        """def update(self, dt: float) -> None:
                推进 B 的动画，返回 None；在 apply 后、draw 前调用。

                dt 为本轮动画经过的秒数，由入口计算并限制到配置上限；暂停或
                本轮切换暂停状态时传 0。新播放反馈留给下一轮 poll_events()。"""
        hud=HudState(controller=snapshot,fps=clock.get_fps(),input_kind=InputKind.CAMERA,)
        ##7.更新画面
        renderer.draw(hud)
        if save_requested:
            try:
                saved_path = save_frame(renderer, hud)
                print(f"已保存图片及元信息：{saved_path}")
            except (OSError, ValueError, NotImplementedError) as error:
                print(f"保存未完成（图片或元信息写入失败）：{error}")
        pygame.display.flip()
        ##9.控制帧率
        previous_time = now
        clock.tick(60)  # 控制帧率为 60 FPS

finally:
    try:
        if source is not None:
            source.close()
    finally:
        try:
            if renderer is not None:
                renderer.close()
        finally:
            pygame.quit()
