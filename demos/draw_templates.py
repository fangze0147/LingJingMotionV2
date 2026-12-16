"""鼠标绘制、测试识别并保存模板：python -m demos.draw_templates。"""

import argparse
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from common.contracts import CanvasSpec, Point
from interaction.template_capture import TemplateCapture, normalize_mouse_point


class TemplateCaptureWindow:
    def __init__(self, root: tk.Tk, capture: TemplateCapture, *, camera_input: bool = False) -> None:
        self.root = root
        self.capture = capture
        self.label = tk.StringVar(root, value="circle")
        self.template_id = tk.StringVar(root)
        self.empty_hint = "先定位，再捏合停稳；光标变绿后绘制，张掌结束。" if camera_input else "按住左键，画出一个图形"
        self.status = tk.StringVar(root, value=self.empty_hint if camera_input else "在左侧按住鼠标左键，一笔画完后松开。")
        self.count = tk.StringVar(root)
        root.title("灵境 Motion · 摄像头轨迹采集" if camera_input else "灵境 Motion · 轨迹模板采集")
        root.resizable(False, False)
        root.configure(background="#f3f5f9")
        root.option_add("*Font", ("Microsoft YaHei UI", 10))

        body = ttk.Frame(root, padding=20)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="轨迹模板采集", font=("Microsoft YaHei UI", 19, "bold")).grid(
            row=0, column=0, sticky="w", pady=(0, 5),
        )
        ttk.Label(body, text="真实摄像头绘制 → 人工标注 → 选择模板或独立测试" if camera_input else "绘制一笔  →  测试识别  →  按需保存样本").grid(
            row=1, column=0, sticky="w", pady=(0, 16),
        )

        spec = capture.library.judge.canvas
        scale = min(800 / spec.width, 500 / spec.height,
                    max(240, root.winfo_screenwidth() - 400) / spec.width,
                    max(200, root.winfo_screenheight() - 270) / spec.height)
        self.display_width = max(1, round(spec.width * scale))
        self.display_height = max(1, round(spec.height * scale))
        self.canvas = tk.Canvas(
            body, width=self.display_width, height=self.display_height,
            background="#ffffff", highlightthickness=0, borderwidth=0, cursor="crosshair",
        )
        self.canvas.grid(row=2, column=0, sticky="nw")

        panel = ttk.Frame(body, padding=(20, 0, 0, 0), width=270)
        panel.grid(row=2, column=1, sticky="nsew")
        ttk.Label(panel, text="样本类别").pack(anchor="w")
        self.label_entry = ttk.Combobox(
            panel, textvariable=self.label, values=("circle", "lightning", "spiral", "s"), width=27,
        )
        self.label_entry.pack(fill="x", pady=(5, 12))
        ttk.Label(panel, text="样本名称（自动生成，可修改）").pack(anchor="w")
        ttk.Entry(panel, textvariable=self.template_id, width=29).pack(fill="x", pady=(5, 14))
        self.recognize_button = ttk.Button(panel, text="识别这一笔  Ctrl+R", command=self.recognize)
        self.recognize_button.pack(fill="x", pady=(0, 8))
        self.save_button = ttk.Button(panel, text="保存此样本  Ctrl+S", command=self.save)
        self.save_button.pack(fill="x", pady=(0, 8))
        ttk.Button(panel, text="重画这一笔  Esc", command=self.clear).pack(fill="x", pady=(0, 18))
        ttk.Label(panel, textvariable=self.count).pack(anchor="w", pady=(0, 7))
        self.samples = tk.Listbox(
            panel, width=30, height=4 if camera_input else 11, background="#ffffff", borderwidth=0,
            highlightthickness=0, activestyle="none",
        )
        self.samples.pack(fill="both", expand=True)
        ttk.Label(panel, text="类别仅用于人工标注，不影响预测。\n完成后可保存模板或独立测试样本。" if camera_input else "类别仅用于保存，识别自动判断。\n移出画布会取消本笔。", foreground="#596579").pack(
            anchor="w", pady=(12, 0),
        )
        ttk.Label(body, textvariable=self.status, wraplength=self.display_width + 270).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(14, 7),
        )
        ttk.Label(body, text=f"模板文件：{capture.path.resolve()}", foreground="#596579",
                  wraplength=self.display_width + 270).grid(
            row=4, column=0, columnspan=2, sticky="w",
        )
        if not camera_input:
            self.canvas.bind("<ButtonPress-1>", self.on_press)
            self.canvas.bind("<B1-Motion>", self.on_move)
            self.canvas.bind("<ButtonRelease-1>", self.on_release)
            self.canvas.bind("<Leave>", self.on_leave)
        root.bind("<Escape>", lambda event: self.clear())
        root.bind("<Control-r>", lambda event: self.recognize())
        root.bind("<Control-s>", lambda event: self.save())
        self.label.trace_add("write", self.update_template_id)
        self.update_template_id()
        self.refresh_samples()
        self.redraw()
        root.update_idletasks()
        left = max(0, (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2)
        top = max(0, (root.winfo_screenheight() - root.winfo_reqheight()) // 2 - 25)
        root.geometry(f"+{left}+{top}")

    def update_template_id(self, *args) -> None:
        self.template_id.set(self.capture.next_template_id(self.label.get()))

    def mouse_point(self, event: tk.Event) -> Point | None:
        return normalize_mouse_point(event.x, event.y, self.display_width, self.display_height)

    def on_press(self, event: tk.Event) -> None:
        point = self.mouse_point(event)
        if point is not None:
            self.capture.begin(point)
            self.status.set("正在绘制……松开鼠标结束这一笔。")
            self.redraw()

    def on_move(self, event: tk.Event) -> None:
        if not self.capture.is_drawing:
            return
        point = self.mouse_point(event)
        if point is None:
            self.on_leave(event)
        else:
            self.capture.append(point)
            self.redraw()

    def on_release(self, event: tk.Event) -> None:
        if not self.capture.is_drawing:
            return
        point = self.mouse_point(event)
        if point is None:
            self.on_leave(event)
            return
        self.capture.finish(point)
        rejection = self.capture.library.judge.validate(self.capture.raw_points)
        if rejection is not None:
            self.status.set(rejection.reason)
        else:
            self.status.set(f"已完成 {len(self.capture.raw_points)} 个坐标点。点击“识别这一笔”测试，或选择类别后保存样本。")
        self.redraw()

    def on_leave(self, event: tk.Event) -> None:
        if self.capture.is_drawing:
            self.capture.clear()
            self.status.set("已取消：鼠标移出了画布，请在画布内重新绘制完整一笔。")
            self.redraw()

    def clear(self) -> None:
        self.capture.clear()
        self.status.set("当前笔迹已清除，已保存的样本仍保留。")
        self.redraw()

    def save(self) -> None:
        try:
            template = self.capture.save(self.template_id.get(), self.label.get())
        except (ValueError, OSError) as error:
            self.status.set(f"未保存：{error}")
            return
        self.status.set(f"已保存 {template.template_id}，类别 {template.label}。可以继续绘制下一条样本。")
        self.update_template_id()
        self.refresh_samples()
        self.redraw()

    def recognize(self) -> None:
        try:
            result = self.capture.recognize()
        except (ValueError, OSError) as error:
            self.status.set(f"无法识别：{error}")
            return
        distance = f"{result.distance:.4f}" if result.distance is not None else "未进行匹配"
        outcome = f"识别成功：{result.label}" if result.accepted else f"拒识：{result.reason}"
        note = "本笔已入库，此结果为回代检查" if self.capture.saved else "本笔未保存，模板库保持不变"
        self.status.set(f"{outcome}；距离 {distance}；{note}。")

    def refresh_samples(self) -> None:
        templates = self.capture.library.templates
        self.count.set(f"已保存样本：{len(templates)} 条")
        self.samples.delete(0, "end")
        for template in templates:
            self.samples.insert("end", f"{template.label}  ·  {template.template_id}")
        if templates:
            self.samples.see("end")

    def redraw(self) -> None:
        self.canvas.delete("all")
        for fraction in (0.25, 0.5, 0.75):
            self.canvas.create_line(self.display_width * fraction, 0,
                                    self.display_width * fraction, self.display_height, fill="#edf0f5")
            self.canvas.create_line(0, self.display_height * fraction,
                                    self.display_width, self.display_height * fraction, fill="#edf0f5")
        points = self.capture.raw_points
        if not points:
            self.canvas.create_text(
                self.display_width / 2, self.display_height / 2,
                text=self.empty_hint, fill="#8a95a7", font=("Microsoft YaHei UI", 13),
            )
        else:
            pixels = tuple((x * self.display_width, y * self.display_height) for x, y in points)
            if len(pixels) >= 2:
                self.canvas.create_line(*(value for point in pixels for value in point),
                                        fill="#3867d6", width=3, capstyle="round", joinstyle="round")
            x, y = pixels[0]
            self.canvas.create_oval(x - 5, y - 5, x + 5, y + 5, fill="#20a477", outline="")
            if not self.capture.is_drawing:
                x, y = pixels[-1]
                self.canvas.create_oval(x - 7, y - 7, x + 7, y + 7, outline="#ed9438", width=2)
        completed = len(points) >= 2 and not self.capture.is_drawing
        self.recognize_button.state(["!disabled"] if completed else ["disabled"])
        self.save_button.state(["!disabled"] if completed and not self.capture.saved else ["disabled"])


def main() -> None:
    root_path = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="用鼠标采集单笔轨迹模板")
    parser.add_argument("--output", type=Path, default=root_path / "data/templates/custom.json")
    parser.add_argument("--width", type=int, default=1280, help="逻辑画布宽度")
    parser.add_argument("--height", type=int, default=720, help="逻辑画布高度")
    args = parser.parse_args()
    try:
        capture = TemplateCapture(args.output, CanvasSpec(width=args.width, height=args.height))
    except (ValueError, OSError) as error:
        parser.error(f"无法打开模板库：{error}")
    try:
        root = tk.Tk()
    except tk.TclError as error:
        parser.error(f"无法创建采集窗口：{error}")
    TemplateCaptureWindow(root, capture)
    root.mainloop()


if __name__ == "__main__":
    main()
