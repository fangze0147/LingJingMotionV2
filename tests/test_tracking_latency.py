from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from common.contracts import CanvasSpec, HandState
from main.tracking_latency import TrackingLatency


class TrackingLatencyTests(unittest.TestCase):
    def sample(self, timestamp, *, valid=True):
        raw = HandState(timestamp, valid, position=(.4, .5) if valid else None,
                        pinch_position=(.4, .5) if valid else None)
        filtered = replace(raw, position=(.39, .5), pinch_position=(.39, .5)) if valid else raw
        return SimpleNamespace(state=filtered, raw_state=raw, timings={"inference": .012})

    def record(self, monitor, sample, presented_at):
        monitor.record(sample, received_at=presented_at-.01, presented_at=presented_at,
                       controller_s=.0001, rendering_s=.005)

    def test_redraw_without_new_input_does_not_inflate_input_rate_or_delay(self):
        monitor = TrackingLatency(CanvasSpec(1280, 720))
        self.record(monitor, self.sample(10.), 10.03)
        self.record(monitor, None, 10.045)
        self.record(monitor, self.sample(10.05), 10.08)
        report = monitor.report()
        self.assertEqual((report["frames"], report["samples"]), (3, 2))
        self.assertAlmostEqual(report["consumed_input_hz"], 20.)
        self.assertAlmostEqual(report["metrics"]["sample_age_at_present_ms"]["mean"], 30.)
        self.assertEqual(report["metrics"]["sample_age_at_present_ms"]["count"], 2)
        self.assertAlmostEqual(report["metrics"]["pinch_position_filter_offset_px"]["mean"], 12.8)

    def test_invalid_new_input_counts_as_sample_but_has_no_filter_offset(self):
        monitor = TrackingLatency(CanvasSpec())
        self.record(monitor, self.sample(0., valid=False), .03)
        report = monitor.report()
        self.assertEqual((report["samples"], report["valid_samples"]), (1, 0))
        self.assertNotIn("pinch_position_filter_offset_px", report["metrics"])

    def test_metrics_are_bounded_and_duplicate_sample_is_not_counted_twice(self):
        monitor = TrackingLatency(CanvasSpec(), window_size=2)
        for i in range(5):
            self.record(monitor, self.sample(i), i+.03)
        self.record(monitor, self.sample(4.), 4.06)
        report = monitor.report()
        self.assertEqual((report["frames"], report["samples"]), (6, 5))
        self.assertTrue(all(metric["count"] <= 2 for metric in report["metrics"].values()))

    def test_empty_session_report_and_existing_report_are_preserved(self):
        monitor = TrackingLatency(CanvasSpec())
        with TemporaryDirectory() as directory:
            path = Path(directory)/"latency.json"
            monitor.save(path)
            before = path.read_bytes()
            self.assertEqual(json.loads(before)["samples"], 0)
            self.assertIsNone(json.loads(before)["consumed_input_hz"])
            with self.assertRaises(FileExistsError):
                monitor.save(path)
            self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
