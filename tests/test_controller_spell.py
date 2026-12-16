from unittest.mock import patch
import unittest

from common.contracts import (
    EffectId, EffectSpec, HandState, InteractionState, Mode, Phase, Point, Pose,
    RenderEvent, RenderEventKind, UserAction,
)
from interaction.controller import InteractionController
from interaction.trajectory_judge import RecognitionResult
from interaction.trajectory_templates import generate_builtin_templates


def frame(timestamp: float, pose: Pose, point: Point) -> HandState:
    return HandState(
        timestamp=timestamp, valid=True, pose=pose, position=point,
        pinch_position=point, pinch_ratio=0.5, openness=0.5,
    )


class ControllerSpellTests(unittest.TestCase):
    def setUp(self):
        self.templates = generate_builtin_templates()
        self.specs = (EffectSpec(EffectId.FREE_LIGHT, None),) + tuple(
            EffectSpec(effect, 1.0) for effect in (
                EffectId.SHIELD, EffectId.LIGHTNING, EffectId.PATRONUS, EffectId.DARK_MARK,
            )
        )

    def controller(self, **kwargs):
        return InteractionController(effect_specs=self.specs, templates=self.templates, **kwargs)

    def draw(self, controller, points):
        controller.handle_action(UserAction.TOGGLE_MODE)
        frames = [frame(0.0, Pose.PINCH, points[0]), frame(0.2, Pose.PINCH, points[0])]
        frames.extend(frame(0.2 + i * 0.01, Pose.PINCH, point)
                      for i, point in enumerate(points[1:], 1))
        last = frames[-1].timestamp
        frames.extend((frame(last + 0.01, Pose.OPEN_HAND, points[-1]),
                       frame(last + 0.11, Pose.OPEN_HAND, points[-1])))
        commands = []
        for hand in frames:
            commands.extend(controller.update(hand))
            if hand is frames[-1]:
                self.assertEqual(controller.state, InteractionState.JUDGING)
                self.assertEqual(controller.pending_trajectory, tuple(points))
            commands.extend(controller.tick(hand.timestamp, []))
        return commands, frames[-1].timestamp

    def step(self, controller, timestamp, pose, point, events=()):
        commands = controller.update(frame(timestamp, pose, point))
        commands.extend(controller.tick(timestamp, list(events)))
        return commands

    def confirm_next_pinch(self, controller, ready_at, point):
        # 已恢复 IDLE 后，仍须用新采样重新确认，不能沿用忙碌期间的计时。
        for delay in (.01, .11):
            self.step(controller, ready_at + delay, Pose.PINCH, point)
            self.assertEqual(controller.state, InteractionState.IDLE)
        now = ready_at + .22
        self.step(controller, now, Pose.PINCH, point)
        self.assertEqual(controller.state, InteractionState.RECORDING)
        self.assertEqual(controller.recorder.snapshot(), (point,))
        return now

    def finish_started_stroke(self, controller, points, now):
        commands = []
        for point in points[1:]:
            now += .01
            commands.extend(self.step(controller, now, Pose.PINCH, point))
        now += .01
        commands.extend(self.step(controller, now, Pose.OPEN_HAND, points[-1]))
        now += .11
        commands.extend(self.step(controller, now, Pose.OPEN_HAND, points[-1]))
        return commands, now

    def test_default_constructor_uses_shared_template_loader(self):
        with patch("interaction.controller.load_default_templates", return_value=self.templates) as load:
            controller = InteractionController()
        load.assert_called_once_with(controller.trajectory_judge)
        self.assertEqual(controller.templates, self.templates)

    def test_each_shape_emits_one_start_at_original_bounds_center(self):
        effects = {"circle": EffectId.SHIELD, "lightning": EffectId.LIGHTNING,
                   "spiral": EffectId.PATRONUS, "s": EffectId.DARK_MARK}
        for template in self.templates:
            with self.subTest(label=template.label):
                controller = self.controller()
                commands, now = self.draw(controller, template.raw_points)
                starts = [command for command in commands if command.phase == Phase.START]
                self.assertEqual(len(starts), 1)
                command = starts[0]
                self.assertEqual(command.effect_id, effects[template.label])
                for axis in (0, 1):
                    coordinates = [point[axis] for point in template.raw_points]
                    self.assertAlmostEqual(command.position[axis], (min(coordinates) + max(coordinates)) / 2)
                self.assertEqual(controller.state, InteractionState.PLAYING)
                self.assertEqual(controller.active_event_id, command.event_id)
                self.assertIsNone(controller.pending_trajectory)
                self.assertEqual(len(controller.recorder), 0)
                self.assertEqual(controller.tick(now + 0.01, []), [])
                self.assertEqual(controller.recognize_trajectory(), [])
                self.assertEqual(controller.state, InteractionState.PLAYING)

    def test_finish_feedback_preserves_cooldown_before_idle(self):
        controller = self.controller()
        commands, now = self.draw(controller, self.templates[0].raw_points)
        start = next(command for command in commands if command.phase == Phase.START)
        controller.tick(now + 0.02, [RenderEvent(start.event_id, RenderEventKind.FINISHED)])
        self.assertEqual(controller.state, InteractionState.COOLDOWN)
        controller.tick(now + 0.42, [])
        self.assertEqual(controller.state, InteractionState.COOLDOWN)
        controller.tick(now + 0.82, [])
        self.assertEqual(controller.state, InteractionState.IDLE)

    def test_three_spells_when_next_pinch_begins_during_playback_or_cooldown(self):
        points = self.templates[0].raw_points
        for pinch_during in (InteractionState.PLAYING, InteractionState.COOLDOWN):
            with self.subTest(pinch_during=pinch_during):
                controller = self.controller()
                commands, now = self.draw(controller, points)
                start = next(command for command in commands if command.phase == Phase.START)
                start_ids = [start.event_id]

                for _ in range(2):
                    finish_step = 4 if pinch_during == InteractionState.PLAYING else 1
                    played_at = now
                    for index in range(1, 5):
                        now = played_at + index * .1
                        pose = (Pose.PINCH if pinch_during == InteractionState.PLAYING
                                or index > 1 else Pose.OPEN_HAND)
                        events = ([RenderEvent(start.event_id, RenderEventKind.FINISHED)]
                                  if index == finish_step else [])
                        commands = self.step(controller, now, pose, points[0], events)
                        self.assertNotEqual(controller.state, InteractionState.RECORDING)
                        self.assertFalse(any(command.phase == Phase.START for command in commands))

                    for _ in range(20):
                        if controller.state == InteractionState.IDLE:
                            break
                        now += .1
                        commands = self.step(controller, now, Pose.PINCH, points[0])
                        self.assertFalse(any(command.phase == Phase.START for command in commands))
                    self.assertEqual(controller.state, InteractionState.IDLE)

                    now = self.confirm_next_pinch(controller, now, points[0])
                    commands, now = self.finish_started_stroke(controller, points, now)
                    starts = [command for command in commands if command.phase == Phase.START]
                    self.assertEqual(len(starts), 1)
                    start = starts[0]
                    self.assertEqual(start.effect_id, EffectId.SHIELD)
                    self.assertGreater(start.event_id, start_ids[-1])
                    start_ids.append(start.event_id)
                    self.assertEqual(controller.state, InteractionState.PLAYING)

                self.assertEqual(len(set(start_ids)), 3)

    def test_failed_cancelled_or_timed_out_spell_allows_another_pinch(self):
        points = self.templates[0].raw_points
        for kind in (RenderEventKind.FAILED, RenderEventKind.CANCELLED, None):
            with self.subTest(kind=kind):
                controller = self.controller()
                commands, played_at = self.draw(controller, points)
                start = next(command for command in commands if command.phase == Phase.START)
                for index in range(1, 4):
                    now = played_at + index * .1
                    self.step(controller, now, Pose.PINCH, points[0])
                now = played_at + .4
                events = [] if kind is None else [RenderEvent(start.event_id, kind)]
                commands = self.step(controller, now, Pose.PINCH, points[0], events)
                for _ in range(20):
                    if controller.state == InteractionState.IDLE:
                        break
                    now += .1
                    commands.extend(self.step(controller, now, Pose.PINCH, points[0]))
                self.assertEqual(controller.state, InteractionState.IDLE)
                if kind is None:
                    stops = [command for command in commands if command.phase == Phase.STOP]
                    self.assertEqual(len(stops), 1)
                self.confirm_next_pinch(controller, now, points[0])

    def test_rejection_returns_idle_and_is_not_repeated(self):
        controller = self.controller()
        with patch.object(controller.trajectory_judge, "recognize", wraps=controller.trajectory_judge.recognize) as recognize:
            commands, now = self.draw(controller, ((0.2, 0.5), (0.8, 0.5)))
            controller.tick(now + 0.01, [])
            self.assertEqual(recognize.call_count, 1)
        self.assertEqual(commands, [])
        self.assertEqual(controller.state, InteractionState.IDLE)
        self.assertIsNone(controller.pending_trajectory)
        self.assertIn("差异过大", controller.message)

    def test_unsupported_effect_returns_idle_without_repeated_recognition(self):
        controller = InteractionController(templates=self.templates)
        with patch.object(controller.trajectory_judge, "recognize", wraps=controller.trajectory_judge.recognize) as recognize:
            commands, now = self.draw(controller, self.templates[0].raw_points)
            controller.tick(now + 0.01, [])
            self.assertEqual(recognize.call_count, 1)
        self.assertEqual(commands, [])
        self.assertEqual(controller.state, InteractionState.IDLE)
        self.assertIsNone(controller.active_event_id)
        self.assertIn("渲染器", controller.message)

    def test_missing_or_empty_pending_stroke_recovers_to_idle(self):
        for points in (None, ()):
            with self.subTest(points=points):
                controller = self.controller()
                controller.mode = Mode.SPELL
                controller.state = InteractionState.JUDGING
                controller.pending_trajectory = points
                self.assertEqual(controller.tick(0.0, []), [])
                self.assertEqual(controller.state, InteractionState.IDLE)
                self.assertIn("没有待识别", controller.message)

    def test_pause_cancels_pending_stroke_without_recognizing(self):
        controller = self.controller()
        controller.mode = Mode.SPELL
        controller.state = InteractionState.JUDGING
        controller.pending_trajectory = self.templates[0].raw_points
        controller.handle_action(UserAction.TOGGLE_PAUSE)
        with patch.object(controller.trajectory_judge, "recognize") as recognize:
            self.assertEqual(controller.tick(0.0, []), [])
            recognize.assert_not_called()
        self.assertEqual(controller.state, InteractionState.IDLE)
        self.assertIsNone(controller.pending_trajectory)

    def test_provided_templates_are_copied_and_preserved_across_reset(self):
        provided = list(self.templates)
        with patch("interaction.controller.load_default_templates", side_effect=AssertionError("unexpected file read")):
            controller = InteractionController(templates=provided)
        provided.clear()
        self.assertEqual(controller.templates, self.templates)
        controller.reset_session()
        self.assertEqual(controller.templates, self.templates)

    def test_empty_template_library_rejects_cleanly(self):
        controller = InteractionController(templates=())
        commands, now = self.draw(controller, self.templates[0].raw_points)
        self.assertEqual(commands, [])
        self.assertEqual(controller.state, InteractionState.IDLE)
        self.assertIn("模板", controller.message)

    def test_unknown_effect_mapping_rejects_cleanly(self):
        controller = self.controller()
        controller.mode = Mode.SPELL
        controller.state = InteractionState.JUDGING
        controller.pending_trajectory = self.templates[0].raw_points
        with patch.object(controller.trajectory_judge, "recognize",
                          return_value=RecognitionResult("new_shape", True, 0.01, "matched")):
            self.assertEqual(controller.tick(0.0, []), [])
        self.assertEqual(controller.state, InteractionState.IDLE)
        self.assertIn("未配置", controller.message)

    def test_match_threshold_is_forwarded_to_judge(self):
        controller = self.controller(max_match_distance=1e-8)
        self.assertEqual(controller.trajectory_judge.max_match_distance, 1e-8)
        commands, now = self.draw(controller, self.templates[0].raw_points)
        self.assertEqual(commands, [])
        self.assertEqual(controller.state, InteractionState.IDLE)

    def test_class_margin_is_forwarded_to_judge(self):
        controller = self.controller(min_match_margin=.015)
        self.assertEqual(controller.trajectory_judge.min_match_margin, .015)


if __name__ == "__main__":
    unittest.main()
