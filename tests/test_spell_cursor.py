"""SPELL positioning feedback must stay separate from the recorded stroke."""

from dataclasses import replace
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from common.contracts import (
    CanvasSpec, ControllerSnapshot, HandState, HudState, InteractionState, Mode, Pose, UserAction,
)
from interaction.controller import InteractionController

HAS_PYGAME = importlib.util.find_spec("pygame") is not None
if HAS_PYGAME:
    import pygame
    from rendering.pygame_renderer import BACKGROUND, PygameRenderer


def hand(timestamp, pose=Pose.PINCH, point=(.6, .6)):
    return HandState(timestamp, True, pose=pose, position=(.7, .6), pinch_position=point)


class SpellCursorSnapshotTests(unittest.TestCase):
    def test_cursor_uses_the_pen_point_and_hides_when_input_is_unusable(self):
        controller = InteractionController()
        controller.update(hand(0.))
        self.assertIsNone(controller.snapshot().cursor_position)
        controller.handle_action(UserAction.TOGGLE_MODE)
        controller.update(hand(.05, Pose.OTHER, None))
        self.assertEqual(controller.snapshot().cursor_position, (.7, .6))
        controller.update(hand(.1))
        controller.update(hand(.3))
        snapshot = controller.snapshot()
        self.assertEqual(snapshot.trajectory, ((.6, .6),))
        self.assertEqual(snapshot.cursor_position, (.6, .6))
        controller.update(hand(.35, point=None))
        self.assertIsNone(controller.snapshot().cursor_position)
        controller.update(hand(.4))
        controller.tick(.7, [])
        self.assertIsNone(controller.snapshot().cursor_position)
        # 已返回的快照仍描述当时的光标和笔迹。
        self.assertEqual(snapshot.cursor_position, (.6, .6))
        self.assertEqual(snapshot.trajectory, ((.6, .6),))

    def test_pause_clear_busy_states_and_new_session_hide_the_cursor(self):
        controller = InteractionController()
        controller.handle_action(UserAction.TOGGLE_MODE)
        controller.update(hand(0., Pose.OPEN_HAND))
        self.assertIsNotNone(controller.snapshot().cursor_position)
        controller.handle_action(UserAction.TOGGLE_PAUSE)
        self.assertIsNone(controller.snapshot().cursor_position)
        controller.handle_action(UserAction.TOGGLE_PAUSE)
        controller.update(hand(.1, Pose.OPEN_HAND))
        controller.handle_action(UserAction.CLEAR)
        self.assertIsNone(controller.snapshot().cursor_position)
        controller.update(hand(.2, Pose.OPEN_HAND))
        for state in (InteractionState.JUDGING, InteractionState.PLAYING, InteractionState.COOLDOWN):
            controller.state = state
            self.assertIsNone(controller.snapshot().cursor_position)
        controller.reset_session()
        self.assertIsNone(controller.snapshot().cursor_position)


@unittest.skipUnless(HAS_PYGAME, "Install requirements-rendering.txt")
class SpellCursorRenderingTests(unittest.TestCase):
    def setUp(self):
        self.renderer = PygameRenderer(CanvasSpec(320, 180))
        self.addCleanup(self.renderer.close)

    def pixel(self, point):
        return tuple(round(v * (size - 1)) for v, size in zip(point, (320, 180)))

    def test_cursor_changes_color_without_recording_the_preparation_motion(self):
        controller = InteractionController()
        controller.handle_action(UserAction.TOGGLE_MODE)
        for timestamp, pose, point, color, count in (
            (0., Pose.OTHER, (.25, .6), (104, 212, 255), 0),
            (.05, Pose.PINCH, (.4, .6), (255, 201, 92), 0),
            (.15, Pose.PINCH, (.5, .6), (255, 201, 92), 0),
            (.25, Pose.PINCH, (.6, .6), (102, 240, 158), 1),
            (.3, Pose.PINCH, (.75, .6), (102, 240, 158), 2),
            (.35, Pose.OTHER, (.8, .6), (102, 240, 158), 3),
            (.45, Pose.FIST, (.85, .6), (255, 201, 92), 3),
            (.5, Pose.PINCH, (.9, .6), (102, 240, 158), 4),
        ):
            with self.subTest(timestamp=timestamp):
                self.assertEqual(controller.update(hand(timestamp, pose, point)), [])
                snapshot = controller.snapshot()
                self.renderer.draw(HudState(snapshot))
                self.assertEqual(len(snapshot.trajectory), count)
                self.assertEqual(self.renderer._display.get_at(self.pixel(point))[:3], color)
                self.assertEqual(self.renderer.get_stats().particle_count, 0)
        self.assertEqual(controller.snapshot().trajectory, ((.6, .6), (.75, .6), (.8, .6), (.9, .6)))
        # 准备阶段经过的位置不留下线段。
        self.assertEqual(self.renderer._display.get_at(self.pixel((.4, .6)))[:3], BACKGROUND)

    def test_cursor_is_hud_only_and_cannot_appear_in_free_or_busy_frames(self):
        view = ControllerSnapshot(mode=Mode.SPELL, hand_valid=True, pose=Pose.OPEN_HAND,
                                  cursor_position=(.6, .6))
        center = self.pixel(view.cursor_position)
        self.renderer.draw(HudState(view))
        with TemporaryDirectory() as directory:
            plain, hud = (Path(directory) / name for name in ("plain.png", "hud.png"))
            self.renderer.capture(plain)
            self.renderer.capture(hud, include_hud=True)
            self.assertEqual(pygame.image.load(plain).get_at(center)[:3], BACKGROUND)
            self.assertEqual(pygame.image.load(hud).get_at(center)[:3], (104, 212, 255))
        for options in ({"mode": Mode.FREE}, {"paused": True}, {"hand_valid": False},
                        {"state": InteractionState.PLAYING}, {"cursor_position": None}):
            with self.subTest(options=options):
                self.renderer.draw(HudState(replace(view, **options)))
                self.assertEqual(self.renderer._display.get_at(center)[:3], BACKGROUND)
