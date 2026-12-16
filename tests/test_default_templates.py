from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from common.contracts import CanvasSpec, EffectId, EffectSpec, InteractionState, Mode, Phase
from interaction.controller import InteractionController
from interaction.trajectory_judge import TrajectoryJudge
from interaction.trajectory_templates import (
    TemplateLibrary,
    load_default_templates,
    write_builtin_templates,
)


class DefaultTemplateTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory(prefix="lingjing_default_templates_")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.judge = TrajectoryJudge()
        self.builtin = write_builtin_templates(self.root / "builtin.json")
        self.extra_points = tuple(reversed(self.builtin[0].raw_points))

    def save_custom(self, template_id="circle_mouse_01", judge=None):
        library = TemplateLibrary(judge if judge is not None else self.judge)
        template = library.add_template(template_id, "circle", self.extra_points, source_str="mouse")
        library.save(self.root / "custom.json")
        return template

    def test_optional_custom_file_is_not_required(self):
        self.assertEqual(load_default_templates(self.judge, directory=self.root), self.builtin)

    def test_merging_keeps_all_samples_and_allows_repeated_labels(self):
        extra = self.save_custom()
        combined = load_default_templates(self.judge, directory=self.root)
        self.assertEqual(combined, self.builtin + (extra,))
        self.assertEqual(sum(template.label == "circle" for template in combined), 2)
        self.assertEqual(combined[-1].source, "mouse")

    def test_duplicate_ids_across_files_are_rejected(self):
        self.save_custom(template_id=self.builtin[0].template_id)
        with self.assertRaisesRegex(ValueError, "Duplicate template id across files"):
            load_default_templates(self.judge, directory=self.root)

    def test_an_explicit_custom_file_replaces_the_default_custom_path(self):
        self.save_custom()
        selected = self.root / "selected.json"
        library = TemplateLibrary(self.judge)
        extra = library.add_template("selected_circle", "circle", self.extra_points)
        library.save(selected)
        combined = load_default_templates(self.judge, directory=self.root, custom_path=selected)
        self.assertEqual(combined, self.builtin + (extra,))

    def test_selecting_the_builtin_file_does_not_load_it_twice(self):
        combined = load_default_templates(
            self.judge, directory=self.root, custom_path=self.root / "builtin.json",
        )
        self.assertEqual(combined, self.builtin)

    def test_custom_canvas_must_match_the_shared_judge(self):
        self.save_custom(judge=TrajectoryJudge(CanvasSpec(width=800, height=800)))
        with self.assertRaisesRegex(ValueError, "custom.json.*canvas"):
            load_default_templates(self.judge, directory=self.root)

    def test_invalid_custom_file_is_reported_and_never_silently_skipped(self):
        path = self.root / "custom.json"
        path.write_text("{broken", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "custom.json"):
            load_default_templates(self.judge, directory=self.root)
        self.assertEqual(path.read_text(encoding="utf-8"), "{broken")

    def test_controller_recognizes_an_additional_sample_and_emits_one_start(self):
        # 正反方向现在都可识别；本测试验证额外文件确实交给识别器。
        self.assertEqual(self.judge.recognize(self.extra_points, self.builtin).label, "circle")
        extra = self.save_custom()
        specs = (EffectSpec(EffectId.FREE_LIGHT, None), EffectSpec(EffectId.SHIELD, 1.0))
        with patch("interaction.trajectory_templates.DEFAULT_TEMPLATE_DIRECTORY", self.root):
            controller = InteractionController(effect_specs=specs)
        expected = self.builtin + (extra,)
        self.assertEqual(controller.templates, expected)
        controller.mode = Mode.SPELL
        controller.state = InteractionState.JUDGING
        controller.pending_trajectory = self.extra_points
        with patch.object(controller.trajectory_judge, "recognize",
                          wraps=controller.trajectory_judge.recognize) as recognize:
            commands = controller.tick(0.0, [])
        recognize.assert_called_once_with(self.extra_points, expected)
        self.assertEqual(len(commands), 1)
        self.assertEqual(commands[0].effect_id, EffectId.SHIELD)
        self.assertEqual(commands[0].phase, Phase.START)
        self.assertEqual(controller.state, InteractionState.PLAYING)
        self.assertIsNone(controller.pending_trajectory)
        self.assertEqual(controller.tick(0.1, []), [])
        controller.reset_session()
        self.assertEqual(controller.templates, expected)

    def test_explicit_templates_bypass_default_files_including_invalid_custom(self):
        (self.root / "custom.json").write_text("{broken", encoding="utf-8")
        with patch("interaction.trajectory_templates.DEFAULT_TEMPLATE_DIRECTORY", self.root):
            controller = InteractionController(templates=self.builtin)
            empty = InteractionController(templates=())
        self.assertEqual(controller.templates, self.builtin)
        self.assertEqual(empty.templates, ())


if __name__ == "__main__":
    unittest.main()
