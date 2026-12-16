"""生成、保存和加载单笔轨迹模板。文件保留原始坐标，加载时统一预处理。"""

from collections.abc import Sequence
from dataclasses import dataclass
from html import escape
import json
from math import cos, hypot, pi, sin
from pathlib import Path
from tempfile import NamedTemporaryFile

from common.contracts import CanvasSpec, Point
from interaction.trajectory_judge import TrajectoryJudge

DEFAULT_TEMPLATE_DIRECTORY = Path(__file__).resolve().parents[1] / "data/templates"


@dataclass(frozen=True)
class TrajectoryTemplate:
    template_id: str
    label: str
    raw_points: tuple[Point, ...]
    points: tuple[Point, ...]
    drawing_hint: str
    source: str


class TemplateLibrary:
    """管理轨迹模板。ID 唯一，label 可以重复；加载文件会替换当前库。"""

    def __init__(self, judge: TrajectoryJudge) -> None:
        self.judge = judge
        self._templates: dict[str, TrajectoryTemplate] = {}

    def add_template(
        self, template_id: str, label: str, raw_points: Sequence[Point],
        drawing_hint: str = "", source_str: str = "hand_drawn",
    ) -> TrajectoryTemplate:
        """复制原始坐标并预处理；检查失败时不改变模板库。"""
        if not isinstance(template_id, str) or not template_id.strip():
            raise ValueError("Template id must be a nonempty string")
        if not isinstance(label, str) or not label.strip() or label == "unknown":
            raise ValueError("Template label must be nonempty and cannot be unknown")
        if not isinstance(drawing_hint, str):
            raise ValueError("Template drawing_hint must be a string")
        if not isinstance(source_str, str) or not source_str.strip():
            raise ValueError("Template source must be a nonempty string")
        if template_id in self._templates:
            raise ValueError(f"Duplicate template id: {template_id}")
        try:
            raw_copy = tuple(tuple(point) for point in raw_points)
        except TypeError as error:
            raise ValueError("Template points must be coordinate pairs") from error
        points = self.judge.preprocess(raw_copy)
        template = TrajectoryTemplate(
            template_id, label, raw_copy, points, drawing_hint, source_str,
        )
        self._templates[template_id] = template
        return template

    @property
    def templates(self) -> tuple[TrajectoryTemplate, ...]:
        """当前模板集合的只读快照。"""
        return tuple(self._templates.values())

    def save(self, path: str | Path, *, overwrite: bool = False) -> None:
        """保存原始坐标和画布。默认保留已有文件，空库不能保存。"""
        _write_template_file(path, self.templates, self.judge.canvas, overwrite=overwrite)

    def load(self, path: str | Path) -> None:
        """完整校验并重新预处理后替换当前库；失败时保留原有模板。"""
        templates = load_templates(path, self.judge)
        self._templates = {template.template_id: template for template in templates}


