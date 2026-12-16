"""Timed automatic camera + C/B stress test; synthetic visual load is labelled."""
import argparse
from dataclasses import replace
import json
import math
from pathlib import Path
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ''):
    sys.path.insert(0, str(ROOT))
from common.contracts import CanvasSpec, EffectCommand, EffectId, Phase, HudState, InputKind, HandState, Pose
from interaction.controller import InteractionController
from perception.camera import CameraSource
from perception.processing import PerceptionConfig


def metric(values):
    if not values:
        return None
    ordered=sorted(values)
    return dict(mean_ms=statistics.mean(values)*1000,
                p95_ms=ordered[min(len(ordered)-1,int(len(ordered)*.95))]*1000,
                max_ms=ordered[-1]*1000)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--seconds',type=float,default=600)
    p.add_argument('--window',action='store_true')
    p.add_argument('--output',type=Path,default=ROOT/'outputs/performance/automated-pipeline.json')
    p.add_argument('--record',type=Path)
    args=p.parse_args()
    if args.seconds <= 0: p.error('seconds must be positive')
    import pygame
    from rendering.pygame_renderer import PygameRenderer
    canvas=CanvasSpec()
    pygame.display.init()
    screen=pygame.display.set_mode((canvas.width,canvas.height)) if args.window else None
    if args.window: pygame.display.set_caption('AUTOMATIC TEST - SYNTHETIC EFFECTS + LIVE CAMERA TIMING')
    renderer=source=None
    report={}
    try:
        renderer=PygameRenderer(canvas,surface=screen,seed=42)
        source=CameraSource(config=PerceptionConfig.load(ROOT/'config/perception.json'),
                            record_path=args.record,record_info=dict(participant='AUTOMATIC_PERFORMANCE'))
        # Warm up camera/model before starting the measured interval.
        deadline=time.monotonic()+20
        warm=0
        while warm < 15:
            if source.read_sample() is not None: warm+=1
            if time.monotonic()>deadline: raise RuntimeError('Camera warm-up timeout')
            pygame.event.pump()
            time.sleep(.002)
        clock=pygame.time.Clock()
        real_controller=InteractionController()
        synthetic_controller=InteractionController()
        start=previous=time.monotonic()
        last_camera=start
        stages={}
        frame_times=[]
        processing=[]
        ages=[]
        particles=[]
        bins=[]
        bin_start=start
        bin_frames=0
        camera_samples=valid_samples=frames=0
        event_id=0
        next_effect=0.0
        report['completed']=False
        effects=(EffectId.SHIELD,EffectId.LIGHTNING,EffectId.PATRONUS,EffectId.DARK_MARK)
        while time.monotonic()-start < args.seconds:
            tick=time.perf_counter()
            now=time.monotonic()
            for event in pygame.event.get():
                if event.type==pygame.QUIT or (event.type==pygame.KEYDOWN and event.key==pygame.K_ESCAPE):
                    raise RuntimeError('Benchmark interrupted before its planned duration')
            sample=source.read_sample()
            commands=[]
            if sample is not None:
                camera_samples+=1
                valid_samples+=sample.state.valid
                last_camera=now
                commands+=real_controller.update(sample.state)
                for name,value in (sample.timings or {}).items(): stages.setdefault(name,[]).append(value)
            if now-last_camera>2: raise RuntimeError('Camera stalled during benchmark')
            t=now-start
            # Independent, explicitly SYNTHETIC visual load keeps an empty room
            # from becoming an unrealistically cheap no-particle benchmark.
            fake=HandState(now,True,position=(.5+.25*math.sin(t),.5+.2*math.cos(t)),
                           pinch_position=(.5,.5),velocity=(1,0),speed=1,
                           pinch_ratio=.2 if int(t)%4<2 else .8,openness=.9,pose=Pose.OPEN_HAND)
            commands+=synthetic_controller.update(fake)
            if t>=next_effect:
                event_id+=1
                commands.append(EffectCommand(effects[(event_id-1)%4],Phase.START,(.5,.5),
                                              intensity=.9,event_id=event_id))
                next_effect=t+2.5
            renderer.poll_events()
            renderer.apply(commands)
            renderer.update(min(now-previous,.1))
            renderer.draw(HudState(replace(synthetic_controller.snapshot(),message='AUTOMATIC SYNTHETIC LOAD'),
                                   input_kind=InputKind.SYNTHETIC,manual_trigger=True,fps=clock.get_fps()))
            if screen is not None: pygame.display.flip()
            drawn=time.monotonic()
            if sample is not None: ages.append(drawn-sample.state.timestamp)
            processing.append(time.perf_counter()-tick)
            particles.append(renderer.get_stats().particle_count)
            frames+=1
            bin_frames+=1
            if now-bin_start >=10:
                bins.append(bin_frames/(now-bin_start))
                print(f'{t:.0f}s: render {bins[-1]:.1f} FPS; camera {camera_samples/t:.1f} Hz; particles {particles[-1]}',flush=True)
                bin_start=now
                bin_frames=0
            previous=now
            clock.tick(60)
            frame_times.append(time.monotonic()-now)
        elapsed=time.monotonic()-start
        report.update(completed=True,duration_s=elapsed,window_visible=args.window,
                      canvas=[canvas.width,canvas.height],render_fps=frames/elapsed,
                      lowest_10s_render_fps=min(bins) if bins else None,
                      input_hz=camera_samples/elapsed,camera_samples=camera_samples,
                      valid_camera_samples=valid_samples,peak_particles=max(particles),
                      mean_particles=statistics.mean(particles),frame_time=metric(frame_times),
                      processing_time=metric(processing),post_capture_to_draw=metric(ages),
                      stages={key:metric(values) for key,values in stages.items()},
                      software_targets_pass=(frames/elapsed>=29 and (not bins or min(bins)>=29)
                                             and metric(ages)['p95_ms']<=150),
                      limitations='Synthetic effects; real camera may see no hands. Sensor exposure, OS camera buffers and physical display delay excluded. Not human gesture accuracy or physical motion-to-photon latency.')
    finally:
        try:
            if source: source.close()
        finally:
            if renderer: renderer.close()
            pygame.quit()
            args.output.parent.mkdir(parents=True,exist_ok=True)
            args.output.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))


if __name__=='__main__': main()
