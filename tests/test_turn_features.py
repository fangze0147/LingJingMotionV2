"""验证转角特征、复核边界和独立评估的计分规则。"""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from demos.evaluate_spells import compare, held_out_queries
from interaction.trajectory_judge import TrajectoryJudge
from interaction.trajectory_templates import TemplateLibrary, generate_builtin_templates


def judge(mode):
    return TrajectoryJudge(max_match_distance=.12, min_match_margin=.015, turn_mode=mode)


class TurnReviewTests(unittest.TestCase):
    def setUp(self):
        self.templates = generate_builtin_templates()
        self.circle, self.bolt, self.spiral, self.s = self.templates

    def test_reverse_stroke_preserves_turn_evidence_and_alignment(self):
        describe = judge("dtw").describe_turns
        bolt = describe(self.bolt.raw_points)
        curve = describe(self.s.raw_points)
        reverse = describe(self.bolt.raw_points[::-1])
        self.assertGreater(bolt.paired_peak, curve.paired_peak)
        self.assertGreater(bolt.concentration, curve.concentration)
        self.assertAlmostEqual(bolt.distance(reverse), 0.)
        self.assertAlmostEqual(bolt.alignment_distance(reverse), 0.)
        self.assertGreater(bolt.alignment_distance(curve), .1)

    def test_dtw_can_align_nearby_corners_but_not_arbitrarily_distant_ones(self):
        base = judge("dtw").describe_turns(self.bolt.raw_points)
        def shifted(offset):
            angles = [0.] * 58
            angles[14 + offset], angles[38 + offset] = -.8, .7
            return replace(base, angles=tuple(angles))
        original = shifted(0)
        self.assertLess(original.alignment_distance(shifted(3)),
                        original.alignment_distance(shifted(10)))
        self.assertGreater(original.alignment_distance(shifted(3)), 0.)

    def test_line_and_single_hook_do_not_have_paired_peaks(self):
        describe = judge("geometry").describe_turns
        line = describe(((.1, .1), (.1, .1), (.9, .9)))
        self.assertEqual((line.paired_peak, line.concentration), (0., 0.))
        hook = describe(((.1, .1), (.3, .1), (.24, .18)))
        self.assertAlmostEqual(hook.paired_peak, 0.)

    def test_sharp_ambiguous_stroke_is_recovered_in_both_directions(self):
        points = ((.59, .17), (.42, .42), (.56, .5), (.41, .83))
        self.assertFalse(judge("off").recognize(points, self.templates).accepted)
        for mode in ("geometry", "dtw"):
            for stroke in (points, points[::-1]):
                result = judge(mode).recognize(stroke, self.templates)
                self.assertTrue(result.accepted)
                self.assertEqual(result.label, "lightning")
                self.assertLessEqual(result.distance, .12)

    def test_same_stroke_under_two_labels_still_rejected(self):
        conflict = replace(self.s, label="lightning", template_id="duplicate")
        for mode in ("geometry", "dtw"):
            self.assertFalse(judge(mode).recognize(self.s.raw_points, (self.s, conflict)).accepted)

    def test_distant_shapes_and_non_target_classes_keep_baseline_decision(self):
        baseline, enhanced = judge("off"), judge("dtw")
        for points in (self.circle.raw_points, self.spiral.raw_points, ((0., .3), (.9, .3))):
            self.assertEqual(enhanced.recognize(points, self.templates),
                             baseline.recognize(points, self.templates))

    def test_revised_winner_cannot_bypass_third_class_margin_or_distance_limit(self):
        for mode in ("geometry", "dtw"):
            classifier = judge(mode)
            for scores in ((.05, .08, .085), (.115, .121, .3)):
                with patch.object(classifier, "golden_angle_search",
                                  side_effect=[d for d in scores for _ in range(2)]):
                    result = classifier.recognize(self.bolt.raw_points,
                                                  (self.s, self.bolt, self.circle))
                self.assertFalse(result.accepted)

    def test_evaluation_counts_rejections_and_excludes_reverse_copies(self):
        line = replace(self.s, raw_points=((.1, .1), (.9, .1)), template_id="line")
        query = replace(self.s, template_id="reversed", raw_points=self.s.raw_points[::-1])
        with self.assertRaises(ValueError):
            compare([query], self.templates)
        case = compare([query, line], self.templates, leave_one_out=True, repeats=2)
        self.assertEqual(case["rows"][0]["references"], 3)
        for result in case["summary"].values():
            self.assertEqual(result["total"], 2)
            self.assertGreaterEqual(result["rejected"], 1)
            self.assertEqual(result["accuracy"], result["correct"]/2)

    def test_external_test_requires_new_strokes_and_evaluation_source(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            with self.assertRaises(ValueError):
                held_out_queries(directory, self.templates)
            path = directory / "sample.json"
            for source, points in (("mouse", ((.1, .3), (.4, .2))),
                                   ("camera_evaluation", self.s.raw_points[::-1])):
                library = TemplateLibrary(judge("off"))
                library.add_template("other", "s", points, source_str=source)
                library.save(path, overwrite=True)
                with self.assertRaises(ValueError):
                    held_out_queries(directory, self.templates)
            library = TemplateLibrary(judge("off"))
            library.add_template("novel", "s", self.s.raw_points[1:], source_str="camera_evaluation")
            library.save(path, overwrite=True)
            self.assertEqual(len(held_out_queries(directory, self.templates)), 1)
