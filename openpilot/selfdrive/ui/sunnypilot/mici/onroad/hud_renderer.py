"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import math
import raylib_nb as rl

from opendbc.sunnypilot.car.subaru.values_ext import SubaruFlagsSP
from openpilot.common.constants import CV
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.selfdrive.ui.mici.onroad.hud_renderer import HudRenderer
from openpilot.selfdrive.ui.sunnypilot.onroad.blind_spot_indicators import BlindSpotIndicators
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode as SpeedLimitMode
from openpilot.sunnypilot.system.user_defaults import (
  SHOW_SPEED_LIMIT_SIGN_KEY,
  SUBARU_LIVE_LONG_MODE_KEY,
  get_subpilot_pref,
  set_subpilot_pref,
)
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached

TORQUE_ICON_SIZE = 20
TORQUE_RING_RADIUS = 16.0
TORQUE_RING_THICKNESS = 2.5

SPEED_LIMIT_W = 80
SPEED_LIMIT_H = 88
SPEED_LIMIT_TOP_Y = 8
SPEED_LIMIT_RED = rl.Color(235, 32, 32, 255)
SPEED_LIMIT_GREY = rl.Color(135, 140, 145, 255)

HYBRID_PILL_W = 40
HYBRID_PILL_H = 24
HYBRID_ES_GREEN = rl.Color(46, 204, 113, 255)
HYBRID_OP_BLUE = rl.Color(45, 140, 255, 255)
HYBRID_BLEND_AMBER = rl.Color(245, 166, 35, 255)

LIVE_PILL_W = 94
LIVE_PILL_H = 38
LIVE_PILL_MARGIN_X = 52  # clear of ConfidenceBall column (rect.width - 48..rect.width - 4)
LIVE_PILL_MARGIN_Y = 12
LIVE_PILL_FONT_SIZE = 22
LIVE_PILL_HIT_PAD = 18
LIVE_MODE_CYCLE = ("alpha", "icbm", "acc")
LIVE_MODE_STYLE = {
  "alpha": ("ALPHA", rl.Color(255, 149, 0, 255), rl.Color(20, 20, 20, 255)),
  "icbm": ("ICBM", rl.Color(255, 214, 10, 255), rl.Color(20, 20, 20, 255)),
  "acc": ("ACC", rl.Color(46, 204, 113, 255), rl.Color(20, 20, 20, 255)),
}
LIVE_CODE_TO_MODE = {0: "alpha", 1: "icbm", 2: "acc"}


def _draw_text_centered(font: rl.Font, text: str, size: int, cx: float, cy: float, color: rl.Color) -> None:
  sz = measure_text_cached(font, text, size)
  rl.draw_text_ex(font, text, rl.Vector2(cx - sz.x / 2, cy - sz.y / 2), size, 0, color)


