from dataclasses import FrozenInstanceError
from math import atan2, cos, hypot, isfinite, pi, sin
import unittest

from common.contracts import CanvasSpec, HandState, InteractionState, Point, Pose, UserAction
from interaction.controller import InteractionController
from interaction.trajectory_judge import RecognitionResult, TrajectoryJudge, path_length


def frame(timestamp: float, pose: Pose, point: Point = (0.4, 0.5)) -> HandState:
    return HandState(
        timestamp=timestamp, valid=True, pose=pose, position=(0.5, 0.5),
        pinch_position=point, pinch_ratio=0.5, openness=0.5,
    )


class PathLengthTests(unittest.TestCase):
    def test_adds_segment_lengths_instead_of_using_endpoint_distance(self):
        self.assertEqual(path_length(((0.0, 0.0), (3.0, 0.0), (3.0, 4.0))), 7.0)

    def test_empty_single_and_repeated_points_have_zero_length(self):
        for points in ((), ((0.4, 0.5),), ((0.4, 0.5), (0.4, 0.5))):
            with self.subTest(points=points):
                self.assertEqual(path_length(points), 0.0)


class TrajectoryValidationTests(unittest.TestCase):
    def setUp(self):
        self.judge = TrajectoryJudge(CanvasSpec(width=1000, height=500))

    def test_coordinates_already_normalized_by_a_only_need_aspect_correction(self):
        points = ((0.5, 0.5), (0.6, 0.7))
        self.assertEqual(self.judge.normalize_coordinates(points), ((0.5, 0.25), (0.6, 0.35)))
        self.assertEqual(points, ((0.5, 0.5), (0.6, 0.7)))

    def test_same_pixel_distance_is_measured_consistently_in_both_directions(self):
        horizontal = ((0.0, 0.0), (0.1, 0.0))
        vertical = ((0.0, 0.0), (0.0, 0.2))
        self.assertEqual(path_length(self.judge.normalize_coordinates(horizontal)), 0.1)
        self.assertEqual(path_length(self.judge.normalize_coordinates(vertical)), 0.1)
        judge = TrajectoryJudge(self.judge.canvas, min_path_length=0.15)
        self.assertFalse(judge.validate(horizontal).accepted)
        self.assertFalse(judge.validate(vertical).accepted)

    def test_too_few_points_returns_a_rejection_with_no_template_distance(self):
        for points in ((), ((0.4, 0.5),)):
            with self.subTest(points=points):
                result = self.judge.validate(points)
                self.assertIsInstance(result, RecognitionResult)
                self.assertEqual(result.label, "unknown")
                self.assertFalse(result.accepted)
                self.assertIsNone(result.distance)
                self.assertIn("点数不足", result.reason)

    def test_short_and_stationary_trajectories_are_rejected(self):
        for points in (((0.4, 0.5), (0.401, 0.501)), ((0.4, 0.5), (0.4, 0.5))):
            with self.subTest(points=points):
                result = self.judge.validate(points)
                self.assertFalse(result.accepted)
                self.assertIsNone(result.distance)
                self.assertIn("过短", result.reason)

    def test_exact_threshold_and_longer_strokes_proceed_without_a_fake_shape_result(self):
        for points in (((0.0, 0.0), (0.05, 0.0)), ((0.0, 0.0), (1.0, 0.0))):
            with self.subTest(points=points):
                self.assertIsNone(self.judge.validate(points))

    def test_canvas_configuration_changes_the_physical_distance(self):
        points = ((0.0, 0.0), (0.0, 0.08))
        self.assertIsNotNone(self.judge.validate(points))
        square_judge = TrajectoryJudge(CanvasSpec(width=1000, height=1000))
        self.assertIsNone(square_judge.validate(points))

    def test_invalid_coordinates_cannot_bypass_the_length_check(self):
        for point in ((float("nan"), 0.2), (0.2, float("inf")), (-0.1, 0.2),
                      (0.2, 1.1), (True, 0.2), (0.2,), None):
            with self.subTest(point=point):
                result = self.judge.validate(((0.1, 0.1), point))
                self.assertFalse(result.accepted)
                self.assertIn("坐标无效", result.reason)

    def test_threshold_must_be_positive_and_finite(self):
        for threshold in (0.0, -0.1, float("nan"), float("inf"), True, None):
            with self.subTest(threshold=threshold), self.assertRaises(ValueError):
                TrajectoryJudge(min_path_length=threshold)

    def test_rejection_is_an_immutable_value(self):
        result = self.judge.validate(())
        with self.assertRaises(FrozenInstanceError):
            result.accepted = True


