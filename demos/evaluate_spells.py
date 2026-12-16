"""对相同的完整笔迹比较 $1、转角统计与带约束 DTW，拒识计入分母。"""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import get_args

from interaction.camera_profile import CAMERA_MATCH_DISTANCE, CAMERA_MATCH_MARGIN
from interaction.trajectory_judge import TrajectoryJudge, TURN_REVIEW_GAP, TURN_WEIGHT
from interaction.trajectory_templates import (
    DEFAULT_TEMPLATE_DIRECTORY, load_default_templates, load_templates,
)
from interaction.turn_features import TurnMode

MODES = get_args(TurnMode)


def _stroke_key(t):
    return min(t.raw_points, t.raw_points[::-1])


def held_out_queries(directory: Path, templates):
    """只接受采集工具单独留存的笔迹，遇到同一笔重复或流入模板库时终止。"""
    ids = {t.template_id for t in templates}
    strokes = {_stroke_key(t) for t in templates}
    labels = {t.label for t in templates}
    queries = []
    for file in sorted(directory.glob("*.json")):
        for t in load_templates(file, TrajectoryJudge()):
            if t.source != "camera_evaluation" or t.label not in labels:
                raise ValueError(f"{file.name} 缺少独立测试标记或类别不在模板库中")
            key = _stroke_key(t)
            if t.template_id in ids or key in strokes:
                raise ValueError(f"模板与测试笔迹重叠，或重复测试同一笔 {t.template_id}")
            ids.add(t.template_id)
            strokes.add(key)
            queries.append(t)
    if not queries:
        raise ValueError(f"{directory} 没有独立测试笔迹，请先用 Ctrl+E 留样")
    return queries


def compare(queries, templates, *, leave_one_out=False, repeats=1):
    """对三种模式使用完全相同的查询、参考集和拒识阈值。"""
    if not leave_one_out and {_stroke_key(t) for t in templates}.intersection(
            _stroke_key(t) for t in queries):
        raise ValueError("查询与参考模板包含相同笔迹，不能进行独立对照")
    judges = {mode: TrajectoryJudge(
        max_match_distance=CAMERA_MATCH_DISTANCE, min_match_margin=CAMERA_MATCH_MARGIN,
        turn_mode=mode,
    ) for mode in MODES}
    rows = []
    for query in queries:
        refs = templates
        if leave_one_out:
            key = _stroke_key(query)
            refs = tuple(t for t in templates
                         if t.template_id != query.template_id and _stroke_key(t) != key)
        if not refs:
            raise ValueError("没有可用于匹配的参考模板")
        predictions = {}
        for mode, judge in judges.items():
            times = []
            for _ in range(repeats):
                before = perf_counter()
                result = judge.recognize(query.raw_points, refs)
                times.append((perf_counter() - before) * 1000)
            outcome = ("rejected" if not result.accepted else
                       "correct" if result.label == query.label else "wrong")
            predictions[mode] = dict(label=result.label, outcome=outcome,
                                     distance=result.distance, reason=result.reason,
                                     median_ms=median(times))
        rows.append(dict(id=query.template_id, expected=query.label, references=len(refs),
                         predictions=predictions))

    if not rows:
        raise ValueError("没有可评估的查询笔迹")
    summary = {}
    for mode in judges:
        results = [row["predictions"][mode] for row in rows]
        counts = Counter(r["outcome"] for r in results)
        confusion = {}
        for row, r in zip(rows, results):
            confusion.setdefault(row["expected"], Counter())[r["label"]] += 1
        summary[mode] = dict(
            total=len(rows), correct=counts["correct"], wrong=counts["wrong"],
            rejected=counts["rejected"], accuracy=counts["correct"] / len(rows),
            median_ms=median(r["median_ms"] for r in results), confusion=confusion,
        )
    return dict(summary=summary, rows=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evaluation-dir", type=Path, help="仅评估 Ctrl+E 留存的笔迹")
    parser.add_argument("--output", type=Path, help="将逐笔结果保存为新的 JSON 文件")
    parser.add_argument("--repeats", type=int, default=1, help="计时重复次数，每笔仍只统计一次")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("重复次数须大于零")
    try:
        library = load_default_templates(TrajectoryJudge())
        if args.evaluation_dir is not None:
            queries = held_out_queries(args.evaluation_dir, library)
            cases = [("held_out", queries, library, False)]
        else:
            queries = [t for t in library if t.source == "camera"]
            base = [t for t in library if t.source in ("synthetic", "mouse")]
            cases = [("camera_without_camera_templates", queries, base, False),
                     ("camera_leave_one_out", queries, library, True)]
            print("内部开发集对照，样本参与过筛选。独立测试请指定 --evaluation-dir。")
        report = dict(
            max_distance=CAMERA_MATCH_DISTANCE, min_margin=CAMERA_MATCH_MARGIN,
            review_gap=TURN_REVIEW_GAP, turn_weight=TURN_WEIGHT, repeats=args.repeats,
            library_hashes={p.name: sha256(p.read_bytes()).hexdigest()
                            for p in (DEFAULT_TEMPLATE_DIRECTORY / name
                                      for name in ("builtin.json", "custom.json", "camera.json"))
                            if p.exists()},
            cases={},
        )
        for name, strokes, references, loo in cases:
            case = compare(strokes, references, leave_one_out=loo, repeats=args.repeats)
            report["cases"][name] = case
            print(name)
            for mode, metrics in case["summary"].items():
                print(f"  {mode:8} {metrics['correct']}/{metrics['total']} "
                      f"正确率 {metrics['accuracy']:.1%} 误判 {metrics['wrong']} "
                      f"拒识 {metrics['rejected']} 匹配中位数 {metrics['median_ms']:.2f} ms")
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as file:
                json.dump(report, file, ensure_ascii=False, indent=2)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
