"""A03 latest-sample camera source. Device ownership stays in the worker."""

from dataclasses import dataclass
from pathlib import Path
from threading import Event, Lock, Thread
import time
from typing import Callable

from common.contracts import CanvasSpec, HandState, PenGeometry
from perception.features import tracking_state_from_points, index_tip_is_crowded, hand_quality, pen_geometry
from perception.processing import HandProcessor, PerceptionConfig
from perception.pen_tracking import PenTracker
from perception.recording import Recorder, metadata
from dataclasses import asdict, replace

DEFAULT_MODEL = Path(__file__).resolve().parents[1] / 'assets/models/gesture_recognizer.task'


@dataclass(frozen=True)
class CameraSample:
    state: HandState
    frame: object  # Debug image only; never passed to C through read().
    points: tuple[tuple[float, float], ...]
    raw_state: HandState | None = None
    timings: dict[str, float] | None = None
    tip_rejected: bool = False
    tip_crowded: bool = False
    out_of_frame: bool = False
    discontinuity: bool = False
    pen_geometry: PenGeometry | None = None


class CameraBackend:
    """Blocking implementation, only called by the acquisition thread."""

    def __init__(self, model=DEFAULT_MODEL, camera=0, backend='auto', canvas=CanvasSpec(),
                 config=PerceptionConfig(), record_path=None, record_info=None, *, enable_pen_guard=True):
        self.model, self.camera_index, self.backend, self.canvas = model, camera, backend, canvas
        self.capture = self.detector = None
        self.previous_ms = -1
        self._last_capture_time = None
        self.config = config
        self.processor = HandProcessor(canvas, config)
        self.pen_tracker = PenTracker() if enable_pen_guard else None
        self.record_path, self.record_info = record_path, record_info or {}
        self.recorder = self.raw_recorder = None

    def open(self):
        import cv2
        import mediapipe as mp
        if not Path(self.model).is_file():
            raise RuntimeError(f'Model missing: {self.model}')
        # Read in Python to support Unicode model paths on Windows.
        options = mp.tasks.vision.GestureRecognizerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_buffer=Path(self.model).read_bytes()),
            running_mode=mp.tasks.vision.RunningMode.VIDEO, num_hands=1,
            min_hand_detection_confidence=self.config.detection_confidence,
            min_hand_presence_confidence=self.config.presence_confidence,
            min_tracking_confidence=self.config.tracking_confidence)
        self.detector = mp.tasks.vision.GestureRecognizer.create_from_options(options)
        api = {'auto': cv2.CAP_ANY, 'dshow': cv2.CAP_DSHOW, 'msmf': cv2.CAP_MSMF}[self.backend]
        self.capture = cv2.VideoCapture(self.camera_index, api)
        if not self.capture.isOpened():
            raise RuntimeError('Cannot open camera. Check permissions, camera index and other apps.')
        self.capture.set(cv2.CAP_PROP_FRAME_WIDTH, self.config.capture_width)
        self.capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self.config.capture_height)
        self.capture.set(cv2.CAP_PROP_FPS, self.config.capture_fps)
        if self.record_path is not None:
            info = metadata(self.canvas, position_reference="index_tip_8", gesture_model="gesture_recognizer_float16_v1", processing=asdict(self.config),
                            capture_width=int(self.capture.get(cv2.CAP_PROP_FRAME_WIDTH)),
                            capture_height=int(self.capture.get(cv2.CAP_PROP_FRAME_HEIGHT)),
                            **self.record_info)
            # Fail before either write if the paired file already exists.
            raw_path = Path(self.record_path).with_suffix('.raw.jsonl')
            if Path(self.record_path).exists() or raw_path.exists():
                raise FileExistsError('Recording or raw companion already exists')
            self.recorder = Recorder(self.record_path, info)
            self.raw_recorder = Recorder(raw_path, dict(info, processing_stage='raw'))

    def _capture_frame(self):
        # On Windows monotonic() can have coarse resolution. Driver bursts may
        # land on the same clock tick. Discard these frames rather than invent
        # a future timestamp that would disagree with C's shared clock.
        while True:
            ok, frame = self.capture.read()
            if not ok or frame is None:
                raise RuntimeError('Camera disconnected or frame read failed.')
            captured = time.monotonic()
            if self._last_capture_time is None or captured > self._last_capture_time:
                self._last_capture_time = captured
                return frame, captured
            time.sleep(.001)

    def next_sample(self):
        import cv2
        import mediapipe as mp
        begin = time.perf_counter()
        frame, captured = self._capture_frame()
        read_end = time.perf_counter()
        milliseconds = max(self.previous_ms + 1, int(captured * 1000))
        self.previous_ms = milliseconds
        frame = cv2.flip(frame, 1)
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        convert_end = time.perf_counter()
        result = self.detector.recognize_for_video(
            mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), milliseconds)
        inference_end = time.perf_counter()
        points = tuple((p.x, p.y) for p in result.hand_landmarks[0]) if result.hand_landmarks else ()
        worlds = getattr(result, 'hand_world_landmarks', None)
        world = tuple((p.x, p.y, p.z) for p in worlds[0]) if worlds else ()
        geometry = pen_geometry(points, frame.shape[0] / frame.shape[1], world) if points else None
        if self.pen_tracker is not None:
            geometry = self.pen_tracker.update(captured, geometry)
        raw = tracking_state_from_points(points or None, captured, self.canvas,
                                         self.config.min_palm_width)
        if raw.valid and result.gestures and result.gestures[0]:
            category = max(result.gestures[0], key=lambda item: item.score)
            raw = replace(raw, gesture=category.category_name or 'None',
                          gesture_score=float(category.score))
        state = self.processor.process(
            raw, tip_crowded=index_tip_is_crowded(points, self.canvas),
            quality=hand_quality(points, self.canvas),
            pen_blocked=geometry is not None and geometry.blocked)
        processing_end = time.perf_counter()
        if self.recorder is not None:
            self.recorder.write(state)
            self.raw_recorder.write(raw)
        end = time.perf_counter()
        timings = dict(capture=read_end-begin, conversion=convert_end-read_end,
                       inference=inference_end-convert_end, features=processing_end-inference_end,
                       recording=end-processing_end, total=end-begin,
                       post_capture=end-read_end)
        return CameraSample(state, frame, points, raw, timings, self.processor.last_tip_rejected,
                            self.processor.last_tip_crowded, self.processor.last_out_of_frame,
                            self.processor.last_discontinuity, pen_geometry=geometry)

    def close(self):
        errors = []
        for resource, method in ((self.recorder, 'close'), (self.raw_recorder, 'close'),
                                 (self.capture, 'release'), (self.detector, 'close')):
            if resource is not None:
                try:
                    getattr(resource, method)()
                except Exception as error:
                    errors.append(error)
        self.capture = self.detector = self.recorder = self.raw_recorder = None
        if errors:
            raise RuntimeError('Resource cleanup failed: ' + '; '.join(map(str, errors)))


