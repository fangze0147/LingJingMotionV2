"""Camera geometry and pose compatibility with the SPELL consumer."""
from dataclasses import replace
from itertools import product
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from common.contracts import (
    CanvasSpec, EffectId, EffectSpec, InteractionState, InteractionTiming, Mode, Phase, Pose,
)
from interaction.controller import InteractionController
from interaction.trajectory_judge import TrajectoryJudge
from interaction.trajectory_templates import generate_builtin_templates
from perception.camera import CameraBackend
from perception.features import tracking_state_from_points
from perception.processing import HandProcessor
from test_perception_features import open_hand


class SpellPerceptionTests(unittest.TestCase):
    def test_camera_pinch_records_midpoints_and_release_finishes_stroke(self):
        backend = CameraBackend()
        backend.detector = MagicMock()
        controller = InteractionController()
        controller.mode = Mode.SPELL
        recorded, finished = [], []
        finish = controller.recorder.finish
        def capture_finished():
            points = finish()
            finished.append(points)
            return points
        controller.recorder.finish = capture_finished
        for i in range(25):
            points = [(x + i*.003, y) for x, y in open_hand()]
            if i < 18:
                points[4] = (points[8][0] - .03, points[8][1])
            backend.detector.recognize_for_video.return_value = SimpleNamespace(
                hand_landmarks=[[SimpleNamespace(x=x,y=y) for x,y in points]],
                gestures=[[SimpleNamespace(category_name='None' if i < 18 else 'Open_Palm',score=.9)]])
            with patch.object(backend, '_capture_frame', return_value=(
                    np.zeros((360,640,3), dtype=np.uint8), i/30)):
                state = backend.next_sample().state
            controller.update(state)
            if i < 18:
                self.assertEqual(state.pose, Pose.PINCH)
                self.assertIsNotNone(state.pinch_ratio)
                self.assertNotEqual(state.position, state.pinch_position)
                if controller.state == InteractionState.RECORDING:
                    recorded.append(state.pinch_position)
        self.assertGreater(len(recorded), 3)
        self.assertNotEqual(controller.state, InteractionState.RECORDING)
        self.assertEqual(finished, [tuple(recorded)])

    def test_smoothed_strokes_tolerate_label_noise_and_reject_ambiguous_geometry(self):
        canvas = CanvasSpec()
        judge = TrajectoryJudge(canvas)
        specs = (EffectSpec(EffectId.FREE_LIGHT, None), EffectSpec(EffectId.LIGHTNING, 1.),
                 EffectSpec(EffectId.DARK_MARK, 1.))
        expected = {"lightning": EffectId.LIGHTNING, "s": EffectId.DARK_MARK}
        for template, geometry_noise in product(generate_builtin_templates(canvas), (False, True)):
            if template.label not in expected:
                continue
            for reverse in (False, True):
                with self.subTest(label=template.label, reverse=reverse, geometry_noise=geometry_noise):
                    processor = HandProcessor(canvas)
                    controller = InteractionController(
                        InteractionTiming(release_confirm_s=.2, lost_cancel_s=.5),
                        canvas=canvas, effect_specs=specs, max_match_distance=.12,
                        min_match_margin=.015,
                    )
                    controller.mode = Mode.SPELL
                    points = judge.resample(template.raw_points, 45)
                    if reverse:
                        points = tuple(reversed(points))
                    starts, expected_points, first_pen, finished_stroke = [], [], None, None
                    # 与光标提示一致，先捏合等待落笔，再移动绘制。
                    samples = (points[0],) * 8 + points + (points[-1],) * 8
                    release_at = 8 + len(points)
                    for i, (x, y) in enumerate(samples):
                        landmarks = [(x+.05, y+.125)] * 21
                        for base, offset in zip((5, 9, 13, 17), (0., .025, .05, .075)):
                            for joint in range(4):
                                landmarks[base+joint] = (x+offset, y+.075-.025*joint)
                        # 区分纯姿态标签抖动与真实拇指位移，两者不能等同。
                        pinched = i < release_at and (not geometry_noise or i not in (20, 21))
                        landmarks[4] = (x - (.005 if pinched else .08), y)
                        category = "Open_Palm" if i >= release_at else (
                            "Closed_Fist" if i == 21 else "None"
                        )
                        raw = replace(tracking_state_from_points(landmarks, i/30, canvas),
                                      gesture=category, gesture_score=.9)
                        state = processor.process(raw)
                        if not geometry_noise and i in (20, 21):
                            state = replace(state, pose=Pose.OTHER if i == 20 else Pose.FIST)
                        if i == 6:
                            first_pen = state.pinch_position
                        controller.update(state)
                        if 6 <= i < release_at:
                            self.assertEqual(controller.state, InteractionState.RECORDING)
                            expected_points.append(state.pinch_position)
                        if controller.state == InteractionState.JUDGING:
                            finished_stroke = controller.pending_trajectory
                        starts.extend(c for c in controller.tick(i/30, []) if c.phase == Phase.START)
                    self.assertIsNotNone(finished_stroke)
                    self.assertEqual(finished_stroke[0], first_pen)
                    self.assertEqual(finished_stroke, tuple(expected_points))
                    if geometry_noise:
                        # 中点随拇指实际偏移时允许拒识，不能误施放另一类别。
                        self.assertLessEqual(len(starts), 1)
                        self.assertTrue(all(c.effect_id == expected[template.label] for c in starts))
                        if not starts:
                            self.assertEqual(controller.state, InteractionState.IDLE)
                            self.assertTrue(any(text in controller.message
                                                for text in ("不够明确", "差异过大")))
                    else:
                        self.assertEqual([c.effect_id for c in starts], [expected[template.label]])

    def test_pinch_priority_and_hysteresis_do_not_depend_on_model_category(self):
        for category in ('None', 'Pointing_Up', 'Open_Palm', 'Closed_Fist', None):
            with self.subTest(category=category):
                processor = HandProcessor()
                for i, (ratio, expected) in enumerate(((.2, True),(.3, True),(.4, False))):
                    points = open_hand()
                    points[4] = (points[8][0] - .3*ratio, points[8][1])
                    raw = replace(tracking_state_from_points(points,i/30),
                                  gesture=category,gesture_score=.9 if category is not None else 0)
                    state = processor.process(raw)
                    self.assertEqual(state.pose == Pose.PINCH, expected)
                    self.assertEqual(state.gesture, category)

    def test_free_pinch_does_not_gather_but_model_fist_still_does(self):
        for category, gathering in (('None',False),('Closed_Fist',True)):
            controller, processor = InteractionController(), HandProcessor()
            points = open_hand()
            points[4] = points[8]
            for i in range(12):
                raw = replace(tracking_state_from_points(points,i/30),
                              gesture=category,gesture_score=.9 if category is not None else 0)
                state = processor.process(raw)
                command, = controller.update(state)
            self.assertEqual(state.pose,Pose.PINCH)
            self.assertEqual(command.attraction > 0, gathering)

    def test_missing_thumb_clears_pen_without_losing_index(self):
        processor = HandProcessor()
        points = open_hand()
        points[4] = points[8]
        self.assertEqual(processor.process(tracking_state_from_points(points,0)).pose,Pose.PINCH)
        points[4] = (float('nan'),.3)
        state = processor.process(tracking_state_from_points(points,1/30))
        self.assertTrue(state.valid)
        self.assertIsNone(state.pinch_position)
        self.assertIsNone(state.pinch_ratio)
        self.assertNotEqual(state.pose,Pose.PINCH)

    def test_geometry_uses_canvas_aspect_and_unclipped_coordinates(self):
        points = open_hand()
        points[4] = (points[8][0],points[8][1]+.12)
        state = tracking_state_from_points(points,0,CanvasSpec(200,100))
        self.assertAlmostEqual(state.pinch_ratio,.2)
        shifted = [(x+1,y) for x,y in points]
        clipped = tracking_state_from_points(shifted,1,CanvasSpec(200,100))
        self.assertAlmostEqual(clipped.pinch_ratio,state.pinch_ratio)
        self.assertEqual(clipped.pinch_position[0],1)

    def test_tip_rejection_does_not_freeze_or_reuse_independent_pen(self):
        processor = HandProcessor()
        raw = tracking_state_from_points(open_hand(),0)
        first = processor.process(raw)
        second = processor.process(replace(raw,timestamp=1/30,position=(.95,.9),
                                           pinch_position=(.28,.35)))
        self.assertTrue(processor.last_tip_rejected)
        self.assertNotEqual(second.pinch_position,first.pinch_position)
        third = processor.process(replace(raw,timestamp=2/30,position=(.95,.9),
                                          pinch_position=None,pinch_ratio=None))
        self.assertIsNone(third.pinch_position)
