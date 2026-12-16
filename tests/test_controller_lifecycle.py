import unittest
from dataclasses import replace

from common.contracts import (
    EffectId, EffectSpec, HandState, InteractionState, InteractionTiming, Mode,
    Phase, Pose, RenderEvent, RenderEventKind, UserAction,
)
from interaction.controller import InteractionController
from rendering.console_renderer import ConsoleRenderer


def frame(timestamp: float, pose: Pose = Pose.OTHER) -> HandState:
    return HandState(
        timestamp=timestamp, valid=True, pose=pose, position=(0.4, 0.5),
        pinch_position=(0.42, 0.45), pinch_ratio=0.5, openness=0.5,
    )


class ControllerLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.renderer = ConsoleRenderer(verbose=False)
        self.addCleanup(self.renderer.close)
        self.controller = InteractionController(effect_specs=self.renderer.get_effect_specs())
        self.now = 0.0

    def step(self, now: float, hand: HandState | None = None) -> list:
        self.now = now
        events = self.renderer.poll_events()
        commands = [] if hand is None else self.controller.update(hand)
        commands += self.controller.tick(now, events)
        self.renderer.apply(commands)
        return commands

    def begin_burst(self) -> int:
        self.step(0.0, frame(0.0, Pose.OPEN_HAND))
        commands = self.step(0.2, frame(0.2, Pose.OPEN_HAND))
        starts = [command for command in commands if command.phase == Phase.START]
        self.assertEqual(len(starts), 1)
        self.assertEqual(starts[0].effect_id, EffectId.BURST)
        return starts[0].event_id

    def begin_recording(self) -> None:
        self.renderer.apply(self.controller.handle_action(UserAction.TOGGLE_MODE))
        self.step(0.0, frame(0.0, Pose.PINCH))
        self.step(0.2, frame(0.2, Pose.PINCH))
        self.assertEqual(self.controller.snapshot().state, InteractionState.RECORDING)

    def test_stale_input_stops_emission_once_and_clears_history_without_new_frames(self) -> None:
        self.step(0.0, frame(0.0))
        stopped = self.step(0.3)
        self.assertEqual(len(stopped), 1)
        self.assertIsNone(stopped[0].position)
        self.assertFalse(self.controller.snapshot().hand_valid)
        self.assertEqual(self.step(0.6), [])
        self.assertEqual(list(self.controller.history), [])
        self.step(0.7, frame(0.7))
        self.assertTrue(self.controller.snapshot().hand_valid)

    def test_recording_cancels_on_timeout_without_a_new_hand_frame(self) -> None:
        self.begin_recording()
        self.step(0.5)
        self.assertEqual(self.controller.snapshot().state, InteractionState.IDLE)
        self.assertEqual(self.controller.recorder.snapshot(), ())
        self.assertIsNone(self.controller.pending_trajectory)
        self.assertIn("输入中断", self.controller.snapshot().message)

    def test_loss_timeout_can_fire_before_the_stale_input_deadline(self) -> None:
        controller = InteractionController(InteractionTiming(lost_cancel_s=0.1))
        controller.handle_action(UserAction.TOGGLE_MODE)
        controller.update(frame(0.0, Pose.PINCH))
        controller.tick(0.0, [])
        controller.update(frame(0.2, Pose.PINCH))
        controller.tick(0.2, [])
        controller.update(HandState(0.25, False))
        controller.tick(0.35, [])
        self.assertEqual(controller.snapshot().state, InteractionState.IDLE)
        self.assertIn("不可用", controller.snapshot().message)

    def test_clear_immediately_cancels_recording_and_preserves_mode(self) -> None:
        self.begin_recording()
        self.controller.handle_action(UserAction.TOGGLE_PAUSE)
        commands = self.controller.handle_action(UserAction.CLEAR)
        self.assertEqual(commands[0].phase, Phase.CLEAR)
        self.assertGreater(commands[0].event_id, 1)
        snapshot = self.controller.snapshot()
        self.assertEqual((snapshot.mode, snapshot.paused), (Mode.SPELL, True))
        self.assertEqual(snapshot.state, InteractionState.IDLE)
        self.assertEqual(snapshot.trajectory, ())

    def test_pause_resume_requires_fresh_pose_confirmation(self) -> None:
        self.begin_recording()
        self.controller.handle_action(UserAction.TOGGLE_PAUSE)
        self.assertEqual(self.controller.snapshot().state, InteractionState.IDLE)
        self.controller.handle_action(UserAction.TOGGLE_PAUSE)
        self.step(0.3, frame(0.3, Pose.PINCH))
        self.assertEqual(self.controller.snapshot().state, InteractionState.IDLE)
        self.step(0.5, frame(0.5, Pose.PINCH))
        self.assertEqual(self.controller.snapshot().state, InteractionState.RECORDING)

    def test_mode_change_immediately_discards_pending_stroke(self) -> None:
        self.begin_recording()
        self.step(0.22, replace(frame(0.22, Pose.PINCH), pinch_position=(0.6, 0.6)))
        self.step(0.25, frame(0.25, Pose.OPEN_HAND))
        # 在下一次 tick 消费轨迹之前切换模式，验证待识别数据能被取消。
        self.controller.update(frame(0.35, Pose.OPEN_HAND))
        self.assertIsNotNone(self.controller.pending_trajectory)
        commands = self.controller.handle_action(UserAction.TOGGLE_MODE)
        self.assertEqual(commands[0].phase, Phase.CLEAR)
        self.assertEqual(self.controller.snapshot().mode, Mode.FREE)
        self.assertEqual(self.controller.snapshot().state, InteractionState.IDLE)
        self.assertIsNone(self.controller.pending_trajectory)

    def test_finished_enters_cooldown_and_held_open_hand_does_not_repeat(self) -> None:
        first = self.begin_burst()
        self.renderer.update(0.7)
        self.step(0.3, frame(0.3, Pose.OPEN_HAND))
        self.assertEqual(self.controller.snapshot().state, InteractionState.COOLDOWN)
        for index in range(4, 15):
            now = index / 10
            commands = self.step(now, frame(now, Pose.OPEN_HAND))
            self.assertFalse(any(command.phase == Phase.START for command in commands))
        self.assertEqual(self.controller.snapshot().state, InteractionState.IDLE)
        for now, pose in ((1.5, Pose.OTHER), (1.7, Pose.OTHER),
                          (1.8, Pose.OPEN_HAND), (2.0, Pose.OPEN_HAND)):
            commands = self.step(now, frame(now, pose))
        starts = [command for command in commands if command.phase == Phase.START]
        self.assertEqual(len(starts), 1)
        self.assertGreater(starts[0].event_id, first)

    def test_missing_feedback_stops_effect_and_late_finish_does_not_change_idle(self) -> None:
        first = self.begin_burst()
        self.step(1.0)
        commands = self.step(1.31)
        stops = [command for command in commands if command.phase == Phase.STOP]
        self.assertEqual(len(stops), 1)
        self.assertEqual(stops[0].effect_id, EffectId.BURST)
        self.assertGreater(stops[0].event_id, first)
        self.assertEqual(self.controller.snapshot().state, InteractionState.IDLE)
        self.controller.tick(1.4, [RenderEvent(first, RenderEventKind.FINISHED)])
        self.assertEqual(self.controller.snapshot().state, InteractionState.IDLE)

    def test_clear_ignores_old_feedback(self) -> None:
        first = self.begin_burst()
        clear = self.controller.handle_action(UserAction.CLEAR)
        self.renderer.apply(clear)
        self.step(0.3)
        self.controller.tick(0.4, [RenderEvent(first, RenderEventKind.FINISHED)])
        self.assertEqual(self.controller.snapshot().state, InteractionState.IDLE)
        self.assertIsNone(self.controller.active_event_id)

    def test_pause_freezes_playback_watchdog(self) -> None:
        self.begin_burst()
        self.step(0.4)
        self.controller.handle_action(UserAction.TOGGLE_PAUSE)
        self.step(10.0)
        self.controller.handle_action(UserAction.TOGGLE_PAUSE)
        self.step(20.0)
        self.step(20.8)
        self.assertEqual(self.controller.snapshot().state, InteractionState.PLAYING)
        self.step(21.0)
        self.assertEqual(self.controller.snapshot().state, InteractionState.IDLE)

    def test_failed_or_cancelled_playback_returns_to_idle(self) -> None:
        for kind in (RenderEventKind.FAILED, RenderEventKind.CANCELLED):
            with self.subTest(kind=kind):
                controller = InteractionController(effect_specs=self.renderer.get_effect_specs())
                controller.update(frame(0.0, Pose.OPEN_HAND))
                controller.tick(0.0, [])
                controller.update(frame(0.2, Pose.OPEN_HAND))
                controller.tick(0.2, [])
                controller.tick(0.3, [RenderEvent(controller.active_event_id, kind)])
                self.assertEqual(controller.snapshot().state, InteractionState.IDLE)

    def test_burst_is_only_requested_if_the_renderer_registers_it(self) -> None:
        controller = InteractionController()
        controller.update(frame(0.0, Pose.OPEN_HAND))
        commands = controller.update(frame(0.2, Pose.OPEN_HAND))
        self.assertFalse(any(command.phase == Phase.START for command in commands))
        self.assertEqual(controller.snapshot().state, InteractionState.IDLE)
        with self.assertRaises(ValueError):
            InteractionController(effect_specs=(EffectSpec(EffectId.BURST, 0.6),))

    def test_application_actions_and_invalid_clock_fail_clearly(self) -> None:
        for action in (UserAction.SAVE, UserAction.EXIT, "CLEAR"):
            with self.subTest(action=action), self.assertRaises(ValueError):
                self.controller.handle_action(action)
        self.step(1.0, frame(1.0))
        for now in (0.9, float("nan"), float("inf"), True):
            with self.subTest(now=now), self.assertRaises(ValueError):
                self.controller.tick(now, [])
