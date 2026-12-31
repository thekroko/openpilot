"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import math
import raylib_nb as rl

from opendbc.sunnypilot.car.subaru.values_ext import SubaruFlagsSP
from openpilot.common.constants import CV
from openpilot.selfdrive.ui.mici.onroad.torque_bar import TorqueBar
from openpilot.selfdrive.ui.sunnypilot.onroad.developer_ui import DeveloperUiRenderer, DeveloperUiState, get_bottom_dev_ui_offset
from openpilot.selfdrive.ui.sunnypilot.onroad.road_name import RoadNameRenderer
from openpilot.selfdrive.ui.sunnypilot.onroad.rocket_fuel import RocketFuel
from openpilot.selfdrive.ui.sunnypilot.onroad.speed_limit import SpeedLimitRenderer
from openpilot.selfdrive.ui.sunnypilot.onroad.smart_cruise_control import SmartCruiseControlRenderer
from openpilot.selfdrive.ui.sunnypilot.onroad.turn_signal import TurnSignalController
from openpilot.selfdrive.ui.sunnypilot.onroad.circular_alerts import CircularAlertsRenderer
from openpilot.selfdrive.ui.sunnypilot.onroad.speed_renderer import SpeedRenderer
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.selfdrive.ui.onroad.hud_renderer import HudRenderer, UI_CONFIG, FONT_SIZES, COLORS, CRUISE_DISABLED_CHAR
from openpilot.sunnypilot.system.user_defaults import (
  SUBARU_LIVE_LONG_MODE_KEY,
  get_subpilot_pref,
  set_subpilot_pref,
)
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached

SLA_ACTIVE_COLOR = rl.Color(0x91, 0x9b, 0x95, 0xff)
LIVE_PILL_W = 156
LIVE_PILL_H = 64
LIVE_PILL_MARGIN = 40
LIVE_PILL_HIT_PAD = 20
LIVE_MODE_CYCLE = ("acc", "alpha")
LIVE_MODE_STYLE = {
  "alpha": ("ALPHA", rl.Color(255, 149, 0, 255), rl.Color(20, 20, 20, 255)),
  "acc": ("ACC", rl.Color(46, 204, 113, 255), rl.Color(20, 20, 20, 255)),
}
LIVE_CODE_TO_MODE = {0: "alpha", 2: "acc"}
ES_GUARD_RED = rl.Color(235, 32, 32, 235)


