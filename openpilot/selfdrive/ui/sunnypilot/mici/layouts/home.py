"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import math
import time

import raylib_nb as rl

from openpilot.selfdrive.ui.mici.layouts.home import (
  HOME_PADDING,
  WAKE_ICON_DURATION,
  WAKE_ICON_STAGGER,
  WAKE_ICONS_START,
  MiciHomeLayout,
)
from openpilot.selfdrive.ui.ui_state import ui_state, ChestnutState
from openpilot.sunnypilot.system.alpha_long_odometer import (
  format_alpha_long_miles,
  read_alpha_long_miles,
)
from openpilot.sunnypilot.system.ble.connect_phone import phone_indicator, read_status
from openpilot.sunnypilot.system.user_defaults import (
  SUBARU_LIVE_LONG_MODE_KEY,
  SUBARU_LIVE_LONG_SWITCH_KEY,
  get_subpilot_pref,
)
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets.icon_widget import IconWidget
from openpilot.system.ui.widgets.label import UnifiedLabel

BT_POLL_SECONDS = 1.0
BT_WAITING_OPACITY = 0.35

LONG_BADGE_FONT_SIZE = 32
LONG_BADGE_ICON_RADIUS = 12.0
LONG_BADGE_ICON_GAP = 7.0
LONG_BADGE_REFRESH_S = 0.5
LONG_BADGE_ORANGE = rl.Color(255, 149, 0, 255)
LONG_BADGE_GREEN = rl.Color(46, 204, 113, 255)
ALPHA_MILES_FONT_SIZE = 32
ALPHA_MILES_COLOR = rl.Color(215, 215, 215, 230)


def _build_atom_orbits(segments: int = 24, aspect: float = 0.42) -> list[list[tuple[float, float]]]:
  orbits = []
  for deg in (0.0, 60.0, 120.0):
    rad = math.radians(deg)
    ca, sa = math.cos(rad), math.sin(rad)
    pts = []
    for i in range(segments + 1):
      theta = 2.0 * math.pi * i / segments
      ex = math.cos(theta)
      ey = math.sin(theta) * aspect
      pts.append((ex * ca - ey * sa, ex * sa + ey * ca))
    orbits.append(pts)
  return orbits


_ATOM_ORBITS = _build_atom_orbits()


def _draw_atom_icon(cx: float, cy: float, radius: float, color: rl.Color):
  for pts in _ATOM_ORBITS:
    for i in range(len(pts) - 1):
      x1, y1 = pts[i]
      x2, y2 = pts[i + 1]
      rl.draw_line_ex(
        rl.Vector2(cx + x1 * radius, cy + y1 * radius),
        rl.Vector2(cx + x2 * radius, cy + y2 * radius),
        1.8,
        color,
      )
  rl.draw_circle_v(rl.Vector2(cx, cy), max(2.2, radius * 0.22), color)


