from queue import Queue
from threading import Event
import time
import unittest
from unittest.mock import MagicMock, patch
from pathlib import Path
import tempfile

from common.contracts import HandState
from perception.camera import CameraBackend, CameraSample, CameraSource
from common.contracts import CanvasSpec
from perception.processing import PerceptionConfig


class FakeBackend:
    def __init__(self):
        self.queue = Queue()
        self.opened = Event()
        self.released = Event()

    def open(self):
        self.opened.set()

    def next_sample(self):
        item = self.queue.get(timeout=2)
        if isinstance(item, Exception):
            raise item
        return CameraSample(HandState(item, False), None, ())

    def close(self):
        self.released.set()


def wait_for(predicate):
    deadline = time.monotonic() + 1
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError('Worker did not reach expected state')
        time.sleep(0.001)


class CameraSourceTests(unittest.TestCase):
    def setUp(self):
        self.device = FakeBackend()
        self.source = CameraSource(backend_factory=lambda: self.device)
        self.assertTrue(self.device.opened.wait(1))

    def tearDown(self):
        # Unblock the fake driver's native read to permit cooperative shutdown.
        self.source._stop.set()
        self.device.queue.put(1000.0)
        try:
            self.source.close()
        except RuntimeError:
            pass
        self.assertTrue(self.device.released.is_set())

    def test_none_while_driver_waits_then_invalid_sample_once(self):
        start = time.perf_counter()
        for _ in range(100):
            self.assertIsNone(self.source.read())
        self.assertLess(time.perf_counter() - start, 0.2)
        self.device.queue.put(1.0)
        wait_for(lambda: self.source._latest is not None)
        self.assertEqual(self.source.read(), HandState(1, False))
        self.assertIsNone(self.source.read())

    def test_latest_replaces_old_and_debug_consumes_same_slot(self):
        self.device.queue.put(1.0)
        self.device.queue.put(2.0)
        wait_for(lambda: self.source._last_timestamp == 2)
        self.assertEqual(self.source.read_sample().state.timestamp, 2)
        self.assertIsNone(self.source.read())

    def test_failure_is_reported_repeatedly_and_clears_stale_data(self):
        self.device.queue.put(1.0)
        self.device.queue.put(RuntimeError('disconnected'))
        wait_for(lambda: self.device.released.is_set())
        for _ in range(2):
            with self.assertRaisesRegex(RuntimeError, 'disconnected'):
                self.source.read()

    def test_timestamp_regression_is_rejected(self):
        self.device.queue.put(2.0)
        self.device.queue.put(1.0)
        wait_for(lambda: self.device.released.is_set())
        with self.assertRaisesRegex(RuntimeError, 'timestamps'):
            self.source.read()

    def test_close_timeout_then_retry_and_no_read_after_close(self):
        with self.assertRaisesRegex(RuntimeError, 'timed out'):
            self.source.close(timeout=0.01)
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            self.source.read()
        self.device.queue.put(1.0)
        self.source.close()
        self.source.close()
        self.assertTrue(self.device.released.is_set())

    def test_open_failure_releases_partial_resources(self):
        device = FakeBackend()
        def fail():
            raise RuntimeError('open failed')
        device.open = fail
        source = CameraSource(backend_factory=lambda: device)
        wait_for(lambda: device.released.is_set())
        with self.assertRaisesRegex(RuntimeError, 'open failed'):
            source.read()
        with self.assertRaisesRegex(RuntimeError, 'open failed'):
            source.close()


class CaptureConfigurationTests(unittest.TestCase):
    def test_coarse_clock_duplicate_frames_are_discarded_not_retimestamped(self):
        device=CameraBackend()
        device.capture=MagicMock()
        first, duplicate, third = object(), object(), object()
        device.capture.read.side_effect=[(True,first),(True,duplicate),(True,third)]
        with patch('perception.camera.time.monotonic',side_effect=[1.0,1.0,1.016]), patch('perception.camera.time.sleep'):
            self.assertEqual(device._capture_frame(),(first,1.0))
            self.assertEqual(device._capture_frame(),(third,1.016))

    def test_capture_resolution_does_not_reduce_logical_canvas(self):
        cv=MagicMock()
        cv.CAP_ANY=0
        cv.CAP_PROP_FRAME_WIDTH=3
        cv.CAP_PROP_FRAME_HEIGHT=4
        cv.CAP_PROP_FPS=5
        mp=MagicMock()
        with tempfile.TemporaryDirectory() as directory:
            model=Path(directory)/'model.task'
            model.touch()
            device=CameraBackend(model=model,canvas=CanvasSpec(1280,720))
            with patch.dict('sys.modules',{'cv2':cv,'mediapipe':mp}):
                device.open()
                capture=cv.VideoCapture.return_value
                capture.set.assert_any_call(3,640)
                capture.set.assert_any_call(4,360)
                capture.set.assert_any_call(5,30)
                self.assertEqual(device.canvas,CanvasSpec(1280,720))
                device.close()
                capture.release.assert_called_once()

    def test_capture_dimensions_reject_invalid_configuration(self):
        for values in ({'capture_width':0},{'capture_height':-1},{'capture_width':640.5}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                PerceptionConfig(**values)


class GestureAdapterTests(unittest.TestCase):
    def test_model_category_and_landmarks_reach_processed_state(self):
        import numpy as np
        from types import SimpleNamespace
        from test_perception_features import open_hand
        from common.contracts import Pose
        result = SimpleNamespace(
            hand_landmarks=[[SimpleNamespace(x=x,y=y) for x,y in open_hand()]],
            gestures=[[SimpleNamespace(category_name='Closed_Fist',score=.92)]])
        backend = CameraBackend()
        backend.detector = MagicMock()
        backend.detector.recognize_for_video.return_value = result
        with patch.object(backend,'_capture_frame',return_value=(np.zeros((360,640,3),dtype=np.uint8),1.)):
            sample = backend.next_sample()
        self.assertEqual(sample.state.gesture,'Closed_Fist')
        self.assertEqual(sample.state.pose,Pose.FIST)
        self.assertAlmostEqual(sample.state.gesture_score,.92)
        self.assertIsNotNone(sample.state.palm_position)
        self.assertEqual(sample.raw_state.gesture,'Closed_Fist')
        backend.detector.recognize_for_video.assert_called_once()