class CameraSource:
    """Single consumer. read and read_sample consume the SAME latest slot.

    Construction starts a worker but never waits for device/model initialization.
    read() never waits for a frame; failures persist until close. A stuck native
    driver cannot safely be killed by Python: close reports a timeout explicitly.
    """

    def __init__(self, model=DEFAULT_MODEL, camera=0, backend='auto', canvas=CanvasSpec(),
                 *, config=PerceptionConfig(), record_path=None, record_info=None,
                 backend_factory: Callable | None = None, enable_pen_guard=True):
        self._factory = backend_factory or (lambda: CameraBackend(
            model, camera, backend, canvas, config, record_path, record_info,
            enable_pen_guard=enable_pen_guard))
        self._lock = Lock()
        self._stop = Event()
        self._latest = None
        self._error = None
        self._closed = False
        self._last_timestamp = -float('inf')
        self._thread = Thread(target=self._run, name='LingJing-camera', daemon=True)
        self._thread.start()

    def _run(self):
        device = None
        try:
            device = self._factory()
            device.open()
            while not self._stop.is_set():
                sample = device.next_sample()
                if sample.state.timestamp <= self._last_timestamp:
                    raise RuntimeError('Camera sample timestamps must increase.')
                self._last_timestamp = sample.state.timestamp
                with self._lock:
                    if not self._stop.is_set():
                        self._latest = sample
        except Exception as error:
            with self._lock:
                self._error = error
                self._latest = None
        finally:
            if device is not None:
                try:
                    device.close()
                except Exception as error:
                    with self._lock:
                        self._error = self._error or error

    def read_sample(self) -> CameraSample | None:
        """Optional debug frame + state, paired from the same capture."""
        with self._lock:
            if self._closed:
                raise RuntimeError('Camera source is closed.')
            if self._error is not None:
                raise RuntimeError(f'Camera source failed: {self._error}') from self._error
            sample, self._latest = self._latest, None
            return sample

    def read(self) -> HandState | None:
        sample = self.read_sample()
        return sample.state if sample is not None else None

    def close(self, timeout=5.0):
        with self._lock:
            self._closed = True
            self._latest = None
            self._stop.set()
        self._thread.join(timeout)
        if self._thread.is_alive():
            raise RuntimeError('Camera shutdown timed out; driver may be stuck. '
                               'Worker will release resources when its native call returns.')
        if self._error is not None:
            raise RuntimeError(f'Camera worker ended with an error: {self._error}') from self._error
