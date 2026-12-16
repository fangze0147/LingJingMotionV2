"""Protocol simulator: logical lifetimes only, no particles or image output."""

from dataclasses import dataclass
from math import isfinite
from pathlib import Path

from common.contracts import (
    EffectCommand, EffectId, EffectSpec, HudState, Phase, Point,
    RenderEvent, RenderEventKind, RenderStats,
)


@dataclass
class _Playback:
    event_id: int
    elapsed: float
    duration: float | None


class ConsoleRenderer:
    def __init__(self, verbose: bool = True) -> None:
        self._verbose = verbose
        self._closed = False
        # These are synthetic durations, not specifications for production art.
        self._specs = (
            EffectSpec(EffectId.FREE_LIGHT, None),
            EffectSpec(EffectId.BURST, 0.6),
        )
        self.reset_session()

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("renderer is closed")

    def _finish(self, effect_id: EffectId, kind: RenderEventKind) -> None:
        playback = self._active.pop(effect_id)
        self._events.append(RenderEvent(playback.event_id, kind))

    def apply(self, commands: list[EffectCommand]) -> None:
        self._require_open()
        specs = {spec.effect_id: spec for spec in self._specs}
        for command in commands:
            if command.phase != Phase.UPDATE:
                if command.event_id <= self._last_event_id:
                    continue
                # Failed requests consume IDs too; resends must not retry them.
                self._last_event_id = command.event_id
            if command.phase == Phase.CLEAR:
                for effect_id in tuple(self._active):
                    self._finish(effect_id, RenderEventKind.CANCELLED)
                self._free_position = None
            elif command.phase == Phase.STOP:
                if command.effect_id in self._active:
                    self._finish(command.effect_id, RenderEventKind.CANCELLED)
                if command.effect_id == EffectId.FREE_LIGHT:
                    self._free_position = None
            else:
                spec = specs.get(command.effect_id)
                error = ""
                if spec is None:
                    error = "effect is not available in this renderer"
                elif command.target_id is not None and command.target_id not in spec.target_ids:
                    error = "unknown target_id"
                if error:
                    if command.phase == Phase.START:
                        self._events.append(RenderEvent(
                            command.event_id, RenderEventKind.FAILED, error))
                        continue
                    raise ValueError(error)
                if command.phase == Phase.START:
                    if command.effect_id in self._active:
                        self._finish(command.effect_id, RenderEventKind.CANCELLED)
                    self._active[command.effect_id] = _Playback(
                        command.event_id, 0.0, spec.max_duration_s)
                # UPDATE may start only the continuous FREE_LIGHT emission.
                if command.effect_id == EffectId.FREE_LIGHT:
                    self._free_position = command.position
            if self._verbose:
                print(f"{command.phase.value} {command.effect_id.value}: "
                      f"id={command.event_id}, position={command.position}, "
                      f"intensity={command.intensity:.2f}")

    def update(self, dt: float) -> None:
        self._require_open()
        if isinstance(dt, bool) or not isinstance(dt, (int, float)) or not isfinite(dt) or dt < 0:
            raise ValueError("dt must be finite and nonnegative")
        for effect_id, playback in tuple(self._active.items()):
            playback.elapsed += dt
            if playback.duration is not None and playback.elapsed >= playback.duration:
                self._finish(effect_id, RenderEventKind.FINISHED)

    def draw(self, hud: HudState | None = None) -> None:
        self._require_open()
        active = set(self._active)
        if self._free_position is not None:
            active.add(EffectId.FREE_LIGHT)
        self._stats = RenderStats(
            frame_id=self._stats.frame_id + 1,
            particle_count=0,  # This renderer creates no actual particles.
            active_effects=tuple(sorted(active, key=lambda effect: effect.value)),
        )
        if self._verbose and hud is not None:
            print(f"HUD [{hud.input_kind.value}] mode={hud.controller.mode.value}, "
                  f"state={hud.controller.state.value}, paused={hud.controller.paused}, "
                  f"manual_trigger={hud.manual_trigger}")

    def poll_events(self) -> list[RenderEvent]:
        self._require_open()
        events, self._events = self._events, []
        return events

    def get_effect_specs(self) -> tuple[EffectSpec, ...]:
        return self._specs

    def get_stats(self) -> RenderStats:
        return self._stats

    def capture(self, path: Path, include_hud: bool = False) -> Path:
        self._require_open()
        raise NotImplementedError("ConsoleRenderer has no image surface to capture")

    def reset_session(self) -> None:
        self._require_open()
        self._last_event_id = 0
        self._active: dict[EffectId, _Playback] = {}
        self._free_position: Point | None = None
        self._events: list[RenderEvent] = []
        self._stats = RenderStats()

    def close(self) -> None:
        if not self._closed:
            self.reset_session()
            self._closed = True
