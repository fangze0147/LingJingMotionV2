import unittest

from common.contracts import CanvasSpec, HandState, InteractionState, Mode, Pose, UserAction
from interaction.controller import InteractionController
from interaction.stroke_start import StrokeStartGate


def frame(t, point=(.5, .5), pose=Pose.PINCH):
    return HandState(t, True, pose=pose, position=point, pinch_position=point)


class StrokeStartTests(unittest.TestCase):
    def controller(self):
        c = InteractionController(start_settle_s=.12, templates=())
        c.mode = Mode.SPELL
        return c

    def test_drift_restarts_the_settling_timer_without_adding_preparation_points(self):
        c = self.controller()
        for t, point in ((0., (.2, .2)), (.2, (.3, .3)), (.25, (.4, .4)),
                         (.3, (.5, .5)), (.4, (.501, .501))):
            c.update(frame(t, point))
            self.assertEqual(c.state, InteractionState.IDLE)
            self.assertEqual(c.snapshot().trajectory, ())
            self.assertFalse(c.snapshot().pen_down)
        c.update(frame(.42, (.502, .502)))
        self.assertEqual(c.state, InteractionState.RECORDING)
        self.assertEqual(c.recorder.snapshot(), ((.502, .502),))
        self.assertEqual(c.recorder.started_at, .42)
        self.assertTrue(c.snapshot().pen_down)

    def test_interruption_requires_new_pose_confirmation_and_new_settling(self):
        for interruption in (frame(.25, pose=Pose.OTHER), HandState(.25, False)):
            with self.subTest(interruption=interruption):
                c = self.controller()
                for hand in (frame(0.), frame(.2), interruption, frame(.3), frame(.5)):
                    c.update(hand)
                self.assertEqual(c.state, InteractionState.IDLE)
                c.update(frame(.62))
                self.assertEqual(c.state, InteractionState.RECORDING)

    def test_stale_gap_and_window_actions_reset_the_pending_start(self):
        for action in (None, UserAction.CLEAR, UserAction.TOGGLE_PAUSE):
            with self.subTest(action=action):
                c = self.controller()
                c.update(frame(0.))
                c.update(frame(.2))
                if action is None:
                    c.tick(.5, [])
                else:
                    c.handle_action(action)
                    if c.paused:
                        c.handle_action(UserAction.TOGGLE_PAUSE)
                c.update(frame(.6))
                c.update(frame(.8))
                self.assertEqual(c.state, InteractionState.IDLE)
                c.update(frame(.92))
                self.assertEqual(c.state, InteractionState.RECORDING)

    def test_radius_uses_canvas_width_units_for_both_axes(self):
        gate = StrokeStartGate(CanvasSpec(1000, 500), .12, .01)
        self.assertFalse(gate.update((.5, .5), 0.))
        self.assertFalse(gate.update((.5, .518), .1))
        self.assertTrue(gate.update((.5, .518), .12))
        gate.reset()
        self.assertFalse(gate.update((.5, .5), 0.))
        self.assertFalse(gate.update((.518, .5), .12))

    def test_invalid_settings_and_zero_settle_compatibility(self):
        for settle, radius in ((-.1, .01), (True, .01), (float('inf'), .01),
                               (.1, 0.), (.1, float('nan'))):
            with self.subTest(settle=settle, radius=radius), self.assertRaises(ValueError):
                StrokeStartGate(CanvasSpec(), settle, radius)
        self.assertTrue(StrokeStartGate(CanvasSpec()).update((.5, .5), 0.))
