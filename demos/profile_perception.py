"""Reproducible camera-stage timing; no images are saved."""
import argparse
import json
from pathlib import Path
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ''):
    sys.path.insert(0, str(ROOT))
from perception.camera import CameraBackend
from perception.processing import PerceptionConfig


def summary(values):
    ordered = sorted(values)
    return dict(mean_ms=statistics.mean(values)*1000,
                p95_ms=ordered[min(len(ordered)-1, int(len(ordered)*.95))]*1000,
                max_ms=max(values)*1000)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend', choices=('auto','dshow','msmf'),default='auto')
    parser.add_argument('--seconds',type=float,default=10)
    parser.add_argument('--record',type=Path)
    parser.add_argument('--width',type=int,default=1280)
    parser.add_argument('--height',type=int,default=720)
    parser.add_argument('--mjpg',action='store_true')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    backend=CameraBackend(backend=args.backend,
                          config=PerceptionConfig(capture_width=args.width,capture_height=args.height),
                          record_path=args.record)
    timings={}
    sample_count=valid_count=0
    try:
        backend.open()
        import cv2
        if args.mjpg:
            backend.capture.set(cv2.CAP_PROP_FOURCC,cv2.VideoWriter_fourcc(*'MJPG'))
        backend.capture.set(cv2.CAP_PROP_FRAME_WIDTH,args.width)
        backend.capture.set(cv2.CAP_PROP_FRAME_HEIGHT,args.height)
        backend.capture.set(cv2.CAP_PROP_FPS,30)
        properties = dict(backend=backend.capture.getBackendName(),
                          width=backend.capture.get(cv2.CAP_PROP_FRAME_WIDTH),
                          height=backend.capture.get(cv2.CAP_PROP_FRAME_HEIGHT),
                          reported_fps=backend.capture.get(cv2.CAP_PROP_FPS),
                          exposure=backend.capture.get(cv2.CAP_PROP_EXPOSURE))
        for _ in range(10): backend.next_sample()
        start=time.perf_counter()
        while time.perf_counter()-start < args.seconds:
            sample=backend.next_sample()
            sample_count+=1
            valid_count+=sample.state.valid
            for key,value in sample.timings.items(): timings.setdefault(key,[]).append(value)
        elapsed=time.perf_counter()-start
        report=dict(properties=properties, seconds=elapsed, samples=sample_count,
                    valid_samples=valid_count, input_hz=sample_count/elapsed,
                    stages={key:summary(values) for key,values in timings.items()},
                    note='Software timestamps begin after camera.read; sensor and display delay excluded.')
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(report,indent=2),encoding='utf-8')
        print(json.dumps(report,indent=2))
    finally: backend.close()


if __name__=='__main__': main()
