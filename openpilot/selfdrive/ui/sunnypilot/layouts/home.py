"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import raylib_nb as rl
from openpilot.selfdrive.ui.layouts.home import HomeLayout, HomeLayoutState, HEAD_BUTTON_FONT_SIZE, SPACING
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.home import (
  LONG_BADGE_GREEN,
  LONG_BADGE_ORANGE,
  ALPHA_MILES_COLOR,
  _draw_atom_icon,
)
from openpilot.sunnypilot.system.alpha_long_odometer import (
  format_alpha_long_miles,
  read_alpha_long_miles,
)
from openpilot.sunnypilot.system.user_defaults import (
  SUBARU_LIVE_LONG_MODE_KEY,
  SUBARU_LIVE_LONG_SWITCH_KEY,
  get_subpilot_pref,
)
from openpilot.system.ui.lib.application import gui_app, FontWeight, TextAlignment
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.multilang import tr, trn
from openpilot.system.ui.widgets.label import gui_label

BRAND_FONT_SIZE = 48
BRAND_DESC_SPACING = 12
LONG_BADGE_FONT_SIZE = 38
LONG_BADGE_ICON_RADIUS = 15.0
LONG_BADGE_ICON_GAP = 10.0
LONG_BADGE_REFRESH_S = 0.5


