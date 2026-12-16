from dataclasses import replace
import json
from math import hypot
from pathlib import Path
import tempfile
import unittest

from common.contracts import CanvasSpec, HandState, Pose
from perception.features import HandQuality
from perception.processing import HandProcessor, PerceptionConfig
from perception.recording import Recorder, ReplaySource, load_recording, metadata


def sample(t, x=.5, y=.5, pinch=.8, openness=.95):
    return HandState(t, True, position=(x,y), pinch_position=(x+.02,y),
                     pinch_ratio=pinch, openness=openness)


class ProcessorTests(unittest.TestCase):
    def test_static_and_sub_deadzone_jitter_zero_speed(self):
        p=HandProcessor()
        p.process(sample(0))
        for i in range(1,30):
            s=p.process(sample(i/30,x=.5+(-1)**i*.0005))
            self.assertEqual(s.position,(.5,.5))
            self.assertEqual(s.speed,0)

    def test_motion_uses_filtered_index_tip_and_canvas_aspect(self):
        p=HandProcessor(CanvasSpec(200,100),PerceptionConfig(position_deadzone=0))
        p.process(sample(0))
        s=p.process(sample(.1,x=.6,y=.6))
        self.assertGreater(s.position[0],.5)
        self.assertLess(s.position[0],.6)
        self.assertAlmostEqual(s.velocity[1],s.velocity[0]*.5)
        self.assertAlmostEqual(s.speed,hypot(*s.velocity))

    def test_index_tip_speed_is_independent_of_pen(self):
        p=HandProcessor()
        p.process(sample(0))
        s=p.process(replace(sample(.1),pinch_position=(.8,.5)))
        self.assertEqual(s.speed,0)
        self.assertGreater(s.pinch_position[0],.52)

    def test_short_gap_keeps_state_and_long_gap_resets(self):
        p=HandProcessor()
        p.process(sample(0))
        self.assertFalse(p.process(HandState(.1,False)).valid)
        # A single lost frame must not let the next sample teleport.
        s=p.process(sample(.2,x=.9))
        self.assertTrue(p.last_tip_rejected)
        self.assertEqual(s.position,(.5,.5))
        self.assertEqual(s.speed,0)
        s=p.process(sample(2,x=.1))
        self.assertEqual(s.speed,0)
        self.assertEqual(s.position,(.1,.5))

    def test_pose_hysteresis_and_pinch_priority(self):
        p=HandProcessor()
        self.assertEqual(p.process(sample(0,pinch=.2)).pose,Pose.PINCH)
        self.assertEqual(p.process(sample(.1,pinch=.3)).pose,Pose.PINCH)
        self.assertEqual(p.process(sample(.2,pinch=.4)).pose,Pose.OPEN_HAND)
        self.assertEqual(p.process(sample(.3,openness=.75)).pose,Pose.OPEN_HAND)
        self.assertEqual(p.process(sample(.4,openness=.6)).pose,Pose.OTHER)

    def test_speed_cap_and_tiny_dt(self):
        p=HandProcessor(config=PerceptionConfig(smoothing_tau_s=.0001,smoothing_min_tau_s=.0001,max_speed=1,spike_jump=0))
        p.process(sample(0,x=.1))
        self.assertAlmostEqual(p.process(sample(.01,x=.8)).speed,1)
        self.assertEqual(p.process(sample(.01001,x=.2)).speed,0)

    def test_pinch_priority_preserves_independent_model_fist_and_palm(self):
        p = HandProcessor()
        raw = replace(sample(0,pinch=.1),gesture='Closed_Fist',gesture_score=.9,
                      palm_position=(.4,.6))
        result = p.process(raw)
        self.assertEqual(result.pose,Pose.PINCH)
        self.assertEqual(result.palm_position,(.4,.6))
        self.assertEqual(result.gesture,'Closed_Fist')
        opened = p.process(replace(raw,timestamp=.1,gesture='Open_Palm',pinch_ratio=.8))
        self.assertEqual(opened.pose,Pose.OPEN_HAND)

    def test_isolated_model_spike_is_held_without_falsifying_raw_sample(self):
        p=HandProcessor()
        p.process(sample(0))
        raw=sample(1/30,x=.85,y=.15)
        held=p.process(raw)
        self.assertTrue(p.last_tip_rejected)
        self.assertEqual(held.position,(.5,.5))
        self.assertEqual(held.speed,0)
        self.assertEqual(raw.position,(.85,.15))
        back=p.process(sample(2/30))
        self.assertFalse(p.last_tip_rejected)
        self.assertEqual(back.position,(.5,.5))

    def test_sustained_fast_motion_is_confirmed_inside_the_window(self):
        p=HandProcessor()
        flags=[]
        for i,x in enumerate((.1,.3,.5,.7)):
            out=p.process(sample(i/30,x=x))
            flags.append(p.last_tip_rejected)
        self.assertEqual(flags,[False,True,True,False])
        self.assertGreater(out.position[0],.4)
        self.assertGreater(out.speed,.5)

    def test_rejected_frame_extrapolates_instead_of_freezing(self):
        p=HandProcessor()
        last=None
        for i in range(6):
            last=p.process(sample(i/30,x=.1+i*.0333))
        jumped=p.process(sample(6/30,x=.1+6*.0333+.3))
        self.assertTrue(p.last_tip_rejected)
        self.assertGreater(jumped.position[0],last.position[0]+.02)
        self.assertGreater(jumped.speed,.3)

    def test_two_frame_detector_error_is_rejected(self):
        p=HandProcessor()
        true=[.1+i*.0333 for i in range(20)]
        flags=[]; outputs=[]
        for i,x in enumerate(true):
            shifted=x+(.12 if i in (12,13) else 0.)
            outputs.append(p.process(sample(i/30,x=shifted)).position[0])
            flags.append(p.last_tip_rejected)
        self.assertEqual(flags[12],True)
        self.assertEqual(flags[13],True)
        self.assertEqual(flags[14],False)
        self.assertLess(max(abs(a-b) for a,b in zip(outputs,true)),.05)

    def test_persistent_detector_error_is_confirmed_after_the_window(self):
        p=HandProcessor()
        true=[.1+i*.0333 for i in range(20)]
        flags=[]; outputs=[]
        for i,x in enumerate(true):
            shifted=x+(.12 if 12<=i<17 else 0.)
            outputs.append(p.process(sample(i/30,x=shifted)).position[0])
            flags.append(p.last_tip_rejected)
        self.assertEqual(flags[12:15],[True,True,False])
        self.assertGreater(outputs[14],true[14]+.03)

    def test_smooth_acceleration_is_not_mistaken_for_a_jump(self):
        p=HandProcessor()
        steps=(.02,.04,.06,.08,.1,.1,.1,.1,.1)
        x=.1; positions=[x]
        for step in steps:
            x+=step
            positions.append(x)
        flags=[]
        for i,x in enumerate(positions):
            p.process(sample(i/30,x=x))
            flags.append(p.last_tip_rejected)
        self.assertFalse(any(flags[1:]))

    def test_adaptive_filter_reduces_motion_lag(self):
        adaptive=HandProcessor()
        fixed=HandProcessor(config=PerceptionConfig(smoothing_speed_gain=0))
        for i in range(20):
            raw=sample(i/30,x=.2+i*.015)
            a=adaptive.process(raw); b=fixed.process(raw)
        self.assertLess(abs(raw.position[0]-a.position[0]),abs(raw.position[0]-b.position[0]))

    def test_crowded_region_removes_short_peak_in_palm_relative_motion(self):
        p=HandProcessor()
        outputs=[]
        for i,x in enumerate((.5,.5,.54,.5,.5)):
            raw=replace(sample(i/30,x=x),palm_position=(.5,.6))
            outputs.append(p.process(raw,tip_crowded=True).position[0])
        self.assertLess(max(outputs)-min(outputs),.002)

    def test_crowded_filter_does_not_freeze_whole_hand_translation(self):
        p=HandProcessor()
        for i in range(30):
            x=.2+i*.01
            result=p.process(replace(sample(i/30,x=x),palm_position=(x,.6)),tip_crowded=True)
        self.assertGreater(result.position[0],.45)
        self.assertGreater(result.speed,.15)
        self.assertTrue(p.last_tip_crowded)
        for i in range(30,38):
            p.process(replace(sample(i/30,x=.49),palm_position=(.49,.6)))
        self.assertFalse(p.last_tip_crowded)

    def test_dense_region_stabilises_from_the_second_sample(self):
        p=HandProcessor()
        p.process(replace(sample(0,x=.5,y=.6),palm_position=(.5,.4)),tip_crowded=True)
        second=p.process(replace(sample(1/30,x=.6,y=.6),palm_position=(.5,.4)),tip_crowded=True)
        self.assertLess(second.position[0],.57)

    def test_out_of_frame_disables_dense_region_and_reports_it(self):
        inside=HandQuality(palm_width=.2)
        border=HandQuality(palm_width=.2,out_of_frame=True)
        p=HandProcessor()
        for i in (0,1):
            p.process(replace(sample(i/30,x=.5,y=.6),palm_position=(.5,.4)),
                      tip_crowded=True,quality=inside)
        stabilised=p.process(replace(sample(2/30,x=.6,y=.6),palm_position=(.5,.4)),
                             tip_crowded=True,quality=inside)
        self.assertTrue(p.last_tip_crowded)
        q=HandProcessor()
        for i in (0,1):
            q.process(replace(sample(i/30,x=.5,y=.6),palm_position=(.5,.4)),
                      tip_crowded=True,quality=border)
        free=q.process(replace(sample(2/30,x=.6,y=.6),palm_position=(.5,.4)),
                       tip_crowded=True,quality=border)
        self.assertFalse(q.last_tip_crowded)
        self.assertTrue(q.last_out_of_frame)
        self.assertGreater(free.position[0],stabilised.position[0])

    def test_whole_hand_teleport_reanchors_instead_of_gliding(self):
        p=HandProcessor()
        quality=HandQuality(palm_width=.2)
        frames=[replace(sample(i/30,x=.4,y=.5),palm_position=(.4,.4)) for i in range(10)]
        frames+=[replace(sample(i/30,x=.8,y=.5),palm_position=(.8,.4)) for i in range(10,20)]
        flags=[]; final=None
        for frame in frames:
            final=p.process(frame,quality=quality)
            flags.append(p.last_discontinuity)
        self.assertFalse(any(flags[:10]))
        self.assertTrue(flags[10])
        self.assertEqual(final.position[0],.8)

    def test_dense_rejected_candidates_do_not_create_motion_from_stationary_hand(self):
        p=HandProcessor()
        for i in range(8):
            out=p.process(replace(sample(i/30),palm_position=(.5,.6)),tip_crowded=True)
        origin=out.position
        for i,x in enumerate((.75,.90,.95),8):
            out=p.process(replace(sample(i/30,x=x),palm_position=(.5,.6)),tip_crowded=True)
            if p.last_tip_rejected:
                self.assertEqual(out.position,origin)
                self.assertEqual(out.speed,0)

    def test_dense_catchup_keeps_dense_smoothing(self):
        p=HandProcessor()
        p.last_tip_crowded=True
        p._catchup=False
        normal=p._smooth((.5,.5),(.7,.5),1/30,adaptive=True)
        p._catchup=True
        confirmed=p._smooth((.5,.5),(.7,.5),1/30,adaptive=True)
        self.assertEqual(normal,confirmed)

    def test_teleport_emits_invalid_break_before_reanchoring(self):
        p=HandProcessor()
        quality=HandQuality(palm_width=.2)
        p.process(replace(sample(0,x=.2),palm_position=(.2,.5)),quality=quality)
        broken=p.process(replace(sample(1/30,x=.8),palm_position=(.8,.5)),quality=quality)
        self.assertFalse(broken.valid)
        self.assertTrue(p.last_discontinuity)
        recovered=p.process(replace(sample(2/30,x=.8),palm_position=(.8,.5)),quality=quality)
        self.assertTrue(recovered.valid)
        self.assertEqual(recovered.speed,0)

    def test_nonincreasing_time_and_bad_configuration_rejected(self):
        p=HandProcessor()
        p.process(sample(1))
        for t in (1,.5):
            with self.assertRaises(ValueError): p.process(sample(t))
        for kwargs in ({'smoothing_tau_s':0},{'pinch_enter':.5}, {'open_exit':.99},
                       {'max_speed':float('nan')}, {'spike_confirm_frames':0},
                       {'spike_confirm_frames':9}, {'spike_palm_ratio':-1},
                       {'hold_frames':0}, {'crowd_window_s':0}, {'spike_dt_cap_s':0},
                       {'teleport_palm_ratio':0}):
            with self.assertRaises(ValueError): PerceptionConfig(**kwargs)


class RecordingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'sample.jsonl'

    def write(self):
        r=Recorder(self.path,metadata(synthetic=True))
        try:
            r.write(sample(10))
            r.write(HandState(10.1,False))
            r.write(sample(10.3))
        finally: r.close()

    def test_roundtrip_relative_times_loss_and_nonblocking_schedule(self):
        self.write()
        clock=[100.0]
        replay=ReplaySource(self.path,clock=lambda:clock[0])
        self.assertEqual(replay.read().timestamp,100)
        self.assertIsNone(replay.read())
        clock[0]=100.15
        lost=replay.read()
        self.assertFalse(lost.valid)
        self.assertAlmostEqual(lost.timestamp,100.1)
        self.assertIsNone(replay.read())
        clock[0]=100.31
        self.assertTrue(replay.read().valid)
        with self.assertRaises(EOFError): replay.read()
        replay.close(); replay.close()
        with self.assertRaises(RuntimeError): replay.read()

    def test_no_overwrite_and_bad_record_time(self):
        r=Recorder(self.path,metadata())
        try:
            r.write(sample(0))
            with self.assertRaises(ValueError): r.write(sample(0))
            with self.assertRaises(FileExistsError): Recorder(self.path,metadata())
        finally: r.close()

    def test_corrupt_files_rejected(self):
        self.write()
        original=self.path.read_text()
        lines=original.splitlines()
        cases=[original.replace('"schema_version": "0.2"','"schema_version": "0.1"'),
               original.replace('"mirrored": true','"mirrored": false'),
               '\n'.join([lines[0],lines[1],lines[1]]),
               original.replace('"timestamp": 0.0','"timestamp": NaN'),
               lines[0]+'\n', '']
        for bad in cases:
            self.path.write_text(bad)
            with self.subTest(bad=bad[:40]), self.assertRaises(ValueError): load_recording(self.path)

    def test_clock_regression_rejected(self):
        self.write()
        clock=[100.0]
        r=ReplaySource(self.path,clock=lambda:clock[0])
        clock[0]=99
        with self.assertRaises(ValueError): r.read()

    def test_replay_does_not_resmooth_or_remirror(self):
        self.write()
        _,states=load_recording(self.path)
        replay=ReplaySource(self.path,clock=lambda:100)
        self.assertEqual(replace(replay.read(),timestamp=0),states[0])


class GestureRecordingTests(unittest.TestCase):
    def test_new_fields_roundtrip_and_legacy_defaults(self):
        from perception.recording import state_dict, parse_state
        hand = replace(sample(1),gesture='Closed_Fist',gesture_score=.88,
                       palm_position=(.4,.6),pose=Pose.FIST)
        self.assertEqual(parse_state(json.loads(json.dumps(state_dict(hand)))),hand)
        legacy = state_dict(sample(1))
        for key in ('gather_ratio','palm_position','gesture','gesture_score'):
            legacy.pop(key)
        result = parse_state(legacy)
        self.assertIsNone(result.gesture)
        self.assertIsNone(result.palm_position)
        self.assertEqual(result.gesture_score,0)

    def test_gesture_contract_rejects_invalid_scores_and_lost_hand_data(self):
        for score in (-.1,1.1,float('nan')):
            with self.assertRaises(ValueError):
                replace(sample(0),gesture='Closed_Fist',gesture_score=score)
        with self.assertRaises(ValueError):
            HandState(0,False,gesture='Closed_Fist',gesture_score=.9)
