"""同帧 CV 手形与 SPELL 录制的联合回归，不访问真实摄像头。"""

import unittest
from dataclasses import replace
from math import cos, sin
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from common.contracts import CanvasSpec, HandState, InteractionState, Mode, Pose, UserAction
from interaction.controller import InteractionController
from main.turn_probe import TurnProbe
from perception.camera import CameraBackend
from perception.features import pen_geometry, tracking_state_from_points
from perception.processing import HandProcessor
from perception.pen_tracking import PenTracker

CANVAS = CanvasSpec()
ASPECT = CANVAS.height / CANVAS.width


def landmarks(*, x=.76, y=.74, width=.10, gap=.02, turn=0., tip_turn=None, spike=0.):
    """右下方的合成手。笔尖初始向右，正角度使笔尖向屏幕下方转。"""
    def point(u, v, angle):
        return (x + u*cos(angle) - v*sin(angle), y + (u*sin(angle) + v*cos(angle))/ASPECT)

    points = [(x, y)] * 21
    points[0] = point(0., .10, turn)
    for i, ratio in zip((5, 9, 13, 17), (-.50, 0., .25, .50)):
        points[i] = point(width*ratio, 0., turn)
    for i, dx in ((4, -gap/2), (8, gap/2)):
        points[i] = point(.10 + dx, spike, turn if tip_turn is None else tip_turn)
    return points


def world_points(gap_ratio):
    world = [(0., 0., 0.)] * 21
    world[17] = (.08, 0., 0.)
    world[8] = (0., 0., .08 * gap_ratio)
    return world


def feed(controller, timestamp, points, pose=Pose.PINCH, world=()):
    hand = tracking_state_from_points(points, timestamp)
    hand = replace(hand, pose=pose)
    geometry = controller.test_tracker.update(timestamp, pen_geometry(points, ASPECT, world))
    controller.update(hand, pen_geometry=geometry)
    return hand


def recording(**kwargs):
    controller = InteractionController(templates=(), **kwargs)
    controller.test_tracker = PenTracker()
    controller.mode = Mode.SPELL
    for t in (0., .1, .2):
        feed(controller, t, landmarks())
    return controller


class CameraGeometryTests(unittest.TestCase):
    def test_backend_delivers_same_frame_3d_distance_and_handles_missing_world(self):
        backend = CameraBackend()
        backend.detector = Mock()
        points = landmarks(width=.04)
        result = SimpleNamespace(
            hand_landmarks=[[SimpleNamespace(x=x, y=y) for x, y in points]],
            hand_world_landmarks=[[SimpleNamespace(x=x, y=y, z=z)
                                   for x, y, z in world_points(.20)]],
            gestures=[],
        )
        backend.detector.recognize_for_video.return_value = result
        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        with patch.object(backend, "_capture_frame", side_effect=[(frame, 0.), (frame, .03)]):
            sample = backend.next_sample()
            self.assertAlmostEqual(sample.state.pinch_ratio, .5)
            self.assertAlmostEqual(sample.pen_geometry.gap, .25)
            self.assertAlmostEqual(sample.pen_geometry.world_gap, .20)
            result.hand_world_landmarks = []
            self.assertIsNone(backend.next_sample().pen_geometry.world_gap)

    def test_bad_3d_falls_back_to_image_and_missing_hand_has_no_geometry(self):
        for world in ([], [(0., 0., 0.)]*21, world_points(float("nan"))):
            self.assertIsNone(pen_geometry(landmarks(), ASPECT, world).world_gap)
        self.assertIsNone(pen_geometry((), ASPECT))

    def test_spike_cannot_contaminate_smoothing_on_later_frames(self):
        for spike in (landmarks(spike=.11), landmarks(x=.905)):
            backend = CameraBackend()
            backend.detector = Mock()
            c = InteractionController(templates=())
            c.mode = Mode.SPELL
            frame = np.zeros((360, 640, 3), dtype=np.uint8)
            for i in range(12):
                points = spike if i == 8 else landmarks()
                backend.detector.recognize_for_video.return_value = SimpleNamespace(
                    hand_landmarks=[[SimpleNamespace(x=x, y=y) for x, y in points]], gestures=[])
                with patch.object(backend, "_capture_frame", return_value=(frame, i/30)):
                    sample = backend.next_sample()
                c.update(sample.state, pen_geometry=sample.pen_geometry)
                self.assertEqual(sample.pen_geometry.blocked, i == 8)
            self.assertEqual(len(c.recorder), 5)
            self.assertEqual(len(set(c.recorder.snapshot())), 1)

    def test_palm_foreshortening_with_real_pose_processor_has_bounded_grace(self):
        processor = HandProcessor(CANVAS)
        guarded = InteractionController(templates=())
        baseline = InteractionController(templates=())
        guarded.mode = baseline.mode = Mode.SPELL
        for i in range(17):
            points = landmarks(x=.7 + i*.004, width=.10 if i <= 6 else .04)
            hand = processor.process(tracking_state_from_points(points, i/30))
            guarded.update(hand, pen_geometry=pen_geometry(points, ASPECT, world_points(.2)))
            baseline.update(hand)
        self.assertEqual(hand.pose, Pose.OTHER)
        self.assertTrue(guarded.snapshot().pen_down)
        self.assertFalse(baseline.snapshot().pen_down)
        self.assertEqual(len(guarded.recorder) - len(baseline.recorder), 6)
        guarded.tick(.55, [])
        self.assertFalse(guarded.snapshot().pen_down)


