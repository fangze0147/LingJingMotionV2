"""A -> current C free-control -> B renderer integration (not spell recognition)."""
import argparse
from dataclasses import replace
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ''):
    sys.path.insert(0, str(ROOT))

from common.contracts import CanvasSpec, EffectCommand, EffectId, Phase, HudState, InputKind
from interaction.controller import InteractionController
from perception.camera import CameraSource
from perception.processing import PerceptionConfig
from perception.recording import ReplaySource, load_recording


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replay', type=Path)
    parser.add_argument('--camera', type=int, default=0)
    parser.add_argument('--config', type=Path, default=ROOT / 'config/perception.json')
    parser.add_argument('--offscreen', action='store_true')
    parser.add_argument('--frames', type=int, default=0)
    args = parser.parse_args()
    if args.offscreen and args.frames <= 0:
        parser.error('--offscreen requires positive --frames')
    import pygame
    from rendering.pygame_renderer import PygameRenderer
    source = renderer = None
    try:
        info = load_recording(args.replay)[0] if args.replay else None
        canvas = CanvasSpec(info['canvas_width'], info['canvas_height']) if info else CanvasSpec()
        pygame.display.init()
        screen = None if args.offscreen else pygame.display.set_mode((canvas.width, canvas.height))
        if screen is not None:
            pygame.display.set_caption('A -> C -> B | FREE CONTROL ONLY | Esc exit, Space pause, C clear')
        renderer = PygameRenderer(canvas, surface=screen)
        source = ReplaySource(args.replay) if args.replay else CameraSource(
            camera=args.camera, config=PerceptionConfig.load(args.config))
        controller = InteractionController()
        clock = pygame.time.Clock()
        previous = time.monotonic()
        last_sample = None
        latest_hand = None
        control_anchor = None
        paused = False
        held = set()
        frames = event_id = 0
        while True:
            commands = []
            pause_changed = False
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    return 0
                if event.type == pygame.KEYUP:
                    held.discard(event.key)
                if event.type != pygame.KEYDOWN or event.key in held:
                    continue
                held.add(event.key)
                if event.key == pygame.K_ESCAPE:
                    return 0
                if event.key == pygame.K_SPACE:
                    paused = not paused
                    pause_changed = True
                if event.key == pygame.K_c:
                    event_id += 1
                    commands.append(EffectCommand(EffectId.FREE_LIGHT, Phase.CLEAR, event_id=event_id))
            try:
                hand = source.read()
            except EOFError:
                return 0
            now = time.monotonic()
            if hand is not None:
                last_sample = hand.timestamp
                latest_hand = hand
                controller.paused = paused
                commands += controller.update(hand)
            stale = last_sample is None or now - last_sample >= 0.3
            if paused or pause_changed or stale:
                commands.append(EffectCommand(EffectId.FREE_LIGHT, Phase.UPDATE))
            for command in commands:
                if command.effect_id == EffectId.FREE_LIGHT and command.phase == Phase.UPDATE:
                    control_anchor = command.position
            renderer.poll_events()
            renderer.apply(commands)
            renderer.update(0 if paused or pause_changed else min(now - previous, 0.1))
            hud = HudState(replace(controller.snapshot(), paused=paused,
                                   hand_valid=controller.hand_valid and not stale,
                                   message=(('RELEASE' if controller._release_started is not None else 'GATHER' if controller.gather_confirmation.active else
                                             'GATHER WAIT' if controller.gather_confirmation.candidate_since is not None else 'TRAIL')
                                            + (f' | {latest_hand.gesture or chr(45)} {latest_hand.gesture_score:.2f} | speed: {latest_hand.speed:.2f}'
                                               if latest_hand is not None and latest_hand.valid and latest_hand.gesture is not None
                                               else ' | no gesture input'))),
                           fps=clock.get_fps(), input_kind=InputKind.REPLAY if args.replay else InputKind.CAMERA)
            renderer.draw(hud)
            if screen is not None:
                if control_anchor is not None and not stale and not paused:
                    x = round(control_anchor[0]*(canvas.width-1))
                    y = round(control_anchor[1]*(canvas.height-1))
                    pygame.draw.circle(screen, (240, 250, 255), (x, y), 5, 1)
                pygame.display.flip()
            previous = now
            frames += 1
            if args.frames and frames >= args.frames:
                print(f'Integration completed: {frames} render iterations')
                return 0
            clock.tick(60)
    finally:
        try:
            if source is not None:
                source.close()
        finally:
            if renderer is not None:
                renderer.close()
            pygame.quit()


if __name__ == '__main__':
    raise SystemExit(main())
