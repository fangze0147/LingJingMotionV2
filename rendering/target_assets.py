"""Read offline point clouds whose point indices correspond across frames."""

import json
from math import isfinite
from pathlib import Path

from common.contracts import Point

Frames = tuple[tuple[Point, ...], ...]


def load_target(path: Path) -> tuple[Frames, tuple[float, ...]]:
    with path.open(encoding="utf-8") as source:
        data = json.load(source)
    try:
        raw_frames = data["frames"]
        durations = tuple(float(value) for value in data["durations_s"])
        frames = tuple(tuple((float(x), float(y)) for x, y in frame)
                       for frame in raw_frames)
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"Invalid point cloud: {path}") from error
    if (not 1 <= len(frames) <= 120 or len(frames) != len(durations)
            or not 1 <= len(frames[0]) <= 2400
            or any(len(frame) != len(frames[0]) for frame in frames)
            or any(not isfinite(value) or not -2 <= value <= 2
                   for frame in frames for point in frame for value in point)
            or any(not isfinite(value) or not .001 <= value <= 60
                   for value in durations)):
        raise ValueError(f"Invalid point count, coordinates or frame durations: {path}")
    return frames, durations
