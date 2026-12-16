from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from common.contracts import CanvasSpec
from interaction.trajectory_judge import TrajectoryJudge
from interaction.trajectory_templates import (
    TemplateLibrary,
    generate_builtin_templates,
    load_templates,
)


class TemplateLibraryTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory(prefix="lingjing_library_")
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "custom" / "templates.json"
        self.judge = TrajectoryJudge()
        self.library = TemplateLibrary(self.judge)
        self.sample = generate_builtin_templates()[0]

    def add_sample(self, template_id="circle_hand_01", **kwargs):
        return self.library.add_template(
            template_id, "circle", self.sample.raw_points, **kwargs,
        )

    def test_add_returns_a_template_with_independent_raw_points(self):
        points = [list(point) for point in self.sample.raw_points]
        template = self.library.add_template("circle_hand_01", "circle", points)
        snapshot = self.library.templates
        points[0][0] = 0.0
        points.append([0.0, 0.0])
        self.assertEqual(template.raw_points, self.sample.raw_points)
        self.assertEqual(template.points, self.judge.preprocess(template.raw_points))
        self.assertEqual(template.source, "hand_drawn")
        self.assertEqual(template.drawing_hint, "")
        self.add_sample("circle_hand_02")
        self.assertEqual(snapshot, (template,))
        self.assertEqual(len(self.library.templates), 2)

    def test_duplicate_ids_are_rejected_but_labels_may_repeat(self):
        first = self.add_sample()
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.add_sample()
        second = self.add_sample("circle_hand_02")
        self.assertEqual(self.library.templates, (first, second))

    def test_invalid_add_leaves_the_library_unchanged(self):
        self.add_sample()
        original = self.library.templates
        cases = (
            {"template_id": ""}, {"label": ""}, {"label": "unknown"},
            {"drawing_hint": None}, {"source_str": ""},
            {"raw_points": None}, {"raw_points": [1, 2]},
            {"raw_points": [(0.5, 0.5)]},
            {"raw_points": [(0.1, 0.1), (float("nan"), 0.5)]},
            {"raw_points": [(0.1, 0.1), (1.1, 0.5)]},
        )
        for overrides in cases:
            with self.subTest(overrides=overrides):
                arguments = {"template_id": "new", "label": "circle",
                             "raw_points": self.sample.raw_points}
                arguments.update(overrides)
                with self.assertRaises(ValueError):
                    self.library.add_template(**arguments)
                self.assertEqual(self.library.templates, original)

    def test_save_load_preserves_unicode_raw_points_canvas_and_processed_result(self):
        canvas = CanvasSpec(width=800, height=600)
        judge = TrajectoryJudge(canvas)
        library = TemplateLibrary(judge)
        sample = generate_builtin_templates(canvas)[0]
        template = library.add_template(
            "圆形_手绘_01", "circle", sample.raw_points, "顺时针绘制",
        )
        library.save(self.path)
        document = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(document["schema_version"], 1)
        self.assertEqual(document["canvas"], {"width": 800, "height": 600})
        self.assertEqual(document["source"], "hand_drawn")
        entry = document["templates"][0]
        self.assertEqual(entry["points"], [list(point) for point in sample.raw_points])
        self.assertNotIn("processed_points", entry)
        self.assertEqual(len(entry["points"]), len(sample.raw_points))

        restored = TemplateLibrary(judge)
        restored.load(self.path)
        self.assertEqual(restored.templates, (template,))
        self.assertEqual(load_templates(self.path, judge), restored.templates)
        result = judge.recognize(sample.raw_points, restored.templates)
        self.assertTrue(result.accepted)
        self.assertEqual(result.label, "circle")

    def test_mixed_sources_survive_save_and_load(self):
        self.add_sample("circle_generated_01", source_str="synthetic")
        self.add_sample("circle_hand_01")
        self.library.save(self.path)
        document = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(document["source"], "mixed")
        self.assertEqual([entry["source"] for entry in document["templates"]],
                         ["synthetic", "hand_drawn"])
        restored = TemplateLibrary(self.judge)
        restored.load(self.path)
        self.assertEqual(restored.templates, self.library.templates)

    def test_legacy_file_without_entry_sources_still_loads(self):
        builtin = Path(__file__).resolve().parents[1] / "data/templates/builtin.json"
        self.library.load(builtin)
        self.assertEqual(self.library.templates, generate_builtin_templates())

    def test_empty_library_cannot_create_or_overwrite_a_file(self):
        with self.assertRaisesRegex(ValueError, "At least one"):
            self.library.save(self.path)
        self.assertFalse(self.path.exists())
        self.add_sample()
        self.library.save(self.path)
        original = self.path.read_bytes()
        empty = TemplateLibrary(self.judge)
        with self.assertRaises(ValueError):
            empty.save(self.path, overwrite=True)
        self.assertEqual(self.path.read_bytes(), original)

    def test_existing_file_is_kept_until_overwrite_is_requested(self):
        self.add_sample()
        self.library.save(self.path)
        original = self.path.read_bytes()
        self.add_sample("circle_hand_02")
        with self.assertRaises(FileExistsError):
            self.library.save(self.path)
        self.assertEqual(self.path.read_bytes(), original)
        self.library.save(self.path, overwrite=True)
        self.assertEqual(load_templates(self.path), self.library.templates)

    def test_failed_overwrite_preserves_the_file_and_cleans_temporary_output(self):
        self.add_sample()
        self.library.save(self.path)
        original = self.path.read_bytes()
        self.add_sample("circle_hand_02")
        with patch("interaction.trajectory_templates.Path.replace",
                   side_effect=OSError("replace failed")):
            with self.assertRaisesRegex(OSError, "replace failed"):
                self.library.save(self.path, overwrite=True)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_load_replaces_the_current_library_after_success(self):
        template = self.add_sample()
        self.library.save(self.path)
        other = TemplateLibrary(self.judge)
        other.add_template("old", "lightning", generate_builtin_templates()[1].raw_points)
        other.load(self.path)
        self.assertEqual(other.templates, (template,))

    def test_invalid_load_never_partially_replaces_the_current_library(self):
        self.add_sample()
        self.library.save(self.path)
        document = json.loads(self.path.read_text(encoding="utf-8"))
        duplicate = deepcopy(document)
        duplicate["templates"].append(deepcopy(duplicate["templates"][0]))
        invalid_last = deepcopy(document)
        invalid_last["templates"].append({
            "id": "bad", "label": "circle", "points": [[0.5, 0.5]],
        })
        invalid_source = deepcopy(document)
        invalid_source["templates"][0]["source"] = None
        unknown_label = deepcopy(document)
        unknown_label["templates"][0]["label"] = "unknown"
        original = self.library.templates
        for invalid in (duplicate, invalid_last, invalid_source, unknown_label):
            with self.subTest(document=invalid):
                self.path.write_text(json.dumps(invalid), encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.library.load(self.path)
                self.assertEqual(self.library.templates, original)
        self.path.write_text("{broken json", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.library.load(self.path)
        self.assertEqual(self.library.templates, original)
        with self.assertRaises(FileNotFoundError):
            self.library.load(self.path.with_name("missing.json"))
        self.assertEqual(self.library.templates, original)

    def test_canvas_mismatch_keeps_existing_templates(self):
        square = CanvasSpec(width=800, height=800)
        library = TemplateLibrary(TrajectoryJudge(square))
        library.add_template("square_canvas_circle", "circle",
                             generate_builtin_templates(square)[0].raw_points)
        library.save(self.path)
        self.add_sample()
        original = self.library.templates
        with self.assertRaisesRegex(ValueError, "canvas"):
            self.library.load(self.path)
        self.assertEqual(self.library.templates, original)


if __name__ == "__main__":
    unittest.main()
