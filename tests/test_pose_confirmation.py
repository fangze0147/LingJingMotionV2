import unittest

from common.contracts import HandState, InteractionTiming, Mode, Phase, Pose
from interaction.controller import InteractionController
from interaction.pose_confirmation import StablePose, StablePoseDebouncer


def frame(timestamp: float, pose: Pose) -> HandState:
    return HandState(
        timestamp=timestamp, valid=True, pose=pose,
        position=(0.4, 0.5), pinch_position=(0.42, 0.45),
        pinch_ratio=0.5, openness=0.5,
    )


class StablePoseDebouncerTests(unittest.TestCase):
    def test_default_threshold_applies_to_pinch_and_open_hand(self):
        for pose in (StablePose.PINCHED, StablePose.OPEN_HAND):
            with self.subTest(pose=pose):
                debouncer = StablePoseDebouncer()
                self.assertIsNone(debouncer.update(pose, 1.0))
                self.assertIsNone(debouncer.update(pose, 1.19))
                self.assertEqual(debouncer.update(pose, 1.2), pose)
                self.assertIsNone(debouncer.update(pose, 1.25))
                self.assertEqual(debouncer.stable_since, 1.2)
                self.assertIsNone(debouncer.candidate_pose)
                self.assertIsNone(debouncer.candidate_since)

    def test_candidate_returning_to_stable_state_clears_the_timer(self):
        debouncer = StablePoseDebouncer()
        debouncer.reset(StablePose.RELEASED)
        self.assertIsNone(debouncer.update(StablePose.PINCHED, 0.0))
        self.assertIsNone(debouncer.update(StablePose.RELEASED, 0.1))
        self.assertIsNone(debouncer.update(StablePose.PINCHED, 0.2))
        self.assertEqual(debouncer.stable_pose, StablePose.RELEASED)
        self.assertEqual(debouncer.update(StablePose.PINCHED, 0.4), StablePose.PINCHED)

    def test_gap_at_stale_threshold_restarts_confirmation(self):
        debouncer = StablePoseDebouncer()
        debouncer.update(StablePose.OPEN_HAND, 1.0)
        self.assertIsNone(debouncer.update(StablePose.OPEN_HAND, 1.3))
        self.assertEqual(debouncer.update(StablePose.OPEN_HAND, 1.5), StablePose.OPEN_HAND)

    def test_duplicate_and_older_samples_cannot_interrupt_the_candidate(self):
        debouncer = StablePoseDebouncer()
        debouncer.update(StablePose.PINCHED, 1.0)
        self.assertIsNone(debouncer.update(StablePose.OTHER, 1.0))
        self.assertIsNone(debouncer.update(None, 0.9))
        self.assertEqual(debouncer.update(StablePose.PINCHED, 1.2), StablePose.PINCHED)


class ControllerPoseTests(unittest.TestCase):
    def test_confirmation_preserves_free_updates_and_raw_pose(self):
        controller = InteractionController()
        command, = controller.update(frame(0.0, Pose.OPEN_HAND))
        self.assertEqual(command.phase, Phase.UPDATE)
        self.assertEqual(controller.snapshot().pose, Pose.OPEN_HAND)
        self.assertIsNone(controller.pose_transition)

        command, = controller.update(frame(0.2, Pose.OPEN_HAND))
        self.assertEqual(command.phase, Phase.UPDATE)
        self.assertEqual(controller.pose_transition, StablePose.OPEN_HAND)
        self.assertEqual(controller.update(frame(0.2, Pose.OPEN_HAND)), [])
        self.assertIsNone(controller.pose_transition)

        command, = controller.update(frame(0.27, Pose.OTHER))
        self.assertEqual(command.position, (0.4, 0.5))
        self.assertIsNone(controller.pose_transition)
        self.assertEqual(controller.pose_debouncer.stable_pose, StablePose.OPEN_HAND)

    def test_spell_requires_open_hand_instead_of_other_or_fist_for_release(self):
        controller = InteractionController()
        controller.mode = Mode.SPELL
        self.assertEqual(controller.update(frame(0.8, Pose.PINCH)), [])
        self.assertEqual(controller.pose_debouncer.stable_pose, StablePose.RELEASED)
        controller.update(frame(1.0, Pose.PINCH))
        self.assertEqual(controller.pose_transition, StablePose.PINCHED)

        controller.update(frame(1.1, Pose.OTHER))
        controller.update(frame(1.19, Pose.FIST))
        self.assertIsNone(controller.pose_transition)
        controller.update(frame(1.2, Pose.OPEN_HAND))
        self.assertIsNone(controller.pose_transition)
        controller.update(frame(1.3, Pose.OPEN_HAND))
        self.assertEqual(controller.pose_transition, StablePose.RELEASED)
        self.assertEqual(controller.snapshot().pose, Pose.OPEN_HAND)
        controller.update(frame(1.35, Pose.OPEN_HAND))
        self.assertIsNone(controller.pose_transition)

    def test_missing_hand_does_not_count_toward_spell_release(self):
        for interruption in (frame(0.4, Pose.UNKNOWN), HandState(0.4, False)):
            with self.subTest(interruption=interruption):
                controller = InteractionController()
                controller.mode = Mode.SPELL
                controller.update(frame(0.0, Pose.PINCH))
                controller.update(frame(0.2, Pose.PINCH))
                controller.update(frame(0.35, Pose.OPEN_HAND))
                controller.update(interruption)
                controller.update(frame(0.45, Pose.OPEN_HAND))
                self.assertIsNone(controller.pose_transition)
                self.assertEqual(controller.pose_debouncer.stable_pose, StablePose.PINCHED)
                controller.update(frame(0.55, Pose.OPEN_HAND))
                self.assertEqual(controller.pose_transition, StablePose.RELEASED)

    def test_mode_switch_restarts_timing_and_uses_shared_config(self):
        timing = InteractionTiming(pinch_confirm_s=0.125)
        controller = InteractionController(timing)
        controller.update(frame(0.0, Pose.OPEN_HAND))
        controller.update(frame(0.125, Pose.OPEN_HAND))
        self.assertEqual(controller.pose_transition, StablePose.OPEN_HAND)
        controller.update(frame(0.25, Pose.PINCH))
        controller.mode = Mode.SPELL
        controller.update(frame(0.375, Pose.PINCH))
        self.assertIsNone(controller.pose_transition)
        controller.update(frame(0.5, Pose.PINCH))
        self.assertEqual(controller.pose_transition, StablePose.PINCHED)

    def test_pause_and_new_session_clear_confirmation(self):
        controller = InteractionController()
        controller.update(frame(0.0, Pose.PINCH))
        controller.paused = True
        self.assertEqual(controller.update(frame(0.15, Pose.PINCH)), [])
        controller.paused = False
        controller.update(frame(0.24, Pose.PINCH))
        self.assertIsNone(controller.pose_transition)
        controller.update(frame(0.45, Pose.PINCH))
        self.assertEqual(controller.pose_transition, StablePose.PINCHED)

        controller.reset_session()
        controller.update(frame(0.0, Pose.PINCH))
        self.assertIsNone(controller.pose_transition)
        self.assertIsNone(controller.pose_debouncer.stable_pose)
