"""演示版预览合成、截图及输入循环验证，不连接真人摄像头。"""

import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from common.contracts import CanvasSpec, ControllerSnapshot, HandState, HudState

HAS_PREVIEW_DEPS = all(importlib.util.find_spec(name) for name in ("pygame", "numpy"))
if HAS_PREVIEW_DEPS:
    import numpy as np
    import pygame
    from main import demo_recording as demo
    from perception.camera import CameraSample
    from rendering.camera_preview import CameraPreview
    from rendering.pygame_renderer import BACKGROUND


@unittest.skipUnless(HAS_PREVIEW_DEPS, "Install perception and rendering requirements")
class DemoRecordingTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, SDL_VIDEODRIVER="dummy")
        env.start()
        self.addCleanup(env.stop)
        pygame.font.init()
        self.addCleanup(pygame.quit)

    def frame(self, bgr):
        frame = np.empty((120, 160, 3), dtype=np.uint8)
        frame[:] = bgr
        return frame

    def test_preview_keeps_direction_color_and_aspect_ratio(self):
        canvas = CanvasSpec(1280, 720)
        preview = CameraPreview(canvas, pygame.font.Font(None, 20))
        frame = self.frame((0, 0, 255))
        frame[:, 80:] = (255, 0, 0)
        preview.update_frame(frame, 10.)
        # 修改采集缓冲区后，上一帧显示仍应保持完整。
        frame[:] = 0
        surface = pygame.Surface((canvas.width, canvas.height))
        preview.draw(surface, 10.1)
        area = preview.image_rect(surface)
        self.assertEqual(surface.get_at((area.centerx-60, area.centery))[:3], (255, 0, 0))
        self.assertEqual(surface.get_at((area.centerx+60, area.centery))[:3], (0, 0, 255))
        # 4:3 图像装入 16:9 小窗：左右留边，不能拉伸。
        self.assertEqual(surface.get_at((area.left+5, area.centery))[:3], (2, 5, 12))
        self.assertEqual(area.bottom, canvas.height-24)

    def test_capture_contains_preview_and_toggle_removes_it(self):
        renderer = demo.DemoRenderer(CanvasSpec(1280, 720))
        self.addCleanup(renderer.close)
        renderer.preview.update_frame(self.frame((40, 170, 220)), 10.)
        hud = HudState(ControllerSnapshot(paused=True))
        renderer.draw(hud, now=10.1)
        point = renderer.preview.image_rect(pygame.Surface((1280, 720))).center
        with TemporaryDirectory() as directory:
            included = renderer.capture(Path(directory)/"included.png", include_hud=True)
            artwork = renderer.capture(Path(directory)/"artwork.png", include_hud=False)
            self.assertEqual(pygame.image.load(str(included)).get_at(point)[:3], (220, 170, 40))
            self.assertEqual(pygame.image.load(str(artwork)).get_at(point)[:3], BACKGROUND)
            renderer.preview.visible = False
            renderer.draw(hud, now=10.2)
            hidden = renderer.capture(Path(directory)/"hidden.png", include_hud=True)
            self.assertEqual(pygame.image.load(str(hidden)).get_at(point)[:3], BACKGROUND)

    def test_loop_displays_invalid_hand_frames_and_updates_preview_while_paused(self):
        source = Mock()
        source.read.side_effect = AssertionError("read and read_sample consume the same slot")
        source.read_sample.side_effect = [
            CameraSample(HandState(100., False), self.frame((0, 0, 255)), ()),
            None,
            CameraSample(HandState(100.1, False), self.frame((255, 0, 0)), ()),
        ]
        clock = Mock()
        clock.get_fps.return_value = 60.
        events = [[], [], [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE),
                           pygame.event.Event(pygame.KEYDOWN, key=pygame.K_s)],
                  [pygame.event.Event(pygame.QUIT)]]
        renderers = []
        actual_renderer = demo.DemoRenderer

        def create_renderer(*args, **kwargs):
            renderer = actual_renderer(*args, **kwargs)
            renderers.append(renderer)
            return renderer

        with TemporaryDirectory() as directory, \
             patch.object(demo, "OUTPUT_DIRECTORY", Path(directory)), \
             patch.object(demo, "CameraSource", return_value=source) as factory, \
             patch.object(demo, "DemoRenderer", side_effect=create_renderer), \
             patch.object(demo.time, "monotonic", side_effect=[100., 100., 100.05, 100.1]), \
             patch.object(pygame.time, "Clock", return_value=clock), \
             patch.object(pygame.event, "get", side_effect=events):
            self.assertEqual(demo.run(SimpleNamespace(mode="free", camera=1, backend="dshow")), 0)
            saved, = Path(directory).glob("*.png")
            info = json.loads(saved.with_suffix(".json").read_text(encoding="utf-8"))
            self.assertEqual(info["frame_id"], 3)
            self.assertTrue(info["paused"])
            self.assertTrue(info["preview_has_frame"])
            self.assertEqual(info["particle_count"], 0)
            self.assertEqual(pygame.image.load(str(saved)).get_at((184, 606))[:3], (0, 0, 255))
        self.assertEqual(source.read_sample.call_count, 3)
        source.read.assert_not_called()
        source.close.assert_called_once()
        factory.assert_called_once_with(canvas=CanvasSpec(1280, 720), camera=1, backend="dshow")
        self.assertTrue(renderers[0]._closed)
        self.assertFalse(pygame.display.get_init())

    def test_device_error_releases_source_renderer_and_window(self):
        source = Mock()
        source.read_sample.side_effect = RuntimeError("camera disconnected")
        with patch.object(demo, "CameraSource", return_value=source), \
             patch.object(pygame.event, "get", return_value=[]), \
             patch.object(demo.DemoRenderer, "close", autospec=True) as close:
            with self.assertRaisesRegex(RuntimeError, "camera disconnected"):
                demo.run(SimpleNamespace(mode="spell", camera=0, backend="auto"))
            close.assert_called_once()
        source.close.assert_called_once()
        self.assertFalse(pygame.display.get_init())


if __name__ == "__main__":
    unittest.main()
