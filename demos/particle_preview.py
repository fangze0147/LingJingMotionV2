"""Mouse preview and reproducible benchmark for Member B's renderer."""

import argparse
from dataclasses import replace
from datetime import datetime
import json
from math import cos, hypot, sin
from pathlib import Path
from statistics import mean
from time import perf_counter
from uuid import uuid4

import pygame

from common.contracts import (
    SCHEMA_VERSION, CanvasSpec, ControllerSnapshot, EffectCommand,
    EffectId, HudState, InputKind, Mode, Phase,
)
from rendering.pygame_renderer import PygameRenderer

SPELLS = (EffectId.SHIELD, EffectId.LIGHTNING, EffectId.PATRONUS, EffectId.DARK_MARK)
HELP = "Mouse: light | Hold LMB: gather | 1: burst | 2-5: spells | C / Space / S / Esc"


def _free(point, previous, dt, gathering):
    speed = hypot(point[0] - previous[0], point[1] - previous[1]) / max(dt, .001)
    return EffectCommand(EffectId.FREE_LIGHT, Phase.UPDATE, point,
                         intensity=min(1., speed / 1.15), attraction=float(gathering),
                         hue=.55 + .15 * point[1])


def _save(renderer, hud):
    directory = Path("outputs")
    directory.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = directory / f"preview-{stamp}-{uuid4().hex[:8]}.png"
    image = renderer.capture(path)
    stats = renderer.get_stats()
    snapshot = hud.controller
    info = {
        "schema_version": SCHEMA_VERSION,
        "frame_id": stats.frame_id,
        "input_kind": hud.input_kind.value,
        "manual_trigger": hud.manual_trigger,
        "mode": snapshot.mode.value,
        "state": snapshot.state.value,
        "particle_count": stats.particle_count,
    }
    with path.with_suffix(".json").open("x", encoding="utf-8") as stream:
        json.dump(info, stream, indent=2)
    return image


def preview(canvas, targets):
    screen = pygame.display.set_mode((canvas.width, canvas.height))
    pygame.display.set_caption("LingJing Motion Canvas - Particle Preview")
    renderer = PygameRenderer(canvas, surface=screen, targets=targets)
    clock = pygame.time.Clock()
    hud = HudState(ControllerSnapshot(message=HELP), input_kind=InputKind.SYNTHETIC)
    previous = (.5, .5)
    next_id = 0
    keys = dict(zip((pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4, pygame.K_5),
                    (EffectId.BURST, *SPELLS)))
    try:
        while True:
            dt = clock.tick(60) / 1000
            x, y = pygame.mouse.get_pos()
            point = (min(1., max(0., x / max(1, canvas.width - 1))),
                     min(1., max(0., y / max(1, canvas.height - 1))))
            commands = []
            save = clear = pause_changed = False
            paused = hud.controller.paused
            message = hud.controller.message
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    return
                if event.type != pygame.KEYDOWN:
                    continue
                if event.key == pygame.K_ESCAPE:
                    return
                if event.key == pygame.K_SPACE:
                    paused = not paused
                    pause_changed = True
                if event.key == pygame.K_s:
                    save = True
                if event.key == pygame.K_c:
                    clear = True
                    next_id += 1
                    commands.append(EffectCommand(EffectId.FREE_LIGHT, Phase.CLEAR,
                                                  event_id=next_id))
                    message = HELP
                if event.key in keys:
                    next_id += 1
                    effect = keys[event.key]
                    commands.append(EffectCommand(effect, Phase.START, point,
                                                  intensity=.86, event_id=next_id))
                    hud = replace(hud, manual_trigger=True)
                    message = f"{effect.value}  |  {HELP}"
            hand_valid = pygame.mouse.get_focused()
            if not paused and not pause_changed and not clear:
                commands.append(_free(point, previous, dt, pygame.mouse.get_pressed()[0])
                                if hand_valid else EffectCommand(EffectId.FREE_LIGHT, Phase.UPDATE))
            previous = point
            renderer.apply(commands)
            renderer.update(0. if paused or pause_changed else dt)
            for feedback in renderer.poll_events():
                if feedback.message:
                    message = feedback.message
            hud = replace(hud, fps=clock.get_fps(), controller=ControllerSnapshot(
                mode=Mode.FREE, paused=paused, hand_valid=bool(hand_valid), message=message))
            renderer.draw(hud)
            pygame.display.flip()
            if save:
                try:
                    image = _save(renderer, hud)
                    message = f"Saved {image.name}"
                except (OSError, ValueError) as error:
                    message = f"Save incomplete: {error}"
                hud = replace(hud, controller=replace(hud.controller, message=message))
    finally:
        renderer.close()


def benchmark(canvas, frame_count, targets):
    renderer = PygameRenderer(canvas, targets=targets, seed=19)
    previous = (.5, .5)
    frame_times, counts = [], []
    dt = 1 / 60
    try:
        for frame in range(frame_count):
            start = perf_counter()
            point = (.5 + .28 * cos(frame * .038), .51 + .24 * sin(frame * .065))
            commands = [_free(point, previous, dt, (frame // 90) % 2 == 0)]
            if frame % 210 == 0:
                effect = SPELLS[(frame // 210) % len(SPELLS)]
                commands.append(EffectCommand(effect, Phase.START, (.52, .55),
                                              intensity=.9, event_id=frame + 1))
            previous = point
            renderer.apply(commands)
            renderer.update(dt)
            renderer.draw()
            renderer.poll_events()
            counts.append(renderer.get_stats().particle_count)
            frame_times.append(perf_counter() - start)
    finally:
        renderer.close()
    p95 = sorted(frame_times)[int(.95 * (frame_count - 1))] * 1000
    print(f"Offscreen {canvas.width}x{canvas.height}, {frame_count} frames, "
          f"{1 / mean(frame_times):.1f} FPS, p95 {p95:.2f} ms, "
          f"mean {mean(counts):.0f} points, peak {max(counts)} points")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--benchmark", type=int, metavar="FRAMES")
    parser.add_argument("--deer", type=Path, help="Use a converted point cloud for the deer")
    parser.add_argument("--mark", type=Path, help="Use a converted point cloud for the mark")
    args = parser.parse_args()
    if min(args.width, args.height) <= 0 or (args.benchmark is not None and args.benchmark <= 0):
        parser.error("Dimensions and benchmark frame count must be positive")
    targets = {effect: {key: path} for effect, key, path in (
        (EffectId.PATRONUS, "deer_run", args.deer),
        (EffectId.DARK_MARK, "skull_serpent", args.mark),
    ) if path is not None}
    canvas = CanvasSpec(args.width, args.height)
    try:
        if args.benchmark is not None:
            benchmark(canvas, args.benchmark, targets)
        else:
            preview(canvas, targets)
    finally:
        pygame.quit()


if __name__ == "__main__":
    main()
