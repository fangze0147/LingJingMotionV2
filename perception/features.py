"""A02 raw geometry, independent of OpenCV and MediaPipe.

Input points must already be mirrored. No smoothing, motion or pose classifier yet.
"""

from dataclasses import dataclass
from math import dist, hypot, isfinite
from collections.abc import Sequence

from common.contracts import CanvasSpec, HandState, PenGeometry, Point


def pen_geometry(
    points: Sequence[Point],
    aspect: float,
    world: Sequence[tuple[float, float, float]] = (),
) -> PenGeometry | None:
    """给 SPELL 提取同帧手形。aspect 是相机画面高/宽，三维数据只验证指尖距离。"""
    if len(points) != 21 or not isfinite(aspect) or aspect <= 0:
        return None
    if not all(isfinite(v) for i in (0, 4, 5, 8, 9, 13, 17) for v in points[i]):
        return None

    def xy(i: int) -> Point:
        return points[i][0], points[i][1] * aspect

    palm = tuple(xy(i) for i in (0, 5, 9, 13, 17))
    width = dist(palm[1], palm[-1])
    length = dist(palm[0], palm[2])
    # 手掌侧转时二维掌宽变小，用掌长补偿，但至多放大两倍。
    scale = max(width, min(.8 * length, 2. * width))
    if scale < .005:
        return None
    world_gap = None
    if len(world) == 21 and all(isfinite(v) for i in (4, 5, 8, 17) for v in world[i]):
        width_3d = dist(world[5], world[17])
        if width_3d > 1e-6:
            world_gap = dist(world[4], world[8]) / width_3d
    thumb, index = xy(4), xy(8)
    return PenGeometry(
        palm=palm,
        tip=((thumb[0] + index[0]) / 2, (thumb[1] + index[1]) / 2),
        scale=scale, gap=dist(thumb, index) / scale, world_gap=world_gap,
        tips_visible=all(0. <= v <= 1. for i in (4, 8) for v in points[i]),
    )


def hand_state_from_points(
    points: Sequence[Point] | None,
    timestamp: float,
    canvas: CanvasSpec = CanvasSpec(),
    min_palm_width: float = 1e-4,
) -> HandState:
    """Map 21 normalized (x, y) pairs to a v0.2 sample.

    Bad geometry yields an invalid sample; bad timestamp/config raises ValueError.
    min_palm_width is measured in canvas widths. Confidence filtering belongs
    to the detector adapter; z and handedness are not used here.
    """
    invalid = HandState(timestamp=timestamp, valid=False)
    if not isfinite(min_palm_width) or min_palm_width <= 0:
        raise ValueError('min_palm_width must be finite and positive')
    if points is None or len(points) != 21:
        return invalid
    try:
        if any(len(p) != 2 or any(not isfinite(v) for v in p) for p in points):
            return invalid
    except (TypeError, ValueError):
        return invalid

    aspect = canvas.height / canvas.width

    def distance(a: Point, b: Point) -> float:
        return hypot(a[0] - b[0], (a[1] - b[1]) * aspect)

    # Compute geometry before clipping output positions, so border clipping
    # does not turn an extended finger into an artificial pinch.
    palm_width = distance(points[5], points[17])
    if not isfinite(palm_width) or palm_width < min_palm_width:
        return invalid
    pinch_ratio = distance(points[4], points[8]) / palm_width
    tips = (4, 8, 12, 16, 20)
    gather_ratio = max(distance(points[a], points[b]) for i, a in enumerate(tips)
                       for b in tips[i + 1:]) / palm_width
    extensions = []
    for base in (5, 9, 13, 17):
        chain = points[base:base + 4]
        length = sum(distance(a, b) for a, b in zip(chain, chain[1:]))
        if not isfinite(length) or length < min_palm_width:
            return invalid
        straightness = distance(chain[0], chain[-1]) / length
        extensions.append(max(0.0, min(1.0, (straightness - 0.5) / 0.5)))
    if not isfinite(pinch_ratio):
        return invalid

    def center(indices: tuple[int, ...]) -> Point:
        return tuple(max(0.0, min(1.0, sum(points[i][axis] / len(indices)
                                          for i in indices)))
                     for axis in (0, 1))

    return HandState(
        timestamp=timestamp, valid=True,
        position=center((8,)), palm_position=center((0, 5, 9, 13, 17)),
        pinch_position=center((4, 8)),
        pinch_ratio=pinch_ratio, openness=sum(extensions) / 4, gather_ratio=gather_ratio,
        # UNKNOWN and zero motion explicitly mean not implemented in A02.
    )


