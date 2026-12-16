import unittest
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from common.contracts import (
    EffectCommand, EffectId, EffectSpec, HandState, InteractionState, Mode,
    Phase, Pose, RenderEvent, RenderEventKind, UserAction,
)
from interaction.controller import InteractionController
from perception.mock import MockPerceptionSource, sample_states
from rendering.console_renderer import ConsoleRenderer


def start(event_id, effect_id=EffectId.BURST, **kwargs):
    return EffectCommand(effect_id, Phase.START, position=(0.5, 0.5),
                         event_id=event_id, **kwargs)


class InputContractTests(unittest.TestCase):
    def test_no_new_sample_lost_hand_and_eof_are_distinct(self):
        source = MockPerceptionSource([None, HandState(1.0, False)])
        self.assertIsNone(source.read())
        self.assertFalse(source.read().valid)
        with self.assertRaises(EOFError):
            source.read()
        source.close()
        source.close()

    def test_corrupt_hand_samples_are_rejected_at_boundary(self):
        valid = sample_states()[1]
        for fields in (
            {"position": None}, {"position": (1.1, 0.5)},
            {"pinch_position": [0.4, 0.5]}, {"openness": float("nan")},
            {"timestamp": float("inf")}, {"speed": 3.0},
            {"pinch_ratio": -1.0}, {"pose": "PINCH"}, {"hand_id": 1},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                replace(valid, **fields)
        with self.assertRaises(ValueError):
            HandState(0.0, False, position=(0.4, 0.5))

    def test_velocity_and_pinch_ratio_are_not_artificially_clipped_to_one(self):
        hand = replace(sample_states()[1], velocity=(3.0, 4.0),
                       speed=5.0, pinch_ratio=1.5)
        self.assertEqual(hand.speed, 5.0)

    def test_duplicate_or_older_samples_do_not_restore_a_lost_hand(self):
        controller = InteractionController()
        controller.update(sample_states()[2])
        controller.update(sample_states()[3])
        self.assertEqual(controller.update(sample_states()[2]), [])
        self.assertEqual(controller.update(sample_states()[3]), [])
        self.assertFalse(controller.snapshot().hand_valid)

    def test_idle_polling_stops_stale_emission_once_without_faking_a_hand_frame(self):
        controller = InteractionController()
        controller.update(sample_states()[2])
        self.assertEqual(controller.tick(0.4, []), [])
        commands = controller.tick(0.51, [])
        self.assertEqual(len(commands), 1)
        self.assertIsNone(commands[0].position)
        self.assertFalse(controller.snapshot().hand_valid)
        self.assertEqual(controller.tick(0.7, []), [])
        recovered = replace(sample_states()[4], timestamp=0.8)
        self.assertIsNotNone(controller.update(recovered)[0].position)

    def test_clock_mismatch_is_reported(self):
        controller = InteractionController()
        controller.update(sample_states()[2])
        with self.assertRaises(ValueError):
            controller.tick(0.1, [])
        controller.tick(1.0, [])
        with self.assertRaises(ValueError):
            controller.tick(0.9, [])


class CommandContractTests(unittest.TestCase):
    def test_bad_ids_and_nonfinite_parameters_are_rejected(self):
        for kwargs in ({"event_id": None}, {"event_id": 0}, {"event_id": True},
                       {"event_id": 1, "attraction": 1.1},
                       {"event_id": 1, "hue": -0.1},
                       {"event_id": 1, "intensity": float("nan")}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                EffectCommand(EffectId.BURST, Phase.START, position=(0.5, 0.5), **kwargs)
        with self.assertRaises(ValueError):
            EffectCommand(EffectId.FREE_LIGHT, Phase.UPDATE, event_id=1)
        with self.assertRaises(ValueError):
            EffectCommand(EffectId.BURST, Phase.START, event_id=1)

    def test_registry_requires_finite_spell_duration_and_valid_default_target(self):
        for kwargs in ({"max_duration_s": None}, {"max_duration_s": 0},
                       {"max_duration_s": 1, "default_target_id": "missing"},
                       {"max_duration_s": 1, "target_ids": ("x", "x")}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                EffectSpec(EffectId.SHIELD, **kwargs)


class RendererContractTests(unittest.TestCase):
    def setUp(self):
        self.renderer = ConsoleRenderer(verbose=False)
        self.addCleanup(self.renderer.close)

    def test_duplicate_start_does_not_restart_or_duplicate_feedback(self):
        command = start(1)
        self.renderer.apply([command])
        self.renderer.update(0.4)
        self.renderer.apply([command])
        self.renderer.update(0.21)
        self.assertEqual(self.renderer.poll_events(),
                         [RenderEvent(1, RenderEventKind.FINISHED)])
        self.assertEqual(self.renderer.poll_events(), [])
        self.renderer.apply([command])
        self.renderer.update(2.0)
        self.assertEqual(self.renderer.poll_events(), [])

    def test_bad_asset_fails_once_without_replacing_active_playback(self):
        self.renderer.apply([start(1), start(2, target_id="missing"),
                             start(2, target_id="missing")])
        failed = self.renderer.poll_events()
        self.assertEqual([(e.source_event_id, e.kind) for e in failed],
                         [(2, RenderEventKind.FAILED)])
        self.renderer.update(0.7)
        self.assertEqual(self.renderer.poll_events(),
                         [RenderEvent(1, RenderEventKind.FINISHED)])

    def test_unavailable_effect_has_terminal_failure(self):
        self.renderer.apply([start(1, EffectId.SHIELD)])
        event, = self.renderer.poll_events()
        self.assertEqual((event.source_event_id, event.kind),
                         (1, RenderEventKind.FAILED))

    def test_replacement_and_stop_refer_to_original_start_ids(self):
        self.renderer.apply([start(1), start(2),
                             EffectCommand(EffectId.BURST, Phase.STOP, event_id=3)])
        self.assertEqual(self.renderer.poll_events(), [
            RenderEvent(1, RenderEventKind.CANCELLED),
            RenderEvent(2, RenderEventKind.CANCELLED),
        ])
        self.renderer.update(10.0)
        self.assertEqual(self.renderer.poll_events(), [])

    def test_clear_is_global_and_deduplicated_even_for_unavailable_effect_id(self):
        self.renderer.apply([start(1), start(2, EffectId.FREE_LIGHT)])
        clear = EffectCommand(EffectId.DARK_MARK, Phase.CLEAR, event_id=3)
        self.renderer.apply([clear, clear])
        self.assertEqual({e.source_event_id for e in self.renderer.poll_events()}, {1, 2})
        self.renderer.draw()
        self.assertEqual(self.renderer.get_stats().active_effects, ())
        # Older reliable-channel commands cannot resurrect cleared effects.
        self.renderer.apply([start(2)])
        self.renderer.update(1.0)
        self.assertEqual(self.renderer.poll_events(), [])

    def test_update_does_not_create_one_shot_playback(self):
        self.renderer.apply([EffectCommand(EffectId.BURST, Phase.UPDATE,
                                           position=(0.5, 0.5))])
        self.renderer.update(2.0)
        self.renderer.draw()
        self.assertEqual(self.renderer.poll_events(), [])
        self.assertEqual(self.renderer.get_stats().active_effects, ())

    def test_statistics_describe_last_completed_frame(self):
        self.assertEqual(self.renderer.get_stats().frame_id, 0)
        self.renderer.apply([start(1)])
        self.renderer.draw()
        frame = self.renderer.get_stats()
        self.renderer.update(0.7)
        self.assertEqual(self.renderer.get_stats(), frame)
        self.renderer.draw()
        self.assertEqual(self.renderer.get_stats().frame_id, frame.frame_id + 1)
        self.assertEqual(self.renderer.get_stats().active_effects, ())
        self.assertEqual(frame.particle_count, 0)

    def test_reset_discards_old_feedback_and_accepts_new_session_ids(self):
        self.renderer.apply([start(1)])
        self.renderer.update(0.7)
        self.renderer.reset_session()
        self.assertEqual(self.renderer.poll_events(), [])
        self.assertEqual(self.renderer.get_stats().frame_id, 0)
        self.renderer.apply([start(1)])
        self.renderer.update(0.7)
        self.assertEqual(self.renderer.poll_events(),
                         [RenderEvent(1, RenderEventKind.FINISHED)])

    def test_headless_capture_reports_unsupported_without_creating_a_file(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "frame.png"
            with self.assertRaises(NotImplementedError):
                self.renderer.capture(path)
            self.assertFalse(path.exists())


class ControllerLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.renderer = ConsoleRenderer(verbose=False)
        self.addCleanup(self.renderer.close)
        self.controller = InteractionController(effect_specs=self.renderer.get_effect_specs())
        self.controller.handle_action(UserAction.TOGGLE_MODE)
        self.controller.tick(0.0, [])

    def begin_playback(self):
        # 仅建立反馈测试的播放夹具；真实手势触发由 test_controller_spell 覆盖。
        command, = self.controller._start_effect(EffectId.BURST, (0.5, 0.5))
        self.controller.tick(0.0, [])
        return command

    def test_finished_enters_cooldown_and_old_feedback_cannot_end_new_playback(self):
        first = self.begin_playback()
        finished = RenderEvent(first.event_id, RenderEventKind.FINISHED)
        self.controller.tick(0.7, [finished])
        self.assertEqual(self.controller.snapshot().state, InteractionState.COOLDOWN)
        self.assertEqual(self.controller.recognize_trajectory(), [])
        self.assertEqual(self.controller.snapshot().state, InteractionState.COOLDOWN)
        self.controller.tick(1.51, [])
        second, = self.controller._start_effect(EffectId.BURST, (0.5, 0.5))
        self.controller.tick(1.51, [finished])
        self.assertEqual(self.controller.snapshot().active_event_id, second.event_id)
        self.assertEqual(self.controller.snapshot().state, InteractionState.PLAYING)

    def test_missing_feedback_times_out_with_stop_and_late_finish_is_ignored(self):
        command = self.begin_playback()
        stop, = self.controller.tick(1.11, [])
        self.assertEqual(stop.phase, Phase.STOP)
        self.assertGreater(stop.event_id, command.event_id)
        self.assertEqual(self.controller.snapshot().state, InteractionState.IDLE)
        self.controller.tick(1.2, [RenderEvent(command.event_id, RenderEventKind.FINISHED)])
        self.assertEqual(self.controller.snapshot().state, InteractionState.IDLE)

    def test_pause_freezes_timeout_and_resume_does_not_count_paused_interval(self):
        self.begin_playback()
        self.controller.tick(0.4, [])
        self.controller.handle_action(UserAction.TOGGLE_PAUSE)
        self.controller.tick(10.0, [])
        self.controller.handle_action(UserAction.TOGGLE_PAUSE)
        self.controller.tick(20.0, [])
        self.controller.tick(20.6, [])
        self.assertEqual(self.controller.snapshot().state, InteractionState.PLAYING)
        stop, = self.controller.tick(20.8, [])
        self.assertEqual(stop.phase, Phase.STOP)

    def test_clear_preserves_mode_and_pause_but_not_active_playback(self):
        command = self.begin_playback()
        self.controller.handle_action(UserAction.TOGGLE_PAUSE)
        clear, = self.controller.handle_action(UserAction.CLEAR)
        snapshot = self.controller.snapshot()
        self.assertEqual((snapshot.mode, snapshot.paused), (Mode.SPELL, True))
        self.assertEqual(snapshot.state, InteractionState.IDLE)
        self.assertIsNone(snapshot.active_event_id)
        self.assertGreater(clear.event_id, command.event_id)
        with self.assertRaises(FrozenInstanceError):
            snapshot.paused = False

    def test_application_actions_are_not_silently_interpreted_as_render_commands(self):
        for action in (UserAction.SAVE, UserAction.EXIT):
            with self.subTest(action=action), self.assertRaises(ValueError):
                self.controller.handle_action(action)

    def test_reset_restarts_both_sides_of_session(self):
        first = self.begin_playback()
        self.renderer.apply([first])
        self.controller.reset_session()
        self.renderer.reset_session()
        self.renderer.apply(self.controller.handle_action(UserAction.TOGGLE_MODE))
        second = self.begin_playback()
        self.renderer.apply([second])
        self.renderer.update(0.7)
        self.controller.tick(0.7, self.renderer.poll_events())
        self.assertEqual(self.controller.snapshot().state, InteractionState.COOLDOWN)


if __name__ == "__main__":
    unittest.main()
