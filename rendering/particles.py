"""Time-based free particles, emission and additive glow sprites."""

from dataclasses import dataclass
from functools import lru_cache
from math import exp, isfinite
from random import Random

import pygame

from common.contracts import Point


RGB = tuple[int, int, int]


@dataclass(slots=True)
class Particle:
    position: pygame.Vector2
    velocity: pygame.Vector2
    color: RGB
    life: float
    remaining: float
    size: int


@dataclass(frozen=True)
class ParticleStyle:
    max_particles: int = 1700  # Free sparks per effect, separate from target points.
    emission_rate: float = 360.
    launch_speed: float = 290.  # Pixels per second at 1280 px canvas width.
    attraction_strength: float = 74.
    target_spring: float = 140.
    target_drag: float = 16.
    trail_seconds: float = .48

    def __post_init__(self) -> None:
        if type(self.max_particles) is not int or self.max_particles <= 0:
            raise ValueError("max_particles must be a positive integer")
        for name in ("emission_rate", "launch_speed", "attraction_strength",
                     "target_spring", "target_drag", "trail_seconds"):
            value = getattr(self, name)
            if not isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")


@lru_cache(maxsize=1024)
def _glow(color: RGB, radius: int, level: int) -> pygame.Surface:
    surface = pygame.Surface((radius * 6 + 1,) * 2)
    center = (radius * 3,) * 2
    for scale, opacity in ((3, .09), (2, .20), (1, .5)):
        tint = tuple(round(channel * opacity * level / 8) for channel in color)
        pygame.draw.circle(surface, tint, center, radius * scale)
    tint = tuple(round(channel * level / 8) for channel in color)
    pygame.draw.circle(surface, tint, center, max(1, radius // 2))
    return surface


def glow(surface: pygame.Surface, point: Point, color: RGB,
         radius: int, brightness: float) -> None:
    level = min(8, round(brightness * 8))
    if level > 0:
        sprite = _glow(color, radius, level)
        surface.blit(sprite, sprite.get_rect(center=point),
                     special_flags=pygame.BLEND_RGB_ADD)


class ParticleSystem:
    def __init__(self, limit: int, random: Random) -> None:
        self.limit = limit
        self.random = random
        self.particles: list[Particle] = []

    def emit(self, position: Point, count: int, color: RGB, speed: float,
             spread: float, lifetime: float, inner_spread: float = 0.) -> None:
        for _ in range(min(count, self.limit - len(self.particles))):
            heading = pygame.Vector2(1, 0).rotate(self.random.uniform(0, 360))
            duration = lifetime * self.random.uniform(.55, 1.25)
            origin = pygame.Vector2(position) + heading * self.random.uniform(inner_spread, spread)
            velocity = heading * speed * self.random.uniform(.22, 1)
            self.particles.append(Particle(origin, velocity, color, duration,
                                           duration, self.random.randint(1, 3)))

    def disperse(self, anchor: Point, speed: float, radius: float) -> None:
        """Release the existing cloud once, without teleporting or respawning it."""
        center = pygame.Vector2(anchor)
        for particle in self.particles:
            offset = particle.position-center
            if offset.length_squared() > radius*radius:
                continue
            direction = (offset.normalize() if offset.length_squared() > 1e-6 else
                         pygame.Vector2(1,0).rotate(self.random.uniform(0,360)))
            particle.velocity = direction * speed * self.random.uniform(.65,1.15)
            particle.remaining = max(particle.remaining,self.random.uniform(.7,1.1))
            particle.life = max(particle.life,particle.remaining)

    def update(self, dt: float, anchor: Point | None,
               attraction: float, radius: float, *, converge: bool = False) -> None:
        drag = exp(-2.6 * dt)
        for particle in self.particles:
            particle.remaining -= dt
            if anchor is not None and attraction > 0:
                offset = anchor - particle.position
                if offset.length_squared() < radius * radius:
                    if converge:
                        # A damped inward flow avoids spring overshoot through the anchor.
                        target = offset * min(5., attraction / 12.)
                        particle.velocity += (target - particle.velocity) * (1 - exp(-10 * dt))
                    else:
                        particle.velocity += offset * (attraction * dt)
            particle.velocity *= drag
            particle.position += particle.velocity * dt
        self.particles = [p for p in self.particles if p.remaining > 0]

    def draw(self, surface: pygame.Surface) -> None:
        for particle in self.particles:
            glow(surface, particle.position, particle.color, particle.size,
                 (particle.remaining / particle.life) ** .7)


class Emitter:
    def __init__(self) -> None:
        self.fraction = 0.
        self.previous: Point | None = None

    def emit(self, particles: ParticleSystem, position: Point, dt: float,
             rate: float, color: RGB, speed: float, spread: float,
             lifetime: float, inner_spread: float = 0.) -> None:
        previous = self.previous or position
        self.previous = position
        self.fraction += rate * dt
        count = int(self.fraction)
        self.fraction -= count
        # Spread consecutive groups along the last movement segment.
        for index in range(0, count, 4):
            fraction = min(1., (index + 2) / count)
            origin = (previous[0] + (position[0] - previous[0]) * fraction,
                      previous[1] + (position[1] - previous[1]) * fraction)
            particles.emit(origin, min(4, count - index), color, speed, spread, lifetime, inner_spread)


class Trail:
    def __init__(self) -> None:
        self.points: list[tuple[Point, float, RGB]] = []

    def update(self, dt: float, position: Point | None,
               duration: float, color: RGB) -> None:
        self.points = [(p, age + dt, c) for p, age, c in self.points
                       if age + dt < duration]
        if position is None:
            self.points.clear()
        if position is not None:
            self.points.append((position, 0., color))
            self.points = self.points[-80:]

    def draw(self, surface: pygame.Surface, duration: float, gathering: float = 0.) -> None:
        previous = None
        for position, age, color in self.points:
            fade = (1 - age / duration) ** 1.5 * (1 - .85 * gathering)
            if previous is not None:
                # Connected luminous core preserves a readable fast-motion path.
                tint = tuple(round(c * fade * .85) for c in color)
                pygame.draw.line(surface, tint, previous, position, 3)
            glow(surface, position, color, round(6 - 3*gathering), fade * .95)
            previous = position