class MiciHomeLayoutSP(MiciHomeLayout):
  def __init__(self):
    super().__init__()
    self._openpilot_label = UnifiedLabel("subpilot", font_size=88, font_weight=FontWeight.AUDIOWIDE, max_width=480, wrap_text=False)
    self._bluetooth_icon = IconWidget("../../sunnypilot/selfdrive/assets/offroad/icon_bluetooth.png", (40, 40))
    self._bluetooth_icon.set_visible(False)
    self._bt_polled_at = float("-inf")
    self._status_bar_layout.add_widget(self._bluetooth_icon)
    self._long_badge: tuple[str, rl.Color] | None = None
    self._long_badge_last_t: float = -1.0
    self._alpha_miles_text: str = ""

  def _update_state(self):
    super()._update_state()
    now = time.monotonic()
    if now - self._bt_polled_at >= BT_POLL_SECONDS:
      self._bt_polled_at = now
      state = phone_indicator(read_status(ui_state.params))
      self._bluetooth_icon.set_visible(state != "hidden")
      self._bluetooth_icon.set_opacity(1.0 if state == "connected" else BT_WAITING_OPACITY)

  def show_event(self):
    super().show_event()
    self._long_badge_last_t = -1.0

  def _refresh_long_badge(self):
    now = rl.get_time()
    force = self._long_badge_last_t < 0.0
    if not force and (now - self._long_badge_last_t) < LONG_BADGE_REFRESH_S:
      return
    self._long_badge_last_t = now
    params = ui_state.params
    if params.get_bool("AlphaLongitudinalEnabled"):
      if bool(get_subpilot_pref(SUBARU_LIVE_LONG_SWITCH_KEY, False, params=params, force=True)):
        live_mode = str(get_subpilot_pref(SUBARU_LIVE_LONG_MODE_KEY, "alpha", params=params, force=True)).strip().lower()
        if live_mode == "acc":
          self._long_badge = ("acc", LONG_BADGE_GREEN)
        else:
          self._long_badge = ("alpha", LONG_BADGE_ORANGE)
      else:
        self._long_badge = ("alpha", LONG_BADGE_ORANGE)
    else:
      self._long_badge = None
    alpha_mi = read_alpha_long_miles(params=params, force=force)
    self._alpha_miles_text = format_alpha_long_miles(alpha_mi) if (alpha_mi > 0.0 or self._long_badge is not None) else ""

  def _render(self, rect):
    wake_progress = None
    if self._wake_pending and abs(self.rect.x) < self.rect.width / 2:
      wake_progress = 0.0
    elif self._wake_start is not None:
      visible_icons = sum(1 for w in self._status_bar_layout.widgets if w.is_visible)
      wake_progress = self._wake_progress(WAKE_ICONS_START + visible_icons * WAKE_ICON_STAGGER, WAKE_ICON_DURATION)

    super()._render(rect)

    self._refresh_long_badge()
    if self._long_badge is None and not self._alpha_miles_text:
      return

    font = gui_app.font(FontWeight.SEMI_BOLD)
    alert_count = self._alert_count_callback() if self._alert_count_callback else 0

    badge_x = self.rect.x + self.rect.width - HOME_PADDING
    badge_y = self.rect.y + self.rect.height - 48
    if self._long_badge is not None:
      label_text, color = self._long_badge
      text_size = measure_text_cached(font, label_text, LONG_BADGE_FONT_SIZE)
      icon_d = LONG_BADGE_ICON_RADIUS * 2.0
      total_w = icon_d + LONG_BADGE_ICON_GAP + text_size.x

      badge_x = self.rect.x + self.rect.width - HOME_PADDING - total_w
      if alert_count > 0:
        badge_y = self.rect.y + self.rect.height - self._alerts_pill.rect.height - text_size.y - 6
      else:
        badge_y = self.rect.y + self.rect.height - 48 + (48 - text_size.y) / 2

      icon_cx = badge_x + LONG_BADGE_ICON_RADIUS
      icon_cy = badge_y + text_size.y / 2.0
      _draw_atom_icon(icon_cx, icon_cy, LONG_BADGE_ICON_RADIUS, color)
      rl.draw_text_ex(font, label_text, rl.Vector2(badge_x + icon_d + LONG_BADGE_ICON_GAP, badge_y), LONG_BADGE_FONT_SIZE, 0, color)

      if wake_progress is not None and wake_progress < 1.0:
        pad = 4
        self._fade_in(rl.Rectangle(badge_x - pad, badge_y - pad, total_w + pad * 2, text_size.y + pad * 2), wake_progress)

    if self._alpha_miles_text:
      miles_font = gui_app.font(FontWeight.ROMAN)
      miles_size = measure_text_cached(miles_font, self._alpha_miles_text, ALPHA_MILES_FONT_SIZE)
      if alert_count > 0 and self._long_badge is not None:
        # Alerts pill lifts the badge into the commit row; place miles neatly to the left of the badge
        miles_x = badge_x - 14 - miles_size.x
        miles_y = badge_y + (LONG_BADGE_FONT_SIZE - miles_size.y) / 2.0
      else:
        # Align cleanly on the commit-hash row, right-aligned above the alpha badge
        miles_x = self.rect.x + self.rect.width - HOME_PADDING - miles_size.x
        miles_y = self.rect.y + 131
      rl.draw_text_ex(miles_font, self._alpha_miles_text, rl.Vector2(miles_x, miles_y), ALPHA_MILES_FONT_SIZE, 0, ALPHA_MILES_COLOR)
      if wake_progress is not None and wake_progress < 1.0:
        pad = 4
        self._fade_in(rl.Rectangle(miles_x - pad, miles_y - pad, miles_size.x + pad * 2, miles_size.y + pad * 2), wake_progress)

  def _set_chestnut_visibility(self):
    usb_connected = ui_state.usb_connected
    usb_unknown = ui_state.usb_unknown
    chestnut_state = ui_state.chestnut_state
    loading = chestnut_state == ChestnutState.LOADING

    self._usb_icon.set_visible(usb_connected and usb_unknown)
    self._chestnut_loading_icon.set_opacity(0.35 + 0.65 * (0.5 - 0.5 * math.cos(rl.get_time() * 6.0)))
    self._chestnut_loading_icon.set_visible(not usb_unknown and loading)
    self._chestnut_icon.set_visible(not usb_unknown and not loading and
                                    chestnut_state in (ChestnutState.READY, ChestnutState.ACTIVE))
    self._chestnut_failed_icon.set_visible(not usb_unknown and chestnut_state in (ChestnutState.UNCOMPILED, ChestnutState.FAILED))
