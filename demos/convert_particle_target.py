"""Convert a transparent image, GIF or numbered PNG sequence to a point cloud."""

import argparse
import json
from pathlib import Path

from PIL import Image, ImageSequence


def read_frames(source: Path, frame_ms: int):
    if source.is_dir():
        paths = sorted(source.glob("*.png"))
        for path in paths:
            with Image.open(path) as image:
                yield image.convert("RGBA"), frame_ms
    else:
        with Image.open(source) as image:
            for frame in ImageSequence.Iterator(image):
                yield frame.convert("RGBA"), frame.info.get("duration") or frame_ms


def ordered_samples(image, count, alpha):
    mask = image.getchannel("A")
    width, height = mask.size
    coordinates = [(i % width, i // width) for i, opacity in enumerate(mask.getdata())
                   if opacity >= alpha]
    if len(coordinates) < count:
        raise ValueError(f"Only {len(coordinates)} opaque pixels; lower --points")
    return [coordinates[i * len(coordinates) // count] for i in range(count)]


def match_points(samples, previous, first, closure):
    remaining = set(samples)
    matched = []
    for (px, py), (fx, fy) in zip(previous, first):
        x = px + (fx - px) * closure
        y = py + (fy - py) * closure
        closest = min(remaining, key=lambda p: ((p[0] - x) ** 2 + (p[1] - y) ** 2, p))
        matched.append(closest)
        remaining.remove(closest)
    return matched


def convert(source: Path, output: Path, *, points: int, alpha: int, frame_ms: int):
    frames, durations = [], []
    size = previous = first = None
    for index, (image, duration) in enumerate(read_frames(source, frame_ms)):
        if index >= 120:
            raise ValueError("Trim the animation to at most 120 frames")
        if size is None:
            size = image.size
        if image.size != size:
            raise ValueError("All frames must share the same canvas size")
        samples = ordered_samples(image, points, alpha)
        if first is None:
            first = samples
        elif previous is not None:
            samples = match_points(samples, previous, first, .30)
        previous = samples
        width, height = size
        scale = max(width, height) / 2
        frames.append([[round((x - width / 2) / scale, 5),
                        round((y - height / 2) / scale, 5)] for x, y in samples])
        durations.append(min(60., max(.001, duration / 1000)))
    if not frames:
        raise ValueError("No image frames found")
    with output.open("x", encoding="utf-8") as stream:
        json.dump({"durations_s": durations, "frames": frames},
                  stream, separators=(",", ":"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--points", type=int, default=720)
    parser.add_argument("--alpha", type=int, default=128)
    parser.add_argument("--frame-ms", type=int, default=65)
    args = parser.parse_args()
    if not (1 <= args.points <= 2400 and 1 <= args.alpha <= 255
            and 1 <= args.frame_ms <= 60000):
        parser.error("Invalid --points, --alpha or --frame-ms")
    try:
        convert(args.source, args.output, points=args.points,
                alpha=args.alpha, frame_ms=args.frame_ms)
    except (ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
