from dataclasses import replace
from math import cos, pi, radians, sin
import unittest
from unittest.mock import patch
from dataclasses import replace

from interaction.trajectory_judge import RecognitionResult, TrajectoryJudge
from interaction.trajectory_templates import generate_builtin_templates


class GoldenAngleSearchTests(unittest.TestCase):
    def setUp(self):
        self.judge = TrajectoryJudge()
        self.points = ((-0.5, 0.0), (0.5, 0.0))

    def test_known_rotation_is_found_within_angular_precision(self):
        for angle in (0.0, 0.3, -0.6):
            with self.subTest(angle=angle):
                template = self.judge.rotate_by_radians(self.points, angle)
                distance = self.judge.golden_angle_search(self.points, template)
                self.assertLess(distance, 0.01)

    def test_best_distance_stays_inside_configured_search_range(self):
        template = self.judge.rotate_by_radians(self.points, pi / 2)
        distance = self.judge.golden_angle_search(self.points, template)
        # 两端距重心各 0.5，90° 目标与搜索边界的最小角差为 45°。
        boundary_distance = sin(radians(45.0) / 2)
        self.assertGreaterEqual(distance, boundary_distance - 1e-12)
        self.assertLess(distance, boundary_distance + 0.02)

    def test_search_reuses_previous_distance_evaluations(self):
        with patch.object(self.judge, "distance_by_angle", wraps=self.judge.distance_by_angle) as evaluate:
            self.judge.golden_angle_search(self.points, self.points)
        angles = [call.args[2] for call in evaluate.call_args_list]
        self.assertEqual(len(angles), len(set(angles)))
        self.assertLessEqual(len(angles), 12)


