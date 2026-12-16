"""Integration checks for the real renderer. Install requirements-rendering.txt."""

import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from common.contracts import (
    CanvasSpec, ControllerSnapshot, EffectCommand, EffectId, HandState, HudState,
    InputKind, Phase, Pose, RenderEventKind,
)

HAS_PYGAME = importlib.util.find_spec("pygame") is not None
if HAS_PYGAME:
    import pygame
    from rendering.pygame_renderer import BACKGROUND, PygameRenderer


def command(effect, phase, event_id=None, **options):
    position = (.5, .5) if phase == Phase.START else options.pop("position", None)
    return EffectCommand(effect, phase, position=position, event_id=event_id, **options)


@unittest.skipUnless(HAS_PYGAME, "Install requirements-rendering.txt")
class PygameRendererTests(unittest.TestCase):
    def setUp(self):
        self.renderer = PygameRenderer(CanvasSpec(320, 180), seed=4)
        self.addCleanup(self.renderer.close)

    def advance(self, frames):
        for _ in range(frames):
            self.renderer.update(.1)

    def test_horizontal_hand_color_reaches_trail_gather_and_release(self):
        from dataclasses import replace
        from interaction.controller import InteractionController

        # 检查实际发射的粒子颜色，同时覆盖 HSV 的 0/1 环绕。
        for x, dominant in ((0., 0), (1 / 3, 1), (2 / 3, 2), (1., 0)):
            with self.subTest(x=x):
                renderer = PygameRenderer(CanvasSpec(320, 180), seed=4)
                try:
                    controller = InteractionController(effect_specs=renderer.get_effect_specs())
                    hand = HandState(
                        0., True, position=(x, .5), palm_position=(.5, .5),
                        velocity=(.25, 0.), speed=.25, pose=Pose.PINCH,
                        gesture='Closed_Fist', gesture_score=.95,
                    )
                    for index in range(7):
                        command, = controller.update(replace(hand, timestamp=index * .05))
                        renderer.apply([command])
                        renderer.update(.05)
                    self.assertEqual(command.attraction, 1.)
                    self.assertAlmostEqual(command.intensity, .15625)
                    self.assertLess(abs(command.position[0] - .5), abs(x - .5))

                    for timestamp in (.35, .4, .46):
                        command, = controller.update(replace(
                            hand, timestamp=timestamp, pose=Pose.OTHER, gesture='Open_Palm'))
                        renderer.apply([command])
                        renderer.update(.05)
                    self.assertGreater(command.dispersion, 0.)
                    self.assertEqual(command.hue, x)

                    particles = renderer._sparks[EffectId.FREE_LIGHT].particles
                    self.assertTrue(particles)
                    for particle in particles:
                        for channel in range(3):
                            if channel != dominant:
                                self.assertGreater(particle.color[dominant], particle.color[channel])
                finally:
                    renderer.close()

    def test_normal_trail_is_narrow_and_speed_changes_emission(self):
        results = []
        for intensity in (0., 1.):
            renderer = PygameRenderer(CanvasSpec(1280, 720), seed=4)
            try:
                renderer.apply([command(EffectId.FREE_LIGHT, Phase.UPDATE,
                                        position=(.5, .5), intensity=intensity,
                                        attraction=0)])
                renderer.update(1 / 60)
                particles = renderer._sparks[EffectId.FREE_LIGHT].particles
                anchor = pygame.Vector2(639.5, 359.5)
                self.assertLess(max((p.position-anchor).length() for p in particles), 9)
                results.append((len(particles), sum(p.velocity.length() for p in particles)/len(particles)))
            finally:
                renderer.close()
        self.assertGreater(results[1][0], results[0][0] * 3)
        self.assertGreater(results[1][1], results[0][1])

    def test_moving_trail_stays_narrow_with_partial_attraction(self):
        from dataclasses import replace
        from interaction.controller import InteractionController
        from common.contracts import HandState
        for ratio in (.3, .5, .8, 1.2):
            with self.subTest(gather_ratio=ratio):
                renderer = PygameRenderer(CanvasSpec(1280, 720), seed=4)
                try:
                    controller = InteractionController()
                    for frame in range(120):
                        hand = HandState(frame/60, True, position=(.15 + .7*frame/119, .5),
                                         pinch_position=(.5,.5), velocity=(1.,0.), speed=1.,
                                         pinch_ratio=.1, openness=.2, gather_ratio=ratio)
                        renderer.apply(controller.update(hand))
                        renderer.update(1/60)
                    particles = renderer._sparks[EffectId.FREE_LIGHT].particles
                    self.assertGreater(len(particles), 100)
                    self.assertLess(max(abs(p.position.y-359.5) for p in particles), 15)
                finally:
                    renderer.close()

    def test_full_pinch_keeps_surrounding_inward_flow(self):
        renderer = PygameRenderer(CanvasSpec(1280, 720), seed=4)
        self.addCleanup(renderer.close)
        renderer.apply([command(EffectId.FREE_LIGHT, Phase.UPDATE,
                                position=(.5, .5), intensity=0, attraction=1)])
        for _ in range(120):
            renderer.update(1 / 60)
        anchor = pygame.Vector2(639.5, 359.5)
        outer = [p for p in renderer._sparks[EffectId.FREE_LIGHT].particles
                 if (p.position-anchor).length() > 70]
        self.assertGreater(len(outer), 5)
        self.assertTrue(all(p.velocity.dot(anchor-p.position) > 0 for p in outer))

    def test_pinch_pulls_existing_particles_in_without_teleporting(self):
        from rendering.particles import Particle
        renderer = self.renderer
        anchor = pygame.Vector2(159.5, 89.5)
        tracked = Particle(anchor + (25, 0), pygame.Vector2(), (90, 179, 255), 3., 3., 2)
        renderer._sparks[EffectId.FREE_LIGHT].particles.append(tracked)
        renderer.apply([command(EffectId.FREE_LIGHT, Phase.UPDATE,
                                position=(.5, .5), intensity=0, attraction=1)])
        renderer.update(1 / 60)
        self.assertGreater((tracked.position-anchor).length(), 24)
        for _ in range(30):
            renderer.update(1 / 60)
        self.assertLess((tracked.position-anchor).length(), 15)
        self.assertGreater((tracked.position-anchor).length(), 1)

    def test_release_moves_existing_particles_outward_without_repeated_impulses(self):
        from rendering.particles import Particle
        r=self.renderer
        center=pygame.Vector2(159.5,89.5)
        particle=Particle(center+(8,0),pygame.Vector2(-15,0),(90,179,255),2.,2.,2)
        system=r._sparks[EffectId.FREE_LIGHT]
        system.particles.append(particle)
        release=command(EffectId.FREE_LIGHT,Phase.UPDATE,position=(.5,.5),dispersion=1)
        with patch.object(system,'disperse',wraps=system.disperse) as scatter:
            r.apply([release]); r.update(1/60)
            first=(particle.position-center).length()
            for _ in range(10):
                r.apply([release]); r.update(1/60)
            self.assertEqual(scatter.call_count,1)
            self.assertGreater((particle.position-center).length(),first)
            self.assertIn(particle,system.particles)
            self.assertGreater(particle.velocity.dot(particle.position-center),0)

    def test_hud_draws_when_system_font_scan_fails(self):
        with patch.object(pygame.font, "SysFont", side_effect=TypeError):
            renderer = PygameRenderer(CanvasSpec(320, 180))
        self.addCleanup(renderer.close)
        renderer.draw(HudState(ControllerSnapshot(message="Fallback font")))
        self.assertEqual(renderer.get_stats().frame_id, 1)

    def test_catalog_shapes_play_and_emit_one_finish_each(self):
        specs = self.renderer.get_effect_specs()
        self.assertEqual({spec.effect_id for spec in specs}, set(EffectId))
        for number, spec in enumerate(specs, 1):
            if spec.max_duration_s is None:
                continue
            effect = spec.effect_id
            with self.subTest(effect=effect):
                start = command(effect, Phase.START, number, intensity=.8)
                self.renderer.apply([start, start])
                self.renderer.update(.1)
                self.renderer.draw()
                self.assertGreater(self.renderer.get_stats().particle_count, 0)
                self.assertEqual(self.renderer.get_stats().active_effects, (effect,))
                self.advance(round(spec.max_duration_s * 10) + 1)
                self.assertEqual([(event.source_event_id, event.kind)
                                  for event in self.renderer.poll_events()],
                                 [(number, RenderEventKind.FINISHED)])
                self.renderer.apply([start])
                self.renderer.draw()
                self.assertEqual(self.renderer.get_stats().particle_count, 0)
                self.assertEqual(self.renderer.poll_events(), [])

    def test_invalid_target_preserves_playback_and_clear_cancels_start_ids(self):
        shield = EffectId.SHIELD
        burst = EffectId.BURST
        self.renderer.apply([command(shield, Phase.START, 2),
                             command(shield, Phase.START, 3, target_id="missing"),
                             command(shield, Phase.START, 3),
                             command(burst, Phase.START, 4)])
        with self.assertRaises(ValueError):
            self.renderer.apply([command(shield, Phase.UPDATE, target_id="missing")])
        self.renderer.update(.1)
        self.renderer.draw()
        self.assertIn(shield, self.renderer.get_stats().active_effects)
        self.renderer.apply([command(shield, Phase.START, 5),
                             command(burst, Phase.STOP, 6),
                             command(burst, Phase.CLEAR, 7)])
        self.assertEqual([(event.source_event_id, event.kind)
                          for event in self.renderer.poll_events()],
                         [(3, RenderEventKind.FAILED), (2, RenderEventKind.CANCELLED),
                          (4, RenderEventKind.CANCELLED), (5, RenderEventKind.CANCELLED)])
        self.assertTrue(self.renderer.get_stats().active_effects)
        self.renderer.draw()
        self.assertEqual(self.renderer.get_stats().active_effects, ())
        self.renderer.reset_session()
        self.assertEqual(self.renderer.get_stats().frame_id, 0)
        self.renderer.apply([command(burst, Phase.START, 1)])
        self.advance(10)
        self.assertEqual(self.renderer.poll_events()[0].source_event_id, 1)

    def test_free_update_none_keeps_particles_until_they_expire(self):
        free = EffectId.FREE_LIGHT
        self.renderer.apply([command(free, Phase.UPDATE, position=(.45, .5),
                                     intensity=.8, attraction=.5, hue=.75)])
        self.advance(3)
        self.renderer.draw()
        count = self.renderer.get_stats().particle_count
        self.assertGreater(count, 0)
        self.renderer.apply([command(free, Phase.UPDATE)])
        self.renderer.update(0)
        self.renderer.draw()
        self.assertEqual(self.renderer.get_stats().particle_count, count)
        self.advance(20)
        self.renderer.draw()
        self.assertEqual(self.renderer.get_stats().particle_count, 0)
        self.assertEqual(self.renderer.get_stats().active_effects, ())

    def test_capture_uses_last_completed_frame_and_excludes_hud_by_default(self):
        renderer = PygameRenderer(CanvasSpec(320, 180),
                                  hud_painter=lambda surface, _hud, _stats:
                                  surface.set_at((0, 0), (255, 0, 0)))
        self.addCleanup(renderer.close)
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "art.png"
            with self.assertRaises(ValueError):
                renderer.capture(path)
            renderer.draw(HudState(ControllerSnapshot(), input_kind=InputKind.SYNTHETIC))
            renderer.apply([command(EffectId.BURST, Phase.START, 1)])
            renderer.update(.1)
            renderer.capture(path)
            renderer.capture(path.with_name("hud.png"), include_hud=True)
            self.assertEqual(pygame.image.load(path).get_at((0, 0))[:3], BACKGROUND)
            self.assertEqual(pygame.image.load(path.with_name("hud.png")).get_at((0, 0))[:3],
                             (255, 0, 0))
            with self.assertRaises(FileExistsError):
                renderer.capture(path)
