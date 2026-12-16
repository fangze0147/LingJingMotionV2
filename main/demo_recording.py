"""带左下角摄像头小窗的独立演示版：python -m main.demo_recording。"""

import argparse
from datetime import datetime
import json
from pathlib import Path
import time
from uuid import uuid4

import pygame

from common.contracts import SCHEMA_VERSION, CanvasSpec, HudState, InputKind, InteractionState, UserAction
from interaction.camera_profile import (
    CAMERA_TIMING, CAMERA_MATCH_DISTANCE, CAMERA_MATCH_MARGIN, CAMERA_TURN_MODE,
    CAMERA_START_SETTLE_S, CAMERA_START_RADIUS,
)
from interaction.controller import InteractionController
from main.tracking_latency import TrackingLatency
from main.turn_probe import TurnProbe
from perception.camera import CameraSource
from rendering.camera_preview import CameraPreview
from rendering.pygame_renderer import PygameRenderer

OUTPUT_DIRECTORY = Path(__file__).resolve().parents[1] / "outputs"


class DemoRenderer(PygameRenderer):
    """用现有 HUD 扩展点合成小窗，使屏幕与 include_hud 截图一致。"""
    def __init__(self, canvas, *, surface=None):
        super().__init__(canvas, surface=surface)
        self.preview = CameraPreview(canvas, self._font)
        self._preview_now = 0.

    def draw(self, hud=None, *, now=None):
        self._preview_now = time.monotonic() if now is None else now
        super().draw(hud)

    def _draw_hud(self, surface, hud, stats):
        super()._draw_hud(surface, hud, stats)
        self.preview.draw(surface, self._preview_now)


def save_demo_frame(renderer: DemoRenderer, hud: HudState) -> Path:
    OUTPUT_DIRECTORY.mkdir(parents=True, exist_ok=True)
    path = OUTPUT_DIRECTORY / f"demo-{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:8]}.png"
    saved = renderer.capture(path, include_hud=True)
    stats, view = renderer.get_stats(), hud.controller
    info = dict(schema_version=SCHEMA_VERSION, frame_id=stats.frame_id,
                input_kind=hud.input_kind.value, manual_trigger=hud.manual_trigger,
                mode=view.mode.value, state=view.state.value, paused=view.paused,
                particle_count=stats.particle_count, preview_visible=renderer.preview.visible,
                preview_has_frame=renderer.preview.timestamp is not None)
    with saved.with_suffix(".json").open("x", encoding="utf-8") as stream:
        json.dump(info, stream, ensure_ascii=False, indent=2)
    return saved