class HomeLayoutSP(HomeLayout):
  def __init__(self):
    super().__init__()
    self._long_badge: tuple[str, rl.Color] | None = None
    self._long_badge_last_t: float = -1.0
    self._alpha_miles_text: str = ""

  def show_event(self):
    super().show_event()
    self._long_badge_last_t = -1.0

  def _refresh_long_badge(self):
    now = rl.get_time()
    force = self._long_badge_last_t < 0.0
    if not force and (now - self._long_badge_last_t) < LONG_BADGE_REFRESH_S:
      return
    self._long_badge_last_t = now
    if self.params.get_bool("AlphaLongitudinalEnabled"):
      if bool(get_subpilot_pref(SUBARU_LIVE_LONG_SWITCH_KEY, False, params=self.params, force=True)):
        live_mode = str(get_subpilot_pref(SUBARU_LIVE_LONG_MODE_KEY, "alpha", params=self.params, force=True)).strip().lower()
        self._long_badge = ("acc", LONG_BADGE_GREEN) if live_mode == "acc" else ("alpha", LONG_BADGE_ORANGE)
      else:
        self._long_badge = ("alpha", LONG_BADGE_ORANGE)
    else:
      self._long_badge = None
    alpha_mi = read_alpha_long_miles(params=self.params, force=force)
    self._alpha_miles_text = format_alpha_long_miles(alpha_mi) if (alpha_mi > 0.0 or self._long_badge is not None) else ""

  def _render_header(self):
    font = gui_app.font(FontWeight.MEDIUM)

    version_text_width = self.header_rect.width

    if self.update_available:
      version_text_width -= self.update_notif_rect.width

      highlight_color = rl.Color(75, 95, 255, 255) if self.current_state == HomeLayoutState.UPDATE else rl.Color(54, 77, 239, 255)
      rl.draw_rectangle_rounded(self.update_notif_rect, 0.3, 10, highlight_color)

      text = tr("UPDATE")
      text_size = measure_text_cached(font, text, HEAD_BUTTON_FONT_SIZE)
      text_x = self.update_notif_rect.x + (self.update_notif_rect.width - text_size.x) // 2
      text_y = self.update_notif_rect.y + (self.update_notif_rect.height - text_size.y) // 2
      rl.draw_text_ex(font, text, rl.Vector2(int(text_x), int(text_y)), HEAD_BUTTON_FONT_SIZE, 0, rl.WHITE)

    if self.alert_count > 0:
      version_text_width -= self.alert_notif_rect.width

      highlight_color = rl.Color(255, 70, 70, 255) if self.current_state == HomeLayoutState.ALERTS else rl.Color(226, 44, 44, 255)
      rl.draw_rectangle_rounded(self.alert_notif_rect, 0.3, 10, highlight_color)

      alert_text = trn("{} ALERT", "{} ALERTS", self.alert_count).format(self.alert_count)
      text_size = measure_text_cached(font, alert_text, HEAD_BUTTON_FONT_SIZE)
      text_x = self.alert_notif_rect.x + (self.alert_notif_rect.width - text_size.x) // 2
      text_y = self.alert_notif_rect.y + (self.alert_notif_rect.height - text_size.y) // 2
      rl.draw_text_ex(font, alert_text, rl.Vector2(int(text_x), int(text_y)), HEAD_BUTTON_FONT_SIZE, 0, rl.WHITE)

    if self.update_available or self.alert_count > 0:
      version_text_width -= SPACING * 1.5

    version_right = self.header_rect.x + self.header_rect.width
    version_left = version_right - version_text_width

    brand = "subpilot"
    description = self.params.get("UpdaterCurrentDescription") or ""

    desc_width = 0
    if description:
      desc_size = measure_text_cached(gui_app.font(FontWeight.NORMAL), description, BRAND_FONT_SIZE)
      desc_width = desc_size.x
      desc_rect = rl.Rectangle(version_right - desc_width, self.header_rect.y, desc_width, self.header_rect.height)
      gui_label(desc_rect, description, BRAND_FONT_SIZE, rl.WHITE, alignment=TextAlignment.RIGHT)

    brand_size = measure_text_cached(gui_app.font(FontWeight.AUDIOWIDE), brand, BRAND_FONT_SIZE)
    spacing = BRAND_DESC_SPACING if description else 0
    brand_x = max(version_left, version_right - desc_width - spacing - brand_size.x)
    brand_rect = rl.Rectangle(brand_x, self.header_rect.y, brand_size.x, self.header_rect.height)
    gui_label(brand_rect, brand, BRAND_FONT_SIZE, rl.WHITE, font_weight=FontWeight.AUDIOWIDE)

    # Render Alpha Long mode badge & engaged-miles odometer cleanly to the left of brand when space allows
    self._refresh_long_badge()
    if self._long_badge is None and not self._alpha_miles_text:
      return
    cursor_x = brand_x - 32.0
    mid_y = self.header_rect.y + self.header_rect.height / 2.0
    if self._alpha_miles_text:
      miles_font = gui_app.font(FontWeight.NORMAL)
      miles_sz = measure_text_cached(miles_font, self._alpha_miles_text, LONG_BADGE_FONT_SIZE)
      miles_x = cursor_x - miles_sz.x
      if miles_x >= version_left:
        rl.draw_text_ex(miles_font, self._alpha_miles_text, rl.Vector2(miles_x, mid_y - miles_sz.y / 2.0),
                        LONG_BADGE_FONT_SIZE, 0, ALPHA_MILES_COLOR)
        cursor_x = miles_x - 24.0
    if self._long_badge is not None:
      label_text, color = self._long_badge
      badge_font = gui_app.font(FontWeight.SEMI_BOLD)
      text_sz = measure_text_cached(badge_font, label_text, LONG_BADGE_FONT_SIZE)
      icon_d = LONG_BADGE_ICON_RADIUS * 2.0
      total_w = icon_d + LONG_BADGE_ICON_GAP + text_sz.x
      badge_x = cursor_x - total_w
      if badge_x >= version_left:
        _draw_atom_icon(badge_x + LONG_BADGE_ICON_RADIUS, mid_y, LONG_BADGE_ICON_RADIUS, color)
        rl.draw_text_ex(badge_font, label_text, rl.Vector2(badge_x + icon_d + LONG_BADGE_ICON_GAP, mid_y - text_sz.y / 2.0),
                        LONG_BADGE_FONT_SIZE, 0, color)
