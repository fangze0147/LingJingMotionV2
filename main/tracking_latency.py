"""可选的跟随延迟统计；只保存数字，不改变坐标或控制器的调用顺序。"""

from collections import defaultdict, deque
import json
from math import hypot
from pathlib import Path
from statistics import mean

from common.contracts import CanvasSpec


class TrackingLatency:
    def __init__(self, canvas: CanvasSpec, *, window_size: int = 2048):
        if window_size < 1:
            raise ValueError("window_size must be positive")
        self.canvas, self.window_size = canvas, window_size
        self._values = defaultdict(lambda: deque(maxlen=window_size))
        self.frames = self.samples = self.valid_samples = 0
        self._first_draw = self._last_draw = self._last_sample = None
        self._last_print = None

    def record(self, sample, *, received_at: float, presented_at: float,
               controller_s: float, rendering_s: float) -> None:
        """每次 flip 后调用；没有新输入时传 None，不重复计算旧样本延迟。"""
        self.frames += 1
        self._values["controller_ms"].append(controller_s * 1000)
        self._values["render_and_present_ms"].append(rendering_s * 1000)
        if self._first_draw is None:
            self._first_draw = presented_at
        elif presented_at > self._last_draw:
            self._values["draw_interval_ms"].append((presented_at-self._last_draw)*1000)
        self._last_draw = presented_at
        if sample is None:
            return
        timestamp = sample.state.timestamp
        if self._last_sample is not None and timestamp <= self._last_sample:
            return
        if self._last_sample is not None:
            self._values["consumed_input_interval_ms"].append((timestamp-self._last_sample)*1000)
        self._last_sample = timestamp
        self.samples += 1
        self.valid_samples += int(sample.state.valid)
        self._values["sample_age_at_read_ms"].append((received_at-timestamp)*1000)
        self._values["sample_age_at_present_ms"].append((presented_at-timestamp)*1000)
        for name, duration in (sample.timings or {}).items():
            self._values[f"camera_{name}_ms"].append(duration*1000)
        raw = sample.raw_state
        if raw is not None and raw.valid and sample.state.valid:
            for name in ("position", "pinch_position"):
                before, after = getattr(raw, name), getattr(sample.state, name)
                if before is not None and after is not None:
                    self._values[f"{name}_filter_offset_px"].append(hypot(
                        (before[0]-after[0])*self.canvas.width,
                        (before[1]-after[1])*self.canvas.height,
                    ))

    def report(self) -> dict:
        metrics = {}
        for name, values in self._values.items():
            if values:
                ordered = sorted(values)
                metrics[name] = dict(count=len(values), mean=mean(values),
                                     p95=ordered[min(len(ordered)-1, int(len(ordered)*.95))],
                                     max=ordered[-1])
        interval = metrics.get("consumed_input_interval_ms")
        duration = 0. if self._first_draw is None else self._last_draw-self._first_draw
        return dict(
            frames=self.frames, samples=self.samples, valid_samples=self.valid_samples,
            measured_draw_fps=(self.frames-1)/duration if duration > 0 else None,
            consumed_input_hz=1000/interval["mean"] if interval else None,
            metric_window_size=self.window_size, metrics=metrics,
            note=("Software sample age starts after camera.read returns, before inference; "
                  "it excludes exposure, driver buffering and physical display latency. "
                  "Filter offsets are distances, not milliseconds. Metrics use the latest "
                  "window; frame/sample counts cover the session."),
        )

    def print_if_due(self, now: float) -> None:
        if self._last_print is None:
            self._last_print = now
        elif now-self._last_print >= 5:
            self._last_print = now
            report = self.report()
            print("[tracking latency] " + json.dumps({
                "input_hz": report["consumed_input_hz"],
                "draw_fps": report["measured_draw_fps"],
                "metrics": {k: v for k, v in report["metrics"].items()
                            if k in ("sample_age_at_present_ms", "controller_ms",
                                     "render_and_present_ms", "camera_inference_ms")},
            }, ensure_ascii=False))

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as stream:
            json.dump(self.report(), stream, ensure_ascii=False, indent=2)