class ResamplingTests(unittest.TestCase):
    def setUp(self):
        self.judge = TrajectoryJudge()

    def test_straight_line_has_equally_spaced_points(self):
        result = self.judge.resample(((0.0, 0.0), (1.0, 0.0)), n=4)
        self.assertEqual(len(result), 4)
        for point, expected_x in zip(result, (0.0, 1 / 3, 2 / 3, 1.0)):
            self.assertAlmostEqual(point[0], expected_x)
            self.assertEqual(point[1], 0.0)

    def test_repeated_points_and_rounding_keep_count_endpoints_and_input(self):
        points = [(0.0, 0.0), (0.0, 0.0), (0.1, 0.0), (0.1, 0.1)]
        original = list(points)
        result = self.judge.resample(points)
        self.assertIsInstance(result, tuple)
        self.assertEqual(len(result), 64)
        self.assertEqual(result[0], original[0])
        self.assertEqual(result[-1], original[-1])
        self.assertEqual(points, original)

    def test_invalid_counts_are_rejected(self):
        for n in (0, 1, -1, True, 2.5, None):
            with self.subTest(n=n), self.assertRaises(ValueError):
                self.judge.resample(((0.0, 0.0), (1.0, 0.0)), n)

    def test_missing_or_stationary_points_are_rejected(self):
        for points in ((), ((0.0, 0.0),), ((0.2, 0.3), (0.2, 0.3))):
            with self.subTest(points=points), self.assertRaises(ValueError):
                self.judge.resample(points)


class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.judge = TrajectoryJudge()

    def test_rotation_aligns_start_to_centroid_and_preserves_centroid(self):
        points = ((0.0, 0.0), (1.0, 1.0), (2.0, 0.0))
        rotated = self.judge.rotate_to_zero(points)
        cx = sum(x for x, y in rotated) / len(rotated)
        cy = sum(y for x, y in rotated) / len(rotated)
        self.assertAlmostEqual(cx, 1.0)
        self.assertAlmostEqual(cy, 1 / 3)
        self.assertAlmostEqual(atan2(cy - rotated[0][1], cx - rotated[0][0]), 0.0)
        for before, after in zip(points, rotated):
            self.assertAlmostEqual(hypot(before[0] - cx, before[1] - cy),
                                   hypot(after[0] - cx, after[1] - cy))

    def test_scaling_maps_width_and_height_to_reference_size(self):
        points = ((2.0, 3.0), (4.0, 3.0), (4.0, 4.0), (2.0, 4.0))
        self.assertEqual(self.judge.scale_to_square(points, size=2.0),
                         ((0.0, 0.0), (2.0, 0.0), (2.0, 2.0), (0.0, 2.0)))

    def test_scaling_handles_zero_and_rounding_sized_axes(self):
        cases = (
            (((2.0, 3.0), (4.0, 3.0)), ((0.0, 0.0), (1.0, 0.0))),
            (((2.0, 3.0), (2.0, 4.0)), ((0.0, 0.0), (0.0, 1.0))),
            (((0.0, 0.0), (1.0, 1e-16)), ((0.0, 0.0), (1.0, 0.0))),
        )
        for points, expected in cases:
            with self.subTest(points=points):
                self.assertEqual(self.judge.scale_to_square(points), expected)

    def test_translation_centers_points_and_preserves_relative_positions(self):
        points = ((1.0, 2.0), (4.0, 6.0), (2.0, 3.0))
        translated = self.judge.translate_to_origin(points)
        self.assertAlmostEqual(sum(x for x, y in translated), 0.0)
        self.assertAlmostEqual(sum(y for x, y in translated), 0.0)
        self.assertAlmostEqual(hypot(translated[1][0] - translated[0][0],
                                     translated[1][1] - translated[0][1]), 5.0)

    def test_geometry_operations_reject_empty_input(self):
        for operation in (self.judge.rotate_to_zero, self.judge.scale_to_square,
                          self.judge.translate_to_origin):
            with self.subTest(operation=operation.__name__), self.assertRaises(ValueError):
                operation(())

    def test_scaling_rejects_invalid_reference_size(self):
        for size in (0.0, -1.0, float("nan"), float("inf"), True, None):
            with self.subTest(size=size), self.assertRaises(ValueError):
                self.judge.scale_to_square(((0.0, 0.0), (1.0, 1.0)), size)


