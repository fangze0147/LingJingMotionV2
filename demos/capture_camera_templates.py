"""真实摄像头轨迹采集：python -m demos.capture_camera_templates。"""

import argparse
from pathlib import Path
from time import monotonic
import tkinter as tk
from tkinter import ttk

from common.contracts import CanvasSpec, InteractionState, Pose
from demos.draw_templates import TemplateCaptureWindow
from interaction.camera_template_capture import CameraTemplateCapture
from perception.camera import CameraSource, DEFAULT_MODEL
from perception.processing import PerceptionConfig


class CameraCaptureWindow(TemplateCaptureWindow):
    def __init__(self, root, capture, source, evaluation_directory, *, blind=False):
        super().__init__(root, capture, camera_input=True)
        self.source, self.evaluation_directory = source, evaluation_directory
        self.blind = blind
        self.closed = False
        self.label_entry.configure(state="readonly", values=("s", "lightning", "circle", "spiral"))
        self.label.set("s")
        self.save_button.configure(text="加入摄像头模板  Ctrl+S")
        self.evaluation_button = ttk.Button(
            self.samples.master, text="仅保存为独立测试  Ctrl+E", command=self.save_evaluation,
        )
        self.evaluation_button.pack(fill="x", pady=8)
        self.evaluation_button.state(["disabled"])
        if self.blind:
            root.title("灵境 Motion · 独立盲测")
            self.recognize_button.pack_forget()
            self.save_button.pack_forget()
            root.unbind("<Control-s>")
            root.unbind("<Control-r>")
            self.empty_hint = "盲测中，请先选择要画的类别。光标变绿后绘制，稳定张掌后按 Ctrl+E 保存。"
            self.status.set(self.empty_hint)
        self.preview = ttk.Label(self.samples.master, text="摄像头初始化中……")
        self.preview.pack(pady=5)
        self.input_status = ttk.Label(self.samples.master, text="尚无手部采样")
        self.input_status.pack(anchor="w")
        root.bind("<Control-e>", lambda event: self.save_evaluation())
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.update_idletasks()
        left = max(0, (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2)
        top = max(0, (root.winfo_screenheight() - root.winfo_reqheight()) // 2 - 20)
        root.geometry(f"+{left}+{top}")
        root.after(16, self.pump)

    def redraw(self):
        super().redraw()
        view = self.capture.controller.snapshot()
        if view.cursor_position is not None:
            x, y = view.cursor_position
            x, y = x * self.display_width, y * self.display_height
            color = "#20a477" if view.pen_down else (
                "#ed9438" if view.pose == Pose.PINCH or view.state == InteractionState.RECORDING else "#259fce"
            )
            self.canvas.create_oval(x-9, y-9, x+9, y+9, outline=color, width=2)
            self.canvas.create_line(x-14, y, x+14, y, fill=color)
            self.canvas.create_line(x, y-14, x, y+14, fill=color)

    def clear(self):
        super().clear()
        if self.blind:
            self.label_entry.configure(state="readonly")
        self.status.set(self.empty_hint)

    def save_evaluation(self):
        try:
            path = self.capture.save_evaluation(self.label.get(), self.evaluation_directory)
            self.status.set(f"已保存独立测试：{path.name}；未加入模板。按 Esc 重画下一笔。")
        except (OSError, ValueError) as error:
            self.status.set(f"未保存测试样本：{error}")
        self.redraw()

    def save(self):
        if self.blind:
            return
        was_saved = self.capture.saved
        super().save()
        if not was_saved and self.capture.saved_as == "template":
            self.status.set("摄像头模板已保存。按 Esc 重画下一笔；重启主程序后自动加载。")

    def recognize(self):
        if self.blind:
            return
        try:
            result = self.capture.recognize()
        except (OSError, ValueError) as error:
            self.status.set(f"无法识别：{error}")
            return
        distance = f"{result.distance:.4f}" if result.distance is not None else "未匹配"
        outcome = result.label if result.accepted else f"拒识：{result.reason}"
        note = "本笔已入模板，此次为回代检查" if self.capture.saved_as == "template" else "本笔未入模板，按独立输入识别"
        self.status.set(f"预测：{outcome}；距离 {distance}；{note}。请选择真实类别后决定保存用途。")

    def pump(self):
        if self.closed:
            return
        try:
            sample = self.source.read_sample()
            completed = self.capture.update(
                sample.state if sample else None, monotonic(),
                pen_geometry=sample.pen_geometry if sample else None,
            )
            if sample is not None:
                import cv2
                frame = cv2.resize(sample.frame, (240, 135))
                ok, encoded = cv2.imencode(".png", frame)
                if ok:
                    self.preview_image = tk.PhotoImage(data=encoded.tobytes())
                    self.preview.configure(image=self.preview_image, text="")
                state = sample.state
                self.input_status.configure(text=f"手部：{'可用' if state.valid else '未检测到'} / {state.pose.value}")
            if self.blind:
                locked = self.capture.is_drawing or self.capture.completed
                self.label_entry.configure(state="disabled" if locked else "readonly")
            if completed and self.blind:
                self.status.set(f"已完成 {self.label.get()}，按 Ctrl+E 保存测试笔迹。按 Esc 准备下一笔。")
            elif completed:
                self.recognize()
            elif not self.capture.completed:
                self.status.set(self.capture.controller.snapshot().message or self.empty_hint)
            self.redraw()
            self.evaluation_button.state(["disabled"] if self.capture.saved or not self.capture.completed else ["!disabled"])
        except Exception as error:
            import traceback
            traceback.print_exc()
            self.status.set(f"采集停止：{error}。请关闭窗口后检查摄像头或配置。")
            self.close_source()
            return
        self.root.after(16, self.pump)

    def close_source(self):
        if not self.closed:
            self.closed = True
            try:
                self.source.close()
            except (OSError, RuntimeError) as error:
                self.status.set(f"摄像头清理未完成：{error}")

    def close(self):
        self.close_source()
        self.root.destroy()


def main():
    project = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="用真实摄像头绘制并标注轨迹模板")
    parser.add_argument("--output", type=Path, default=project / "data/templates/camera.json")
    parser.add_argument("--evaluation-dir", type=Path, default=project / "outputs/camera-evaluation")
    parser.add_argument("--blind", action="store_true", help="先选类别，绘制后隐藏预测，只允许保存测试笔迹")
    parser.add_argument("--camera", type=int, default=0)
    parser.add_argument("--backend", choices=("auto", "dshow", "msmf"), default="auto")
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--config", type=Path, help="A 的参数文件；默认与主程序相同")
    parser.add_argument("--check", action="store_true", help="仅检查配置与模板，不打开摄像头或窗口")
    args = parser.parse_args()
    try:
        capture = CameraTemplateCapture(args.output, CanvasSpec())
        config = PerceptionConfig.load(args.config)
        if args.check:
            print(f"Camera capture configuration OK; templates={len(capture.matching_templates())}; "
                  f"settle={capture.controller.start_gate.settle_s}s")
            return
        root = tk.Tk()
    except (OSError, ValueError, tk.TclError) as error:
        parser.error(str(error))
    source, window = None, None
    try:
        source = CameraSource(model=args.model, camera=args.camera, backend=args.backend,
                              canvas=CanvasSpec(), config=config)
        window = CameraCaptureWindow(root, capture, source, args.evaluation_dir, blind=args.blind)
        root.mainloop()
    finally:
        try:
            if source is not None and (window is None or not window.closed):
                source.close()
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass


if __name__ == "__main__":
    main()
