"""Recorded A samples flow through the team's C mapper and real B renderer."""
import importlib.util
from pathlib import Path
import unittest

from common.contracts import CanvasSpec, HudState, InputKind, Pose
from interaction.controller import InteractionController
from perception.recording import ReplaySource, load_recording

FIXTURE = Path(__file__).resolve().parents[1] / 'data/tracked_samples/a_synthetic.jsonl'


class PerceptionIntegrationTests(unittest.TestCase):
    def test_recorded_poses_and_loss_reach_current_controller(self):
        _, states = load_recording(FIXTURE)
        controller = InteractionController()
        poses = set()
        speeds = []
        for state in states:
            commands = controller.update(state)
            poses.add(state.pose)
            speeds.append(state.speed)
            self.assertEqual(commands[0].position, state.position)
            if not state.valid:
                self.assertEqual(commands[0].intensity, 0)
        self.assertTrue({Pose.OPEN_HAND, Pose.PINCH, Pose.UNKNOWN}.issubset(poses))
        self.assertGreater(max(speeds), 0)

    @unittest.skipUnless(importlib.util.find_spec('pygame'), 'Pygame required')
    def test_virtual_clock_replay_through_real_renderer(self):
        from rendering.pygame_renderer import PygameRenderer
        clock = [100.0]
        replay = ReplaySource(FIXTURE, clock=lambda: clock[0])
        renderer = PygameRenderer(CanvasSpec(320,180), seed=42)
        controller = InteractionController()
        peak = 0
        _, states = load_recording(FIXTURE)
        try:
            for state in states:
                clock[0] = 100 + state.timestamp
                hand = replay.read()
                self.assertIsNotNone(hand)
                renderer.apply(controller.update(hand))
                renderer.update(1/30)
                renderer.draw(HudState(controller.snapshot(), input_kind=InputKind.SYNTHETIC))
                peak = max(peak, renderer.get_stats().particle_count)
            self.assertGreater(peak, 0)
            with self.assertRaises(EOFError): replay.read()
        finally:
            replay.close()
            renderer.close()
