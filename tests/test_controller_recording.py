import unittest
from dataclasses import replace

from common.contracts import HandState, InteractionState, InteractionTiming, Mode, Point, Pose, UserAction
from interaction.controller import InteractionController


def frame(timestamp: float, pose: Pose, point: Point = (0.4, 0.5)) -> HandState:
    return HandState(
        timestamp=timestamp, valid=True, pose=pose,
        position=(0.5, 0.5), pinch_position=point,
        pinch_ratio=0.5, openness=0.5,
    )


class ControllerRecordingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = InteractionController()
        self.controller.mode = Mode.SPELL

    def start_recording(self) -> None:
        self.controller.update(frame(0.0, Pose.PINCH, (0.1, 0.1)))
        self.assertEqual(self.controller.snapshot().state, InteractionState.IDLE)
        self.controller.update(frame(0.2, Pose.PINCH, (0.2, 0.2)))
        self.assertEqual(self.controller.snapshot().state, InteractionState.RECORDING)

    def test_records_pinch_and_brief_pose_noise_then_hands_off_one_trajectory(self) -> None:
        self.start_recording()
        self.controller.update(frame(0.2, Pose.PINCH, (0.9, 0.9)))
        self.controller.update(frame(0.25, Pose.PINCH, (0.3, 0.3)))
        self.controller.update(frame(0.30, Pose.OTHER))
        self.assertEqual(self.controller.snapshot().state, InteractionState.RECORDING)
        self.assertEqual(self.controller.snapshot().trajectory, ((0.2, 0.2), (0.3, 0.3), (0.4, 0.5)))

        self.assertEqual(self.controller.update(frame(0.40, Pose.OPEN_HAND)), [])
        self.assertEqual(self.controller.snapshot().state, InteractionState.RECORDING)
        self.assertEqual(self.controller.update(frame(0.50, Pose.OPEN_HAND)), [])
        self.assertEqual(self.controller.snapshot().state, InteractionState.JUDGING)
        pending = self.controller.pending_trajectory
        self.assertEqual(pending, ((0.2, 0.2), (0.3, 0.3), (0.4, 0.5)))
        self.assertEqual(self.controller.recorder.snapshot(), ())
        self.assertEqual(self.controller.snapshot().trajectory, pending)
        self.controller.update(frame(0.55, Pose.OTHER))
        self.controller.update(frame(0.60, Pose.PINCH))
        self.controller.update(frame(0.80, Pose.PINCH))
        self.assertIs(self.controller.pending_trajectory, pending)
        self.assertEqual(self.controller.snapshot().state, InteractionState.JUDGING)

    def test_brief_release_and_missing_frame_leave_the_same_stroke_open(self) -> None:
        self.start_recording()
        self.controller.update(frame(0.25, Pose.OTHER))
        self.controller.update(HandState(0.30, False))
        self.controller.update(frame(0.36, Pose.PINCH, (0.3, 0.3)))
        self.assertEqual(self.controller.snapshot().state, InteractionState.RECORDING)
        self.assertEqual(self.controller.snapshot().trajectory, ((0.2, 0.2), (0.4, 0.5), (0.3, 0.3)))

    def test_sustained_other_and_fist_pause_after_grace_without_finishing(self) -> None:
        self.start_recording()
        for timestamp, pose in ((.25, Pose.OTHER), (.35, Pose.OTHER), (.45, Pose.OTHER),
                                (.55, Pose.FIST), (.65, Pose.FIST)):
            self.controller.update(frame(timestamp, pose))
            self.assertEqual(self.controller.state, InteractionState.RECORDING)
            self.assertIsNone(self.controller.pending_trajectory)
            self.assertEqual(self.controller.recorder.snapshot(), ((.2, .2), (.4, .5)))
        self.controller.update(frame(.75, Pose.PINCH, (.4, .4)))
        self.controller.update(frame(.85, Pose.OPEN_HAND))
        self.controller.update(frame(.95, Pose.OPEN_HAND))
        self.assertEqual(self.controller.state, InteractionState.JUDGING)
        self.assertEqual(self.controller.pending_trajectory, ((.2, .2), (.4, .5), (.4, .4)))

    def test_missing_midpoint_does_not_confirm_a_start_or_release(self) -> None:
        for timestamp in (0., .2):
            self.controller.update(replace(frame(timestamp, Pose.PINCH), pinch_position=None))
        self.assertEqual(self.controller.state, InteractionState.IDLE)
        self.controller.update(frame(.25, Pose.PINCH, (.2, .2)))
        self.controller.update(frame(.45, Pose.PINCH, (.3, .3)))
        self.assertEqual(self.controller.state, InteractionState.RECORDING)
        for timestamp, pose in ((.5, Pose.PINCH), (.65, Pose.OTHER)):
            self.controller.update(replace(frame(timestamp, pose), pinch_position=None))
            self.assertEqual(self.controller.state, InteractionState.RECORDING)
        self.controller.update(frame(.75, Pose.PINCH, (.4, .4)))
        self.assertEqual(self.controller.recorder.snapshot(), ((.3, .3), (.4, .4)))

    def test_main_timing_tolerates_short_loss_and_requires_a_longer_open_palm(self) -> None:
        self.controller = InteractionController(InteractionTiming(
            release_confirm_s=.2, lost_cancel_s=.5,
        ))
        self.controller.mode = Mode.SPELL
        self.start_recording()
        for timestamp in (.25, .4, .55):
            self.controller.update(HandState(timestamp, False))
        self.controller.update(frame(.7, Pose.PINCH, (.4, .4)))
        self.assertEqual(self.controller.state, InteractionState.RECORDING)
        for timestamp in (.75, .85):
            self.controller.update(frame(timestamp, Pose.OPEN_HAND))
            self.assertEqual(self.controller.state, InteractionState.RECORDING)
        self.controller.update(frame(.96, Pose.OPEN_HAND))
        self.assertEqual(self.controller.state, InteractionState.JUDGING)

    def test_recovery_at_loss_deadline_cancels_before_adding_a_point(self) -> None:
        self.start_recording()
        self.controller.update(HandState(0.25, False))
        self.controller.update(HandState(0.40, False))
        self.controller.update(frame(0.55, Pose.PINCH))
        self.assert_cancelled()
        self.assertIn("不可用", self.controller.snapshot().message)
        self.controller.update(frame(0.76, Pose.PINCH))
        self.assertEqual(self.controller.snapshot().state, InteractionState.IDLE)

    def test_gap_followed_by_release_discards_incomplete_stroke(self) -> None:
        self.start_recording()
        self.controller.update(frame(0.25, Pose.PINCH))
        self.controller.update(frame(0.55, Pose.OPEN_HAND))
        self.controller.update(frame(0.65, Pose.OPEN_HAND))
        self.assert_cancelled()
        self.assertIn("输入中断", self.controller.snapshot().message)

    def test_pausing_cancels_active_recording(self) -> None:
        self.start_recording()
        self.controller.paused = True
        self.controller.update(frame(0.25, Pose.PINCH))
        self.assert_cancelled()

    def test_leaving_spell_clears_pending_trajectory(self) -> None:
        self.start_recording()
        self.controller.update(frame(0.22, Pose.PINCH, (0.3, 0.3)))
        self.controller.update(frame(0.25, Pose.OPEN_HAND))
        self.controller.update(frame(0.35, Pose.OPEN_HAND))
        self.assertEqual(self.controller.snapshot().state, InteractionState.JUDGING)
        self.controller.mode = Mode.FREE
        self.controller.update(frame(0.40, Pose.OTHER))
        self.assert_cancelled()

    def test_duration_limit_takes_precedence_over_confirmed_release(self) -> None:
        self.controller.max_recording_s = 0.25
        self.start_recording()
        self.controller.update(frame(0.35, Pose.OTHER))
        self.controller.update(frame(0.45, Pose.OPEN_HAND))
        self.assert_cancelled()
        self.assertIn("时限", self.controller.snapshot().message)

    def test_exceeding_point_limit_cancels_recording(self) -> None:
        self.controller.max_trajectory_points = 2
        self.start_recording()
        self.controller.update(frame(0.25, Pose.PINCH))
        self.assertEqual(len(self.controller.snapshot().trajectory), 2)
        self.controller.update(frame(0.30, Pose.PINCH))
        self.assert_cancelled()
        self.assertIn("点数", self.controller.snapshot().message)

    def test_preparation_movement_is_discarded_and_confirmation_sets_the_start(self) -> None:
        for timestamp, point in ((0., (.1, .1)), (.1, (.2, .3))):
            self.controller.update(frame(timestamp, Pose.PINCH, point))
            self.assertEqual(self.controller.state, InteractionState.IDLE)
            self.assertEqual(self.controller.recorder.snapshot(), ())
        self.controller.update(frame(.2, Pose.PINCH, (.3, .2)))
        self.assertEqual(self.controller.recorder.snapshot(), ((.3, .2),))
        self.assertEqual(self.controller.recorder.started_at, .2)
        self.controller.update(frame(.25, Pose.PINCH, (.5, .4)))
        expected = ((.3, .2), (.5, .4))
        self.controller.update(frame(.3, Pose.OPEN_HAND))
        self.controller.update(frame(.4, Pose.OPEN_HAND))
        self.assertEqual(self.controller.pending_trajectory, expected)

    def test_interrupted_start_requires_fresh_confirmation(self) -> None:
        for interruption in (frame(.1, Pose.OTHER), HandState(.1, False),
                             replace(frame(.1, Pose.PINCH), pinch_position=None)):
            with self.subTest(interruption=interruption):
                controller = InteractionController()
                controller.mode = Mode.SPELL
                for hand in (frame(0., Pose.PINCH, (.1, .1)), interruption,
                             frame(.15, Pose.PINCH, (.3, .3)), frame(.35, Pose.PINCH, (.4, .4))):
                    controller.update(hand)
                self.assertEqual(controller.recorder.snapshot(), ((.4, .4),))
                self.assertEqual(controller.recorder.started_at, .35)

    def test_stale_start_does_not_join_a_later_stroke(self) -> None:
        self.controller.update(frame(0., Pose.PINCH, (.1, .1)))
        self.controller.tick(.3, [])
        self.controller.update(frame(.3, Pose.PINCH, (.3, .3)))
        self.controller.update(frame(.5, Pose.PINCH, (.4, .4)))
        self.assertEqual(self.controller.recorder.snapshot(), ((.4, .4),))

    def test_long_confirmation_does_not_replay_preparation_from_input_history(self) -> None:
        self.controller = InteractionController(InteractionTiming(pinch_confirm_s=.8))
        self.controller.mode = Mode.SPELL
        points = tuple((.1 + i * .1, .2) for i in range(5))
        for i, point in enumerate(points):
            self.controller.update(frame(i * .2, Pose.PINCH, point))
        self.assertGreater(self.controller.history[0].timestamp, 0.)
        self.assertEqual(self.controller.recorder.snapshot(), (points[-1],))
        self.assertEqual(self.controller.recorder.started_at, .8)

    def test_window_actions_discard_an_unconfirmed_start(self) -> None:
        for actions in ((UserAction.CLEAR,), (UserAction.TOGGLE_MODE, UserAction.TOGGLE_MODE),
                        (UserAction.TOGGLE_PAUSE, UserAction.TOGGLE_PAUSE)):
            with self.subTest(actions=actions):
                controller = InteractionController()
                controller.handle_action(UserAction.TOGGLE_MODE)
                controller.update(frame(0., Pose.PINCH, (.1, .1)))
                for action in actions:
                    controller.handle_action(action)
                controller.update(frame(.1, Pose.PINCH, (.3, .3)))
                controller.update(frame(.3, Pose.PINCH, (.4, .4)))
                self.assertEqual(controller.recorder.snapshot(), ((.4, .4),))

    def test_preparation_frames_do_not_count_toward_the_stroke_limit(self) -> None:
        self.controller.max_trajectory_points = 2
        for timestamp in (0., .1, .2):
            self.controller.update(frame(timestamp, Pose.PINCH))
        self.assertEqual(self.controller.state, InteractionState.RECORDING)
        self.assertEqual(len(self.controller.recorder), 1)

    def assert_cancelled(self) -> None:
        snapshot = self.controller.snapshot()
        self.assertEqual(snapshot.state, InteractionState.IDLE)
        self.assertEqual(snapshot.trajectory, ())
        self.assertIsNone(self.controller.pending_trajectory)
        self.assertIsNone(self.controller.recorder.started_at)