class HudRendererSP(HudRenderer):
  def __init__(self):
    super().__init__()
    self.developer_ui = DeveloperUiRenderer()
    self.road_name_renderer = RoadNameRenderer()
    self.rocket_fuel = RocketFuel()
    self.speed_limit_renderer = SpeedLimitRenderer()
    self.smart_cruise_control_renderer = SmartCruiseControlRenderer()
    self.turn_signal_controller = TurnSignalController()
    self.circular_alerts_renderer = CircularAlertsRenderer()
    self.speed_renderer = SpeedRenderer()
    self._torque_bar = TorqueBar(scale=3.0, always=True)

    self.pcm_cruise_speed: bool = True
    self.show_icbm_status: bool = False
    self.icbm_active_counter: int = 0
    self.speed_cluster: float = 0.0
    self.speed_conv: float = CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH
    self._es_guard_active: bool = False
    self._live_long_switch_active: bool = False
    self._live_long_active_mode: str = "alpha"
    self._live_long_requested_mode: str = "alpha"
    self._live_pill_rect: rl.Rectangle | None = None

  def _update_state(self) -> None:
    if not ui_state.received_since_started("carState"):
      return

    if ui_state.CP_SP is not None:
      self.pcm_cruise_speed = ui_state.CP_SP.pcmCruiseSpeed
    self.speed_conv = CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH
    self.speed_cluster = ui_state.sm['carState'].cruiseState.speedCluster * self.speed_conv

    super()._update_state()
    self.road_name_renderer.update()
    self.speed_limit_renderer.update()
    self.smart_cruise_control_renderer.update()
    self.turn_signal_controller.update()
    self.circular_alerts_renderer.update()
    self.speed_renderer.update()

    cp = ui_state.CP
    cp_sp = ui_state.CP_SP
    is_subaru_alpha = bool(cp is not None and cp.brand == "subaru" and cp.openpilotLongitudinalControl and cp_sp is not None)
    es_guard_enabled = bool(is_subaru_alpha and (cp_sp.flags & SubaruFlagsSP.EYESIGHT_BRAKE_GUARD))
    self._live_long_switch_active = bool(is_subaru_alpha and (cp_sp.flags & SubaruFlagsSP.LIVE_LONG_SWITCH))
    car_out_code = (
      int(round(ui_state.sm["carOutput"].actuatorsOutput.speed))
      if ui_state.received_since_started("carOutput")
      else 0
    )
    self._es_guard_active = bool(es_guard_enabled and car_out_code == 1)
    if self._live_long_switch_active:
      if car_out_code >= 10:
        self._live_long_active_mode = LIVE_CODE_TO_MODE.get(car_out_code - 10, "acc")
      else:
        self._live_long_active_mode = "alpha"
      req = str(get_subpilot_pref(SUBARU_LIVE_LONG_MODE_KEY, "alpha", params=ui_state.params)).strip().lower()
      self._live_long_requested_mode = req if req in LIVE_MODE_CYCLE else "alpha"

  def _get_icbm_status(self):
    if not self.pcm_cruise_speed and ui_state.sm['carControl'].enabled:
      if round(self.set_speed) != round(self.speed_cluster):
        self.icbm_active_counter = 3 * gui_app.target_fps  # 3 seconds usually
      elif self.icbm_active_counter > 0:
        self.icbm_active_counter -= 1
    else:
      self.icbm_active_counter = 0

    self.show_icbm_status = self.icbm_active_counter > 0

  def _draw_set_speed(self, rect: rl.Rectangle) -> None:
    long_plan_sp = ui_state.sm['longitudinalPlanSP']
    long_override = ui_state.sm['carControl'].cruiseControl.override
    self._get_icbm_status()

    set_speed_width = UI_CONFIG.set_speed_width_metric if ui_state.is_metric else UI_CONFIG.set_speed_width_imperial
    x = rect.x + 60 + (UI_CONFIG.set_speed_width_imperial - set_speed_width) // 2
    y = rect.y + 45

    set_speed_rect = rl.Rectangle(x, y, set_speed_width, UI_CONFIG.set_speed_height)
    rl.draw_rectangle_rounded(set_speed_rect, 0.35, 10, COLORS.BLACK_TRANSLUCENT)
    rl.draw_rectangle_rounded_lines_ex(set_speed_rect, 0.35, 10, 6, COLORS.BORDER_TRANSLUCENT)

    max_color = COLORS.GREY
    set_speed_color = COLORS.DARK_GREY
    if self.is_cruise_set:
      set_speed_color = COLORS.WHITE
      if long_plan_sp.speedLimit.assist.active:
        set_speed_color = SLA_ACTIVE_COLOR if long_override else rl.Color(0, 0xff, 0, 0xff)
        max_color = SLA_ACTIVE_COLOR if long_override else rl.Color(0x80, 0xd8, 0xa6, 0xff)
      else:
        if ui_state.status == UIStatus.ENGAGED:
          max_color = COLORS.ENGAGED
        elif ui_state.status == UIStatus.DISENGAGED:
          max_color = COLORS.DISENGAGED
        elif ui_state.status == UIStatus.OVERRIDE:
          max_color = COLORS.OVERRIDE

    max_str_size = 60 if self.show_icbm_status else 40
    max_str_y = 15 if self.show_icbm_status else 27

    max_text = str(round(self.speed_cluster)) if self.show_icbm_status else tr("MAX")
    max_text_width = measure_text_cached(self._font_semi_bold, max_text, max_str_size).x
    rl.draw_text_ex(
      self._font_semi_bold,
      max_text,
      rl.Vector2(x + (set_speed_width - max_text_width) / 2, y + max_str_y),
      max_str_size,
      0,
      max_color,
    )

    set_speed_text = CRUISE_DISABLED_CHAR if not self.is_cruise_set else str(round(self.set_speed))
    speed_text_width = measure_text_cached(self._font_bold, set_speed_text, FONT_SIZES.set_speed).x
    rl.draw_text_ex(
      self._font_bold,
      set_speed_text,
      rl.Vector2(x + (set_speed_width - speed_text_width) / 2, y + 77),
      FONT_SIZES.set_speed,
      0,
      set_speed_color,
    )

  def _draw_current_speed(self, rect: rl.Rectangle) -> None:
    self.speed_renderer.render(rect)

  def _render(self, rect: rl.Rectangle) -> None:
    super()._render(rect)

    if ui_state.torque_bar:
      torque_rect = rect
      if ui_state.developer_ui in (DeveloperUiState.BOTTOM, DeveloperUiState.BOTH):
        torque_rect = rl.Rectangle(rect.x, rect.y, rect.width, rect.height - get_bottom_dev_ui_offset())
      self._torque_bar.render(torque_rect)

    self.developer_ui.render(rect)
    self.road_name_renderer.render(rect)
    self.speed_limit_renderer.render(rect)
    self.smart_cruise_control_renderer.render(rect)
    self.turn_signal_controller.render(rect)
    self.circular_alerts_renderer.render(rect)
    self.rocket_fuel.render(rect, ui_state.sm)
    self._draw_es_guard_badge(rect)
    self._draw_live_long_pill(rect)

  def _draw_es_guard_badge(self, rect: rl.Rectangle) -> None:
    if not self._es_guard_active:
      return
    pill = rl.Rectangle(rect.x + rect.width - 120, rect.y + 45, 76, 44)
    rl.draw_rectangle_rounded(pill, 0.45, 8, ES_GUARD_RED)
    rl.draw_rectangle_rounded_lines_ex(pill, 0.45, 8, 2.5, rl.WHITE)
    sz = measure_text_cached(self._font_bold, "ES", 26)
    rl.draw_text_ex(self._font_bold, "ES", rl.Vector2(pill.x + (pill.width - sz.x) / 2, pill.y + (pill.height - sz.y) / 2), 26, 0, rl.WHITE)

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
    bottom_off = get_bottom_dev_ui_offset() if ui_state.developer_ui in (DeveloperUiState.BOTTOM, DeveloperUiState.BOTH) else 0
    x = rect.x + rect.width - LIVE_PILL_W - LIVE_PILL_MARGIN
    y = rect.y + rect.height - LIVE_PILL_H - LIVE_PILL_MARGIN - bottom_off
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

    rl.draw_rectangle_rounded(pill, 0.4, 8, bg)
    rl.draw_rectangle_rounded_lines_ex(pill, 0.4, 8, 3.0 if pending else 2.5, border)
    sz = measure_text_cached(self._font_bold, display_label, 32)
    rl.draw_text_ex(self._font_bold, display_label, rl.Vector2(x + (LIVE_PILL_W - sz.x) / 2, y + (LIVE_PILL_H - sz.y) / 2), 32, 0, txt_color)
