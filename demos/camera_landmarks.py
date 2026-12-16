"""A perception preview: smoothing, motion, poses, recording and replay."""

import argparse
from pathlib import Path
import sys
import time
from math import isfinite

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ''):
    sys.path.insert(0, str(ROOT))  # Support PyCharm's direct script run.

from common.contracts import CanvasSpec
from perception.camera import CameraSource, CameraSample
from perception.processing import PerceptionConfig
from perception.recording import ReplaySource
from collections import deque
CONNECTIONS = (
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (0, 17), (17, 18), (18, 19), (19, 20),
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replay', type=Path)
    parser.add_argument('--record', type=Path)
    parser.add_argument('--participant', default='anonymous')
    parser.add_argument('--label', choices=('circle', 'lightning', 'spiral', 's', 'unknown'), default='unknown')
    parser.add_argument('--split', choices=('tuning', 'validation', 'invalid'), default='tuning')
    parser.add_argument('--config', type=Path, default=ROOT / 'config/perception.json')
    parser.add_argument('--seconds', type=float, default=0)
    parser.add_argument('--camera', type=int, default=0)
    parser.add_argument('--print-state', action='store_true', help='Print one sample per second')
    parser.add_argument('--model', type=Path,
                        default=ROOT / 'assets/models/gesture_recognizer.task')
    parser.add_argument('--backend', choices=('auto', 'dshow', 'msmf'), default='auto')
    parser.add_argument('--check', action='store_true',
                        help='Load model and infer a blank frame without opening camera')
    parser.add_argument('--frames', type=int, default=0,
                        help='Exit after N frames; 0 runs until Q, Esc or window close')
    parser.add_argument('--headless', action='store_true',
                        help='Camera smoke check without preview; requires --frames')
    args = parser.parse_args()
    if args.replay and args.record:
        parser.error('Replay cannot be recorded as a new live sample')
    if args.seconds < 0:
        parser.error('--seconds cannot be negative')
    if args.frames < 0 or (args.headless and not args.frames and not args.seconds and not args.replay and not args.check):
        parser.error('--frames must be positive for a headless camera check')
    if not args.replay and not args.model.is_file():
        print(f'Model missing: {args.model}. See docs/A_model_setup.md.', file=sys.stderr)
        return 1

    import cv2
    import mediapipe as mp
    import numpy as np

    source = None
    window = 'LingJing A - CAMERA' if not args.replay else 'LingJing A - REPLAY'
    raw_trail, smooth_trail = deque(maxlen=90), deque(maxlen=90)
    opened_window = False
    try:
        if args.check:
            # Read in Python to support Unicode model paths on Windows.
            options = mp.tasks.vision.GestureRecognizerOptions(
                base_options=mp.tasks.BaseOptions(model_asset_buffer=args.model.read_bytes()),
                running_mode=mp.tasks.vision.RunningMode.VIDEO, num_hands=1)
            with mp.tasks.vision.GestureRecognizer.create_from_options(options) as detector:
                blank = mp.Image(image_format=mp.ImageFormat.SRGB,
                                 data=np.zeros((480, 640, 3), dtype=np.uint8))
                result = detector.recognize_for_video(blank, 0)
                print(f'Model inference OK; blank-frame hands={len(result.hand_landmarks)}')
            return 0
        source = (ReplaySource(args.replay) if args.replay else CameraSource(
            args.model, args.camera, args.backend, CanvasSpec(),
            config=PerceptionConfig.load(args.config), record_path=args.record,
            record_info=dict(participant=args.participant, label=args.label, split=args.split)))
        if not args.headless:
            cv2.namedWindow(window, cv2.WINDOW_NORMAL)
            opened_window = True
            cv2.imshow(window, np.zeros((720, 1280, 3), dtype=np.uint8))
        count = detected = polls = 0
        max_poll = 0.0
        last_print = -float('inf')
        started = last_sample_at = time.monotonic()
        while True:
            before = time.perf_counter()
            try:
                if args.replay:
                    state = source.read()
                    sample = (None if state is None else CameraSample(
                        state, np.zeros((source.canvas.height, source.canvas.width, 3), dtype=np.uint8), ()))
                else:
                    sample = source.read_sample()
            except EOFError:
                break
            max_poll = max(max_poll, time.perf_counter() - before)
            polls += 1
            now = time.monotonic()
            if sample is not None:
                last_sample_at = now
                state, frame = sample.state, sample.frame
                height, width = frame.shape[:2]
                if args.print_state and now - last_print >= 1:
                    print(state)
                    last_print = now
                count += 1
                detected += state.valid
                fps = count / max(now - started, 1e-6)
                if not args.headless:
                    if state.valid and len(sample.points) == 21 and all(isfinite(v) for point in sample.points for v in point):
                        points = [(max(0, min(width-1, round(x*(width-1)))),
                                   max(0, min(height-1, round(y*(height-1)))))
                                  for x, y in sample.points]
                        for a, b in CONNECTIONS:
                            cv2.line(frame, points[a], points[b], (0, 220, 0), 2)
                        for index, point in enumerate(points):
                            cv2.circle(frame, point, 4, (0, 180, 255), -1)
                            cv2.putText(frame, str(index), point, cv2.FONT_HERSHEY_SIMPLEX,
                                        0.4, (255, 255, 255), 1)
                        for point, color in ((state.position, (255, 255, 0)),):
                            cv2.circle(frame, (round(point[0]*(width-1)), round(point[1]*(height-1))),
                                       9, color, 2)
                    if state.valid:
                        smooth_trail.append((state.timestamp,state.position))
                        if sample.raw_state and sample.raw_state.valid:
                            raw_trail.append((state.timestamp,sample.raw_state.position))
                    else:
                        raw_trail.clear()
                        smooth_trail.clear()
                    for trail, color in ((raw_trail, (0, 100, 255)), (smooth_trail, (255, 255, 0))):
                        while trail and state.timestamp-trail[0][0] > .45:
                            trail.popleft()
                        pixels = [(round(x*(width-1)), round(y*(height-1))) for _,(x,y) in trail]
                        for index,(a,b) in enumerate(zip(pixels,pixels[1:])):
                            age=state.timestamp-trail[index+1][0]
                            fade=max(.15,1-age/.45)
                            tint=tuple(round(c*fade) for c in color)
                            cv2.line(frame,a,b,tint,1 if trail is raw_trail else 2)
                    if sample.raw_state and sample.raw_state.valid:
                        x,y=sample.raw_state.position
                        cv2.circle(frame,(round(x*(width-1)),round(y*(height-1))),3,(0,100,255),-1)
                    if args.replay and state.valid:
                        for point, color in ((state.position, (255,255,0)),):
                            cv2.circle(frame, (round(point[0]*(width-1)), round(point[1]*(height-1))), 9, color, 2)
                    origin = 'REPLAY' if args.replay else 'CAMERA'
                    lines = [f'{origin} {width}x{height} | valid={state.valid} | input FPS: {fps:.1f} | Q/Esc: quit',
                             f'Pose: {state.pose.value} | Speed: {state.speed:.3f} widths/s',
                             'Orange DOT: model tip | Cyan RING: control tip | trails: 0.45s']
                    if state.valid:
                        lines += [f'Index tip (cyan): {state.position[0]:.3f}, {state.position[1]:.3f}',
                                  f'Model gesture: {state.gesture or chr(45)} | score: {state.gesture_score:.2f}',
                                  'Track break: re-acquiring' if sample.discontinuity else
                                  'Hand partly outside: offsets gated' if sample.out_of_frame else
                                  'Tip jump held: extrapolating' if sample.tip_rejected else
                                  'Dense region: stabilized' if sample.tip_crowded else 'Tip tracking']
                    for row, line in enumerate(lines):
                        cv2.putText(frame, line, (15, 30 + row*26), cv2.FONT_HERSHEY_SIMPLEX,
                                    0.55, (0, 255, 255), 1)
                    cv2.imshow(window, frame)
            elif not args.headless and now - last_sample_at > 0.3:
                waiting = np.zeros((720, 1280, 3), dtype=np.uint8)
                cv2.putText(waiting, 'Waiting for new camera input... Q/Esc: quit', (20, 50),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2)
                cv2.imshow(window, waiting)
            if not args.replay and now - last_sample_at > 15:
                raise RuntimeError('No camera sample for 15 seconds.')
            if not args.headless:
                key = cv2.waitKey(1) & 0xff
                if key in (27, ord('q'), ord('Q')):
                    break
                if cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
                    break
            if args.seconds and now - started >= args.seconds:
                break
            if args.frames and count >= args.frames:
                break
            time.sleep(0.005)  # Yield main-loop CPU, never inside source.read().
        print(f'Camera check: {count} consumed frames, {detected} valid hands; '
              f'{polls} polls, max poll {max_poll*1000:.3f} ms. No images saved.')
        if args.record:
            print(f'Hand data recorded: {args.record}')
        return 0
    except (RuntimeError, ValueError, OSError, cv2.error) as error:
        print(f'Perception failed: {error}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        close_error = None
        if source is not None:
            try:
                source.close()
            except RuntimeError as error:
                close_error = error
        if opened_window:
            cv2.destroyAllWindows()
        if close_error is not None:
            print(f'Camera cleanup: {close_error}', file=sys.stderr)
            return 1


if __name__ == '__main__':
    raise SystemExit(main())
