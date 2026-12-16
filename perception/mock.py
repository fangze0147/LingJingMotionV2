"""Deterministic synthetic input for integration; no camera required."""

from collections.abc import Iterable

from common.contracts import HandState, Pose


class MockPerceptionSource:
    """One scripted poll per read; timestamps use the demo's virtual clock."""

    def __init__(self, samples: Iterable[HandState | None] | None = None) -> None:
        self._samples = iter(sample_states() if samples is None else samples)
        self._closed = False

    def read(self) -> HandState | None:
        if self._closed:
            raise RuntimeError("source is closed")
        try:
            return next(self._samples)
        except StopIteration:
            raise EOFError("synthetic replay finished") from None

    def close(self) -> None:
        self._closed = True


def sample_states() -> list[HandState]:
    return [
        HandState(timestamp=0.0, valid=False),
        HandState(timestamp=0.1, valid=True, position=(0.4, 0.5),
                  pinch_position=(0.42, 0.45), pinch_ratio=0.8,
                  openness=0.9, pose=Pose.OPEN_HAND),
        HandState(timestamp=0.2, valid=True, position=(0.45, 0.5),
                  pinch_position=(0.47, 0.45), velocity=(0.5, 0.0),
                  speed=0.5, pinch_ratio=0.15, openness=0.2, pose=Pose.PINCH),
        HandState(timestamp=0.3, valid=False),
        HandState(timestamp=0.4, valid=True, position=(0.8, 0.5),
                  pinch_position=(0.82, 0.45), pinch_ratio=0.8,
                  openness=0.9, pose=Pose.OPEN_HAND),
    ]
