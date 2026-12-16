"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import raylib_nb as rl

from opendbc.sunnypilot.car.subaru.values_ext import SubaruFlagsSP
from openpilot.common.constants import CV
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.selfdrive.ui.mici.onroad.hud_renderer import HudRenderer
from openpilot.selfdrive.ui.sunnypilot.onroad.blind_spot_indicators import BlindSpotIndicators
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode as SpeedLimitMode
from openpilot.sunnypilot.system.user_defaults import SHOW_SPEED_LIMIT_SIGN_KEY, get_subpilot_pref
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached

TORQUE_ICON_SIZE = 20
TORQUE_RING_RADIUS = 16.0
TORQUE_RING_THICKNESS = 2.5

SPEED_LIMIT_W = 48
SPEED_LIMIT_H = 56
SPEED_LIMIT_TOP_Y = 8
SPEED_LIMIT_RED = rl.Color(235, 32, 32, 255)
SPEED_LIMIT_GREY = rl.Color(135, 140, 145, 255)

HYBRID_PILL_W = 40
HYBRID_PILL_H = 24
HYBRID_ES_GREEN = rl.Color(46, 204, 113, 255)
HYBRID_OP_BLUE = rl.Color(45, 140, 255, 255)
HYBRID_BLEND_AMBER = rl.Color(245, 166, 35, 255)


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
      if resolver.speedLimitValid or resolver.speedLimitLastValid:
        self._speed_limit = resolver.speedLimitLast * speed_conv
        self._speed_limit_final = resolver.speedLimitFinalLast * speed_conv
        self._speed_limit_valid = bool(resolver.speedLimitValid)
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
    if self._hybrid_mode_active and ui_state.received_since_started("carOutput"):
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
      radius = 25.0
      cy = rect.y + SPEED_LIMIT_TOP_Y + radius
      rl.draw_circle(int(cx), int(cy + 2), radius, shadow)
      rl.draw_circle(int(cx), int(cy), radius, white)
      rl.draw_ring(rl.Vector2(cx, cy), radius - 5.0, radius, 0.0, 360.0, 36, rl.fade(SPEED_LIMIT_RED, alpha))
      font_size = 20 if len(limit_str) >= 3 else 24
      _draw_text_centered(self._font_bold, limit_str, font_size, cx, cy, txt_color)
    else:
      x = cx - SPEED_LIMIT_W / 2
      y = rect.y + SPEED_LIMIT_TOP_Y
      shadow_rect = rl.Rectangle(x, y + 2, SPEED_LIMIT_W, SPEED_LIMIT_H)
      sign_rect = rl.Rectangle(x, y, SPEED_LIMIT_W, SPEED_LIMIT_H)
      inner_rect = rl.Rectangle(x + 3, y + 3, SPEED_LIMIT_W - 6, SPEED_LIMIT_H - 6)

      rl.draw_rectangle_rounded(shadow_rect, 0.24, 8, shadow)
      rl.draw_rectangle_rounded(sign_rect, 0.24, 8, white)
      rl.draw_rectangle_rounded_lines_ex(inner_rect, 0.18, 8, 1.5, black)

      _draw_text_centered(self._font_semi_bold, "SPEED", 9, cx, y + 11, black)
      _draw_text_centered(self._font_semi_bold, "LIMIT", 9, cx, y + 20, black)
      font_size = 20 if len(limit_str) >= 3 else 25
      _draw_text_centered(self._font_bold, limit_str, font_size, cx, y + 39, txt_color)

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

  def _render(self, rect: rl.Rectangle) -> None:
    super()._render(rect)
    self.blind_spot_indicators.render(rect)
    self._draw_speed_limit(rect)
    self._draw_torque_uncalibrated_icon(rect)
    self._draw_hybrid_badge(rect)
