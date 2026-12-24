"""
Copyright (c) 2021-, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

On-road lead gap meter (adapted from tjinp20/c4-screens): tints the bar behind the lead
vehicle white -> amber (<1.8 s) -> red (<1.0 s) and displays the gap in seconds right
beside the lead vehicle while closer than 1.8 s.
"""
import numpy as np
import raylib_nb as rl

from openpilot.selfdrive.ui.mici.onroad.hud_renderer import _draw_text as draw_shadowed
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.selfdrive.ui.gap_meter import CLOSE, VERY_CLOSE, GapMeter
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.polygon import draw_polygon
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.sunnypilot.widgets.road_scene import RGB, WHITE, color, mix, smooth

AMBER, RED = (255, 176, 46), (255, 92, 60)
BLEND = 0.2  # seconds over which one color blends into the next
OPACITY = 0.85
FONT = 28
SIDE, RIGHT, BOTTOM = 8, 56, 28  # keep clear of ConfidenceBall column on right and bottom HUD row
NEAREST = 2.0  # m
STALE_SECONDS = 0.5


def nearness(gap: float) -> float:
  """0 for a comfortable gap, 1 for a close one."""
  return smooth((CLOSE + BLEND / 4 - gap) / BLEND)


def close_tint(gap: float) -> RGB:
  return mix(AMBER, RED, smooth((VERY_CLOSE + BLEND / 4 - gap) / BLEND))


def tint(gap: float) -> RGB:
  return mix(WHITE, close_tint(gap), nearness(gap))


class GapLine:
  def __init__(self):
    self._meter = GapMeter()
    self._last = float("-inf")

  def draw(self, model_renderer, road: rl.Rectangle, area: rl.Rectangle, has_room: bool) -> None:
    """road is the clipped camera view; area excludes bottom HUD items."""
    now = rl.get_time()
    dt, self._last = now - self._last, now
    meter = self._meter
    if dt > STALE_SECONDS:
      meter.clear()
    meter.update(min(dt, 0.1), self._lead(), ui_state.sm['carState'].vEgo)
    if not has_room or meter.gap is None or meter.line <= 0:
      return
    bar = model_renderer.lead_bar(max(meter.ahead, NEAREST), meter.side)
    if bar is None or not np.isfinite(bar).all():
      return

    # In longitudinal mode ModelRenderer already draws the white lead bar; only add amber/red tint
    stock_line = ui_state.has_longitudinal_control
    shade, there = (close_tint(meter.gap), nearness(meter.gap)) if stock_line else (tint(meter.gap), 1.0)
    if there > 0.01:
      draw_polygon(road, bar, color(shade, OPACITY * smooth(meter.line) * there))

    alpha = smooth(min(meter.line, meter.number))
    if alpha > 0.01:
      self._draw_number(tr("{n} s").format(n=f"{meter.shown:.1f}"), bar, road, area, tint(meter.gap), alpha)

  @staticmethod
  def _lead() -> tuple[float, float] | None:
    if not ui_state.received_since_started('radarState') or not ui_state.sm.valid['radarState']:
      return None
    lead = ui_state.sm['radarState'].leadOne
    return (max(lead.dRel, 0.0), lead.yRel) if lead.present else None

  @staticmethod
  def _draw_number(words: str, bar: np.ndarray, road: rl.Rectangle, area: rl.Rectangle, shade: RGB, alpha: float) -> None:
    font = gui_app.font(FontWeight.BOLD)
    left, right = bar[:, 0].min(), bar[:, 0].max()
    x = min(right + SIDE, area.x + area.width - RIGHT - measure_text_cached(font, words, FONT).x)
    y = min(bar[:, 1].min() - 0.32 * (right - left) - FONT / 2, area.y + area.height - BOTTOM)
    place = rl.Vector2(round(x), round(y))
    draw_shadowed(font, words, place, FONT, alpha, road)
    rl.draw_text_ex(font, words, place, FONT, 0, color(shade, alpha))
