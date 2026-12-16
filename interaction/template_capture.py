"""鼠标模板采集的数据流程，窗口层位于 demos.draw_templates。"""

from math import isfinite
from pathlib import Path
from time import monotonic

from common.contracts import CanvasSpec, Point
from interaction.trajectory_judge import RecognitionResult, TrajectoryJudge
from interaction.trajectory_recorder import TrajectoryRecorder
from interaction.trajectory_templates import TemplateLibrary, TrajectoryTemplate, load_default_templates


def normalize_mouse_point(x: float, y: float, width: int, height: int) -> Point | None:
    """画布内的像素转换为 [0,1] 坐标；画布外返回 None。"""
    if width <= 0 or height <= 0:
        raise ValueError("Canvas display size must be positive")
    if not isfinite(x) or not isfinite(y) or not (0 <= x <= width and 0 <= y <= height):
        return None
    return (x / width, y / height)


class TemplateCapture:
    def __init__(self, path: str | Path, canvas: CanvasSpec | None = None, *,
                 source: str = "mouse", judge: TrajectoryJudge | None = None) -> None:
        if not isinstance(source, str) or not source.strip():
            raise ValueError("source must be nonempty")
        self.source = source
        self.path = Path(path)
        self.library = TemplateLibrary(judge if judge is not None else TrajectoryJudge(canvas))
        if canvas is not None and self.library.judge.canvas != canvas:
            raise ValueError("Capture canvas does not match the judge canvas")
        if self.path.exists():
            self.library.load(self.path)
        self.recorder = TrajectoryRecorder()
        self._points: tuple[Point, ...] = ()
        self._last_point: Point | None = None
        self.saved = False

    @property
    def is_drawing(self) -> bool:
        return self.recorder.started_at is not None

    @property
    def raw_points(self) -> tuple[Point, ...]:
        return self.recorder.snapshot() if self.is_drawing else self._points

    def clear(self) -> None:
        """只清理当前笔迹，已保存的模板仍留在库中。"""
        self.recorder.cancel()
        self._points = ()
        self._last_point = None
        self.saved = False

    def begin(self, point: Point) -> None:
        self.clear()
        self.recorder.start(point, monotonic())
        self._last_point = point

    def append(self, point: Point) -> None:
        if self.is_drawing and point != self._last_point:
            self.recorder.append(point)
            self._last_point = point

    def finish(self, point: Point) -> None:
        if self.is_drawing:
            self.append(point)
            self._points = self.recorder.finish()

    def next_template_id(self, label: str) -> str:
        prefix = label.strip() or "sample"
        existing = {template.template_id for template in self.library.templates}
        number = 1
        while f"{prefix}_{self.source}_{number:02d}" in existing:
            number += 1
        return f"{prefix}_{self.source}_{number:02d}"

    def recognize(self) -> RecognitionResult:
        """用基础模板和当前文件中已保存的模板识别本笔，不将本笔加入模板库。"""
        if self.is_drawing:
            raise ValueError("请先松开鼠标，完成这一笔。")
        if not self._points:
            raise ValueError("请先在画布中绘制一笔轨迹。")
        judge = self.library.judge
        templates = load_default_templates(judge, custom_path=self.path)
        return judge.recognize(self._points, templates)

    def save(self, template_id: str, label: str) -> TrajectoryTemplate:
        """完成校验和磁盘保存后才更新内存；失败时保留笔迹供重试。"""
        if self.is_drawing:
            raise ValueError("请先松开鼠标，完成这一笔。")
        if self.saved:
            raise ValueError("这一笔已经保存，请重画后再添加样本。")
        if not self._points:
            raise ValueError("请先在画布中绘制一笔轨迹。")

        # 每次保存前重新读取文件，保留文件中已经存在的全部样本。
        candidate = TemplateLibrary(self.library.judge)
        existed = self.path.exists()
        if existed:
            candidate.load(self.path)
        else:
            for template in self.library.templates:
                candidate.add_template(
                    template.template_id, template.label, template.raw_points,
                    template.drawing_hint, template.source,
                )
        template = candidate.add_template(
            template_id.strip(), label.strip(), self._points, source_str=self.source,
        )
        candidate.save(self.path, overwrite=existed)
        self.library = candidate
        self.saved = True
        return template