class TurnProbeTests(unittest.TestCase):
    def test_observed_turn_is_counted_separately_from_earlier_palm_rotation(self):
        probe = TurnProbe()
        for cue, down in ((True, True), (True, False), (False, False)):
            probe.interrupt()
            for i in range(7):
                angle = .16 * min(i, 3) / 3 if cue else 0.
                # 先水平移动。用掌心平移抵消笔尖从旋转获得的向下分量。
                x = .65 + .01 * (min(i, 3) if down else i)
                y = .58 - .1 * sin(angle) / ASPECT
                if down:
                    y += .02 * max(0, i-3)
                points = landmarks(x=x, y=y, turn=angle)
                probe.observe(i/30, pen_geometry(points, ASPECT))
        self.assertEqual(probe.strokes, 3)
        self.assertIn("有下转信号  1/2", probe.report())
        self.assertIn("无下转信号  0/1", probe.report())

    def test_never_links_two_strokes_or_across_missing_frames(self):
        probe = TurnProbe()
        for i in range(10):
            if i == 3:
                probe.interrupt()
            points = landmarks(x=.7 + i*.01)
            probe.observe(i/30, None if i == 6 else pen_geometry(points, ASPECT))
        self.assertEqual(probe.strokes, 0)
        self.assertEqual(probe.report().count("暂无样本"), 2)

    def test_one_drawing_interrupted_by_a_spike_is_still_one_stroke(self):
        probe = TurnProbe()
        for i in range(14):
            if i == 7:
                probe.pause()
            probe.observe(i/30, pen_geometry(landmarks(x=.65 + .01*i), ASPECT))
        self.assertEqual(probe.strokes, 1)
        self.assertIn("无下转信号  0/2", probe.report())


class SpellMotionTests(unittest.TestCase):
    def test_identical_downward_tip_motion_with_and_without_palm_rotation(self):
        good, spike = recording(), recording()
        self.assertEqual(good.state, InteractionState.RECORDING)
        original = spike.snapshot().cursor_position
        turned = feed(good, .233, landmarks(turn=.48))
        jumped = feed(spike, .233, landmarks(tip_turn=.48))
        self.assertEqual(turned.pinch_position, jumped.pinch_position)
        self.assertGreater(turned.pinch_position[1], original[1])
        self.assertEqual(good.recorder.snapshot(), (original, turned.pinch_position))
        self.assertEqual(spike.recorder.snapshot(), (original,))
        self.assertEqual(spike.snapshot().cursor_position, original)
        self.assertFalse(spike.snapshot().pen_down)
        self.assertEqual(spike.last_hand, jumped)
        recovered = feed(spike, .266, landmarks(x=.77))
        self.assertEqual(spike.recorder.snapshot(), (original, recovered.pinch_position))

    def test_rotating_palm_alone_never_generates_a_new_position(self):
        c = recording()
        original = c.snapshot().cursor_position
        feed(c, .233, landmarks(turn=.48, tip_turn=0.))
        self.assertEqual(set(c.recorder.snapshot()), {original})
        self.assertEqual(c.snapshot().cursor_position, original)

    def test_whole_hand_can_turn_sharply_without_waiting(self):
        c = recording()
        for i, (x, y) in enumerate(((.82, .74), (.82, .85), (.76, .85)), 1):
            state = feed(c, .2 + i/30, landmarks(x=x, y=y))
            self.assertEqual(c.recorder.snapshot()[-1], state.pinch_position)
            self.assertTrue(c.snapshot().pen_down)
        self.assertEqual(len(c.recorder), 4)

    def test_second_consistent_frame_can_confirm_new_location(self):
        c = recording()
        feed(c, .233, landmarks(spike=.06))
        moved = feed(c, .266, landmarks(spike=.06))
        self.assertEqual(len(c.recorder), 2)
        self.assertEqual(c.recorder.snapshot()[-1], moved.pinch_position)

    def test_only_nearby_other_can_get_extra_time(self):
        for pose, world, grace, expected in (
            (Pose.OTHER, world_points(.20), .15, True),
            (Pose.OTHER, (), .15, True),
            (Pose.OTHER, world_points(.65), .15, False),
            (Pose.FIST, world_points(.20), .15, False),
            (Pose.OTHER, world_points(.20), 0., False),
        ):
            with self.subTest(pose=pose, grace=grace, expected=expected):
                c = recording(pose_grace_s=grace)
                for t in (.26, .32, .38):
                    feed(c, t, landmarks(width=.04), pose, world)
                self.assertEqual(c.snapshot().pen_down, expected)

    def test_border_outlier_cannot_start_or_add_and_persistent_loss_cancels(self):
        c = recording()
        outside = landmarks(x=.905)
        feed(c, .233, outside)
        self.assertEqual(len(c.recorder), 1)
        self.assertFalse(c.snapshot().pen_down)
        for t in (.33, .43, .54):
            feed(c, t, outside)
        self.assertEqual(c.state, InteractionState.IDLE)
        self.assertEqual(len(c.recorder), 0)
        for t in (.6, .7, .8, .9):
            feed(c, t, outside)
        self.assertEqual(c.state, InteractionState.IDLE)

    def test_open_hand_and_loss_do_not_continue_with_close_tips(self):
        for initial in (Pose.UNKNOWN, Pose.OPEN_HAND):
            c = recording()
            feed(c, .23, landmarks(), initial)
            feed(c, .26, landmarks(width=.04), Pose.OTHER)
            self.assertFalse(c.snapshot().pen_down)
            self.assertEqual(len(c.recorder), 1)
        c = recording()
        c.update(HandState(.23, False))
        feed(c, .26, landmarks(width=.04), Pose.OTHER)
        self.assertFalse(c.snapshot().pen_down)
        c.handle_action(UserAction.CLEAR)
        self.assertFalse(c.pen_guard.assisted)
        self.assertIsNone(c.pen_guard.held_cursor)