class HudRendererSP(HudRenderer):
  def __init__(self):
    super().__init__()
    self.blind_spot_indicators = BlindSpotIndicators()
    self._sp_engaged: bool = False
    self._txt_torque_wheel: rl.Texture = gui_app.texture('icons_mici/wheel.png', TORQUE_ICON_SIZE, TORQUE_ICON_SIZE)
    self._torque_cal_alpha_filter = FirstOrderFilter(0.0, 0.15, 1 / gui_app.target_fps)
    self._torque_cal_perc: int = 0
    self._show_torque_uncalibrated: bool = False

    self._speed_limit_alpha_filter = FirstOrderFilter(0.0, 0.15, 1 / gui_app.target_fps)
    self._speed_limit: float = 0.0
    self._speed_limit_final: float = 0.0
    self._speed_limit_valid: bool = False
    self._has_speed_limit: bool = False

    self._hybrid_badge_alpha_filter = FirstOrderFilter(0.0, 0.15, 1 / gui_app.target_fps)
    self._hybrid_state: int = 0
    self._hybrid_mode_active: bool = False
    self._es_guard_active: bool = False
    self._live_long_switch_active: bool = False
    self._live_long_active_mode: str = "alpha"
    self._live_long_requested_mode: str = "alpha"
    self._live_pill_rect: rl.Rectangle | None = None

  def _update_state(self) -> None:
    super()._update_state()
    self.blind_spot_indicators.update()

    sp_engaged = ui_state.engaged
    if sp_engaged != self._sp_engaged:
      self._chestnut_fade_time = rl.get_time() if sp_engaged else 0
    self._sp_engaged = sp_engaged

    if ui_state.received_since_started("lateralTorqueParameters"):
      ltp = ui_state.sm["lateralTorqueParameters"]
      self._show_torque_uncalibrated = bool(ltp.useParams and not ltp.valid)
      self._torque_cal_perc = max(0, min(100, int(ltp.calPerc)))
    else:
      self._show_torque_uncalibrated = False

    speed_conv = CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH
    has_limit = False
    if ui_state.received_since_started("longitudinalPlanSP"):
      resolver = ui_state.sm["longitudinalPlanSP"].speedLimit.resolver
      if resolver.speedLimitValid and resolver.speedLimit > 0:
        self._speed_limit = resolver.speedLimit * speed_conv
        self._speed_limit_final = resolver.speedLimitFinal * speed_conv
        self._speed_limit_valid = True
        has_limit = round(self._speed_limit) > 0
    if not has_limit and ui_state.received_since_started("liveMapDataSP"):
      lmd = ui_state.sm["liveMapDataSP"]
      if lmd.speedLimitValid and lmd.speedLimit > 0:
        self._speed_limit = lmd.speedLimit * speed_conv
        self._speed_limit_final = self._speed_limit
        self._speed_limit_valid = True
        has_limit = round(self._speed_limit) > 0
    self._has_speed_limit = has_limit

    cp = ui_state.CP
    cp_sp = ui_state.CP_SP
    self._hybrid_mode_active = bool(
      cp is not None and cp.brand == "subaru" and not cp.openpilotLongitudinalControl
      and cp_sp is not None and (cp_sp.flags & SubaruFlagsSP.HYBRID_LONG)
    )
    es_guard_enabled = bool(
      cp is not None and cp.brand == "subaru" and cp.openpilotLongitudinalControl
      and cp_sp is not None and (cp_sp.flags & SubaruFlagsSP.EYESIGHT_BRAKE_GUARD)
    )
    self._live_long_switch_active = bool(
      cp is not None and cp.brand == "subaru" and cp.openpilotLongitudinalControl
      and cp_sp is not None and (cp_sp.flags & SubaruFlagsSP.LIVE_LONG_SWITCH)
    )
    if self._live_long_switch_active:
      req = str(get_subpilot_pref(SUBARU_LIVE_LONG_MODE_KEY, "alpha", params=ui_state.params)).strip().lower()
      self._live_long_requested_mode = req if req in LIVE_MODE_STYLE else "alpha"
      if ui_state.received_since_started("carOutput"):
        code = int(round(ui_state.sm["carOutput"].actuatorsOutput.speed))
        self._live_long_active_mode = LIVE_CODE_TO_MODE.get(code // 10, "alpha")
        self._es_guard_active = es_guard_enabled and code == 1
      else:
        self._live_long_active_mode = self._live_long_requested_mode
        self._es_guard_active = False
      self._hybrid_state = 0
    elif self._hybrid_mode_active and ui_state.received_since_started("carOutput"):
      self._hybrid_state = int(round(ui_state.sm["carOutput"].actuatorsOutput.speed))
      self._es_guard_active = False
    elif es_guard_enabled and ui_state.received_since_started("carOutput"):
      self._hybrid_state = 0
      self._es_guard_active = int(round(ui_state.sm["carOutput"].actuatorsOutput.speed)) == 1
    else:
      self._hybrid_state = 0
      self._es_guard_active = False

  def _draw_speed_limit(self, rect: rl.Rectangle) -> None:
    mode = ui_state.speed_limit_mode
    enabled = bool(get_subpilot_pref(SHOW_SPEED_LIMIT_SIGN_KEY, True, params=ui_state.params))
    visible = enabled and self._has_speed_limit and self._can_draw_top_icons
    alpha = self._speed_limit_alpha_filter.update(1.0 if visible else 0.0)
    if alpha < 1e-2:
      return

    limit_str = str(round(self._speed_limit))
    warning_enabled = mode is not None and mode >= SpeedLimitMode.warning
    is_overspeed = warning_enabled and round(self.speed) > round(self._speed_limit_final)

    if is_overspeed:
      txt_color = rl.fade(SPEED_LIMIT_RED, alpha)
    elif not self._speed_limit_valid:
      txt_color = rl.fade(SPEED_LIMIT_GREY, alpha)
    else:
      txt_color = rl.fade(rl.BLACK, alpha)

    white = rl.Color(255, 255, 255, int(245 * alpha))
    black = rl.Color(0, 0, 0, int(245 * alpha))
    shadow = rl.Color(0, 0, 0, int(90 * alpha))
    cx = rect.x + rect.width / 2

    if ui_state.is_metric:
      radius = 38.0
      cy = rect.y + SPEED_LIMIT_TOP_Y + radius
      rl.draw_circle(int(cx), int(cy + 2), radius, shadow)
      rl.draw_circle(int(cx), int(cy), radius, white)
      rl.draw_ring(rl.Vector2(cx, cy), radius - 7.0, radius, 0.0, 360.0, 36, rl.fade(SPEED_LIMIT_RED, alpha))
      font_size = 28 if len(limit_str) >= 3 else 38
      _draw_text_centered(self._font_bold, limit_str, font_size, cx, cy, txt_color)
    else:
      x = cx - SPEED_LIMIT_W / 2
      y = rect.y + SPEED_LIMIT_TOP_Y
      shadow_rect = rl.Rectangle(x, y + 2, SPEED_LIMIT_W, SPEED_LIMIT_H)
      sign_rect = rl.Rectangle(x, y, SPEED_LIMIT_W, SPEED_LIMIT_H)
      inner_rect = rl.Rectangle(x + 4, y + 4, SPEED_LIMIT_W - 8, SPEED_LIMIT_H - 8)

      rl.draw_rectangle_rounded(shadow_rect, 0.22, 8, shadow)
      rl.draw_rectangle_rounded(sign_rect, 0.22, 8, white)
      rl.draw_rectangle_rounded_lines_ex(inner_rect, 0.16, 8, 2.5, black)

      _draw_text_centered(self._font_semi_bold, "SPEED", 13, cx, y + 16, black)
      _draw_text_centered(self._font_semi_bold, "LIMIT", 13, cx, y + 29, black)
      font_size = 30 if len(limit_str) >= 3 else 42
      _draw_text_centered(self._font_bold, limit_str, font_size, cx, y + 60, txt_color)

  def _draw_torque_uncalibrated_icon(self, rect: rl.Rectangle) -> None:
    visible = self._show_torque_uncalibrated and self._can_draw_top_icons
    alpha = self._torque_cal_alpha_filter.update(1.0 if visible else 0.0)
    if alpha < 1e-2:
      return

    # Sit in top-right of camera view, just left of the ConfidenceBall column (rect.width - 42..rect.width - 10)
    cx = rect.x + rect.width - 66
    cy = rect.y + 26
    center = rl.Vector2(cx, cy)

    rl.draw_circle(int(cx), int(cy), TORQUE_RING_RADIUS, rl.Color(0, 0, 0, int(110 * alpha)))
    rl.draw_ring(center, TORQUE_RING_RADIUS - TORQUE_RING_THICKNESS, TORQUE_RING_RADIUS,
                 0.0, 360.0, 32, rl.Color(255, 255, 255, int(65 * alpha)))
    if self._torque_cal_perc > 0:
      end_angle = -90.0 + 3.6 * self._torque_cal_perc
      rl.draw_ring(center, TORQUE_RING_RADIUS - TORQUE_RING_THICKNESS, TORQUE_RING_RADIUS,
                   -90.0, end_angle, 32, rl.Color(255, 255, 255, int(230 * alpha)))

    icon_pos = rl.Vector2(cx - self._txt_torque_wheel.width / 2, cy - self._txt_torque_wheel.height / 2)
    rl.draw_texture_ex(self._txt_torque_wheel, icon_pos, 0.0, 1.0, rl.Color(255, 255, 255, int(230 * alpha)))

  def _draw_hybrid_badge(self, rect: rl.Rectangle) -> None:
    visible = (self._hybrid_mode_active or self._es_guard_active) and self._can_draw_top_icons
    alpha = self._hybrid_badge_alpha_filter.update(1.0 if visible else 0.0)
    if alpha < 1e-2:
      return

    # Sit in top-right just left of ConfidenceBall (or shift left if uncalibrated torque ring is shown)
    cx = rect.x + rect.width - (108 if self._show_torque_uncalibrated else 66)
    cy = rect.y + 26
    pill = rl.Rectangle(cx - HYBRID_PILL_W / 2, cy - HYBRID_PILL_H / 2, HYBRID_PILL_W, HYBRID_PILL_H)

    if self._es_guard_active:  # Alpha Longitudinal EyeSight stereo lead-brake guard intervening
      bg = rl.fade(SPEED_LIMIT_RED, 0.92 * alpha)
      border = rl.Color(255, 255, 255, int(230 * alpha))
      txt_color = rl.Color(255, 255, 255, int(255 * alpha))
      label = "ES"
    elif self._hybrid_state == 1:  # OVERRIDE (openpilot braking/stopping/launching)
      bg = rl.fade(HYBRID_OP_BLUE, 0.90 * alpha)
      border = rl.Color(255, 255, 255, int(220 * alpha))
      txt_color = rl.Color(255, 255, 255, int(255 * alpha))
      label = "OP"
    elif self._hybrid_state == 2:  # BLENDING_OUT (handing back to EyeSight)
      bg = rl.fade(HYBRID_BLEND_AMBER, 0.90 * alpha)
      border = rl.Color(255, 255, 255, int(220 * alpha))
      txt_color = rl.Color(20, 20, 20, int(255 * alpha))
      label = "OP"
    else:  # PASSTHROUGH (EyeSight + ICBM active)
      bg = rl.Color(0, 0, 0, int(135 * alpha))
      border = rl.fade(HYBRID_ES_GREEN, 0.90 * alpha) if self._engaged else rl.Color(255, 255, 255, int(110 * alpha))
      txt_color = rl.fade(HYBRID_ES_GREEN, alpha) if self._engaged else rl.Color(220, 220, 220, int(180 * alpha))
      label = "ES"

    rl.draw_rectangle_rounded(pill, 0.45, 8, bg)
    rl.draw_rectangle_rounded_lines_ex(pill, 0.45, 8, 1.5, border)
    _draw_text_centered(self._font_bold, label, 13, cx, cy, txt_color)

  def handle_live_long_tap(self, mouse_pos) -> bool:
    if not ui_state.started or not self._live_long_switch_active or self._live_pill_rect is None:
      return False
    r = self._live_pill_rect
    if (r.x - LIVE_PILL_HIT_PAD <= mouse_pos.x <= r.x + r.width + LIVE_PILL_HIT_PAD and
        r.y - LIVE_PILL_HIT_PAD <= mouse_pos.y <= r.y + r.height + LIVE_PILL_HIT_PAD):
      cur = self._live_long_requested_mode if self._live_long_requested_mode in LIVE_MODE_CYCLE else "alpha"
      next_mode = LIVE_MODE_CYCLE[(LIVE_MODE_CYCLE.index(cur) + 1) % len(LIVE_MODE_CYCLE)]
      self._live_long_requested_mode = next_mode
      set_subpilot_pref(SUBARU_LIVE_LONG_MODE_KEY, next_mode, params=ui_state.params, bump_version=False)
      return True
    return False

  def _draw_live_long_pill(self, rect: rl.Rectangle) -> None:
    if not self._live_long_switch_active:
      self._live_pill_rect = None
      return
    x = rect.x + rect.width - LIVE_PILL_W - LIVE_PILL_MARGIN_X
    y = rect.y + rect.height - LIVE_PILL_H - LIVE_PILL_MARGIN_Y
    pill = rl.Rectangle(x, y, LIVE_PILL_W, LIVE_PILL_H)
    self._live_pill_rect = pill

    pending = self._live_long_requested_mode != self._live_long_active_mode
    show_mode = self._live_long_requested_mode if pending else self._live_long_active_mode
    label, accent, fg = LIVE_MODE_STYLE.get(show_mode, LIVE_MODE_STYLE["alpha"])

    if pending:
      pulse = 0.55 + 0.45 * (0.5 - 0.5 * math.cos(rl.get_time() * 8.0))
      bg = rl.Color(0, 0, 0, 190)
      border = rl.fade(accent, pulse)
      txt_color = rl.fade(accent, 0.95)
      display_label = f">{label}"
    else:
      bg = rl.fade(accent, 0.90)
      border = rl.Color(255, 255, 255, 210)
      txt_color = fg
      display_label = label

    rl.draw_rectangle_rounded(pill, 0.45, 8, bg)
    rl.draw_rectangle_rounded_lines_ex(pill, 0.45, 8, 2.5 if pending else 2.0, border)
    _draw_text_centered(self._font_bold, display_label, LIVE_PILL_FONT_SIZE, x + LIVE_PILL_W / 2, y + LIVE_PILL_H / 2, txt_color)

  def _render(self, rect: rl.Rectangle) -> None:
    super()._render(rect)
    self.blind_spot_indicators.render(rect)
    self._draw_speed_limit(rect)
    self._draw_torque_uncalibrated_icon(rect)
    self._draw_hybrid_badge(rect)
    self._draw_live_long_pill(rect)
