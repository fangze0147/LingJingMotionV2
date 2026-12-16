import json
from math import nan
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from common.contracts import CanvasSpec
from interaction.template_capture import TemplateCapture, normalize_mouse_point
from interaction.trajectory_templates import TemplateLibrary, generate_builtin_templates, load_templates


class MouseCoordinatesTests(unittest.TestCase):
    def test_pixel_positions_become_normalized_points(self):
        self.assertEqual(normalize_mouse_point(200, 225, 800, 450), (0.25, 0.5))
        self.assertEqual(normalize_mouse_point(0, 0, 800, 450), (0.0, 0.0))
        self.assertEqual(normalize_mouse_point(800, 450, 800, 450), (1.0, 1.0))

    def test_outside_or_nonfinite_positions_do_not_become_stroke_points(self):
        for x, y in ((-1, 0), (801, 0), (0, -1), (0, 451), (nan, 0)):
            with self.subTest(point=(x, y)):
                self.assertIsNone(normalize_mouse_point(x, y, 800, 450))
        with self.assertRaises(ValueError):
            normalize_mouse_point(0, 0, 0, 450)


class TemplateCaptureTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory(prefix="lingjing_capture_")
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "templates.json"
        self.capture = TemplateCapture(self.path)
        self.sample = generate_builtin_templates()[0]

    def draw_sample(self, capture=None):
        capture = capture if capture is not None else self.capture
        capture.begin(self.sample.raw_points[0])
        for point in self.sample.raw_points[1:-1]:
            capture.append(point)
        capture.finish(self.sample.raw_points[-1])

    def test_press_move_release_records_one_complete_stroke(self):
        self.capture.begin((0.2, 0.3))
        self.capture.append((0.2, 0.3))
        self.capture.append((0.4, 0.5))
        self.assertTrue(self.capture.is_drawing)
        snapshot = self.capture.raw_points
        self.capture.finish((0.6, 0.7))
        self.assertFalse(self.capture.is_drawing)
        self.assertEqual(self.capture.raw_points, ((0.2, 0.3), (0.4, 0.5), (0.6, 0.7)))
        self.assertEqual(snapshot, ((0.2, 0.3), (0.4, 0.5)))

    def test_new_press_replaces_the_previous_stroke(self):
        self.draw_sample()
        self.capture.begin((0.1, 0.1))
        self.assertEqual(self.capture.raw_points, ((0.1, 0.1),))
        self.capture.clear()
        self.assertEqual(self.capture.raw_points, ())
        self.assertFalse(self.capture.is_drawing)

    def test_saved_stroke_round_trips_and_is_recognizable(self):
        self.draw_sample()
        template = self.capture.save("circle_mouse_01", "circle")
        self.assertTrue(self.capture.saved)
        self.assertEqual(template.source, "mouse")
        self.assertEqual(template.raw_points, self.sample.raw_points)
        self.assertEqual(load_templates(self.path), (template,))
        restored = TemplateCapture(self.path)
        result = restored.library.judge.recognize(self.sample.raw_points, restored.library.templates)
        self.assertTrue(result.accepted)
        self.assertEqual(result.label, "circle")
        self.assertEqual(restored.next_template_id("circle"), "circle_mouse_02")

    def test_recognizing_an_unsaved_stroke_does_not_add_or_write_a_template(self):
        self.draw_sample()
        points = self.capture.raw_points
        result = self.capture.recognize()
        self.assertTrue(result.accepted)
        self.assertEqual(result.label, "circle")
        self.assertEqual(self.capture.raw_points, points)
        self.assertEqual(self.capture.library.templates, ())
        self.assertFalse(self.capture.saved)
        self.assertFalse(self.path.exists())

    def test_recognition_reloads_the_selected_file_and_never_changes_it(self):
        points = tuple(reversed(self.sample.raw_points))
        self.capture.begin(points[0])
        for point in points[1:-1]:
            self.capture.append(point)
        self.capture.finish(points[-1])
        self.assertTrue(self.capture.recognize().accepted)
        other = TemplateLibrary(self.capture.library.judge)
        other.add_template("reverse_circle", "circle", points)
        other.save(self.path)
        original = self.path.read_bytes()
        judge = self.capture.library.judge
        with patch.object(judge, "recognize", wraps=judge.recognize) as recognize:
            result = self.capture.recognize()
        self.assertIn("reverse_circle", [t.template_id for t in recognize.call_args.args[1]])
        self.assertTrue(result.accepted)
        self.assertEqual(result.label, "circle")
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.capture.raw_points, points)
        self.assertFalse(self.capture.saved)

    def test_recognition_after_saving_keeps_the_saved_flag_and_file_unchanged(self):
        self.draw_sample()
        self.capture.save("circle_mouse_01", "circle")
        original = self.path.read_bytes()
        self.assertTrue(self.capture.recognize().accepted)
        self.assertTrue(self.capture.saved)
        self.assertEqual(self.path.read_bytes(), original)

    def test_recognition_handles_empty_active_and_too_short_strokes(self):
        with self.assertRaises(ValueError):
            self.capture.recognize()
        self.capture.begin((0.5, 0.5))
        with self.assertRaisesRegex(ValueError, "松开鼠标"):
            self.capture.recognize()
        self.capture.finish((0.501, 0.501))
        result = self.capture.recognize()
        self.assertFalse(result.accepted)
        self.assertIsNone(result.distance)
        self.assertFalse(self.path.exists())

    def test_saving_the_same_stroke_twice_does_not_duplicate_it(self):
        self.draw_sample()
        self.capture.save("circle_mouse_01", "circle")
        original = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "已经保存"):
            self.capture.save("circle_mouse_02", "circle")
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(len(self.capture.library.templates), 1)

    def test_redrawing_preserves_previously_saved_templates(self):
        self.draw_sample()
        self.capture.save("circle_mouse_01", "circle")
        self.capture.clear()
        self.draw_sample()
        self.capture.save("circle_mouse_02", "circle")
        self.assertEqual(len(load_templates(self.path)), 2)

    def test_empty_active_and_short_strokes_are_not_saved(self):
        with self.assertRaises(ValueError):
            self.capture.save("empty", "circle")
        self.capture.begin((0.5, 0.5))
        with self.assertRaisesRegex(ValueError, "松开鼠标"):
            self.capture.save("active", "circle")
        self.capture.finish((0.501, 0.501))
        points = self.capture.raw_points
        with self.assertRaises(ValueError):
            self.capture.save("short", "circle")
        self.assertEqual(self.capture.raw_points, points)
        self.assertFalse(self.path.exists())
        self.assertFalse(self.capture.saved)

    def test_disk_failure_keeps_the_stroke_and_library_for_retry(self):
        self.draw_sample()
        points = self.capture.raw_points
        with patch.object(TemplateLibrary, "save", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.capture.save("circle_mouse_01", "circle")
        self.assertEqual(self.capture.library.templates, ())
        self.assertEqual(self.capture.raw_points, points)
        self.assertFalse(self.capture.saved)
        self.capture.save("circle_mouse_01", "circle")
        self.assertEqual(len(load_templates(self.path)), 1)

    def test_duplicate_or_invalid_names_preserve_the_saved_file_and_current_stroke(self):
        self.draw_sample()
        self.capture.save("circle_mouse_01", "circle")
        original = self.path.read_bytes()
        self.draw_sample()
        for template_id, label in (("circle_mouse_01", "circle"), ("", "circle"),
                                   ("new", ""), ("new", "unknown")):
            with self.subTest(template_id=template_id, label=label):
                with self.assertRaises(ValueError):
                    self.capture.save(template_id, label)
                self.assertEqual(self.path.read_bytes(), original)
                self.assertFalse(self.capture.saved)

    def test_save_includes_samples_added_to_the_file_after_startup(self):
        other = TemplateCapture(self.path)
        self.draw_sample(other)
        other.save("circle_mouse_01", "circle")
        self.draw_sample()
        self.capture.save("circle_mouse_02", "circle")
        self.assertEqual(len(self.capture.library.templates), 2)
        self.assertEqual(len(load_templates(self.path)), 2)

    def test_invalid_existing_file_is_not_overwritten(self):
        self.path.write_text("{broken", encoding="utf-8")
        with self.assertRaises(ValueError):
            TemplateCapture(self.path)
        self.draw_sample()
        with self.assertRaises(ValueError):
            self.capture.save("new", "circle")
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{broken")
        self.assertFalse(self.capture.saved)

    def test_canvas_metadata_is_saved_and_checked_on_reopening(self):
        canvas = CanvasSpec(width=800, height=800)
        capture = TemplateCapture(self.path, canvas)
        self.draw_sample(capture)
        capture.save("circle_mouse_01", "circle")
        document = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(document["canvas"], {"width": 800, "height": 800})
        with self.assertRaisesRegex(ValueError, "canvas"):
            TemplateCapture(self.path)
        self.assertEqual(len(TemplateCapture(self.path, canvas).library.templates), 1)


if __name__ == "__main__":
    unittest.main()