def _write_template_file(
    path: str | Path, templates: Sequence[TrajectoryTemplate], canvas: CanvasSpec,
    *, overwrite: bool = False,
) -> None:
    if not templates:
        raise ValueError("At least one template is required")
    sources = {template.source for template in templates}
    document = {
        "schema_version": 1,
        "source": next(iter(sources)) if len(sources) == 1 else "mixed",
        "canvas": {"width": canvas.width, "height": canvas.height},
        "templates": [
            {"id": template.template_id, "label": template.label,
             "drawing_hint": template.drawing_hint, "source": template.source,
             "points": template.raw_points}
            for template in templates
        ],
    }
    payload = json.dumps(document, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not overwrite:
        with path.open("x", encoding="utf-8", newline="\n") as file:
            file.write(payload)
        return

    # 先写完临时文件，再替换目标；写入失败时保留旧模板文件。
    temporary_path: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as file:
            temporary_path = Path(file.name)
            file.write(payload)
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _bezier(control: tuple[Point, Point, Point, Point], steps: int = 64) -> tuple[Point, ...]:
    points: list[Point] = []
    for i in range(steps + 1):
        t = i / steps
        weights = ((1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t ** 2, t ** 3)
        x = sum(weight * point[0] for weight, point in zip(weights, control))
        y = sum(weight * point[1] for weight, point in zip(weights, control))
        points.append((x, y))
    return tuple(points)


def generate_builtin_templates(
    canvas: CanvasSpec | None = None, *, n: int = 64, size: float = 1.0,
) -> tuple[TrajectoryTemplate, ...]:
    """每类生成一个基础模板。圆和螺旋以实际画布上的圆形定义。"""
    canvas = canvas if canvas is not None else CanvasSpec()
    judge = TrajectoryJudge(canvas)
    circle = tuple((0.5 + 0.44 * cos(-pi / 2 + 2 * pi * i / 128),
                    0.5 + 0.44 * sin(-pi / 2 + 2 * pi * i / 128)) for i in range(129))
    circle = circle[:-1] + (circle[0],)
    lightning = ((0.72, 0.04), (0.22, 0.52), (0.62, 0.46), (0.28, 0.96))
    spiral = tuple((0.5 + (0.46 - 0.41 * i / 192) * cos(-pi / 2 + 3 * pi * i / 192),
                    0.5 + (0.46 - 0.41 * i / 192) * sin(-pi / 2 + 3 * pi * i / 192))
                   for i in range(193))
    upper_s = _bezier(((0.82, 0.14), (0.08, 0.0), (0.08, 0.48), (0.5, 0.5)))
    lower_s = _bezier(((0.5, 0.5), (0.92, 0.52), (0.92, 1.0), (0.18, 0.86)))
    shapes = (
        ("circle", "顶部起笔，顺时针一圈，回到起点", circle),
        ("lightning", "右上起笔，向左下、向右、再向左下，一笔完成", lightning),
        ("spiral", "外圈顶部起笔，顺时针向内绘制一圈半", spiral),
        ("s", "右上起笔，先画上半弯，再画下半弯，到左下结束", upper_s + lower_s[1:]),
    )
    side = min(canvas.width, canvas.height) * 0.72
    templates: list[TrajectoryTemplate] = []
    for label, hint, unit_points in shapes:
        raw_points = tuple(
            (0.5 + (x - 0.5) * side / canvas.width,
             0.5 + (y - 0.5) * side / canvas.height)
            for x, y in unit_points
        )
        templates.append(TrajectoryTemplate(
            template_id=f"{label}_generated_01", label=label, raw_points=raw_points,
            points=judge.preprocess(raw_points, n=n, size=size), drawing_hint=hint,
            source="synthetic",
        ))
    return tuple(templates)


def write_builtin_templates(
    path: str | Path, canvas: CanvasSpec | None = None, *, overwrite: bool = False,
) -> tuple[TrajectoryTemplate, ...]:
    """写入原始坐标及来源说明；默认保留已有文件。"""
    canvas = canvas if canvas is not None else CanvasSpec()
    templates = generate_builtin_templates(canvas)
    _write_template_file(path, templates, canvas, overwrite=overwrite)
    return templates


def load_templates(
    path: str | Path, judge: TrajectoryJudge | None = None, *, n: int = 64, size: float = 1.0,
) -> tuple[TrajectoryTemplate, ...]:
    """加载原始模板并预处理；调用方提供的画布必须与文件一致。"""
    with Path(path).open(encoding="utf-8") as file:
        document = json.load(file)
    if (not isinstance(document, dict) or type(document.get("schema_version")) is not int
            or document["schema_version"] != 1):
        raise ValueError("Unsupported template schema_version")
    try:
        canvas = CanvasSpec(**document["canvas"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("Invalid template canvas") from error
    if judge is None:
        judge = TrajectoryJudge(canvas)
    elif judge.canvas != canvas:
        raise ValueError("Template canvas does not match the judge canvas")
    source = document.get("source")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("Template source must be a nonempty string")
    entries = document.get("templates")
    if not isinstance(entries, list) or not entries:
        raise ValueError("At least one template is required")
    seen_ids: set[str] = set()
    templates: list[TrajectoryTemplate] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Each template must be an object")
        template_id, label = entry.get("id"), entry.get("label")
        if (not isinstance(template_id, str) or not template_id.strip()
                or not isinstance(label, str) or not label.strip()):
            raise ValueError("Template id and label must be nonempty strings")
        if label == "unknown":
            raise ValueError("Template label cannot be unknown")
        if template_id in seen_ids:
            raise ValueError(f"Duplicate template id: {template_id}")
        hint = entry.get("drawing_hint", "")
        template_source = entry.get("source", source)
        if not isinstance(template_source, str) or not template_source.strip():
            raise ValueError(f"Invalid template source: {template_id}")
        if not isinstance(hint, str) or not isinstance(entry.get("points"), list):
            raise ValueError(f"Invalid template data: {template_id}")
        try:
            raw_points = tuple(tuple(point) for point in entry["points"])
            points = judge.preprocess(raw_points, n=n, size=size)
        except (TypeError, ValueError) as error:
            raise ValueError(f"Invalid points in template {template_id}: {error}") from error
        seen_ids.add(template_id)
        templates.append(TrajectoryTemplate(template_id, label, raw_points, points, hint, template_source))
    return tuple(templates)


def load_default_templates(
    judge: TrajectoryJudge, *, directory: str | Path | None = None,
    custom_path: str | Path | None = None,
    camera_path: str | Path | None = None,
) -> tuple[TrajectoryTemplate, ...]:
    """合并基础、鼠标和摄像头模板；缺少可选文件时跳过，损坏时报告。"""
    directory = Path(directory) if directory is not None else DEFAULT_TEMPLATE_DIRECTORY
    paths = [directory / "builtin.json"]
    custom_path = Path(custom_path) if custom_path is not None else directory / "custom.json"
    camera_path = Path(camera_path) if camera_path is not None else directory / "camera.json"
    for optional_path in (custom_path, camera_path):
        if optional_path.exists() and optional_path.resolve() not in {path.resolve() for path in paths}:
            paths.append(optional_path)
    templates: list[TrajectoryTemplate] = []
    seen_ids: set[str] = set()
    for path in paths:
        try:
            loaded = load_templates(path, judge)
        except ValueError as error:
            raise ValueError(f"Invalid template file {path.name}: {error}") from error
        for template in loaded:
            if template.template_id in seen_ids:
                raise ValueError(f"Duplicate template id across files: {template.template_id}")
            seen_ids.add(template.template_id)
            templates.append(template)
    return tuple(templates)


def write_template_preview(
    path: str | Path, templates: tuple[TrajectoryTemplate, ...], canvas: CanvasSpec | None = None,
    *, overwrite: bool = False,
) -> None:
    """生成 SVG 预览；绿色点为起点，橙色圈为终点，三角箭头指示方向。"""
    if not templates:
        raise ValueError("At least one template is required")
    canvas = canvas if canvas is not None else CanvasSpec()
    rows = (len(templates) + 1) // 2
    colors = ("#2563eb", "#d97706", "#7c3aed", "#059669")
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="{90 + 330 * rows}" '
           f'viewBox="0 0 1000 {90 + 330 * rows}">',
           '<rect width="100%" height="100%" fill="#f3f5f9"/>',
           '<g font-family="Microsoft YaHei,Arial,sans-serif">',
           '<text x="24" y="32" font-size="22" fill="#172033">基础轨迹模板 · 代码生成</text>',
           '<text x="24" y="57" font-size="14" fill="#566174">绿色点：起笔　橙色圈：结束　箭头：绘制方向</text>']
    for index, template in enumerate(templates):
        left, top = 24 + index % 2 * 488, 78 + index // 2 * 330
        color = colors[index % len(colors)]
        svg.extend((f'<rect x="{left}" y="{top}" width="464" height="312" rx="12" fill="white"/>',
                    f'<text x="{left + 16}" y="{top + 27}" font-size="19" fill="{color}">{escape(template.label)}</text>',
                    f'<text x="{left + 16}" y="{top + 49}" font-size="12" fill="#566174">{escape(template.drawing_hint)}</text>'))
        plot_width = min(430.0, 238.0 * canvas.width / canvas.height)
        plot_height = plot_width * canvas.height / canvas.width
        plot_left, plot_top = left + (464 - plot_width) / 2, top + 62 + (238 - plot_height) / 2
        points = tuple((plot_left + x * plot_width, plot_top + y * plot_height)
                       for x, y in template.raw_points)
        coords = " ".join(f"{x:.3f},{y:.3f}" for x, y in points)
        svg.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="3" '
                   'stroke-linecap="round" stroke-linejoin="round"/>')
        for x, y, radius, fill, stroke in (
            (*points[0], 4, "#16a34a", "white"), (*points[-1], 8, "none", "#ea580c"),
        ):
            svg.append(f'<circle cx="{x:.3f}" cy="{y:.3f}" r="{radius}" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
        i = min(max(1, len(points) // 3), len(points) - 1)
        x, y = points[i]
        dx, dy = x - points[i - 1][0], y - points[i - 1][1]
        length = hypot(dx, dy)
        if length > 0:
            ux, uy = dx / length, dy / length
            triangle = ((x + 7 * ux, y + 7 * uy),
                        (x - 5 * ux - 5 * uy, y - 5 * uy + 5 * ux),
                        (x - 5 * ux + 5 * uy, y - 5 * uy - 5 * ux))
            coords = " ".join(f"{px:.3f},{py:.3f}" for px, py in triangle)
            svg.append(f'<polygon points="{coords}" fill="{color}"/>')
    svg.append('</g></svg>')
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w" if overwrite else "x", encoding="utf-8", newline="\n") as file:
        file.write("\n".join(svg) + "\n")
