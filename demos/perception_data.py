"""Generate explicitly synthetic fixtures, sampling manifest, or compare recordings."""
import argparse
import csv
from dataclasses import replace
import json
from math import sin, cos, pi
from pathlib import Path
import random
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ''):
    sys.path.insert(0, str(ROOT))
from common.contracts import HandState
from perception.processing import HandProcessor
from perception.recording import Recorder, load_recording, metadata


def synthetic(path):
    rng = random.Random(42)
    processor = HandProcessor()
    info = metadata(synthetic=True, participant='SYNTHETIC', scenario='stationary-then-moving-loss-recovery')
    raw_writer = Recorder(path.with_suffix('.raw.jsonl'), dict(info, processing_stage='raw'))
    writer = None
    try:
        writer = Recorder(path, info)
        for i in range(180):
            t = i / 30
            if 100 <= i < 110:
                raw = HandState(t, False)
            else:
                x = .5 + (0 if i < 60 else .2 * sin(t * 2)) + rng.uniform(-.004, .004)
                y = .5 + rng.uniform(-.004, .004)
                raw = HandState(t, True, position=(x, y), pinch_position=(x + .03, y - .04),
                                pinch_ratio=.15 if 60 <= i < 95 else .8, openness=.3 if 60 <= i < 95 else .95)
            raw_writer.write(raw)
            writer.write(processor.process(raw))
    finally:
        raw_writer.close()
        if writer:
            writer.close()


def compare(path, raw_path, output):
    info, states = load_recording(path)
    raw_info, raw = load_recording(raw_path)
    if len(states) != len(raw) or any(a.timestamp != b.timestamp for a,b in zip(states,raw)):
        raise ValueError('Comparison requires the same timestamps and number of samples')
    for key in ('canvas_width','canvas_height','participant','synthetic'):
        if info[key] != raw_info[key]:
            raise ValueError('Comparison metadata mismatch')
    output.mkdir(parents=True, exist_ok=True)
    valid = [(a,b) for a,b in zip(raw,states) if a.valid and b.valid]
    if not valid:
        raise ValueError('No valid samples to compare')
    intervals = [b.timestamp-a.timestamp for a,b in zip(states,states[1:])]
    report = dict(synthetic=info['synthetic'], samples=len(states), valid_samples=len(valid),
                  mean_sample_hz=1/statistics.mean(intervals) if intervals else None,
                  max_speed=max(s.speed for s in states),
                  note='Position spread includes deliberate motion; not an accuracy or stationary-jitter score.')
    report['raw_x_std'] = statistics.pstdev(a.position[0] for a,b in valid)
    report['filtered_x_std'] = statistics.pstdev(b.position[0] for a,b in valid)
    (output/'summary.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    with (output/'comparison.csv').open('w',newline='',encoding='utf-8') as stream:
        writer = csv.writer(stream)
        writer.writerow(('time','valid','raw_x','raw_y','filtered_x','filtered_y','speed','pose'))
        for a,b in zip(raw,states):
            writer.writerow((b.timestamp,b.valid,*(a.position or ('','')),*(b.position or ('','')),b.speed,b.pose.value))
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(2,1,figsize=(10,6), layout='constrained')
    for series,name in ((raw,'Raw'),(states,'Filtered')):
        axes[0].plot([s.timestamp for s in series], [s.position[0] if s.valid else float('nan') for s in series],label=name)
    axes[0].set(ylabel='Palm x (normalized)',title='SYNTHETIC DATA' if info['synthetic'] else 'Recorded hand data')
    axes[0].legend()
    axes[1].plot([s.timestamp for s in states],[s.speed for s in states])
    axes[1].set(xlabel='Seconds',ylabel='Speed (canvas widths/s)')
    fig.savefig(output/'comparison.png',dpi=160)
    plt.close(fig)
    print(json.dumps(report,indent=2))


def manifest(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',newline='',encoding='utf-8-sig') as stream:
        writer=csv.writer(stream)
        writer.writerow(('participant','split','label','trial','file','completed','notes'))
        for split in ('tuning','validation'):
            for person in ('P1','P2','P3'):
                for label in ('circle','lightning','spiral','s'):
                    for trial in range(1,6):
                        writer.writerow((person,split,label,trial,f'{person}_{split}_{label}_{trial}.jsonl','NO',''))
        for person in ('P1','P2','P3'):
            for trial in range(1,11):
                writer.writerow((person,'invalid','unknown',trial,f'{person}_invalid_{trial}.jsonl','NO',''))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='action',required=True)
    for action in ('synthetic','manifest'):
        sub.add_parser(action).add_argument('path',type=Path)
    p=sub.add_parser('compare')
    p.add_argument('path',type=Path)
    p.add_argument('raw',type=Path)
    p.add_argument('--output',type=Path,default=ROOT/'outputs/perception-report')
    args=parser.parse_args()
    if args.action=='synthetic': synthetic(args.path)
    elif args.action=='manifest': manifest(args.path)
    else: compare(args.path,args.raw,args.output)


if __name__=='__main__': main()