class RotationByRadiansTests(unittest.TestCase):
    def setUp(self):
        self.judge = TrajectoryJudge()

    def test_zero_angle_returns_the_same_coordinates_without_modifying_input(self):
        points = [(1.0, 2.0), (4.0, 6.0), (2.0, 3.0)]
        original = list(points)
        result = self.judge.rotate_by_radians(points, 0.0)
        self.assertIsInstance(result, tuple)
        self.assertEqual(result, tuple(original))
        self.assertEqual(points, original)

    def test_quarter_turn_uses_centroid_as_pivot(self):
        points = ((1.0, 1.0), (3.0, 1.0))
        result = self.judge.rotate_by_radians(points, pi / 2)
        for actual, expected in zip(result, ((2.0, 0.0), (2.0, 2.0))):
            self.assertAlmostEqual(actual[0], expected[0])
            self.assertAlmostEqual(actual[1], expected[1])

    def test_rotation_preserves_centroid_distances_and_can_be_reversed(self):
        points = ((1.0, 2.0), (4.0, 6.0), (2.0, 3.0))
        rotated = self.judge.rotate_by_radians(points, 0.7)
        self.assertAlmostEqual(sum(x for x, y in rotated), sum(x for x, y in points))
        self.assertAlmostEqual(sum(y for x, y in rotated), sum(y for x, y in points))
        self.assertAlmostEqual(hypot(rotated[1][0] - rotated[0][0],
                                     rotated[1][1] - rotated[0][1]), 5.0)
        restored = self.judge.rotate_by_radians(rotated, -0.7)
        self.assertLess(self.judge.path_distance(points, restored), 1e-12)

    def test_empty_input_is_rejected(self):
        with self.assertRaises(ValueError):
            self.judge.rotate_by_radians((), 0.0)

    def test_nonfinite_or_nonnumeric_angles_are_rejected(self):
        for angle in (float("nan"), float("inf"), float("-inf"), True, None, "0"):
            with self.subTest(angle=angle), self.assertRaises(ValueError):
                self.judge.rotate_by_radians(((0.0, 0.0), (1.0, 1.0)), angle)


class PathDistanceTests(unittest.TestCase):
    def setUp(self):
        self.judge = TrajectoryJudge()

    def test_identical_paths_and_known_offset(self):
        points = ((0.0, 0.0), (1.0, 0.0))
        shifted = ((0.0, 1.0), (1.0, 1.0))
        self.assertEqual(self.judge.path_distance(points, points), 0.0)
        self.assertEqual(self.judge.path_distance(points, shifted), 1.0)
        self.assertEqual(self.judge.path_distance(shifted, points), 1.0)

    def test_empty_or_unequal_paths_are_rejected(self):
        for a, b in (((), ()), (((0.0, 0.0),), ()),
                     (((0.0, 0.0),), ((0.0, 0.0), (1.0, 1.0)))):
            with self.subTest(a=a, b=b), self.assertRaises(ValueError):
                self.judge.path_distance(a, b)