def run(args) -> int:
    canvas = CanvasSpec(1280, 720)
    latency_path = getattr(args, "latency_report", None)
    if latency_path is not None and latency_path.exists():
        raise FileExistsError(f"延迟报告已存在，请换一个文件名：{latency_path}")
    latency = TrackingLatency(canvas) if latency_path is not None else None
    probe = TurnProbe() if getattr(args, "turn_report", False) else None
    source = renderer = None
    try:
        pygame.display.init()
        screen = pygame.display.set_mode((canvas.width, canvas.height))
        pygame.display.set_caption("灵境 Motion · 录屏演示版 | V 摄像头 | Tab 模式 | S 截图 | Esc 退出")
        renderer = DemoRenderer(canvas, surface=screen)
        controller = InteractionController(
            canvas=canvas, effect_specs=renderer.get_effect_specs(), timing=CAMERA_TIMING,
            max_match_distance=CAMERA_MATCH_DISTANCE, min_match_margin=CAMERA_MATCH_MARGIN,
            turn_mode=getattr(args, "turn_mode", CAMERA_TURN_MODE),
            start_settle_s=CAMERA_START_SETTLE_S, start_radius=CAMERA_START_RADIUS,
        )
        if args.mode == "spell":
            renderer.apply(controller.handle_action(UserAction.TOGGLE_MODE))
        use_pen_guard = not getattr(args, "no_pen_guard", False)
        options = {} if use_pen_guard else {"enable_pen_guard": False}
        source = CameraSource(canvas=canvas, camera=args.camera, backend=args.backend, **options)
        clock = pygame.time.Clock()
        previous = time.monotonic()
        held = set()
        running = True
        actions = {pygame.K_TAB: UserAction.TOGGLE_MODE, pygame.K_c: UserAction.CLEAR,
                   pygame.K_SPACE: UserAction.TOGGLE_PAUSE}
        while running:
            commands = []
            save_requested = pause_changed = False
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    running = False
                    break
                if event.type == pygame.WINDOWFOCUSLOST:
                    held.clear()
                if event.type == pygame.KEYUP:
                    held.discard(event.key)
                if event.type != pygame.KEYDOWN or event.key in held:
                    continue
                held.add(event.key)
                if event.key == pygame.K_ESCAPE:
                    running = False
                    break
                if event.key == pygame.K_v:
                    renderer.preview.visible = not renderer.preview.visible
                elif event.key == pygame.K_s:
                    save_requested = True
                elif event.key in actions:
                    action = actions[event.key]
                    commands.extend(controller.handle_action(action))
                    pause_changed |= action == UserAction.TOGGLE_PAUSE
            if not running:
                break

            # 一次 read_sample 同时取到画面和该画面的 HandState，不能再调用 read。
            sample = source.read_sample()
            received_at = time.monotonic() if latency is not None else 0.
            control_begin = time.perf_counter() if latency is not None else 0.
            if sample is not None:
                geometry = sample.pen_geometry if use_pen_guard else None
                commands.extend(controller.update(sample.state, pen_geometry=geometry))
            now = time.monotonic()
            commands.extend(controller.tick(now, renderer.poll_events()))
            controller_s = time.perf_counter()-control_begin if latency is not None else 0.
            render_begin = time.perf_counter() if latency is not None else 0.
            renderer.apply(commands)
            snapshot = controller.snapshot()
            if probe is not None:
                if snapshot.state != InteractionState.RECORDING:
                    probe.interrupt()
                elif not snapshot.pen_down:
                    probe.pause()
                elif sample is not None:
                    probe.observe(sample.state.timestamp, sample.pen_geometry)
            dt = 0. if snapshot.paused or pause_changed else min(now-previous, CAMERA_TIMING.max_animation_dt_s)
            renderer.update(dt)
            hud = HudState(snapshot, fps=clock.get_fps(), input_kind=InputKind.CAMERA)
            if sample is not None:
                renderer.preview.update_frame(sample.frame, sample.state.timestamp)
            renderer.draw(hud, now=now)
            rendering_s = time.perf_counter()-render_begin if latency is not None else 0.
            if save_requested:
                try:
                    print(f"演示画面已保存：{save_demo_frame(renderer, hud)}")
                except (OSError, ValueError, NotImplementedError) as error:
                    print(f"保存未完成：{error}")
            flip_begin = time.perf_counter() if latency is not None else 0.
            pygame.display.flip()
            if latency is not None:
                rendering_s += time.perf_counter()-flip_begin
                presented_at = time.monotonic()
                latency.record(sample, received_at=received_at, presented_at=presented_at,
                               controller_s=controller_s, rendering_s=rendering_s)
                latency.print_if_due(presented_at)
            previous = now
            clock.tick(60)
        return 0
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
                if probe is not None:
                    print(probe.report())
                if latency is not None:
                    try:
                        latency.save(latency_path)
                        print(f"延迟报告已保存：{latency_path}")
                    except OSError as error:
                        print(f"延迟报告保存失败：{error}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--camera", type=int, default=0, help="摄像头编号")
    parser.add_argument("--no-pen-guard", action="store_true", help="对照测试时关闭 SPELL 手形辅助和跳点检查")
    parser.add_argument("--turn-report", action="store_true", help="退出时比较有无掌部下转信号的后续转弯比例")
    parser.add_argument("--backend", choices=("auto", "dshow", "msmf"), default="auto")
    parser.add_argument("--mode", choices=("free", "spell"), default="free", help="启动时的模式")
    parser.add_argument("--turn-mode", choices=("off", "geometry", "dtw"), default=CAMERA_TURN_MODE,
                        help="S 与闪电的转角复核方式")
    parser.add_argument("--latency-report", type=Path, help="退出时保存跟随延迟统计 JSON；不记录图像")
    args = parser.parse_args()
    try:
        return run(args)
    except (OSError, ValueError, RuntimeError, pygame.error) as error:
        print(f"演示版启动或运行失败：{error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
