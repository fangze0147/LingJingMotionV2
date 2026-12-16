"""Original vector outlines sampled with stable point indices."""

from math import cos, sin, tau

from common.contracts import EffectId, Point


def stroke(*vertices: Point, steps: int = 16) -> tuple[Point, ...]:
    points = []
    for (x, y), (end_x, end_y) in zip(vertices, vertices[1:]):
        for index in range(steps):
            fraction = index / steps
            points.append((x + (end_x - x) * fraction,
                           y + (end_y - y) * fraction))
    return (*points, vertices[-1])


def ellipse(x: float, y: float, rx: float, ry: float,
            count: int = 100) -> tuple[Point, ...]:
    return tuple((x + rx * cos(tau * i / count),
                  y + ry * sin(tau * i / count)) for i in range(count))


def _deer(phase: float) -> tuple[Point, ...]:
    points = list(ellipse(-.17, -.12, .52, .24, 112))
    points.extend(stroke((-.61, -.29), (-.77, -.23), (-.92, -.39), steps=13))
    points.extend(stroke((.21, -.29), (.40, -.60), (.51, -.68), (.83, -.63),
                         (.91, -.51), (.72, -.46), (.56, -.46), (.33, .02)))
    points.extend(stroke((.57, -.65), (.46, -.87), (.27, -.98), (.14, -.96)))
    points.extend(stroke((.46, -.87), (.47, -1.03), (.34, -1.11)))
    points.extend(stroke((.61, -.66), (.64, -.88), (.80, -1.01), (.92, -1.03)))
    points.extend(stroke((.64, -.88), (.61, -1.04), (.67, -1.10)))
    points.extend(ellipse(.67, -.57, .026, .026, 12))
    for hip, offset, rear in ((-.49, 0, True), (.21, .65, False),
                              (-.39, 2.8, True), (.31, 3.45, False)):
        swing = sin(phase + offset)
        lift = max(0, cos(phase + offset))
        knee = hip + .28 * swing + (.11 if rear else -.08)
        hoof = hip + .48 * swing
        ground = .74 - lift * .45
        points.extend(stroke((hip, .01), (knee, .36 - .11 * lift),
                             (hoof, ground), (hoof + .09, ground), steps=23))
    return tuple(points)


def _mark() -> tuple[Point, ...]:
    skull = stroke((-.43, -.30), (-.50, -.55), (-.42, -.80), (-.23, -.94),
                   (.10, -.98), (.37, -.87), (.49, -.65), (.46, -.39),
                   (.31, -.27), (.25, -.07), (-.25, -.07), (-.31, -.26),
                   (-.43, -.30), steps=12)
    eyes = ellipse(-.20, -.55, .14, .105, 44) + ellipse(.20, -.55, .14, .105, 44)
    nose = stroke((-.08, -.36), (.0, -.46), (.08, -.36), (-.08, -.36), steps=9)
    teeth = tuple(point for x in (-.16, -.055, .055, .16)
                  for point in stroke((x, -.22), (x, -.08), steps=8))
    snake = stroke((.03, -.11), (.37, .02), (.49, .20), (.35, .38),
                   (-.18, .43), (-.47, .59), (-.35, .80), (.0, .88),
                   (.43, .73), (.62, .49), steps=22)
    body = tuple((x, y + .085 * (1 - i / len(snake)))
                 for i, (x, y) in enumerate(snake))
    return skull + eyes + nose + teeth + snake + body


BUILTIN_TARGETS = {
    EffectId.SHIELD: ("shield_rings", (
        ellipse(0, 0, 1, 1, 176) + ellipse(0, 0, .82, .82, 132)
        + ellipse(0, 0, .64, .64, 96),
    ), (1.,)),
    EffectId.LIGHTNING: ("lightning_bolt", (
        stroke((-.88, -.82), (-.27, -.21), (.09, -.32), (.25, .13),
               (.52, .06), (.91, .68), steps=41)
        + stroke((.25, .13), (.04, .45), (.17, .69), steps=27)
        + stroke((-.27, -.21), (-.59, .07), (-.54, .23), steps=18),
    ), (1.,)),
    EffectId.PATRONUS: ("deer_run", tuple(_deer(tau * i / 10) for i in range(10)),
                       (.064,) * 10),
    EffectId.DARK_MARK: ("skull_serpent", (_mark(),), (1.,)),
}
