"""生成四个基础模板及绘制方向预览：python -m demos.generate_templates。"""

import argparse
from pathlib import Path

from common.contracts import CanvasSpec
from interaction.trajectory_templates import write_builtin_templates, write_template_preview


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Generate synthetic gesture templates and SVG preview")
    parser.add_argument("--output", type=Path, default=root / "data/templates/builtin.json")
    parser.add_argument("--preview", type=Path, default=root / "outputs/trajectory-templates.svg")
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--overwrite", action="store_true", help="Replace generated files at the specified paths")
    args = parser.parse_args()
    if args.output.resolve() == args.preview.resolve():
        parser.error("JSON and preview must use different paths")
    if not args.overwrite:
        for path in (args.output, args.preview):
            if path.exists():
                parser.error(f"File already exists: {path}; use --overwrite to regenerate")
    canvas = CanvasSpec(width=args.width, height=args.height)
    templates = write_builtin_templates(args.output, canvas, overwrite=args.overwrite)
    write_template_preview(args.preview, templates, canvas, overwrite=args.overwrite)
    for template in templates:
        print(f"{template.label}: raw={len(template.raw_points)}, processed={len(template.points)}")
    print(f"Templates: {args.output}")
    print(f"Preview: {args.preview}")


if __name__ == "__main__":
    main()