class PreprocessingTests(unittest.TestCase):
    def setUp(self):
        self.judge = TrajectoryJudge(CanvasSpec(width=1000, height=1000))
        self.points = ((0.1, 0.2), (0.8, 0.25), (0.65, 0.85), (0.1, 0.2))

    def test_result_is_centered_finite_and_keeps_original_stroke(self):
        points = list(self.points)
        result = self.judge.preprocess(points)
        self.assertIsInstance(result, tuple)
        self.assertEqual(len(result), 64)
        self.assertEqual(points, list(self.points))
        self.assertTrue(all(isfinite(value) for point in result for value in point))
        for axis in (0, 1):
            self.assertAlmostEqual(sum(point[axis] for point in result) / len(result), 0.0)
            self.assertAlmostEqual(max(p[axis] for p in result) - min(p[axis] for p in result), 1.0)

    def test_closed_shape_is_invariant_to_rotation_translation_and_uniform_scale(self):
        angle = 1.1
        transformed = tuple(
            (0.45 + 0.6 * ((x - 0.5) * cos(angle) - (y - 0.5) * sin(angle)),
             0.55 + 0.6 * ((x - 0.5) * sin(angle) + (y - 0.5) * cos(angle)))
            for x, y in self.points
        )
        a = self.judge.preprocess(self.points)
        b = self.judge.preprocess(transformed)
        self.assertLess(self.judge.path_distance(a, b), 1e-10)

    def test_canvas_aspect_correction_matches_same_physical_stroke(self):
        wide_judge = TrajectoryJudge(CanvasSpec(width=1000, height=500))
        square_canvas_points = tuple((x, y * 0.5) for x, y in self.points)
        a = wide_judge.preprocess(self.points)
        b = self.judge.preprocess(square_canvas_points)
        self.assertLess(self.judge.path_distance(a, b), 1e-10)

    def test_straight_strokes_remain_lines_after_rotation_and_scaling(self):
        for end in ((0.9, 0.2), (0.2, 0.9), (0.9, 0.9)):
            with self.subTest(end=end):
                result = self.judge.preprocess(((0.2, 0.2), end))
                self.assertEqual(len(result), 64)
                self.assertTrue(all(abs(y) < 1e-12 for x, y in result))
                self.assertAlmostEqual(max(x for x, y in result) - min(x for x, y in result), 1.0)

    def test_invalid_strokes_are_rejected_before_normalizing_their_size(self):
        for points in ((), ((0.4, 0.5),), ((0.4, 0.5), (0.401, 0.501)),
                       ((0.4, 0.5), (0.4, 0.5)), ((0.4, 0.5), (float("nan"), 0.5)),
                       ((0.4, 0.5), (1.1, 0.5))):
            with self.subTest(points=points), self.assertRaises(ValueError):
                self.judge.preprocess(points)

    def test_custom_point_count_and_reference_size(self):
        result = self.judge.preprocess(self.points, n=32, size=2.0)
        self.assertEqual(len(result), 32)
        for axis in (0, 1):
            self.assertAlmostEqual(sum(p[axis] for p in result), 0.0)
            self.assertAlmostEqual(max(p[axis] for p in result) - min(p[axis] for p in result), 2.0)


class ControllerRejectionTests(unittest.TestCase):
    def setUp(self):
        self.controller = InteractionController()
        self.controller.handle_action(UserAction.TOGGLE_MODE)

    def test_finishing_a_short_stroke_returns_to_idle_and_allows_a_new_stroke(self):
        for hand in (frame(0.0, Pose.PINCH), frame(0.2, Pose.PINCH),
                     frame(0.25, Pose.OPEN_HAND), frame(0.35, Pose.OPEN_HAND)):
            self.assertEqual(self.controller.update(hand), [])
        self.assertEqual(self.controller.snapshot().state, InteractionState.IDLE)
        self.assertIsNone(self.controller.pending_trajectory)
        self.assertEqual(self.controller.recorder.snapshot(), ())
        self.assertIn("点数不足", self.controller.snapshot().message)

        self.controller.update(frame(0.4, Pose.PINCH))
        self.controller.update(frame(0.6, Pose.PINCH))
        self.assertEqual(self.controller.snapshot().state, InteractionState.RECORDING)

    def test_two_points_with_tiny_movement_are_rejected_when_released(self):
        for hand in (frame(0.0, Pose.PINCH), frame(0.2, Pose.PINCH),
                     frame(0.23, Pose.PINCH, (0.401, 0.501)),
                     frame(0.25, Pose.OPEN_HAND), frame(0.35, Pose.OPEN_HAND)):
            self.controller.update(hand)
        self.assertEqual(self.controller.snapshot().state, InteractionState.IDLE)
        self.assertIsNone(self.controller.pending_trajectory)
        self.assertIn("过短", self.controller.snapshot().message)

    def test_long_enough_stroke_remains_pending_for_future_template_matching(self):
        for hand in (frame(0.0, Pose.PINCH), frame(0.2, Pose.PINCH),
                     frame(0.23, Pose.PINCH, (0.6, 0.7)),
                     frame(0.25, Pose.OPEN_HAND), frame(0.35, Pose.OPEN_HAND)):
            self.controller.update(hand)
        self.assertEqual(self.controller.snapshot().state, InteractionState.JUDGING)
        self.assertEqual(self.controller.pending_trajectory, ((0.4, 0.5), (0.6, 0.7)))
