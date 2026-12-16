"""Strict v0.2 JSONL recording and nonblocking, timestamp-preserving replay."""

from dataclasses import asdict, replace
import json
from math import isfinite
from pathlib import Path
import time

from common.contracts import CanvasSpec, HandState, Pose, SCHEMA_VERSION


def metadata(canvas=CanvasSpec(), *, participant='anonymous', label='unknown',
             split='tuning', synthetic=False, **extra):
    result = dict(extra, type='metadata', schema_version=SCHEMA_VERSION,
                  canvas_width=canvas.width, canvas_height=canvas.height, mirrored=True,
                  participant=participant, label=label, split=split, synthetic=synthetic)
    validate_metadata(result)
    return result


def validate_metadata(info):
    if not isinstance(info, dict) or info.get('type') != 'metadata' or info.get('schema_version') != SCHEMA_VERSION:
        raise ValueError('Expected v0.2 metadata')
    CanvasSpec(info.get('canvas_width'), info.get('canvas_height'))
    if info.get('mirrored') is not True or type(info.get('synthetic')) is not bool:
        raise ValueError('Metadata requires mirrored=true and boolean synthetic')
    if info.get('split') not in ('tuning', 'validation', 'invalid'):
        raise ValueError('Invalid dataset split')
    if info.get('label') not in ('circle', 'lightning', 'spiral', 's', 'unknown'):
        raise ValueError('Invalid trajectory label')
    if not isinstance(info.get('participant'), str) or not info['participant'].strip():
        raise ValueError('Participant identifier required')


def state_dict(state):
    result = asdict(state)
    result.update(type='hand_state', pose=state.pose.value)
    return result


def parse_state(data):
    if not isinstance(data, dict) or data.get('type') != 'hand_state':
        raise ValueError('Expected hand_state record')
    data = dict(data)
    data.setdefault("gather_ratio", None)  # Legacy recordings have no five-tip geometry.
    data.setdefault("palm_position", None)
    data.setdefault("gesture", None)
    data.setdefault("gesture_score", 0.0)
    fields = set(HandState.__dataclass_fields__)
    if set(data) != fields | {'type'}:
        raise ValueError('HandState fields must be complete with no unknown keys')
    values = {key: data[key] for key in fields}
    try:
        for key in ('position', 'pinch_position', 'palm_position', 'velocity'):
            if values[key] is not None:
                values[key] = tuple(values[key])
        values['pose'] = Pose(values['pose'])
        return HandState(**values)
    except (TypeError, ValueError) as error:
        raise ValueError(f'Invalid hand_state: {error}') from error


class Recorder:
    """Write every acquisition sample; caller owns synchronization and close."""
    def __init__(self, path, info):
        validate_metadata(info)
        header = json.dumps(info, ensure_ascii=False, allow_nan=False)
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self.path.open('x', encoding='utf-8')
        self._first = self._last = None
        self._file.write(header + '\n')
        self._file.flush()

    def write(self, state):
        if self._file.closed:
            raise RuntimeError('Recorder is closed')
        if self._last is not None and state.timestamp <= self._last:
            raise ValueError('Recording timestamps must increase')
        first = state.timestamp if self._first is None else self._first
        relative = replace(state, timestamp=state.timestamp - first)
        line = json.dumps(state_dict(relative), allow_nan=False)
        self._file.write(line + '\n')
        self._file.flush()
        self._first, self._last = first, state.timestamp

    def close(self):
        self._file.close()


def load_recording(path):
    def reject_constant(value):
        raise ValueError(f'Nonfinite JSON constant: {value}')
    states = []
    with Path(path).open(encoding='utf-8-sig') as stream:
        try:
            info = json.loads(next(stream), parse_constant=reject_constant)
            validate_metadata(info)
            previous = -1.0
            for number, line in enumerate(stream, 2):
                try:
                    state = parse_state(json.loads(line, parse_constant=reject_constant))
                    if state.timestamp < 0 or state.timestamp <= previous:
                        raise ValueError('Relative timestamps must be nonnegative and increasing')
                    previous = state.timestamp
                    states.append(state)
                except (ValueError, TypeError) as error:
                    raise ValueError(f'Line {number}: {error}') from error
        except StopIteration as error:
            raise ValueError('Empty recording file') from error
    if not states or states[0].timestamp != 0:
        raise ValueError('Recording must contain samples starting at relative time zero')
    return info, states


class ReplaySource:
    def __init__(self, path, *, clock=time.monotonic):
        self.metadata, self._states = load_recording(path)
        self.canvas = CanvasSpec(self.metadata['canvas_width'], self.metadata['canvas_height'])
        self._clock = clock
        self._start = self._last_now = clock()
        if not isfinite(self._start):
            raise ValueError('Invalid replay clock')
        self._index = 0
        self._closed = False

    def read(self):
        if self._closed:
            raise RuntimeError('Replay is closed')
        now = self._clock()
        if not isfinite(now) or now < self._last_now:
            raise ValueError('Replay clock must be finite and monotonic')
        self._last_now = now
        if self._index == len(self._states):
            raise EOFError('Replay finished')
        state = self._states[self._index]
        due = self._start + state.timestamp
        if now < due:
            return None
        self._index += 1
        return replace(state, timestamp=due)

    def close(self):
        self._closed = True
