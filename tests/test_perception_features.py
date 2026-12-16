import math
import unittest

from common.contracts import CanvasSpec, HandState, Pose
from perception.features import hand_state_from_points


def open_hand():
    points = [(0.5, 0.8)] * 21
    points[4] = (0.2, 0.4)
    for base, x in zip((5, 9, 13, 17), (0.3, 0.4, 0.5, 0.6)):
        for joint in range(4):
            points[base + joint] = (x, 0.6 - 0.1 * joint)
    return points


class FeatureTests(unittest.TestCase):
    def test_known_centers_and_aspect_corrected_distance(self):
        state = hand_state_from_points(open_hand(), 1.0, CanvasSpec(200, 100))
        self.assertTrue(state.valid)
        self.assertAlmostEqual(state.position[0], 0.3)
        self.assertAlmostEqual(state.position[1], 0.3)
        self.assertAlmostEqual(state.pinch_position[0], 0.25)
        self.assertAlmostEqual(state.pinch_position[1], 0.35)
        self.assertAlmostEqual(state.pinch_ratio, math.hypot(0.1, 0.05) / 0.3)
        self.assertAlmostEqual(state.openness, 1.0)
        self.assertEqual(state.pose, Pose.UNKNOWN)
        self.assertEqual(state.speed, 0)

    def test_index_motion_with_fixed_palm_and_thumb_pinch(self):
        from perception.processing import HandProcessor
        points = open_hand()
        processor = HandProcessor()
        first = processor.process(hand_state_from_points(points, 1.0))
        points[8] = (0.4, 0.3)
        moved = processor.process(hand_state_from_points(points, 1.1))
        self.assertGreater(moved.position[0], first.position[0])
        self.assertGreater(moved.speed, 0)
        points[4] = points[8]
        pinched = processor.process(hand_state_from_points(points, 1.2))
        self.assertEqual(pinched.pinch_ratio, 0)
        self.assertEqual(pinched.pose, Pose.PINCH)

    def test_index_circle_near_thumb_does_not_gather_other_fingers(self):
        from interaction.free_control import map_free_light
        from perception.processing import HandProcessor
        points = open_hand()
        for base in (9, 13, 17):
            points[base+3] = (points[base][0], .65)
        points[4] = (.25, .4)
        processor = HandProcessor()
        for frame in range(90):
            angle = frame * 2 * math.pi / 30
            points[8] = (.25 + .08*math.cos(angle), .32 + .08*math.sin(angle))
            hand = processor.process(hand_state_from_points(points, 1 + frame/30))
            self.assertTrue(hand.valid)
            self.assertEqual(map_free_light(hand).attraction, 0)
        points[8] = points[4]
        touched = hand_state_from_points(points, 5)
        self.assertEqual(touched.pinch_ratio, 0)
        self.assertEqual(map_free_light(touched).attraction, 0)

    def test_all_five_tips_must_converge(self):
        from interaction.free_control import map_free_light
        points = open_hand()
        for index in (4, 8, 12, 16, 20):
            points[index] = (.45, .4)
        gathered = hand_state_from_points(points, 1)
        self.assertEqual(gathered.gather_ratio, 0)
        self.assertEqual(map_free_light(gathered).attraction, 0)  # Geometry alone is not a classified fist.
        for index in (4, 8, 12, 16, 20):
            separated = list(points)
            separated[index] = (.8, .2)
            self.assertEqual(map_free_light(hand_state_from_points(separated, 2)).attraction, 0)

    def test_scale_and_translation_do_not_change_ratios(self):
        original = hand_state_from_points(open_hand(), 1)
        moved = [(x * 0.5 + 0.1, y * 0.5 + 0.1) for x, y in open_hand()]
        smaller = hand_state_from_points(moved, 2)
        self.assertAlmostEqual(original.pinch_ratio, smaller.pinch_ratio)
        self.assertAlmostEqual(original.openness, smaller.openness)

    def test_missing_nonfinite_and_degenerate_geometry(self):
        bad = open_hand()
        bad[8] = (float('nan'), 0.3)
        for points in (None, [], bad, [(0.5, 0.5)] * 21):
            with self.subTest(points=points):
                self.assertEqual(hand_state_from_points(points, 3), HandState(3, False))

    def test_folded_fingers_reduce_openness(self):
        points = open_hand()
        for base in (5, 9, 13, 17):
            x, y = points[base]
            points[base + 1] = (x, y - 0.1)
            points[base + 2] = (x, y - 0.05)
            points[base + 3] = (x, y)
        self.assertAlmostEqual(hand_state_from_points(points, 1).openness, 0)

    def test_clipping_does_not_change_geometry_and_no_second_mirror(self):
        shifted = [(x + 0.7, y) for x, y in open_hand()]
        state = hand_state_from_points(shifted, 1)
        self.assertEqual(state.position[0], 1)
        self.assertAlmostEqual(state.pinch_position[0], 0.95)
        self.assertAlmostEqual(state.pinch_ratio,
                               hand_state_from_points(open_hand(), 1).pinch_ratio)

    def test_loss_and_recovery_never_reuse_positions(self):
        valid = hand_state_from_points(open_hand(), 1)
        lost = hand_state_from_points(None, 2)
        recovered = hand_state_from_points(open_hand(), 3)
        self.assertTrue(valid.valid and recovered.valid)
        self.assertIsNone(lost.position)
        self.assertEqual(recovered.velocity, (0, 0))

    def test_bad_time_or_config_is_not_silently_accepted(self):
        with self.assertRaises(ValueError):
            hand_state_from_points(None, float('nan'))
        with self.assertRaises(ValueError):
            hand_state_from_points(open_hand(), 1, min_palm_width=0)


class MinimalTrackingTests(unittest.TestCase):
    def test_unused_fingers_do_not_invalidate_index_tracking(self):
        from perception.features import tracking_state_from_points
        points=open_hand()
        points[4]=(float('nan'),.5)
        points[12]=points[11]=points[10]=points[9]
        result=tracking_state_from_points(points,1)
        self.assertTrue(result.valid)
        self.assertAlmostEqual(result.position[0],points[8][0])
        self.assertIsNone(result.pinch_ratio)
        self.assertIsNone(result.pinch_position)
        self.assertIsNone(result.gather_ratio)
        self.assertIsNone(result.openness)
        points[0]=(float('nan'),.5)
        result=tracking_state_from_points(points,2)
        self.assertTrue(result.valid)
        self.assertIsNone(result.palm_position)
        points[8]=(float('nan'),.5)
        self.assertFalse(tracking_state_from_points(points,3).valid)

    def test_quality_reports_border_and_palm_width(self):
        from perception.features import HandQuality, hand_quality
        points=open_hand()
        inside=hand_quality(points)
        self.assertFalse(inside.out_of_frame)
        self.assertFalse(inside.tip_out_of_frame)
        self.assertAlmostEqual(inside.palm_width,.3)
        shifted=[(x+.85,y) for x,y in points]
        border=hand_quality(shifted)
        self.assertTrue(border.out_of_frame)
        self.assertTrue(border.tip_out_of_frame)
        self.assertAlmostEqual(border.palm_width,.3)
        self.assertEqual(hand_quality(None),HandQuality())
