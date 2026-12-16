"""Pygame implementation of the shared C01 v0.2 Renderer contract."""

from bisect import bisect_right
from colorsys import hsv_to_rgb
from dataclasses import dataclass, field
from io import BytesIO
from itertools import accumulate
from math import cos, exp, isfinite, sin, tau
import os
from pathlib import Path
from random import Random
from typing import Callable, Mapping

import pygame

from common.contracts import (
    CanvasSpec, EffectCommand, EffectId, EffectSpec, HudState, InteractionTiming,
    InteractionState, Mode, Phase, Point, Pose, RenderEvent, RenderEventKind, RenderStats,
)
from rendering.particles import Emitter, ParticleStyle, ParticleSystem, RGB, Trail, glow
from rendering.shapes import BUILTIN_TARGETS
from rendering.target_assets import Frames, load_target

BACKGROUND = (5, 8, 21)
DEFAULT_DURATIONS = {
    EffectId.FREE_LIGHT: None, EffectId.BURST: .8, EffectId.SHIELD: 1.8,
    EffectId.LIGHTNING: 1.15, EffectId.PATRONUS: 3.6, EffectId.DARK_MARK: 3.,
}
_RADIUS = {EffectId.FREE_LIGHT: .13, EffectId.BURST: .13,
           EffectId.SHIELD: .105, EffectId.LIGHTNING: .14,
           EffectId.PATRONUS: .115, EffectId.DARK_MARK: .115}
_COLORS = {
    EffectId.FREE_LIGHT: (90, 179, 255), EffectId.BURST: (255, 189, 112),
    EffectId.SHIELD: (88, 164, 255), EffectId.LIGHTNING: (134, 173, 255),
    EffectId.PATRONUS: (143, 218, 255), EffectId.DARK_MARK: (74, 243, 147),
}

HudPainter = Callable[[pygame.Surface, HudState, RenderStats], None]


@dataclass
class _Playback:
    event_id: int
    origin: Point
    command: EffectCommand
    age: float = 0.
    points: list[pygame.Vector2] = field(default_factory=list)
    velocities: list[pygame.Vector2] = field(default_factory=list)
    terminal_spark: bool = False