def tracking_state_from_points(points, timestamp, canvas=CanvasSpec(), min_palm_width=1e-4):
    """Track the index independently; supply available geometry for SPELL."""
    invalid = HandState(timestamp, False)
    def usable(index):
        try:
            return len(points[index]) == 2 and all(isfinite(v) for v in points[index])
        except (IndexError, TypeError):
            return False
    if not usable(8):
        return invalid
    def center(indices):
        return tuple(max(0., min(1., sum(points[i][axis] for i in indices)/len(indices)))
                     for axis in (0,1))
    palm_indices = (0,5,9,13,17)
    palm = center(palm_indices) if all(usable(i) for i in palm_indices) else None
    if not isfinite(min_palm_width) or min_palm_width <= 0:
        raise ValueError('min_palm_width must be finite and positive')
    pinch_position = pinch_ratio = None
    if all(usable(i) for i in (4, 5, 8, 17)):
        aspect = canvas.height / canvas.width
        def distance(a, b):
            return hypot(a[0] - b[0], (a[1] - b[1]) * aspect)
        width = distance(points[5], points[17])
        if isfinite(width) and width >= min_palm_width:
            ratio = distance(points[4], points[8]) / width
            if isfinite(ratio):
                pinch_position, pinch_ratio = center((4, 8)), ratio
    geometry = hand_state_from_points(points, timestamp, canvas, min_palm_width)
    return HandState(timestamp, True, position=center((8,)), palm_position=palm,
                     pinch_position=pinch_position, pinch_ratio=pinch_ratio,
                     openness=geometry.openness)


def index_tip_is_crowded(points, canvas=CanvasSpec()):
    """Geometric ambiguity hint, not a model confidence or gesture decision."""
    try:
        if len(points) != 21 or any(not isfinite(v) for p in points for v in p):
            return False
        aspect=canvas.height/canvas.width
        def distance(a,b):
            return hypot(a[0]-b[0],(a[1]-b[1])*aspect)
        width=distance(points[5],points[17])
        if width < .005:
            return False
        return min(distance(points[8],points[i]) for i in (0,1,2,3,4,9,10,11,12,13,14,15,16,17,18,19,20)) < .22*width
    except (TypeError,IndexError):
        return False


@dataclass(frozen=True)
class HandQuality:
    """Per-frame reliability hints for the processor; not part of HandState v0.2."""

    palm_width: float | None = None  # |5-17| in canvas widths, from unclipped points.
    out_of_frame: bool = False       # At least one landmark lies outside the image.
    tip_out_of_frame: bool = False   # Landmark 8 itself lies outside the image.


def hand_quality(points, canvas=CanvasSpec()):
    """Report frame-border and hand-scale facts derived from unclipped landmarks.

    Clipping happens when HandState positions are produced, so a partly visible
    hand hides its own loss of information.  These hints let the processor stop
    trusting palm-relative offsets exactly while the hand crosses the border.
    """
    if not points or len(points) != 21:
        return HandQuality()
    try:
        if any(len(p) != 2 or any(not isfinite(value) for value in p) for p in points):
            return HandQuality()
    except (TypeError, ValueError):
        return HandQuality()
    aspect = canvas.height / canvas.width
    width = hypot(points[5][0] - points[17][0], (points[5][1] - points[17][1]) * aspect)

    def inside(point):
        return 0. <= point[0] <= 1. and 0. <= point[1] <= 1.

    return HandQuality(palm_width=width if isfinite(width) and width > 0 else None,
                       out_of_frame=not all(inside(point) for point in points),
                       tip_out_of_frame=not inside(points[8]))
