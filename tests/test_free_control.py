"""Independent tests for C's free-control block; no A/B implementations needed."""

from dataclasses import asdict, replace
import unittest

from common.contracts import EffectId, HandState, Mode, Phase, Pose, UserAction
from interaction.controller import InteractionController
from interaction.free_control import map_free_light, normalize01, smoothstep


def valid_hand(speed=0.25, pinch_ratio=0.35, timestamp=1.0):
    return HandState(
        timestamp=timestamp, valid=True,
        position=(0.2, 0.7), pinch_position=(0.8, 0.3),
        velocity=(speed, 0.0), speed=speed,
        pinch_ratio=pinch_ratio, gather_ratio=pinch_ratio, openness=0.5, pose=Pose.OTHER,
    )


class ResponseCurveTests(unittest.TestCase):
    def test_fixed_range_and_clamping(self):
        for value, expected in ((-10, 0.0), (20, 0.0), (40, 0.25),
                                (60, 0.5), (100, 1.0), (200, 1.0)):
            with self.subTest(value=value):
                self.assertEqual(normalize01(value, 20.0, 100.0), expected)

    def test_invalid_ranges_and_values_fail_clearly(self):
        bad = (float("nan"), float("inf"), -float("inf"), True, "0.5", None)
        for value in bad:
            for args in ((value, 0, 1), (0.5, value, 1), (0.5, 0, value)):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    normalize01(*args)
        for low, high in ((1, 1), (2, 1), (-1e308, 1e308)):
            with self.subTest(low=low, high=high), self.assertRaises(ValueError):
                normalize01(0.5, low, high)

    def test_s_curve_endpoints_and_quarters(self):
        for u, expected in ((-1, 0.0), (0, 0.0), (0.25, 0.15625),
                            (0.5, 0.5), (0.75, 0.84375), (1, 1.0), (2, 1.0)):
            with self.subTest(u=u):
                self.assertEqual(smoothstep(u), expected)

    def test_s_curve_rejects_nonfinite_input(self):
        for value in (float("nan"), float("inf"), -float("inf"), True, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                smoothstep(value)

    def test_s_curve_is_monotonic_and_bounded(self):
        outputs = [smoothstep(index / 100) for index in range(101)]
        self.assertTrue(all(0.0 <= value <= 1.0 for value in outputs))
        self.assertTrue(all(left <= right for left, right in zip(outputs, outputs[1:])))


class FreeMappingTests(unittest.TestCase):
    def test_position_uses_index_tip_and_continuous_command_has_no_event_id(self):
        command = map_free_light(valid_hand())
        self.assertEqual(command.position, (0.2, 0.7))
        self.assertEqual((command.effect_id, command.phase),
                         (EffectId.FREE_LIGHT, Phase.UPDATE))
        self.assertIsNone(command.event_id)
        self.assertEqual(command.hue, 0.2)
        self.assertIsNone(command.target_id)
        self.assertEqual(command.radius, 0.0)

    def test_speed_uses_s_curve_and_saturates(self):
        for speed, expected in ((0.0, 0.0), (0.25, 0.15625), (0.5, 0.5),
                                (0.75, 0.84375), (1.0, 1.0), (4.0, 1.0)):
            with self.subTest(speed=speed):
                self.assertEqual(map_free_light(valid_hand(speed=speed)).intensity, expected)

    def test_distance_alone_never_triggers_gathering(self):
        cases = ((0.0, 1.0), (0.2, 1.0), (0.35, 0.84375),
                 (0.5, 0.5), (0.65, 0.15625), (0.8, 0.0), (2.0, 0.0))
        for ratio, expected in cases:
            with self.subTest(ratio=ratio):
                command = map_free_light(valid_hand(pinch_ratio=ratio))
                self.assertEqual(command.attraction, 0)

    def test_configuration_changes_mapping_without_changing_hand(self):
        hand = valid_hand(speed=1.0, pinch_ratio=0.3)
        command = map_free_light(hand, speed_reference=2.0)
        self.assertAlmostEqual(command.intensity, 0.5)
        self.assertEqual(command.attraction, 0)

    def test_invalid_hand_stops_emission_and_does_not_read_missing_ratio(self):
        command = map_free_light(HandState(timestamp=1.0, valid=False))
        self.assertIsNone(command.position)
        self.assertEqual((command.intensity, command.attraction), (0.0, 0.0))
        self.assertEqual(command.phase, Phase.UPDATE)
        self.assertIsNone(command.event_id)

    def test_bad_configuration_is_rejected_even_without_a_hand(self):
        cases = (
            {"speed_reference": 0.0}, {"speed_reference": -1.0},
            {"speed_reference": float("inf")}, {"speed_reference": True},
        )
        for settings in cases:
            for hand in (valid_hand(), HandState(1.0, False)):
                with self.subTest(settings=settings, valid=hand.valid), self.assertRaises(ValueError):
                    map_free_light(hand, **settings)

    def test_two_tip_pinch_and_legacy_samples_do_not_trigger_gathering(self):
        hand = replace(valid_hand(), pinch_ratio=0, pose=Pose.PINCH, gather_ratio=1.2)
        self.assertEqual(map_free_light(hand).attraction, 0)
        self.assertEqual(map_free_light(replace(hand, gather_ratio=None)).attraction, 0)
        for value in (-1, float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                replace(hand, gather_ratio=value)

    def test_mapping_has_no_history_or_one_shot_pose_behavior(self):
        hand = replace(valid_hand(), pose=Pose.OPEN_HAND)
        before = asdict(hand)
        first = map_free_light(hand)
        map_free_light(HandState(timestamp=2.0, valid=False))
        self.assertEqual(map_free_light(hand), first)
        self.assertEqual(asdict(hand), before)
        self.assertEqual(first.phase, Phase.UPDATE)


class ControllerFreeControlTests(unittest.TestCase):
    def test_controller_applies_s_mapping_and_tracks_latest_input(self):
        controller = InteractionController()
        hand = valid_hand()
        command, = controller.update(hand)
        self.assertEqual(command.intensity, 0.15625)
        self.assertEqual(command.attraction, 0)
        self.assertEqual(controller.last_hand, hand)
        self.assertTrue(controller.snapshot().hand_valid)

    def test_duplicate_and_older_frames_do_not_emit_or_change_history(self):
        controller = InteractionController()
        hand = valid_hand()
        controller.update(hand)
        for timestamp in (1.0, 0.9):
            self.assertEqual(controller.update(replace(hand, timestamp=timestamp)), [])
        self.assertEqual(list(controller.history), [hand])

    def test_lost_hand_stops_and_recovery_is_not_affected_by_old_input(self):
        controller = InteractionController()
        controller.update(valid_hand(speed=2.0))
        stopped, = controller.update(HandState(timestamp=1.1, valid=False))
        self.assertIsNone(stopped.position)
        self.assertFalse(controller.snapshot().hand_valid)
        recovered, = controller.update(valid_hand(speed=0.0, timestamp=1.2))
        self.assertEqual(recovered.intensity, 0.0)
        self.assertEqual(recovered.position, (0.2, 0.7))

    def test_paused_or_spell_controller_only_updates_input_state(self):
        for mode, paused in ((Mode.FREE, True), (Mode.SPELL, False)):
            with self.subTest(mode=mode, paused=paused):
                controller = InteractionController()
                controller.mode, controller.paused = mode, paused
                hand = valid_hand()
                self.assertEqual(controller.update(hand), [])
                self.assertEqual(controller.last_hand, hand)

    def test_mapping_failure_does_not_consume_the_sample(self):
        controller = InteractionController()
        controller.speed_reference = 0.0
        hand = valid_hand()
        with self.assertRaises(ValueError):
            controller.update(hand)
        self.assertIsNone(controller.last_timestamp)
        self.assertEqual(list(controller.history), [])
        controller.speed_reference = 1.0
        self.assertEqual(len(controller.update(hand)), 1)


if __name__ == "__main__":
    unittest.main()


class GatherConfirmationTests(unittest.TestCase):
    def feed(self, controller, t, gesture='Closed_Fist', score=.9, speed=0):
        hand = replace(valid_hand(timestamp=t), gesture=gesture, gesture_score=score,
                       palm_position=(.5,.5), gather_ratio=1.5,
                       speed=speed, velocity=(speed,0))
        commands = controller.update(hand)
        return commands[0] if commands else None

    def test_fist_confirms_with_motion_and_without_close_fingertips(self):
        c = InteractionController()
        self.assertEqual(self.feed(c, 0, speed=1).attraction, 0)
        anticipation = self.feed(c, .06, speed=1)
        self.assertGreater(anticipation.attraction, 0)
        self.assertLess(anticipation.attraction, .35)
        confirmed = self.feed(c, .13, speed=1)
        self.assertEqual(confirmed.attraction, 1)
        self.assertTrue(c.gather_confirmation.active)
        for t in (.2,.3,.4,.5): last = self.feed(c,t,speed=1)
        self.assertAlmostEqual(last.position[0], .5, places=2)
        self.assertAlmostEqual(last.position[1], .5, places=2)

    def test_open_palm_releases_and_brief_uncertainty_does_not_flicker(self):
        c = InteractionController()
        self.feed(c, 0)
        self.feed(c, .13)
        self.assertEqual(self.feed(c,.18,'None',.9).attraction,1)
        self.assertEqual(self.feed(c,.24).attraction,1)
        self.assertEqual(self.feed(c,.28,'Open_Palm').attraction,1)
        self.assertEqual(self.feed(c,.39,'Open_Palm').attraction,0)
        self.assertFalse(c.gather_confirmation.active)

    def test_low_confidence_and_other_gestures_do_not_enter(self):
        for label,score in (('Closed_Fist',.4),('Pointing_Up',.99),('None',.99),('Open_Palm',.99)):
            c = InteractionController()
            for i in range(30):
                self.assertEqual(self.feed(c,i/30,label,score).attraction,0)

    def test_loss_pause_gap_and_prolonged_uncertainty_reset(self):
        for reason in ('loss','pause','gap','unknown'):
            c = InteractionController()
            self.feed(c,0)
            self.feed(c,.13)
            if reason == 'loss':
                c.update(HandState(.2,False))
                self.assertEqual(self.feed(c,.23).attraction,0)
            elif reason == 'pause':
                c.paused = True
                self.feed(c,.2)
            elif reason == 'gap':
                self.assertEqual(self.feed(c,.5).attraction,0)
            else:
                for t in (.2,.3,.4,.51): self.feed(c,t,'None',.99)
            self.assertFalse(c.gather_confirmation.active)

    def test_short_false_fist_does_not_confirm(self):
        c = InteractionController()
        self.feed(c,0)
        self.feed(c,.05)
        self.assertEqual(self.feed(c,.08,'Pointing_Up').attraction,0)
        self.assertFalse(c.gather_confirmation.active)

    def test_unrecognized_legacy_geometry_does_not_gather(self):
        c = InteractionController()
        for i in range(20):
            hand = replace(valid_hand(timestamp=i/30),gather_ratio=0,pinch_ratio=0)
            self.assertEqual(c.update(hand)[0].attraction,0)

    def test_open_palm_scatters_once_and_holds_center_before_returning_to_tip(self):
        c = InteractionController()
        for t in (0,.13,.23,.33,.43): gathered=self.feed(c,t)
        gathered=self.feed(c,.50,'Open_Palm')
        released=self.feed(c,.61,'Open_Palm')
        self.assertEqual(released.dispersion,1)
        self.assertEqual(released.position,gathered.position)
        self.assertEqual(self.feed(c,.71,'Open_Palm').position,released.position)
        halfway=self.feed(c,.96,'Open_Palm')
        self.assertGreater(halfway.position[0],.2)
        self.assertLess(halfway.position[0],released.position[0])
        self.feed(c,1.10,'Open_Palm')
        done=self.feed(c,1.32,'Open_Palm')
        self.assertEqual(done.position,(.2,.7))
        self.assertEqual(done.dispersion,0)

    def test_pointing_and_lost_input_do_not_fire_open_palm_release(self):
        for label in ('Pointing_Up','None'):
            c=InteractionController()
            for t in (0,.13,.23): self.feed(c,t)
            for t in (.3,.4,.5,.61):
                self.assertEqual(self.feed(c,t,label).dispersion,0)
        c=InteractionController()
        self.feed(c,0); self.feed(c,.13)
        self.assertEqual(c.update(HandState(.2,False))[0].dispersion,0)

    def test_clear_and_mode_change_immediately_reset_gathering(self):
        for action in (UserAction.CLEAR, UserAction.TOGGLE_MODE):
            with self.subTest(action=action):
                controller = InteractionController()
                self.feed(controller, 0.)
                self.feed(controller, .13)
                self.assertTrue(controller.gather_confirmation.active)
                controller.handle_action(action)
                self.assertFalse(controller.gather_confirmation.active)
                self.assertEqual(controller._gather_mix, 0.)
                self.assertIsNone(controller._last_free_position)
                self.assertIsNone(controller._release_started)
                self.assertIsNone(controller._release_origin)

    def test_pause_resume_without_samples_requires_fresh_confirmation(self):
        controller = InteractionController()
        self.feed(controller, 0.)
        self.feed(controller, .13)
        controller.handle_action(UserAction.TOGGLE_PAUSE)
        self.assertFalse(controller.gather_confirmation.active)
        controller.handle_action(UserAction.TOGGLE_PAUSE)
        self.assertEqual(self.feed(controller, .18).attraction, 0.)
        self.assertEqual(self.feed(controller, .31).attraction, 1.)

    def test_input_staleness_resets_gathering_without_a_new_frame(self):
        controller = InteractionController()
        self.feed(controller, 0.)
        self.feed(controller, .13)
        controller.tick(.13, [])
        commands = controller.tick(.44, [])
        self.assertTrue(commands)
        self.assertFalse(controller.gather_confirmation.active)
        self.assertEqual(controller._gather_mix, 0.)
        self.assertIsNone(controller._last_free_position)
        self.assertEqual(self.feed(controller, .46).attraction, 0.)
