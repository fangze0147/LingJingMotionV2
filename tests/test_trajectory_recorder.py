import unittest

from interaction.trajectory_recorder import TrajectoryRecorder


class TrajectoryRecorderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.recorder = TrajectoryRecorder()

    def test_finished_points_survive_cleanup_and_next_recording(self) -> None:
        self.recorder.start((0.2, 0.3), timestamp=0.0)
        self.recorder.append((0.4, 0.5))
        self.recorder.append((0.6, 0.7))
        self.assertEqual(self.recorder.started_at, 0.0)

        points = self.recorder.finish()
        self.assertIsNone(self.recorder.started_at)
        self.assertEqual(self.recorder.snapshot(), ())
        self.recorder.start((0.9, 0.9), timestamp=1.0)
        self.assertEqual(points, ((0.2, 0.3), (0.4, 0.5), (0.6, 0.7)))

    def test_cancel_discards_points_and_prevents_finishing_them(self) -> None:
        self.recorder.start((0.2, 0.3), timestamp=1.0)
        self.recorder.cancel()
        self.recorder.cancel()
        self.assertEqual(self.recorder.snapshot(), ())
        self.assertIsNone(self.recorder.started_at)
        with self.assertRaises(RuntimeError):
            self.recorder.finish()
        with self.assertRaises(RuntimeError):
            self.recorder.append((0.4, 0.5))

    def test_snapshot_remains_unchanged_when_recording_continues(self) -> None:
        self.recorder.start((0.2, 0.3), timestamp=1.0)
        snapshot = self.recorder.snapshot()
        self.recorder.append((0.4, 0.5))
        self.assertEqual(snapshot, ((0.2, 0.3),))
        self.assertEqual(self.recorder.finish(), ((0.2, 0.3), (0.4, 0.5)))

    def test_start_replaces_old_points_and_time(self) -> None:
        self.recorder.start((0.2, 0.3), timestamp=1.0)
        self.recorder.append((0.4, 0.5))
        self.recorder.start((0.6, 0.7), timestamp=2.0)
        self.assertEqual(self.recorder.started_at, 2.0)
        self.assertEqual(self.recorder.finish(), ((0.6, 0.7),))
