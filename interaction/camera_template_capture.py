"""用实际 A→C 录制链路采集模板；类别由人标注，不自动学习预测结果。"""

from datetime import datetime
from pathlib import Path
from uuid import uuid4

from common.contracts import CanvasSpec, HandState, InteractionState, PenGeometry, UserAction
from interaction.camera_profile import (
    CAMERA_TIMING, CAMERA_MATCH_DISTANCE, CAMERA_MATCH_MARGIN, CAMERA_TURN_MODE,
    CAMERA_START_SETTLE_S, CAMERA_START_RADIUS,
)
from interaction.controller import InteractionController
from interaction.template_capture import TemplateCapture
from interaction.trajectory_templates import TemplateLibrary, load_default_templates


class CameraTemplateCapture(TemplateCapture):
    def __init__(self, path: str | Path, canvas: CanvasSpec | None = None, *,
                 template_directory: str | Path | None = None):
        self.controller = InteractionController(
            canvas=canvas, timing=CAMERA_TIMING, templates=(),
            max_match_distance=CAMERA_MATCH_DISTANCE, min_match_margin=CAMERA_MATCH_MARGIN,
            turn_mode=CAMERA_TURN_MODE,
            start_settle_s=CAMERA_START_SETTLE_S, start_radius=CAMERA_START_RADIUS,
        )
        self.controller.handle_action(UserAction.TOGGLE_MODE)
        super().__init__(path, canvas, source="camera", judge=self.controller.trajectory_judge)
        self.template_directory = template_directory
        self.saved_as: str | None = None
        # 启动时校验识别用的全部模板；不等待画完才报告损坏文件。
        self.matching_templates()

    @property
    def is_drawing(self):
        return self.controller.state == InteractionState.RECORDING

    @property
    def raw_points(self):
        return self._points or self.controller.snapshot().trajectory

    @property
    def completed(self) -> bool:
        return bool(self._points)

    def matching_templates(self):
        return load_default_templates(
            self.library.judge, directory=self.template_directory, camera_path=self.path,
        )

    def update(
        self, hand: HandState | None, now: float, *, pen_geometry: PenGeometry | None = None,
    ) -> bool:
        """每轮调用；完成时先备份完整轨迹，再暂停 C，等待人工保存或重画。"""
        if hand is not None:
            self.controller.update(hand, pen_geometry=pen_geometry)
        completed = False
        if not self._points and self.controller.state == InteractionState.JUDGING:
            self._points = self.controller.snapshot().trajectory
            self.controller.handle_action(UserAction.TOGGLE_PAUSE)
            completed = True
        self.controller.tick(now, [])
        return completed

    def clear(self):
        super().clear()
        self.saved_as = None
        self.controller.handle_action(UserAction.CLEAR)
        if self.controller.paused:
            self.controller.handle_action(UserAction.TOGGLE_PAUSE)

    def recognize(self):
        if self.is_drawing or not self._points:
            raise ValueError("请先捏合绘制完整一笔，再稳定张掌结束。")
        return self.library.judge.recognize(self._points, self.matching_templates())

    def save(self, template_id, label):
        # 父类在落盘成功后才标记 saved，失败后可以重试。
        if not self.completed:
            raise ValueError("请先稳定张掌，完成这一笔。")
        template = super().save(template_id, label)
        self.saved_as = "template"
        return template

    def save_evaluation(self, label: str, directory: str | Path) -> Path:
        """一笔只选一种用途，防止同一条轨迹同时入库和作为独立测试。"""
        if self.saved:
            raise ValueError("这一笔已有保存用途，请重画新的一笔作为测试。")
        if self.is_drawing or not self._points:
            raise ValueError("请先完成一笔轨迹。")
        identifier = f"{label}_camera_test_{uuid4().hex[:10]}"
        library = TemplateLibrary(self.library.judge)
        library.add_template(identifier, label, self._points, source_str="camera_evaluation")
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:10]}.json"
        library.save(path)
        self.saved, self.saved_as = True, "evaluation"
        return path
