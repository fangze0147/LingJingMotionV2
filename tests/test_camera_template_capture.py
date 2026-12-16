import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from common.contracts import HandState, Pose
from interaction.camera_template_capture import CameraTemplateCapture
from interaction.trajectory_templates import TemplateLibrary, load_default_templates, load_templates, write_builtin_templates


class CameraTemplateCaptureTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.builtin = write_builtin_templates(self.root / 'builtin.json')
        self.path = self.root / 'camera.json'
        self.capture = CameraTemplateCapture(self.path, template_directory=self.root)

    def draw(self):
        c = self.capture
        points = c.library.judge.resample(self.builtin[3].raw_points, 32)
        samples = [(p, Pose.PINCH) for p in (points[0],) * 10 + points]
        samples += [(points[-1], Pose.OPEN_HAND)] * 6
        finished = 0
        for i, (point, pose) in enumerate(samples):
            hand = HandState(i*.05, True, pose=pose, position=point, pinch_position=point)
            finished += c.update(hand, hand.timestamp)
        self.assertEqual(finished, 1)
        self.assertTrue(c.completed)
        return c.raw_points

    def test_records_real_controller_output_then_freezes_until_explicit_clear(self):
        points = self.draw()
        self.assertTrue(self.capture.controller.paused)
        self.assertEqual(self.capture.recognize().label, 's')
        self.capture.update(HandState(4., False), 4.)
        self.assertEqual(self.capture.raw_points, points)
        self.capture.clear()
        self.assertFalse(self.capture.completed)
        self.assertFalse(self.capture.controller.paused)

    def test_camera_sample_saves_separately_and_is_loaded_by_default(self):
        mouse = TemplateLibrary(self.capture.library.judge)
        mouse.add_template('mouse_circle', 'circle', self.builtin[0].raw_points, source_str='mouse')
        mouse.save(self.root / 'custom.json')
        original_mouse = (self.root / 'custom.json').read_bytes()
        points = self.draw()
        name = self.capture.next_template_id('s')
        self.assertEqual(name, 's_camera_01')
        template = self.capture.save(name, 's')
        self.assertEqual(template.source, 'camera')
        self.assertEqual(template.raw_points, points)
        merged = load_default_templates(self.capture.library.judge, directory=self.root)
        self.assertEqual(len(merged), 6)
        self.assertEqual(merged[-1], template)
        self.assertEqual((self.root / 'custom.json').read_bytes(), original_mouse)

    def test_evaluation_stroke_cannot_also_become_a_training_template(self):
        self.draw()
        path = self.capture.save_evaluation('s', self.root / 'evaluation')
        self.assertEqual(load_templates(path)[0].source, 'camera_evaluation')
        self.assertFalse(self.path.exists())
        self.assertEqual(len(self.capture.matching_templates()), 4)
        with self.assertRaises(ValueError):
            self.capture.save('leaked_test', 's')

    def test_training_stroke_cannot_be_saved_as_an_independent_test(self):
        self.draw()
        self.capture.save('s_camera_01', 's')
        with self.assertRaises(ValueError):
            self.capture.save_evaluation('s', self.root / 'evaluation')

    def test_disk_failure_preserves_the_unsaved_stroke_for_retry(self):
        points = self.draw()
        with patch.object(TemplateLibrary, 'save', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.capture.save('s_camera_01', 's')
        self.assertFalse(self.capture.saved)
        self.assertEqual(self.capture.raw_points, points)
        self.capture.save('s_camera_01', 's')

    def test_corrupt_or_duplicate_camera_file_is_not_silently_ignored(self):
        self.path.write_text('{broken', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'camera.json'):
            self.capture.matching_templates()
        self.assertEqual(self.path.read_text(encoding='utf-8'), '{broken')
        self.path.unlink()
        camera = TemplateLibrary(self.capture.library.judge)
        t = self.builtin[0]
        camera.add_template(t.template_id, t.label, t.raw_points, source_str='camera')
        camera.save(self.path)
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            self.capture.matching_templates()

    def test_selected_camera_file_does_not_replace_the_mouse_file(self):
        self.draw()
        self.capture.save('s_camera_01', 's')
        combined = load_default_templates(self.capture.library.judge, directory=self.root,
                                         custom_path=self.path, camera_path=self.path)
        self.assertEqual(len(combined), 5)
        self.assertEqual(json.loads(self.path.read_text(encoding='utf-8'))['source'], 'camera')
