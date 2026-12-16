import unittest

from interaction.controller import InteractionController
from perception.mock import sample_states


class ContractFlowTests(unittest.TestCase):
    def test_lost_hand_stops_emission_and_recovery_has_zero_speed(self):
        states = sample_states()
        controller = InteractionController()
        moving = controller.update(states[2])[0]
        lost = controller.update(states[3])[0]
        recovered = states[4]
        self.assertGreater(moving.intensity, 0.0)
        self.assertIsNone(lost.position)
        self.assertEqual(lost.intensity, 0.0)
        self.assertEqual(recovered.speed, 0.0)
        self.assertEqual(recovered.velocity, (0.0, 0.0))

    def test_mock_timestamps_are_strictly_increasing(self):
        times = [state.timestamp for state in sample_states()]
        self.assertTrue(all(a < b for a, b in zip(times, times[1:])))


if __name__ == "__main__":
    unittest.main()
