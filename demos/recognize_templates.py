"""验证一次轨迹识别：python -m demos.recognize_templates。"""

import argparse

from interaction.trajectory_judge import TrajectoryJudge
from interaction.trajectory_templates import load_default_templates


def main() -> None:
    parser = argparse.ArgumentParser(description="Check recognition with built-in and saved templates")
    parser.add_argument("--threshold", type=float, default=0.10)
    args = parser.parse_args()
    judge = TrajectoryJudge(max_match_distance=args.threshold)
    templates = load_default_templates(judge)
    examples = [(template.template_id, template.raw_points) for template in templates]
    examples.extend((
        ("line", ((0.2, 0.5), (0.8, 0.5))),
        ("short", ((0.5, 0.5), (0.501, 0.501))),
    ))
    print("TEMPLATE ROUND-TRIP CHECK / NOT INDEPENDENT ACCURACY")
    print(f"templates={len(templates)}")
    print(f"max_match_distance={judge.max_match_distance}")
    print(f"{'input':28} {'predicted':11} accepted  distance")
    for name, points in examples:
        result = judge.recognize(points, templates)
        distance = "None" if result.distance is None else f"{result.distance:.4f}"
        print(f"{name:28} {result.label:11} {str(result.accepted):8}  {distance}")


if __name__ == "__main__":
    main()