class PygameRenderer:
    """Draw to an application-owned window surface, or to an offscreen canvas."""

    def __init__(
        self, canvas: CanvasSpec = CanvasSpec(), *,
        surface: pygame.Surface | None = None,
        hud_painter: HudPainter | None = None,
        style: ParticleStyle = ParticleStyle(),
        durations: Mapping[EffectId, float] | None = None,
        targets: Mapping[EffectId, Mapping[str, Path]] | None = None,
        seed: int | None = None,
    ) -> None:
        size = (canvas.width, canvas.height)
        if surface is not None and surface.get_size() != size:
            raise ValueError("surface dimensions must match CanvasSpec")
        if not pygame.font.get_init():
            pygame.font.init()
        self.canvas = canvas
        self._screen = surface
        self._work = pygame.Surface(size)
        self._display = pygame.Surface(size)
        try:
            self._font = pygame.font.SysFont(
                ("microsoftyahei", "notosanscjk", "dejavusans"), 17)
        except (TypeError, OSError, pygame.error):
            # Some Windows font registry entries break Pygame's system scan.
            # Read the CJK font directly so the pen-down instructions stay legible.
            windows_dir = os.environ.get("WINDIR")
            font_path = Path(windows_dir) / "Fonts" / "msyh.ttc" if windows_dir else None
            try:
                self._font = pygame.font.Font(str(font_path) if font_path else None, 17)
            except (OSError, pygame.error):
                self._font = pygame.font.Font(None, 17)
        self._hud_painter = hud_painter or self._draw_hud
        self._style = style
        self._seed = seed
        self._closed = False
        overrides = durations or {}
        if any(effect not in DEFAULT_DURATIONS or effect == EffectId.FREE_LIGHT
               for effect in overrides):
            raise ValueError("duration overrides apply to finite effects only")
        self._targets: dict[EffectId, dict[str, tuple[Frames, tuple[float, ...]]]] = {}
        defaults = {}
        for effect, (key, frames, frame_times) in BUILTIN_TARGETS.items():
            defaults[effect] = key
            self._targets[effect] = {key: (frames, tuple(accumulate(frame_times)))}
        for effect, entries in (targets or {}).items():
            if effect not in self._targets:
                raise ValueError("external targets apply to the four contour effects")
            for key, path in entries.items():
                frames, frame_times = load_target(path)
                self._targets[effect][key] = (frames, tuple(accumulate(frame_times)))
        self._specs = {
            effect: EffectSpec(effect, overrides.get(effect, duration),
                               tuple(self._targets.get(effect, ())), defaults.get(effect))
            for effect, duration in DEFAULT_DURATIONS.items()
        }
        self.reset_session()

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("renderer is closed")

    def _pixel(self, position: Point) -> Point:
        return position[0] * (self.canvas.width - 1), position[1] * (self.canvas.height - 1)

    def _radius(self, command: EffectCommand) -> float:
        # At most twice the canvas width, including for client-supplied radii.
        return min(2., command.radius or _RADIUS[command.effect_id]) * self.canvas.width

    @staticmethod
    def _color(command: EffectCommand) -> RGB:
        if command.hue is None:
            return _COLORS[command.effect_id]
        rgb = hsv_to_rgb((round(command.hue * 48) % 48) / 48, .64, 1.)
        return tuple(round(component * 255) for component in rgb)

    def _stop(self, effect: EffectId, kind: RenderEventKind) -> None:
        playback = self._playing.pop(effect, None)
        if playback is not None:
            self._events.append(RenderEvent(playback.event_id, kind))
        self._sparks[effect].particles.clear()
        if effect in self._effect_emitters:
            self._effect_emitters[effect] = Emitter()
        if effect == EffectId.FREE_LIGHT:
            self._free = None
            self._free_attraction = 0.
            self._free_dispersing = False
            self._emitter = Emitter()
            self._trail = Trail()

    def apply(self, commands: list[EffectCommand]) -> None:
        self._require_open()
        for command in commands:
            effect = command.effect_id
            if command.event_id is not None:
                if command.event_id <= self._last_id:
                    continue
                self._last_id = command.event_id
            if command.phase == Phase.CLEAR:
                for known in self._specs:
                    self._stop(known, RenderEventKind.CANCELLED)
                continue
            if command.phase == Phase.STOP:
                self._stop(effect, RenderEventKind.CANCELLED)
                continue
            spec = self._specs[effect]
            if command.target_id is not None and command.target_id not in spec.target_ids:
                message = f"Unknown target_id for {effect.value}: {command.target_id}"
                if command.phase == Phase.START:
                    self._events.append(RenderEvent(command.event_id, RenderEventKind.FAILED,
                                                    message))
                    continue
                raise ValueError(message)
            if command.phase == Phase.START:
                self._stop(effect, RenderEventKind.CANCELLED)
                origin = self._pixel(command.position)
                self._playing[effect] = _Playback(command.event_id, origin, command)
                if effect == EffectId.BURST:
                    self._sparks[effect].emit(
                        origin, round(85 + 150 * command.intensity), self._color(command),
                        self._radius(command) * (2 + 2.5 * command.intensity), 3., .70)
            elif effect in self._playing:
                self._playing[effect].command = command
                if command.position is not None:
                    self._playing[effect].origin = self._pixel(command.position)
            if effect == EffectId.FREE_LIGHT:
                self._free = command if command.position is not None else None
                if self._free is None:
                    self._emitter.previous = None
                    self._free_attraction = 0.
                    self._free_dispersing = False

    def _update_free(self, dt: float) -> None:
        command = self._free
        system = self._sparks[EffectId.FREE_LIGHT]
        position = None
        color = _COLORS[EffectId.FREE_LIGHT]
        attraction = radius = 0.
        dispersion = 0.
        if command is not None:
            position = self._pixel(command.position)
            color = self._color(command)
            radius = self._radius(command)
            scale = self.canvas.width / 1280
            intensity = command.intensity
            dispersion = command.dispersion
            if dispersion > 0:
                if not self._free_dispersing:
                    system.disperse(position, 240*scale, radius*1.4)
                    self._emitter.previous = None
                self._free_attraction = 0.
                # Let the original cloud expand, then bring the ordinary trail back.
                resume = max(0., (.70-dispersion)/.70)
                self._emitter.emit(system, position, dt,
                    self._style.emission_rate*(.22+.78*intensity)*resume*resume,
                    color, self._style.launch_speed*scale*(.04+.06*intensity),
                    4*scale, .32+.50*intensity)
            else:
                self._free_attraction += (command.attraction-self._free_attraction)*(1-exp(-dt/.18))
                pull = self._free_attraction
                attraction = pull*self._style.attraction_strength
                self._emitter.emit(system, position, dt,
                    self._style.emission_rate*((.22+.78*intensity)*(1-pull)+(.40+.60*intensity)*pull),
                    color, self._style.launch_speed*scale*((.04+.06*intensity)*(1-pull)-.4*(.55+.45*intensity)*pull),
                    (4+136*pull)*scale, (.32+.50*intensity)*(1-pull)+(1.40+.35*intensity)*pull,
                    inner_spread=100*pull*scale)
        self._free_dispersing = dispersion > 0
        self._trail.update(dt, position if dispersion < .5 else None, self._style.trail_seconds, color)
        system.update(dt, position, attraction, radius, converge=True)

    def _destination(self, effect: EffectId, playback: _Playback,
                     progress: float) -> list[pygame.Vector2]:
        spec = self._specs[effect]
        key = playback.command.target_id or spec.default_target_id
        frames, frame_ends = self._targets[effect][key]
        motion = max(0., progress - .23) * spec.max_duration_s
        position_in_cycle = motion % frame_ends[-1]
        index = bisect_right(frame_ends, position_in_cycle)
        start = frame_ends[index - 1] if index else 0.
        blend = (position_in_cycle - start) / (frame_ends[index] - start)
        radius = self._radius(playback.command)
        cx, cy = playback.origin
        if effect == EffectId.PATRONUS:
            edge = min(radius * 1.1, self.canvas.width * .4)
            cx = min(self.canvas.width - edge, max(edge, cx))
            destination = max(edge, self.canvas.width - edge)
            direction = 1
            if cx > self.canvas.width * .57:
                destination, direction = edge, -1
            travel = min(1., max(0., (progress - .23) / .66))
            cx += (destination - cx) * travel
            cy = min(self.canvas.height * .77, max(self.canvas.height * .26, cy))
            cy += sin(tau * motion / .32) * radius * .035
        else:
            direction = 1
        if effect == EffectId.SHIELD:
            radius *= 1 + .17 * sin(progress * tau * 2) + .24 * progress
        if effect == EffectId.DARK_MARK:
            cy += sin(progress * tau) * radius * .13
        return [pygame.Vector2(cx + direction * radius * (x + (nx - x) * blend),
                               cy + radius * (y + (ny - y) * blend))
                for (x, y), (nx, ny) in zip(frames[index], frames[(index + 1) % len(frames)])]

    def _update_playback(self, effect: EffectId, playback: _Playback, dt: float) -> None:
        spec = self._specs[effect]
        playback.age += dt
        if spec.max_duration_s is not None and playback.age + 1e-9 >= spec.max_duration_s:
            self._stop(effect, RenderEventKind.FINISHED)
            return
        if effect in self._targets:
            progress = playback.age / spec.max_duration_s
            targets = self._destination(effect, playback, progress)
            if not playback.points:
                spread = self._radius(playback.command) * 1.55
                playback.points = [
                    target + pygame.Vector2(self._random.uniform(-spread, spread),
                                            self._random.uniform(-spread, spread))
                    for target in targets
                ]
                playback.velocities = [pygame.Vector2() for _ in targets]
            # Custom UPDATE can switch to a point cloud with a different count.
            if len(playback.points) != len(targets):
                playback.points = [point.copy() for point in targets]
                playback.velocities = [pygame.Vector2() for _ in targets]
            drag = exp(-dt * self._style.target_drag)
            spring = self._style.target_spring * (1.8 if effect == EffectId.LIGHTNING else 1.)
            for point, velocity, target in zip(playback.points, playback.velocities, targets):
                velocity += (target - point) * (spring * dt)
                velocity *= drag
                point += velocity * dt
            color = self._color(playback.command)
            system = self._sparks[effect]
            emits = playback.command.position is not None
            if (emits and effect == EffectId.LIGHTNING and progress > .47
                    and not playback.terminal_spark):
                index = max(range(len(targets)), key=lambda i: targets[i].x)
                system.emit(targets[index], 94, color, self._radius(playback.command) * 2.8,
                            7., .48)
                playback.terminal_spark = True
            if emits and effect in (EffectId.PATRONUS, EffectId.DARK_MARK) and progress > .25:
                self._effect_emitters[effect].emit(
                    system, targets[0], dt, 75., color,
                    self.canvas.width * .058, self._radius(playback.command) * .24, .65)
            elif effect in self._effect_emitters:
                self._effect_emitters[effect].previous = None
        if effect != EffectId.FREE_LIGHT:
            self._sparks[effect].update(dt, None, 0., 0.)

    def update(self, dt: float) -> None:
        self._require_open()
        if not isfinite(dt) or dt < 0:
            raise ValueError("dt must be finite and nonnegative")
        remaining = min(dt, InteractionTiming().max_animation_dt_s)
        while remaining > 1e-9:
            step = min(remaining, 1 / 60)
            self._update_free(step)
            for effect, playback in tuple(self._playing.items()):
                self._update_playback(effect, playback, step)
            remaining -= step

    def _draw_effect(self, effect: EffectId, playback: _Playback) -> None:
        duration = self._specs[effect].max_duration_s
        if duration is None:
            return
        ratio = playback.age / duration
        color = self._color(playback.command)
        if effect == EffectId.BURST:
            radius = self._radius(playback.command) * (.08 + ratio * 1.05)
            tint = tuple(round(channel * (1 - ratio) ** 2 * .86) for channel in color)
            center = tuple(round(value) for value in playback.origin)
            pygame.draw.circle(self._work, tint, center, max(1, round(radius)), 2)
            glow(self._work, center, color, 7, (1 - ratio) ** 3)
            return
        fade = min(1., (1 - ratio) / .21) * min(1., .24 + ratio * 4)
        fade *= .65 + playback.command.intensity * .35
        if effect == EffectId.DARK_MARK:
            fade *= .83 + .17 * cos(tau * ratio * 3)
        visible = len(playback.points)
        if effect == EffectId.LIGHTNING:
            visible = int(visible * min(1., .06 + ratio * 3))
        for index, point in enumerate(playback.points[:visible]):
            tint = color
            if (effect == EffectId.SHIELD and playback.command.hue is None
                    and (176 <= index < 308 or index % 19 == 0)):
                tint = (255, 194, 96)
            glow(self._work, point, tint, 1 + (index % 7 == 0), fade)

    def _draw_hud(self, surface: pygame.Surface, hud: HudState, stats: RenderStats) -> None:
        view = hud.controller
        status = "PAUSED" if view.paused else "LIVE"
        hand = "ON" if view.hand_valid else "OFF"
        text = (f"{view.mode.value}  {view.state.value}  {status}  HAND {hand}  "
                f"{hud.fps:.0f} FPS  {stats.particle_count} PTS  {hud.input_kind.value}")
        if hud.manual_trigger:
            text += "  MANUAL"
        for row, line in enumerate((text, view.message)):
            if line:
                label = self._font.render(line, True, (218, 233, 251))
                pygame.draw.rect(surface, (12, 21, 40),
                                 (12, 12 + row * 27, label.get_width() + 16, 24))
                surface.blit(label, (20, 14 + row * 27))
        if len(view.trajectory) > 1:
            pygame.draw.lines(surface, (99, 171, 255), False,
                              [self._pixel(point) for point in view.trajectory], 2)
        self._draw_spell_cursor(surface, hud)

    def _draw_spell_cursor(self, surface: pygame.Surface, hud: HudState) -> None:
        """定位与落笔反馈属于 HUD，不发射粒子、不加入轨迹或无 HUD 截图。"""
        view = hud.controller
        if (
            view.mode != Mode.SPELL or view.paused or not view.hand_valid
            or view.cursor_position is None
            or view.state not in (InteractionState.IDLE, InteractionState.RECORDING)
        ):
            return
        drawing = view.state == InteractionState.RECORDING and view.pen_down
        waiting = view.pose == Pose.PINCH or view.state == InteractionState.RECORDING
        color = (102, 240, 158) if drawing else ((255, 201, 92) if waiting else (104, 212, 255))
        x, y = (round(value) for value in self._pixel(view.cursor_position))
        pygame.draw.circle(surface, (5, 8, 21), (x, y), 11)
        pygame.draw.circle(surface, color, (x, y), 9, 2)
        pygame.draw.circle(surface, color, (x, y), 2)
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            pygame.draw.line(surface, color,
                             (x + dx * 12, y + dy * 12), (x + dx * 16, y + dy * 16), 2)

    def draw(self, hud: HudState | None = None) -> None:
        self._require_open()
        self._work.fill(BACKGROUND)
        self._trail.draw(self._work, self._style.trail_seconds, self._free_attraction)
        for effect, system in self._sparks.items():
            if effect in self._playing:
                self._draw_effect(effect, self._playing[effect])
            system.draw(self._work)
        active = set(self._playing)
        active.update(effect for effect, system in self._sparks.items() if system.particles)
        if self._trail.points:
            active.add(EffectId.FREE_LIGHT)
        count = sum(len(system.particles) for system in self._sparks.values())
        count += sum(len(playback.points) for playback in self._playing.values())
        stats = RenderStats(self._stats.frame_id + 1, count,
                            tuple(effect for effect in self._specs if effect in active))
        self._display.blit(self._work, (0, 0))
        if hud is not None:
            self._hud_painter(self._display, hud, stats)
        if self._screen is not None:
            self._screen.blit(self._display, (0, 0))
        self._last_images = self._work.copy(), self._display.copy()
        self._stats = stats

    def poll_events(self) -> list[RenderEvent]:
        self._require_open()
        events, self._events = self._events, []
        return events

    def get_effect_specs(self) -> tuple[EffectSpec, ...]:
        self._require_open()
        return tuple(self._specs.values())

    def get_stats(self) -> RenderStats:
        self._require_open()
        return self._stats

    def capture(self, path: Path, include_hud: bool = False) -> Path:
        self._require_open()
        path = path.resolve()
        if path.suffix.lower() != ".png" or self._last_images is None:
            raise ValueError("capture requires a completed frame and a .png path")
        if path.exists():
            raise FileExistsError(path)
        encoded = BytesIO()
        try:
            pygame.image.save(self._last_images[int(include_hud)], encoded, "frame.png")
        except pygame.error as error:
            raise OSError(f"PNG encoding failed: {error}") from error
        with path.open("xb") as output:
            output.write(encoded.getbuffer())
        return path

    def reset_session(self) -> None:
        self._require_open()
        self._last_id = 0
        self._events: list[RenderEvent] = []
        self._playing: dict[EffectId, _Playback] = {}
        self._random = Random(self._seed)
        self._sparks = {
            effect: ParticleSystem(self._style.max_particles, self._random)
            for effect in self._specs
        }
        self._effect_emitters = {effect: Emitter() for effect in self._targets}
        self._trail, self._emitter = Trail(), Emitter()
        self._free: EffectCommand | None = None
        self._free_attraction = 0.
        self._free_dispersing = False
        self._stats = RenderStats()
        self._last_images: tuple[pygame.Surface, pygame.Surface] | None = None

    def close(self) -> None:
        if not self._closed:
            self.reset_session()
            self._closed = True
            self._screen = None
