"""校验、预处理单笔轨迹，并通过 $1 模板距离返回识别结果。"""

from collections.abc import Sequence
from dataclasses import dataclass
from math import atan2, cos, hypot, isclose, isfinite, radians, sin, sqrt
from typing import TYPE_CHECKING

from common.contracts import CanvasSpec, Point
from interaction.turn_features import TurnFeatures, TurnMode, turn_features

TURN_LABELS = frozenset(("s", "lightning"))
# 只复核 $1 形状距离接近的两类，按标准化方框的边长计。
TURN_REVIEW_GAP = 0.05
TURN_WEIGHT = 0.15

if TYPE_CHECKING:
    from interaction.trajectory_templates import TrajectoryTemplate


@dataclass(frozen=True)
class RecognitionResult:
    label: str
    accepted: bool
    distance: float | None
    reason: str


def path_length(points: Sequence[Point]) -> float:
    """累加相邻点的欧氏距离，点数不足两个时返回 0.0。"""
    length = 0.0
    for i in range(1, len(points)):
        previous_x, previous_y = points[i - 1]
        current_x, current_y = points[i]
        length += hypot(current_x - previous_x, current_y - previous_y)
    return length


class TrajectoryJudge:
    def __init__(
        self,
        canvas: CanvasSpec | None = None,
        *,
        min_path_length: float = 0.05,
        max_match_distance: float = 0.10,
        min_match_margin: float = 0.0,
        turn_mode: TurnMode = "off",
    ) -> None:
        if (
            isinstance(min_path_length, bool)
            or not isinstance(min_path_length, (int, float))
            or not isfinite(min_path_length)
            or min_path_length <= 0.0
        ):
            raise ValueError("min_path_length must be finite and positive")
        if (
            isinstance(max_match_distance, bool)
            or not isinstance(max_match_distance, (int, float))
            or not isfinite(max_match_distance)
            or max_match_distance <= 0.0
        ):
            raise ValueError("max_match_distance must be finite and positive")
        self.canvas = canvas if canvas is not None else CanvasSpec()
        self.min_path_length = min_path_length
        self.max_match_distance = max_match_distance
        if (
            isinstance(min_match_margin, bool)
            or not isinstance(min_match_margin, (int, float))
            or not isfinite(min_match_margin)
            or min_match_margin < 0.0
        ):
            raise ValueError("min_match_margin must be finite and nonnegative")
        self.min_match_margin = min_match_margin
        if turn_mode not in ("off", "geometry", "dtw"):
            raise ValueError("turn_mode must be off, geometry or dtw")
        self.turn_mode = turn_mode

    def normalize_coordinates(self, points: Sequence[Point]) -> tuple[Point, ...]:
        """输入为 A 已归一化的坐标，将横纵统一成画布宽度单位。"""
        ratio = self.canvas.height / self.canvas.width
        metric_points: list[Point] = []
        for point in points:
            if not isinstance(point, (tuple, list)) or len(point) != 2:
                raise ValueError("Each point must contain exactly two coordinates")
            for value in point:
                if (
                    isinstance(value, bool) or not isinstance(value, (int, float))
                    or not isfinite(value) or not 0.0 <= value <= 1.0
                ):
                    raise ValueError("Input coordinates must be finite numbers in [0, 1]")
            x, y = point
            metric_points.append((x, y * ratio))
        return tuple(metric_points)

    def validate(self, points: Sequence[Point]) -> RecognitionResult | None:
        """拒绝时返回结果。返回 None 表示可继续后续重采样和模板匹配。"""
        if len(points) < 2:
            return RecognitionResult(
                label="unknown", accepted=False, distance=None,
                reason="轨迹点数不足，请重新绘制",
            )
        try:
            metric_points = self.normalize_coordinates(points)
        except ValueError:
            return RecognitionResult(
                label="unknown", accepted=False, distance=None,
                reason="轨迹坐标无效，请重新绘制",
            )
        length = path_length(metric_points)
        if length < self.min_path_length:
            return RecognitionResult(
                label="unknown", accepted=False, distance=None,
                reason="轨迹过短，请重新绘制",
            )
        return None

    def resample(self, points: Sequence[Point], n: int = 64) -> tuple[Point, ...]:
        """沿路径等距离取 n 个点，保留起点和终点，不修改输入。"""
        if isinstance(n, bool) or not isinstance(n, int) or n < 2:
            raise ValueError("n must be an integer greater than or equal to 2")
        if len(points) < 2:
            raise ValueError("At least two points are required")
        length = path_length(points)
        interval = length / (n - 1)
        if not isfinite(interval) or interval <= 0.0:
            raise ValueError("The path must have a finite positive length")

        src_points: list[Point] = list(points)
        dst_points: list[Point] = [src_points[0]]
        accumulated = 0.0
        i = 1
        while i < len(src_points) and len(dst_points) < n:
            x1, y1 = src_points[i - 1]
            x2, y2 = src_points[i]
            segment_length = hypot(x2 - x1, y2 - y1)
            if segment_length == 0.0:
                i += 1
                continue
            if accumulated + segment_length >= interval:
                ratio = (interval - accumulated) / segment_length
                point = (x1 + ratio * (x2 - x1), y1 + ratio * (y2 - y1))
                dst_points.append(point)
                src_points.insert(i, point)
                accumulated = 0.0
            else:
                accumulated += segment_length
            i += 1

        # 浮点误差可能使最后一个采样点遗漏；终点始终使用原坐标。
        if len(dst_points) == n - 1:
            dst_points.append(src_points[-1])
        else:
            dst_points[-1] = src_points[-1]
        return tuple(dst_points)

    def rotate_to_zero(self, points: Sequence[Point]) -> tuple[Point, ...]:
        """绕重心旋转，使起点指向重心的方向与 x 轴正方向一致。"""
        if not points:
            raise ValueError("At least one point is required")
        cx = sum(x for x, y in points) / len(points)
        cy = sum(y for x, y in points) / len(points)
        start_x, start_y = points[0]
        angle = -atan2(cy - start_y, cx - start_x)
        return self.rotate_by_radians(points, angle)

    def rotate_by_radians(
        self, points: Sequence[Point], angle: float,
    ) -> tuple[Point, ...]:
        """按给定弧度绕重心旋转，返回独立坐标元组，不修改输入。"""
        if not points:
            raise ValueError("At least one point is required")
        if (
            isinstance(angle, bool) or not isinstance(angle, (int, float))
            or not isfinite(angle)
        ):
            raise ValueError("angle must be a finite number in radians")
        cx = sum(x for x, y in points) / len(points)
        cy = sum(y for x, y in points) / len(points)
        cos_angle = cos(angle)
        sin_angle = sin(angle)
        rotated_points: list[Point] = []
        for x, y in points:
            dx = x - cx
            dy = y - cy
            rotated_x = dx * cos_angle - dy * sin_angle + cx
            rotated_y = dx * sin_angle + dy * cos_angle + cy
            rotated_points.append((rotated_x, rotated_y))
        return tuple(rotated_points)

    def scale_to_square(
        self, points: Sequence[Point], size: float = 1.0,
    ) -> tuple[Point, ...]:
        """宽高分别缩放到 size；零宽或零高的轴保持为零。"""
        if not points:
            raise ValueError("At least one point is required")
        if (
            isinstance(size, bool) or not isinstance(size, (int, float))
            or not isfinite(size) or size <= 0.0
        ):
            raise ValueError("size must be finite and positive")
        min_x = min(x for x, y in points)
        max_x = max(x for x, y in points)
        min_y = min(y for x, y in points)
        max_y = max(y for x, y in points)
        width = max_x - min_x
        height = max_y - min_y
        # 旋转直线可能留下浮点级的微小宽高，避免将其放大成整条轴。
        tolerance = max(width, height) * 1e-12
        scale_width = size / width if width > tolerance else 0.0
        scale_height = size / height if height > tolerance else 0.0
        return tuple(
            ((x - min_x) * scale_width, (y - min_y) * scale_height)
            for x, y in points
        )

    def translate_to_origin(self, points: Sequence[Point]) -> tuple[Point, ...]:
        """将当前轨迹的重心平移到原点，保持相对位置。"""
        if not points:
            raise ValueError("At least one point is required")
        cx = sum(x for x, y in points) / len(points)
        cy = sum(y for x, y in points) / len(points)
        return tuple((x - cx, y - cy) for x, y in points)

    def path_distance(self, points1: Sequence[Point], points2: Sequence[Point]) -> float:
        """计算两条非空、等长轨迹的平均对应点距离。"""
        if not points1 or len(points1) != len(points2):
            raise ValueError("Both point sequences must be nonempty and have the same length")
        total_distance = 0.0
        for (x1, y1), (x2, y2) in zip(points1, points2):
            total_distance += hypot(x2 - x1, y2 - y1)
        return total_distance / len(points1)

    def preprocess(
        self, points: Sequence[Point], *, n: int = 64, size: float = 1.0,
    ) -> tuple[Point, ...]:
        """接收 A 的 [0,1] 坐标；拒绝无效轨迹，返回独立的标准化点序列。"""
        rejection = self.validate(points)
        if rejection is not None:
            raise ValueError(rejection.reason)
        metric_points = self.normalize_coordinates(points)
        resampled_points = self.resample(metric_points, n)
        rotated_points = self.rotate_to_zero(resampled_points)
        scaled_points = self.scale_to_square(rotated_points, size)
        return self.translate_to_origin(scaled_points)

    def distance_by_angle(
        self, points: Sequence[Point], template: Sequence[Point], angle: float,
    ) -> float:
        """输入与模板均已预处理；旋转输入后计算对应点平均距离。"""
        rotated_points = self.rotate_by_radians(points, angle)
        return self.path_distance(rotated_points, template)

    def golden_angle_search(
        self, points: Sequence[Point], template: Sequence[Point],
    ) -> float:
        """在 -45° 到 +45° 搜索，以 2° 区间宽度停止，返回找到的最小距离。"""
        phi = (sqrt(5) - 1) / 2  # 约 0.618
        a = radians(-45.0)
        b = radians(45.0)
        tolerance = radians(2.0)
        x1 = a + (1 - phi) * (b - a)
        x2 = a + phi * (b - a)
        d1 = self.distance_by_angle(points, template, x1)
        d2 = self.distance_by_angle(points, template, x2)
        while abs(b - a) > tolerance:
            if d1 < d2:
                b = x2
                x2 = x1
                d2 = d1
                x1 = a + (1 - phi) * (b - a)
                d1 = self.distance_by_angle(points, template, x1)
            else:
                a = x1
                x1 = x2
                d1 = d2
                x2 = a + phi * (b - a)
                d2 = self.distance_by_angle(points, template, x2)
        return min(d1, d2)

    def describe_turns(self, points: Sequence[Point]) -> TurnFeatures:
        """保留真实转角，几何特征与 $1 的方框缩放分开计算。"""
        return turn_features(self.resample(self.normalize_coordinates(points), 64))

    def _too_close(self, gap: float) -> bool:
        return gap < self.min_match_margin and not isclose(
            gap, self.min_match_margin, rel_tol=1e-9, abs_tol=1e-12,
        )

    def _review_turns(
        self, points: Sequence[Point], candidates: list[tuple[float, "TrajectoryTemplate"]],
        other_distance: float, size: float,
    ) -> RecognitionResult:
        """对 S 和闪电按单个模板联合打分，同类只保留得分最低的一条。"""
        query = self.describe_turns(points)
        best: dict[str, tuple[float, float]] = {}
        for distance, template in candidates:
            reference = self.describe_turns(template.raw_points)
            delta = query.distance(reference)
            if self.turn_mode == "dtw":
                delta += query.alignment_distance(reference)
            score = distance + size * TURN_WEIGHT * delta
            record = (score, distance)
            if template.label not in best or record < best[template.label]:
                best[template.label] = record

        first, second = sorted(best, key=best.__getitem__)
        score, raw_distance = best[first]
        # 第三类没有几何加分或扣分。换到另一类后仍须和第三类保持距离。
        if (self._too_close(best[second][0] - score)
                or other_distance <= raw_distance
                or self._too_close(other_distance - raw_distance)):
            return RecognitionResult(
                "unknown", False, min(d for d, _ in candidates),
                "轨迹在 s 与 lightning 等候选之间不够明确，请重画并突出转折",
            )
        method = "转角与 DTW 复核" if self.turn_mode == "dtw" else "转角复核"
        return RecognitionResult(first, True, raw_distance, f"轨迹匹配成功（{method}）")

    def recognize(
        self, points: Sequence[Point], templates: Sequence["TrajectoryTemplate"],
        *, n: int = 64, size: float = 1.0,
    ) -> RecognitionResult:
        """比较正反绘制方向；按类别比较最优距离，拒绝超限或类别含糊的轨迹。"""
        rejection = self.validate(points)
        if rejection is not None:
            return rejection
        if not templates:
            return RecognitionResult("unknown", False, None, "尚未加载轨迹模板")
        processed_points = self.preprocess(points, n=n, size=size)
        reversed_points = self.preprocess(tuple(reversed(points)), n=n, size=size)
        best_label = "unknown"
        best_distance = float("inf")
        class_distances: dict[str, float] = {}
        turn_candidates = []
        for template in templates:
            if not template.label or template.label == "unknown":
                raise ValueError("A matching template must have a non-unknown label")
            if len(template.points) != n:
                raise ValueError(f"Template {template.template_id} has a different point count")
            if not all(isfinite(value) for point in template.points for value in point):
                raise ValueError(f"Template {template.template_id} contains nonfinite coordinates")
            width = max(x for x, y in template.points) - min(x for x, y in template.points)
            height = max(y for x, y in template.points) - min(y for x, y in template.points)
            if not isclose(max(width, height), size, rel_tol=1e-9, abs_tol=1e-12):
                raise ValueError(f"Template {template.template_id} has a different reference size")
            distance = min(
                self.golden_angle_search(processed_points, template.points),
                self.golden_angle_search(reversed_points, template.points),
            )
            if self.turn_mode != "off" and template.label in TURN_LABELS and distance <= self.max_match_distance:
                turn_candidates.append((distance, template))
            class_distances[template.label] = min(
                class_distances.get(template.label, float("inf")), distance,
            )
            if distance < best_distance:
                best_distance = distance
                best_label = template.label
        if best_distance <= self.max_match_distance:
            alternatives = sorted(
                (distance, label) for label, distance in class_distances.items()
                if label != best_label
            )
            if alternatives:
                next_distance, next_label = alternatives[0]
                margin = next_distance - best_distance
                if (self.turn_mode != "off" and {best_label, next_label} == TURN_LABELS
                        and next_distance <= self.max_match_distance
                        and margin <= TURN_REVIEW_GAP * size):
                    other = alternatives[1][0] if len(alternatives) > 1 else float("inf")
                    return self._review_turns(points, turn_candidates, other, size)
                if self._too_close(margin):
                    return RecognitionResult(
                        "unknown", False, best_distance,
                        f"轨迹在 {best_label} 与 {next_label} 之间不够明确，请重画并突出转折",
                    )
            return RecognitionResult(best_label, True, best_distance, "轨迹匹配成功")
        return RecognitionResult(
            "unknown", False, best_distance,
            f"轨迹与模板差异过大，最接近 {best_label}，请重新绘制",
        )

    def recognizer(
        self, points: Sequence[Point], templates: Sequence["TrajectoryTemplate"],
        *, n: int = 64, size: float = 1.0,
    ) -> RecognitionResult:
        """保留早期方法名，使用相同的识别流程。"""
        return self.recognize(points, templates, n=n, size=size)
