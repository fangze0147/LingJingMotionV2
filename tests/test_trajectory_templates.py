from copy import deepcopy
from dataclasses import FrozenInstanceError
import json
from math import hypot, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree

from common.contracts import CanvasSpec
from interaction.trajectory_judge import TrajectoryJudge
from interaction.trajectory_templates import (
    generate_builtin_templates,
    load_templates,
    write_builtin_templates,
    write_template_preview,
)


class GeneratedTemplateTests(unittest.TestCase):
    def setUp(self):
        self.canvas = CanvasSpec()
        self.templates = generate_builtin_templates(self.canvas)

    def test_four_unique_synthetic_templates_have_valid_raw_and_centered_processed_points(self):
        self.assertEqual({template.label for template in self.templates},
                         {"circle", "lightning", "spiral", "s"})
        self.assertEqual(len({template.template_id for template in self.templates}), 4)
        for template in self.templates:
            with self.subTest(label=template.label):
                self.assertEqual(template.source, "synthetic")
                self.assertTrue(template.drawing_hint)
                self.assertEqual(len(template.points), 64)
                self.assertTrue(all(isfinite(value) and 0 <= value <= 1
                                    for point in template.raw_points for value in point))
                self.assertTrue(all(isfinite(value) for point in template.points for value in point))
                self.assertAlmostEqual(sum(x for x, y in template.points), 0.0)
                self.assertAlmostEqual(sum(y for x, y in template.points), 0.0)

    def test_circle_is_closed_clockwise_and_round_in_physical_canvas_units(self):
        circle = next(template for template in self.templates if template.label == "circle")
        self.assertEqual(circle.raw_points[0], circle.raw_points[-1])
        self.assertGreater(circle.raw_points[1][0], circle.raw_points[0][0])
        radii = tuple(hypot((x - 0.5) * self.canvas.width, (y - 0.5) * self.canvas.height)
                      for x, y in circle.raw_points)
        self.assertAlmostEqual(max(radii), min(radii))

    def test_spiral_moves_inward_without_closing_and_lightning_has_opposite_turns(self):
        by_label = {template.label: template for template in self.templates}
        radii = tuple(hypot((x - 0.5) * self.canvas.width, (y - 0.5) * self.canvas.height)
                      for x, y in by_label["spiral"].raw_points)
        self.assertTrue(all(a > b for a, b in zip(radii, radii[1:])))
        lightning = by_label["lightning"].raw_points
        vectors = tuple((b[0] - a[0], b[1] - a[1]) for a, b in zip(lightning, lightning[1:]))
        turns = tuple(a[0] * b[1] - a[1] * b[0] for a, b in zip(vectors, vectors[1:]))
        self.assertLess(turns[0] * turns[1], 0.0)

    def test_templates_can_be_compared_and_their_own_label_is_nearest(self):
        judge = TrajectoryJudge(self.canvas)
        for template in self.templates:
            distances = [(judge.golden_angle_search(template.points, other.points), other.label)
                         for other in self.templates]
            self.assertEqual(min(distances)[1], template.label)

    def test_generation_is_deterministic_and_records_are_immutable(self):
        self.assertEqual(self.templates, generate_builtin_templates(self.canvas))
        with self.assertRaises(FrozenInstanceError):
            self.templates[0].label = "changed"


class TemplateFileTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory(prefix="lingjing_templates_")
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "templates.json"
        self.generated = write_builtin_templates(self.path)

    def read_document(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def write_document(self, document):
        self.path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")

    def test_file_preserves_raw_samples_and_loading_reproduces_processed_points(self):
        document = self.read_document()
        self.assertEqual(document["source"], "synthetic")
        self.assertEqual(document["canvas"], {"width": 1280, "height": 720})
        self.assertNotIn("processed_points", document["templates"][0])
        self.assertEqual(load_templates(self.path), self.generated)

    def test_generator_and_preview_keep_existing_files_by_default(self):
        original = self.path.read_bytes()
        with self.assertRaises(FileExistsError):
            write_builtin_templates(self.path)
        self.assertEqual(self.path.read_bytes(), original)
        preview = self.path.with_suffix(".svg")
        write_template_preview(preview, self.generated)
        original_preview = preview.read_bytes()
        with self.assertRaises(FileExistsError):
            write_template_preview(preview, self.generated)
        self.assertEqual(preview.read_bytes(), original_preview)

    def test_custom_canvas_is_used_and_mismatched_judge_is_rejected(self):
        canvas = CanvasSpec(width=800, height=800)
        generated = write_builtin_templates(self.path, canvas, overwrite=True)
        self.assertEqual(load_templates(self.path), generated)
        self.assertEqual(load_templates(self.path, TrajectoryJudge(canvas)), generated)
        with self.assertRaisesRegex(ValueError, "canvas"):
            load_templates(self.path, TrajectoryJudge())

    def test_loading_can_choose_point_count_and_reference_size(self):
        templates = load_templates(self.path, n=32, size=2.0)
        for template in templates:
            self.assertEqual(len(template.points), 32)
            self.assertAlmostEqual(max(x for x, y in template.points)
                                   - min(x for x, y in template.points), 2.0)

    def test_multiple_samples_with_the_same_label_are_supported(self):
        document = self.read_document()
        extra = deepcopy(document["templates"][0])
        extra["id"] = "circle_generated_02"
        document["templates"].append(extra)
        self.write_document(document)
        loaded = load_templates(self.path)
        self.assertEqual(len(loaded), 5)
        self.assertEqual(sum(template.label == "circle" for template in loaded), 2)

    def test_invalid_metadata_ids_and_points_are_rejected(self):
        original = self.read_document()
        documents = []
        for key, value in (("schema_version", 2), ("schema_version", True),
                           ("source", ""), ("canvas", {"width": 0, "height": 720}),
                           ("templates", [])):
            document = deepcopy(original)
            document[key] = value
            documents.append(document)
        duplicate = deepcopy(original)
        duplicate["templates"].append(deepcopy(duplicate["templates"][0]))
        documents.append(duplicate)
        for value in (None, [], [[0.5, 0.5]], [[0.0, 0.0], [1.1, 0.0]],
                      [[0.0, 0.0], [float("nan"), 0.5]]):
            document = deepcopy(original)
            document["templates"][0]["points"] = value
            documents.append(document)
        for index, document in enumerate(documents):
            with self.subTest(index=index):
                self.write_document(document)
                with self.assertRaises(ValueError):
                    load_templates(self.path)

    def test_preview_is_valid_svg_and_includes_all_labels(self):
        preview = self.path.with_suffix(".svg")
        write_template_preview(preview, self.generated)
        root = ElementTree.parse(preview).getroot()
        self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
        text = preview.read_text(encoding="utf-8")
        for template in self.generated:
            self.assertIn(template.label, text)
        self.assertEqual(len(root.findall(".//{http://www.w3.org/2000/svg}polyline")), 4)


if __name__ == "__main__":
    unittest.main()
