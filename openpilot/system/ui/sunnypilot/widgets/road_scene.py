"""
Copyright (c) 2021-, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Shared color, geometry, mountain, road dash, and snow drawing primitives for the
comma four sunrise loading screen and driving overlays.

The loading screen runs before anything has been compiled, so this module only
imports standard library modules and raylib_nb.
"""
import math
import random

import raylib_nb as rl

RGB = tuple[float, float, float]

WHITE: RGB = (255, 255, 255)
ORANGE: RGB = (255, 122, 46)
GOLD: RGB = (255, 200, 110)
NIGHT_GROUND: RGB = (4, 3, 9)

HORIZON = 0.60  # share of the screen height
SUN_RADIUS = 46
ROAD_HALF_WIDTH = 0.40  # at the bottom edge, share of the screen width
ROAD_EDGE = 0.93  # where the lines along the sides are, share of the road's half width
# two rows of hills: (height, large waves, small waves, phase, opening width around sun)
HILLS = ((0.105, 0.040, 0.018, 0.6, 0.42), (0.060, 0.026, 0.014, 2.4, 0.34))
HILL_STEPS = 64
DASHES = 9

Star = tuple[rl.Vector2, float, float]  # position, radius, twinkle phase


def clamp01(value: float) -> float:
  return max(0.0, min(1.0, value))


def mix(a: RGB, b: RGB, t: float) -> RGB:
  t = clamp01(t)
  return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t


def color(rgb: RGB, alpha: float = 1.0) -> rl.Color:
  return rl.Color(int(rgb[0]), int(rgb[1]), int(rgb[2]), int(255 * clamp01(alpha)))


def smooth(t: float) -> float:
  t = clamp01(t)
  return t * t * (3 - 2 * t)


def fill(points: list[rl.Vector2], tint: rl.Color) -> None:
  """Draw a filled convex polygon; flips winding if needed since raylib culls CW fans."""
  area = sum(a.x * b.y - b.x * a.y for a, b in zip(points, points[1:] + points[:1], strict=True))
  rl.draw_triangle_fan(points if area < 0 else points[::-1], len(points), tint)


def star_field(w: float, h: float, count: int) -> list[Star]:
  rng = random.Random(4)
  return [(rl.Vector2(rng.random() * w, rng.random() * 0.5 * h), 0.8 + rng.random() * 0.8, rng.random() * 6.28) for _ in range(count)]


def draw_stars(stars: list[Star], t: float, strength: float) -> None:
  for position, radius, phase in stars:
    alpha = strength * (0.55 + 0.45 * math.sin(t * 2.2 + phase))
    if alpha > 0.02:
      rl.draw_circle_v(position, radius, color(WHITE, alpha))


def hill_strips(w: float, h: float, cx: float) -> list[list[rl.Vector2]]:
  """Build triangle strips for far and near mountain/hill silhouettes."""
  horizon = h * HORIZON
  rows = []
  for base, big, small, turn, opening in HILLS:
    strip = []
    for i in range(HILL_STEPS + 1):
      x = i * w / HILL_STEPS
      height = base + big * math.sin(i * 0.13 + turn) + small * math.sin(i * 0.31 + turn * 2)
      height *= smooth(abs(x - cx) / (w * opening))  # valley near center keeps the sun visible
      strip += [rl.Vector2(x, horizon - height * h * 1.45), rl.Vector2(x, horizon + 1)]
    rows.append(strip)
  return rows


def draw_dashes(cx: float, horizon: float, depth: float, tint: RGB, travel: float) -> None:
  """Draw perspective road center dashes scrolling toward the viewer."""
  phase = travel % 1.0
  for i in range(DASHES):
    near, far = max(0.55, i + 1 - phase), i + 1.45 - phase
    if far <= near:
      continue
    y1, y2 = horizon + depth * 0.62 / near, horizon + depth * 0.62 / far
    w1, w2 = 5.2 / near, 5.2 / far
    fill([rl.Vector2(cx - w1, y1), rl.Vector2(cx + w1, y1), rl.Vector2(cx + w2, y2), rl.Vector2(cx - w2, y2)],
         color(tint, min(1.0, (y1 - horizon) / (depth * 0.18)) * 0.9))


class Snow:
  """Drifting snowflakes across the loading scene."""
  FLAKES = 46

  def __init__(self, w: float, h: float):
    self.w, self.h = w, h
    rng = random.Random(7)
    self._flakes = [(rng.random(), rng.random(), 0.5 + rng.random(), rng.random() * 6.28) for _ in range(self.FLAKES)]

  def draw(self, t: float) -> None:
    for x, y, size, phase in self._flakes:
      fall = (y + t * (0.10 + 0.11 * size)) % 1.08 - 0.04
      across = (x + 0.022 * math.sin(t * 0.9 + phase) + t * 0.012 * size) % 1.0
      rl.draw_circle_v(rl.Vector2(across * self.w, fall * self.h), 0.8 + size * 1.25, color(WHITE, 0.30 + 0.42 * size))