class RecognitionTests(unittest.TestCase):
    def setUp(self):
        self.judge = TrajectoryJudge()
        self.templates = generate_builtin_templates(self.judge.canvas)

    def test_all_four_classes_are_recognized_without_changing_raw_strokes(self):
        for template in self.templates:
            with self.subTest(label=template.label):
                points = list(template.raw_points)
                original = list(points)
                result = self.judge.recognize(points, self.templates)
                self.assertIsInstance(result, RecognitionResult)
                self.assertTrue(result.accepted)
                self.assertEqual(result.label, template.label)
                self.assertLess(result.distance, 0.01)
                self.assertEqual(points, original)

    def test_lightning_and_s_can_be_drawn_in_reverse(self):
        for template in self.templates:
            if template.label not in ('lightning', 's'):
                continue
            with self.subTest(label=template.label):
                points = list(reversed(template.raw_points))
                original = list(points)
                result = self.judge.recognize(points, self.templates)
                self.assertTrue(result.accepted)
                self.assertEqual(result.label, template.label)
                self.assertLess(result.distance, .01)
                self.assertEqual(points, original)

    def test_close_scores_from_different_classes_are_rejected(self):
        template = next(item for item in self.templates if item.label == 's')
        ambiguous = replace(template, template_id='ambiguous_lightning', label='lightning')
        judge = TrajectoryJudge(min_match_margin=.015)
        result = judge.recognize(template.raw_points, (template, ambiguous))
        self.assertFalse(result.accepted)
        self.assertEqual(result.label, 'unknown')
        self.assertLess(result.distance, judge.max_match_distance)
        self.assertIn('s', result.reason)
        self.assertIn('lightning', result.reason)

    def test_two_close_samples_in_one_class_do_not_count_as_ambiguity(self):
        template = self.templates[0]
        duplicate = replace(template, template_id='another_circle_sample')
        judge = TrajectoryJudge(min_match_margin=.015)
        result = judge.recognize(template.raw_points, (template, duplicate, self.templates[2]))
        self.assertTrue(result.accepted)
        self.assertEqual(result.label, template.label)

    def test_class_margin_accepts_the_boundary(self):
        judge = TrajectoryJudge(min_match_margin=.02)
        templates = self.templates[:2]
        with patch.object(judge, 'golden_angle_search', side_effect=(.05, .05, .07, .07)):
            result = judge.recognize(templates[0].raw_points, templates)
            self.assertTrue(result.accepted)
        with patch.object(judge, 'golden_angle_search', side_effect=(.05, .05, .069, .069)):
            result = judge.recognize(templates[0].raw_points, templates)
            self.assertFalse(result.accepted)

    def test_invalid_class_margins_are_rejected(self):
        for margin in (-.01, float('nan'), float('inf'), True, None):
            with self.subTest(margin=margin), self.assertRaises(ValueError):
                TrajectoryJudge(min_match_margin=margin)

    def test_rotated_translated_and_scaled_physical_strokes_keep_their_class(self):
        width, height = self.judge.canvas.width, self.judge.canvas.height
        angle = 0.65
        for template in self.templates:
            transformed = []
            for x, y in template.raw_points:
                dx, dy = (x - 0.5) * width, (y - 0.5) * height
                transformed.append((0.45 + 0.65 * (dx * cos(angle) - dy * sin(angle)) / width,
                                    0.55 + 0.65 * (dx * sin(angle) + dy * cos(angle)) / height))
            with self.subTest(label=template.label):
                result = self.judge.recognize(transformed, self.templates)
                self.assertTrue(result.accepted)
                self.assertEqual(result.label, template.label)

    def test_unrelated_long_strokes_are_rejected_with_a_distance(self):
        strokes = (
            ((0.2, 0.5), (0.8, 0.5)),
            tuple((0.2 if i % 2 == 0 else 0.8, 0.2 + i * 0.05) for i in range(12)),
        )
        for points in strokes:
            with self.subTest(points=points):
                result = self.judge.recognize(points, self.templates)
                self.assertFalse(result.accepted)
                self.assertEqual(result.label, "unknown")
                self.assertGreater(result.distance, self.judge.max_match_distance)

    def test_invalid_strokes_return_a_rejection_without_template_comparison(self):
        strokes = ((), ((0.5, 0.5),), ((0.5, 0.5), (0.501, 0.501)),
                   ((0.0, 0.0), (float("nan"), 0.5)), ((0.0, 0.0), (1.1, 0.5)))
        for points in strokes:
            with self.subTest(points=points):
                result = self.judge.recognize(points, self.templates)
                self.assertFalse(result.accepted)
                self.assertEqual(result.label, "unknown")
                self.assertIsNone(result.distance)
                self.assertTrue(result.reason)

    def test_empty_template_library_returns_a_clear_rejection(self):
        result = self.judge.recognize(self.templates[0].raw_points, ())
        self.assertFalse(result.accepted)
        self.assertEqual(result.label, "unknown")
        self.assertIsNone(result.distance)
        self.assertIn("模板", result.reason)

    def test_threshold_includes_the_boundary_and_rejects_larger_distances(self):
        template = self.templates[0]
        with patch.object(self.judge, "golden_angle_search", return_value=0.10):
            result = self.judge.recognize(template.raw_points, (template,))
            self.assertTrue(result.accepted)
        with patch.object(self.judge, "golden_angle_search", return_value=0.1001):
            result = self.judge.recognize(template.raw_points, (template,))
            self.assertFalse(result.accepted)
            self.assertEqual(result.label, "unknown")

    def test_acceptance_threshold_is_configurable(self):
        strict = TrajectoryJudge(max_match_distance=1e-8)
        result = strict.recognize(self.templates[0].raw_points, self.templates)
        self.assertFalse(result.accepted)
        self.assertIsNotNone(result.distance)

    def test_invalid_acceptance_thresholds_are_rejected(self):
        for value in (0.0, -0.1, float("nan"), float("inf"), True, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                TrajectoryJudge(max_match_distance=value)

    def test_multiple_samples_in_one_class_are_supported(self):
        circle = self.templates[0]
        duplicate = replace(circle, template_id="circle_sample_02")
        templates = self.templates[1:] + (duplicate, circle)
        result = self.judge.recognize(circle.raw_points, templates)
        self.assertTrue(result.accepted)
        self.assertEqual(result.label, "circle")

    def test_custom_preprocessing_parameters_work_when_both_sides_match(self):
        templates = generate_builtin_templates(n=32, size=2.0)
        for template in templates:
            with self.subTest(label=template.label):
                result = self.judge.recognize(template.raw_points, templates, n=32, size=2.0)
                self.assertTrue(result.accepted)
                self.assertEqual(result.label, template.label)

    def test_mismatched_template_point_count_and_reference_size_are_errors(self):
        for templates in (generate_builtin_templates(n=32), generate_builtin_templates(size=2.0)):
            with self.subTest(count=len(templates[0].points)), self.assertRaises(ValueError):
                self.judge.recognize(templates[0].raw_points, templates)

    def test_invalid_template_label_or_coordinates_are_configuration_errors(self):
        template = self.templates[0]
        invalid = (
            replace(template, label="unknown"),
            replace(template, points=((float("nan"), 0.0),) + template.points[1:]),
        )
        for item in invalid:
            with self.subTest(label=item.label), self.assertRaises(ValueError):
                self.judge.recognize(template.raw_points, (item,))

    def test_original_recognizer_name_is_preserved(self):
        points = self.templates[0].raw_points
        self.assertEqual(self.judge.recognizer(points, self.templates),
                         self.judge.recognize(points, self.templates))


if __name__ == "__main__":
    unittest.main()
