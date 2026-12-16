"""Bounded tolerance for pose labels, while preserving actual pen-up/loss barriers."""

from dataclasses import replace
import unittest

from common.contracts import HandState, InteractionState, Mode, Pose
from interaction.controller import InteractionController


def frame(timestamp, pose=Pose.PINCH, point=(.4, .4)):
    return HandState(timestamp, True, pose=pose, position=(.5, .5), pinch_position=point)


def recording_controller(**options):
    controller = InteractionController(**options)
    controller.mode = Mode.SPELL
    controller.update(frame(0., point=(.1, .1)))
    controller.update(frame(.2, point=(.2, .2)))
    return controller


class RecordingPoseGraceTests(unittest.TestCase):
    def test_short_other_and_fist_keep_all_received_coordinates(self):
        controller = recording_controller()
        expected = [(.2, .2)]
        for timestamp, pose, point in ((.25, Pose.OTHER, (.3, .4)),
                                        (.3, Pose.FIST, (.4, .5)),
                                        (.34, Pose.OTHER, (.5, .4))):
            controller.update(frame(timestamp, pose, point))
            expected.append(point)
            self.assertEqual(controller.state, InteractionState.RECORDING)
            self.assertTrue(controller.snapshot().pen_down)
        self.assertEqual(controller.recorder.snapshot(), tuple(expected))

    def test_alternating_labels_do_not_extend_grace_and_deadline_pauses(self):
        controller = recording_controller()
        for timestamp, pose in ((.25, Pose.OTHER), (.32, Pose.FIST)):
            controller.update(frame(timestamp, pose))
        saved = controller.recorder.snapshot()
        for timestamp, pose in ((.35, Pose.OTHER), (.4, Pose.FIST), (.5, Pose.OTHER)):
            controller.update(frame(timestamp, pose, (.9, .9)))
            self.assertEqual(controller.recorder.snapshot(), saved)
            self.assertFalse(controller.snapshot().pen_down)
            self.assertEqual(controller.state, InteractionState.RECORDING)

    def test_new_pinch_renews_the_window_and_duplicate_pinch_cannot_renew_it(self):
        controller = recording_controller()
        controller.update(frame(.25, Pose.OTHER))
        controller.update(frame(.3, Pose.PINCH))
        controller.update(frame(.44, Pose.FIST))
        self.assertTrue(controller.snapshot().pen_down)
        saved = controller.recorder.snapshot()
        self.assertEqual(controller.update(frame(.44, Pose.PINCH)), [])
        controller.update(frame(.45, Pose.OTHER))
        self.assertEqual(controller.recorder.snapshot(), saved)
        self.assertFalse(controller.snapshot().pen_down)
        controller.update(frame(.5, Pose.PINCH, (.8, .8)))
        self.assertTrue(controller.snapshot().pen_down)
        self.assertEqual(controller.recorder.snapshot(), saved + ((.8, .8),))

    def test_first_open_palm_stops_sampling_and_blocks_following_other(self):
        controller = recording_controller()
        controller.update(frame(.25, Pose.OPEN_HAND, (.9, .9)))
        self.assertFalse(controller.snapshot().pen_down)
        self.assertEqual(controller.state, InteractionState.RECORDING)
        controller.update(frame(.3, Pose.OTHER, (.8, .8)))
        self.assertEqual(controller.recorder.snapshot(), ((.2, .2),))
        controller.update(frame(.35, Pose.PINCH, (.6, .6)))
        controller.update(frame(.4, Pose.OPEN_HAND))
        controller.update(frame(.5, Pose.OPEN_HAND))
        self.assertEqual(controller.state, InteractionState.JUDGING)
        self.assertEqual(controller.pending_trajectory, ((.2, .2), (.6, .6)))
        self.assertFalse(controller.snapshot().pen_down)

    def test_invalid_unknown_and_missing_pen_do_not_use_pose_grace(self):
        interruptions = (HandState(.25, False), frame(.25, Pose.UNKNOWN),
                         replace(frame(.25), pinch_position=None),
                         replace(frame(.25, Pose.OTHER), pinch_position=None))
        for interruption in interruptions:
            with self.subTest(interruption=interruption):
                controller = recording_controller()
                controller.update(interruption)
                self.assertEqual(controller.recorder.snapshot(), ((.2, .2),))
                self.assertFalse(controller.snapshot().pen_down)
                controller.update(frame(.3, Pose.OTHER))
                self.assertEqual(controller.recorder.snapshot(), ((.2, .2),))
                controller.update(frame(.35, Pose.PINCH, (.6, .6)))
                self.assertEqual(controller.recorder.snapshot(), ((.2, .2), (.6, .6)))

    def test_tick_expires_the_green_cursor_without_adding_synthetic_points(self):
        controller = recording_controller()
        controller.update(frame(.25, Pose.OTHER))
        self.assertTrue(controller.snapshot().pen_down)
        saved = controller.recorder.snapshot()
        self.assertEqual(controller.tick(.35, []), [])
        self.assertFalse(controller.snapshot().pen_down)
        self.assertIn("暂停", controller.message)
        self.assertEqual(controller.recorder.snapshot(), saved)
        self.assertEqual(controller.state, InteractionState.RECORDING)

    def test_grace_points_obey_the_existing_point_limit(self):
        controller = recording_controller()
        controller.max_trajectory_points = 2
        controller.update(frame(.25, Pose.OTHER))
        controller.update(frame(.3, Pose.FIST))
        self.assertEqual(controller.state, InteractionState.IDLE)
        self.assertEqual(controller.recorder.snapshot(), ())
        self.assertFalse(controller.snapshot().pen_down)
        self.assertIn("点数", controller.message)

    def test_zero_disables_grace_and_invalid_settings_are_rejected(self):
        controller = recording_controller(pose_grace_s=0.)
        controller.update(frame(.25, Pose.OTHER))
        self.assertEqual(controller.recorder.snapshot(), ((.2, .2),))
        self.assertFalse(controller.snapshot().pen_down)
        for value in (-.1, float("nan"), float("inf"), True, None, "0.15"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                InteractionController(pose_grace_s=value, templates=())
