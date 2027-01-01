"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import math
from itertools import pairwise
import raylib_nb as rl

from openpilot.cereal import custom
from opendbc.sunnypilot.car.subaru.values_ext import SubaruFlagsSP
from openpilot.common.constants import CV
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.selfdrive.ui.mici.onroad.hud_renderer import HudRenderer
from openpilot.selfdrive.ui.sunnypilot.onroad.blind_spot_indicators import BlindSpotIndicators
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.selfdrive.controls.lib.nav_assist import (
  compute_nav_fork_desire,
  compute_nav_slowdown_cap,
  read_phone_nav_maneuver,
)
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode as SpeedLimitMode
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_detector import read_camera_speed_limit
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver import camera_speed_limit_overrides_map
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.strict_zones import read_strict_zone_state
from openpilot.sunnypilot.selfdrive.event_marker import EventMarkObserver
from openpilot.sunnypilot.selfdrive.ui.speed_notes import Slowdown, Why
from openpilot.sunnypilot.system.user_defaults import (
  CAMERA_SPEED_LIMIT_DETECTOR_KEY,
  PHONE_NAV_ASSIST_KEY,
  SHOW_SPEED_LIMIT_SIGN_KEY,
  STRICT_SPEED_ZONES_KEY,
  SUBARU_LIVE_LONG_MODE_KEY,
  get_subpilot_pref,
  set_subpilot_pref,
)
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.sunnypilot.widgets.road_scene import color as rgb_color, fill as fill_poly

PlanSource = custom.LongitudinalPlanSP.LongitudinalPlanSource
SpeedLimitSource = custom.LongitudinalPlanSP.SpeedLimit.Source

TORQUE_ICON_SIZE = 20
TORQUE_RING_RADIUS = 16.0
TORQUE_RING_THICKNESS = 2.5
TORQUE_BAR_BOTTOM_PAD = 44  # lift curved steering torque bar cleanly above bottom banner & ALPHA/ACC pill

SPEED_LIMIT_W = 68
SPEED_LIMIT_H = 76
SPEED_LIMIT_MARGIN_X = 14
SPEED_LIMIT_MARGIN_Y = 10
SPEED_LIMIT_RED = rl.Color(235, 32, 32, 255)
SPEED_LIMIT_YELLOW = rl.Color(255, 208, 0, 255)
SPEED_LIMIT_GREY = rl.Color(135, 140, 145, 255)

SLOWDOWN_PILL_H = 38
SLOWDOWN_PILL_PAD_X = 12
SLOWDOWN_PILL_GAP = 8
SLOWDOWN_PILL_ROUNDNESS = 0.42  # ~8 px corner radius on 38 px height
SLOWDOWN_BG_RGB = (26, 28, 32)
SLOWDOWN_BG_ALPHA = 225  # dark gray, very lightly transparent (~12% see-through)
SLOWDOWN_ICON_W = 24
SLOWDOWN_ICON_GAP = 7
SLOWDOWN_FONT_SIZE = 22
ROAD_NAME_FONTS = (24, 22, 19)
ROAD_NAME_HOLD_S = 5.0
SLOWDOWN_AMBER = (255, 176, 46)
NAV_FORK_CYAN = (56, 189, 248)
BLENDFUL_BLUE = (56, 152, 255)
SLOWDOWN_PAPER = (246, 246, 242)
SLOWDOWN_INK = (16, 16, 18)

ES_GUARD_PILL_W = 40
ES_GUARD_PILL_H = 24

LIVE_PILL_W = 94
LIVE_PILL_H = 38
LIVE_PILL_ROUNDNESS = 0.42  # ~8 px corner radius on 38 px height
LIVE_PILL_MARGIN_X = 14  # aligned symmetrically with bottom-left Speed Limit sign; ConfidenceBall stops above
LIVE_PILL_MARGIN_Y = 12
LIVE_PILL_FONT_SIZE = 22
LIVE_PILL_HIT_PAD = 18
LIVE_MODE_CYCLE = ("acc", "alpha")
LIVE_MODE_STYLE = {
  "alpha": ("ALPHA", rl.Color(255, 149, 0, 255), rl.Color(20, 20, 20, 255)),
  "acc": ("ACC", rl.Color(46, 204, 113, 255), rl.Color(20, 20, 20, 255)),
}
LIVE_CODE_TO_MODE = {0: "alpha", 2: "acc"}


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
    self._speed_limit_from_camera: bool = False
    self._speed_limit_strict_zone: bool = False
    self._strict_zone_max_speed: float = 0.0

    self._slowdown = Slowdown()
    self._slowdown_alpha_filter = FirstOrderFilter(0.0, 0.15, 1 / gui_app.target_fps)
    self._slowdown_last_why: Why | None = None
    self._slowdown_last_text: str = ""
    self._road_name: str = ""
    self._road_name_last_t: float = float("-inf")
    self._road_name_alpha_filter = FirstOrderFilter(0.0, 0.15, 1 / gui_app.target_fps)
    self._blendful_active: bool = False
    self._nav_pill_alpha_filter = FirstOrderFilter(0.0, 0.15, 1 / gui_app.target_fps)
    self._nav_pill_mode: str = ""
    self._nav_pill_text: str = ""
    self._nav_pill_last_mode: str = ""
    self._nav_pill_last_text: str = ""

    self._es_guard_badge_alpha_filter = FirstOrderFilter(0.0, 0.15, 1 / gui_app.target_fps)
    self._es_guard_active: bool = False
    self._live_long_switch_active: bool = False
    self._live_long_active_mode: str = "alpha"
    self._live_long_requested_mode: str = "alpha"
    self._live_pill_rect: rl.Rectangle | None = None
    self._event_mark_observer = EventMarkObserver()
    self._event_mark_until: float = 0.0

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
    map_has_limit = False
    from_camera = False
    cam_detector_enabled = bool(get_subpilot_pref(CAMERA_SPEED_LIMIT_DETECTOR_KEY, False, params=ui_state.params))
    cam_limit = read_camera_speed_limit() if cam_detector_enabled else None
    strict_zone_enabled = bool(get_subpilot_pref(STRICT_SPEED_ZONES_KEY, True, params=ui_state.params))
    strict_zone = read_strict_zone_state() if strict_zone_enabled else None
    self._speed_limit_strict_zone = bool(strict_zone and strict_zone.get("active"))
    self._strict_zone_max_speed = (
      float(strict_zone.get("max_cruise_ms", 0.0)) * speed_conv
      if self._speed_limit_strict_zone
      else 0.0
    )

    if ui_state.received_since_started("liveMapDataSP"):
      lmd = ui_state.sm["liveMapDataSP"]
      map_has_limit = bool(lmd.speedLimitValid and lmd.speedLimit > 0)
      rn = str(lmd.roadName).strip()
      now_t = rl.get_time()
      if rn:
        self._road_name = rn
        self._road_name_last_t = now_t
      elif (now_t - self._road_name_last_t) > ROAD_NAME_HOLD_S:
        self._road_name = ""
    else:
      self._road_name = ""

    if ui_state.received_since_started("modelDataV2SP"):
      md_sp = ui_state.sm["modelDataV2SP"]
      self._blendful_active = bool(
        md_sp.blendfulTrust > 0.01 or (md_sp.blendfulLeftProb + md_sp.blendfulRightProb) > 0.01
      )
    else:
      self._blendful_active = False

    if ui_state.received_since_started("longitudinalPlanSP"):
      resolver = ui_state.sm["longitudinalPlanSP"].speedLimit.resolver
      if resolver.speedLimitValid and resolver.speedLimit > 0:
        self._speed_limit = resolver.speedLimit * speed_conv
        self._speed_limit_final = resolver.speedLimitFinal * speed_conv
        self._speed_limit_valid = True
        has_limit = round(self._speed_limit) > 0
        from_camera = bool(
          has_limit
          and cam_limit is not None
          and (not map_has_limit or resolver.source == SpeedLimitSource.car)
        )
    if not has_limit and map_has_limit:
      lmd = ui_state.sm["liveMapDataSP"]
      if cam_limit is not None and camera_speed_limit_overrides_map(cam_limit, float(lmd.speedLimit)):
        self._speed_limit = float(cam_limit["speed_limit_ms"]) * speed_conv
        self._speed_limit_final = self._speed_limit
        self._speed_limit_valid = True
        has_limit = round(self._speed_limit) > 0
        from_camera = has_limit
      else:
        self._speed_limit = lmd.speedLimit * speed_conv
        self._speed_limit_final = self._speed_limit
        self._speed_limit_valid = True
        has_limit = round(self._speed_limit) > 0
        from_camera = False
    if not has_limit and cam_limit is not None:
      cam_ms = float(cam_limit.get("speed_limit_ms", 0.0))
      if cam_ms > 0.0:
        self._speed_limit = cam_ms * speed_conv
        self._speed_limit_final = self._speed_limit
        self._speed_limit_valid = True
        has_limit = round(self._speed_limit) > 0
        from_camera = has_limit
    self._has_speed_limit = has_limit
    self._speed_limit_from_camera = from_camera

    cp = ui_state.CP
    cp_sp = ui_state.CP_SP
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
    elif es_guard_enabled and ui_state.received_since_started("carOutput"):
      self._es_guard_active = int(round(ui_state.sm["carOutput"].actuatorsOutput.speed)) == 1
    else:
      self._es_guard_active = False

    if self._event_mark_observer.poll() is not None:
      self._event_mark_until = rl.get_time() + 2.0

    # Update "why did car slow down" note (SCC-V / SCC-M curve slowdown or SLA lower limit)
    alpha_owning_long = ui_state.has_longitudinal_control and (
      not self._live_long_switch_active or self._live_long_active_mode == "alpha"
    )
    if (alpha_owning_long
        and ui_state.received_since_started("longitudinalPlanSP")
        and ui_state.received_since_started("carState")
        and ui_state.received_since_started("carControl")
        and ui_state.sm["carControl"].longActive
        and not ui_state.sm["carState"].gasPressed):
      plan = ui_state.sm["longitudinalPlanSP"]
      cs = ui_state.sm["carState"]
      resolver = plan.speedLimit.resolver
      assist = plan.speedLimit.assist
      strict_limit_ms = float(strict_zone["max_cruise_ms"]) if (strict_zone and strict_zone.get("limiting")) else None
      eff_limit_ms = float(resolver.speedLimitFinalLast) if assist.active else strict_limit_ms
      self._slowdown.update(
        rl.get_time(),
        plan.longitudinalPlanSource in (PlanSource.sccVision, PlanSource.sccMap),
        float(plan.vTarget),
        float(cs.vEgo),
        float(cs.vCruise) * CV.KPH_TO_MS,
        eff_limit_ms,
      )
    else:
      self._slowdown.clear()

    # Phone Nav Assist HUD pill (fork bias nudges & pre-turn slowdown)
    self._nav_pill_mode = ""
    self._nav_pill_text = ""
    if bool(get_subpilot_pref(PHONE_NAV_ASSIST_KEY, True, params=ui_state.params)):
      nav_data = read_phone_nav_maneuver()
      if nav_data is not None and ui_state.received_since_started("carState"):
        cs = ui_state.sm["carState"]
        v_ego = float(cs.vEgo)
        man = str(nav_data.get("maneuver", "none"))
        dist_m = float(nav_data.get("dist_m", 0.0))
        lat_on = ui_state.received_since_started("carControl") and bool(ui_state.sm["carControl"].latActive)
        fork = compute_nav_fork_desire(v_ego, man, dist_m, bool(cs.leftBlinker), bool(cs.rightBlinker)) if lat_on else "none"
        if fork == "keepLeft":
          self._nav_pill_mode = "fork_left"
          self._nav_pill_text = tr("Exit left") if man == "ramp_left" else tr("Keep left")
        elif fork == "keepRight":
          self._nav_pill_mode = "fork_right"
          self._nav_pill_text = tr("Exit right") if man == "ramp_right" else tr("Keep right")
        elif (alpha_owning_long
              and ui_state.received_since_started("carControl")
              and ui_state.sm["carControl"].longActive
              and not cs.gasPressed):
          nav_cap, _ = compute_nav_slowdown_cap(man, dist_m)
          if nav_cap is not None and nav_cap < v_ego + 1.5:
            if man == "turn_left":
              self._nav_pill_mode = "turn_left"
              self._nav_pill_text = tr("Turn left")
            elif man == "turn_right":
              self._nav_pill_mode = "turn_right"
              self._nav_pill_text = tr("Turn right")
            elif man in ("ramp_left", "ramp_right"):
              self._nav_pill_mode = "turn_left" if man == "ramp_left" else "turn_right"
              self._nav_pill_text = tr("Exit ahead")
            elif man == "roundabout":
              self._nav_pill_mode = "turn_right"
              self._nav_pill_text = tr("Roundabout")
            else:
              self._nav_pill_mode = "turn_right"
              self._nav_pill_text = tr("Turn ahead")

  def _draw_speed_limit(self, rect: rl.Rectangle) -> float:
    """Draw speed limit sign in bottom-left of camera view; returns right edge x when visible."""
    mode = ui_state.speed_limit_mode
    enabled = bool(get_subpilot_pref(SHOW_SPEED_LIMIT_SIGN_KEY, True, params=ui_state.params))
    visible = enabled and self._has_speed_limit and self._can_draw_top_icons
    alpha = self._speed_limit_alpha_filter.update(1.0 if visible else 0.0)
    if alpha < 1e-2:
      return rect.x + SPEED_LIMIT_MARGIN_X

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
    yellow = rl.fade(SPEED_LIMIT_YELLOW, alpha)
    shadow = rl.Color(0, 0, 0, int(105 * alpha))

    if ui_state.is_metric:
      radius = 34.0
      cx = rect.x + SPEED_LIMIT_MARGIN_X + radius
      cy = rect.y + rect.height - SPEED_LIMIT_MARGIN_Y - radius
      rl.draw_circle(int(cx), int(cy + 2), radius, shadow)
      rl.draw_circle(int(cx), int(cy), radius, white)
      rl.draw_ring(rl.Vector2(cx, cy), radius - 6.0, radius, 0.0, 360.0, 36, rl.fade(SPEED_LIMIT_RED, alpha))
      if self._speed_limit_strict_zone:
        rl.draw_ring(rl.Vector2(cx, cy), radius, radius + 3.0, 0.0, 360.0, 36, rl.fade(SPEED_LIMIT_RED, alpha))
      elif self._speed_limit_from_camera:
        rl.draw_ring(rl.Vector2(cx, cy), radius, radius + 2.8, 0.0, 360.0, 36, yellow)
      font_size = 26 if len(limit_str) >= 3 else 36
      _draw_text_centered(self._font_bold, limit_str, font_size, cx, cy, txt_color)
      return cx + radius + SLOWDOWN_PILL_GAP
    else:
      x = rect.x + SPEED_LIMIT_MARGIN_X
      y = rect.y + rect.height - SPEED_LIMIT_H - SPEED_LIMIT_MARGIN_Y
      cx = x + SPEED_LIMIT_W / 2
      shadow_rect = rl.Rectangle(x, y + 2, SPEED_LIMIT_W, SPEED_LIMIT_H)
      sign_rect = rl.Rectangle(x, y, SPEED_LIMIT_W, SPEED_LIMIT_H)
      inner_rect = rl.Rectangle(x + 3.5, y + 3.5, SPEED_LIMIT_W - 7, SPEED_LIMIT_H - 7)

      rl.draw_rectangle_rounded(shadow_rect, 0.22, 8, shadow)
      rl.draw_rectangle_rounded(sign_rect, 0.22, 8, white)
      if self._speed_limit_strict_zone:
        strict_border_rect = rl.Rectangle(x - 2.6, y - 2.6, SPEED_LIMIT_W + 5.2, SPEED_LIMIT_H + 5.2)
        rl.draw_rectangle_rounded_lines_ex(strict_border_rect, 0.24, 8, 3.0, rl.fade(SPEED_LIMIT_RED, alpha))
      elif self._speed_limit_from_camera:
        cam_border_rect = rl.Rectangle(x - 2.4, y - 2.4, SPEED_LIMIT_W + 4.8, SPEED_LIMIT_H + 4.8)
        rl.draw_rectangle_rounded_lines_ex(cam_border_rect, 0.24, 8, 2.6, yellow)
      rl.draw_rectangle_rounded_lines_ex(inner_rect, 0.16, 8, 2.2, black)

      _draw_text_centered(self._font_semi_bold, "SPEED", 11, cx, y + 14, black)
      _draw_text_centered(self._font_semi_bold, "LIMIT", 11, cx, y + 25, black)
      font_size = 26 if len(limit_str) >= 3 else 36
      _draw_text_centered(self._font_bold, limit_str, font_size, cx, y + 52, txt_color)
      return x + SPEED_LIMIT_W + SLOWDOWN_PILL_GAP

  def _fit_road_name(self, name: str, max_text_w: float) -> tuple[str, int] | None:
    """Choose the largest readable font that fits, truncating with '...' if still too wide."""
    if max_text_w < 32 or not name:
      return None
    for size in ROAD_NAME_FONTS:
      if measure_text_cached(self._font_semi_bold, name, size).x <= max_text_w:
        return name, size
    size = ROAD_NAME_FONTS[-1]
    trimmed = name
    while trimmed and measure_text_cached(self._font_semi_bold, trimmed.rstrip() + "...", size).x > max_text_w:
      trimmed = trimmed[:-1]
    trimmed = trimmed.rstrip()
    return (trimmed + "...", size) if trimmed else None

  def _draw_bottom_banner(self, rect: rl.Rectangle, left_bound: float) -> None:
    """Draw centered bottom pill: slowdown reason (Curve ahead / New limit) takes priority over road name."""
    right_bound = (
      rect.x + rect.width - LIVE_PILL_MARGIN_X - LIVE_PILL_W - SLOWDOWN_PILL_GAP
      if self._live_long_switch_active
      else rect.x + rect.width - 52
    )
    avail_w = right_bound - left_bound
    if avail_w < 64:
      return

    show_nav = self._can_draw_top_icons and bool(self._nav_pill_mode) and bool(self._nav_pill_text)
    if show_nav:
      self._nav_pill_last_mode = self._nav_pill_mode
      self._nav_pill_last_text = self._nav_pill_text
    nav_alpha = self._nav_pill_alpha_filter.update(1.0 if show_nav else 0.0)

    why = self._slowdown.why if (self._can_draw_top_icons and not show_nav) else None
    if why == Why.CURVE:
      self._slowdown_last_why = why
      self._slowdown_last_text = tr("Curve ahead")
    elif why == Why.LIMIT and self._has_speed_limit:
      self._slowdown_last_why = why
      if self._speed_limit_strict_zone and self._strict_zone_max_speed > 0:
        self._slowdown_last_text = tr("Strict limit {n}").format(n=round(self._strict_zone_max_speed))
      else:
        self._slowdown_last_text = tr("New limit {n}").format(n=round(self._speed_limit))

    show_slow = why is not None and bool(self._slowdown_last_text) and nav_alpha < 0.05
    slow_alpha = self._slowdown_alpha_filter.update(1.0 if show_slow else 0.0)
    show_road = self._can_draw_top_icons and bool(self._road_name) and not show_nav and not show_slow and nav_alpha < 0.05 and slow_alpha < 0.05
    road_alpha = self._road_name_alpha_filter.update(1.0 if show_road else 0.0)

    y = rect.y + rect.height - SLOWDOWN_PILL_H - LIVE_PILL_MARGIN_Y
    mid_y = y + SLOWDOWN_PILL_H / 2

    if nav_alpha >= 1e-2 and self._nav_pill_last_mode and self._nav_pill_last_text:
      font_size = SLOWDOWN_FONT_SIZE
      text_sz = measure_text_cached(self._font_semi_bold, self._nav_pill_last_text, font_size)
      pill_w = SLOWDOWN_PILL_PAD_X * 2 + SLOWDOWN_ICON_W + SLOWDOWN_ICON_GAP + text_sz.x
      if pill_w > avail_w:
        font_size = 17
        text_sz = measure_text_cached(self._font_semi_bold, self._nav_pill_last_text, font_size)
        pill_w = SLOWDOWN_PILL_PAD_X * 2 + SLOWDOWN_ICON_W + SLOWDOWN_ICON_GAP + text_sz.x
      if pill_w <= avail_w:
        pill_x = left_bound + (avail_w - pill_w) / 2
        pill = rl.Rectangle(pill_x, y, pill_w, SLOWDOWN_PILL_H)
        is_fork = self._nav_pill_last_mode.startswith("fork_")
        is_left = self._nav_pill_last_mode.endswith("_left")
        accent_rgb = NAV_FORK_CYAN if is_fork else SLOWDOWN_AMBER
        accent = rgb_color(accent_rgb, nav_alpha)

        bg = rl.Color(*SLOWDOWN_BG_RGB, int(SLOWDOWN_BG_ALPHA * nav_alpha))
        rl.draw_rectangle_rounded(pill, SLOWDOWN_PILL_ROUNDNESS, 6, bg)
        rl.draw_rectangle_rounded_lines_ex(pill, SLOWDOWN_PILL_ROUNDNESS, 6, 1.8, rgb_color(accent_rgb, 0.90 * nav_alpha))

        # Directional left/right arrow icon
        icon_cx = pill_x + SLOWDOWN_PILL_PAD_X + SLOWDOWN_ICON_W / 2
        flip = -1.0 if is_left else 1.0
        stem = [
          rl.Vector2(icon_cx - flip * 5, mid_y + 10),
          rl.Vector2(icon_cx - flip * 5, mid_y - 3),
          rl.Vector2(icon_cx + flip * 3, mid_y - 3),
        ]
        for a, b in pairwise(stem):
          rl.draw_line_ex(a, b, 3.8, accent)
        fill_poly([
          rl.Vector2(icon_cx + flip * 3, mid_y - 10),
          rl.Vector2(icon_cx + flip * 3, mid_y + 4),
          rl.Vector2(icon_cx + flip * 11, mid_y - 3),
        ], accent)

        txt_x = pill_x + SLOWDOWN_PILL_PAD_X + SLOWDOWN_ICON_W + SLOWDOWN_ICON_GAP
        rl.draw_text_ex(self._font_semi_bold, self._nav_pill_last_text,
                        rl.Vector2(txt_x, mid_y - text_sz.y / 2), font_size, 0, rl.Color(255, 255, 255, int(245 * nav_alpha)))
      return

    if slow_alpha >= 1e-2 and self._slowdown_last_why is not None and self._slowdown_last_text:
      font_size = SLOWDOWN_FONT_SIZE
      text_sz = measure_text_cached(self._font_semi_bold, self._slowdown_last_text, font_size)
      pill_w = SLOWDOWN_PILL_PAD_X * 2 + SLOWDOWN_ICON_W + SLOWDOWN_ICON_GAP + text_sz.x
      if pill_w > avail_w:
        font_size = 17
        text_sz = measure_text_cached(self._font_semi_bold, self._slowdown_last_text, font_size)
        pill_w = SLOWDOWN_PILL_PAD_X * 2 + SLOWDOWN_ICON_W + SLOWDOWN_ICON_GAP + text_sz.x
      if pill_w > avail_w:
        return
      pill_x = left_bound + (avail_w - pill_w) / 2
      pill = rl.Rectangle(pill_x, y, pill_w, SLOWDOWN_PILL_H)

      bg = rl.Color(*SLOWDOWN_BG_RGB, int(SLOWDOWN_BG_ALPHA * slow_alpha))
      border = rgb_color(SLOWDOWN_AMBER, 0.85 * slow_alpha) if self._slowdown_last_why == Why.CURVE else rl.Color(255, 255, 255, int(190 * slow_alpha))
      rl.draw_rectangle_rounded(pill, SLOWDOWN_PILL_ROUNDNESS, 6, bg)
      rl.draw_rectangle_rounded_lines_ex(pill, SLOWDOWN_PILL_ROUNDNESS, 6, 1.8, border)

      icon_x = pill_x + SLOWDOWN_PILL_PAD_X
      if self._slowdown_last_why == Why.CURVE:
        amber = rgb_color(SLOWDOWN_AMBER, slow_alpha)
        pts = [rl.Vector2(icon_x + 5, mid_y + 10), rl.Vector2(icon_x + 5, mid_y + 3)]
        pts += [rl.Vector2(icon_x + 14 - 9 * math.cos(a), mid_y + 3 - 9 * math.sin(a)) for a in (math.pi / 2 * i / 8 for i in range(1, 9))]
        for a, b in pairwise(pts):
          rl.draw_line_ex(a, b, 3.8, amber)
        fill_poly([rl.Vector2(icon_x + 14, mid_y - 11), rl.Vector2(icon_x + 14, mid_y + 1), rl.Vector2(icon_x + 23, mid_y - 5)], amber)
      else:
        box = rl.Rectangle(icon_x + 3, mid_y - 11, 18, 22)
        rl.draw_rectangle_rounded(box, 0.24, 8, rgb_color(SLOWDOWN_PAPER, slow_alpha))
        rl.draw_rectangle_rounded_lines_ex(rl.Rectangle(box.x + 2, box.y + 2, 14, 18), 0.2, 8, 1.2, rgb_color(SLOWDOWN_INK, slow_alpha))
        fill_poly([rl.Vector2(icon_x + 7.5, mid_y - 2.5), rl.Vector2(icon_x + 12, mid_y + 5.5), rl.Vector2(icon_x + 16.5, mid_y - 2.5)],
                  rgb_color(SLOWDOWN_INK, slow_alpha))

      txt_x = icon_x + SLOWDOWN_ICON_W + SLOWDOWN_ICON_GAP
      rl.draw_text_ex(self._font_semi_bold, self._slowdown_last_text,
                      rl.Vector2(txt_x, mid_y - text_sz.y / 2), font_size, 0, rl.Color(255, 255, 255, int(240 * slow_alpha)))
      return

    if road_alpha >= 1e-2 and self._road_name:
      fitted = self._fit_road_name(self._road_name, avail_w - SLOWDOWN_PILL_PAD_X * 2)
      if fitted is None:
        return
      road_text, road_size = fitted
      text_sz = measure_text_cached(self._font_semi_bold, road_text, road_size)
      pill_w = min(avail_w, SLOWDOWN_PILL_PAD_X * 2 + text_sz.x)
      pill_x = left_bound + (avail_w - pill_w) / 2
      pill = rl.Rectangle(pill_x, y, pill_w, SLOWDOWN_PILL_H)

      rl.draw_rectangle_rounded(pill, SLOWDOWN_PILL_ROUNDNESS, 6, rl.Color(*SLOWDOWN_BG_RGB, int(SLOWDOWN_BG_ALPHA * road_alpha)))
      if self._blendful_active:
        road_border = rl.Color(*BLENDFUL_BLUE, int(235 * road_alpha))
        road_border_w = 2.4
      else:
        road_border = rl.Color(255, 255, 255, int(90 * road_alpha))
        road_border_w = 1.4
      rl.draw_rectangle_rounded_lines_ex(pill, SLOWDOWN_PILL_ROUNDNESS, 6, road_border_w, road_border)
      rl.draw_text_ex(self._font_semi_bold, road_text,
                      rl.Vector2(pill_x + (pill_w - text_sz.x) / 2, mid_y - text_sz.y / 2),
                      road_size, 0, rl.Color(255, 255, 255, int(230 * road_alpha)))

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

  def _draw_es_guard_badge(self, rect: rl.Rectangle) -> None:
    visible = self._es_guard_active and self._can_draw_top_icons
    alpha = self._es_guard_badge_alpha_filter.update(1.0 if visible else 0.0)
    if alpha < 1e-2:
      return

    # Sit in top-right just left of ConfidenceBall (or shift left if uncalibrated torque ring is shown)
    cx = rect.x + rect.width - (108 if self._show_torque_uncalibrated else 66)
    cy = rect.y + 26
    pill = rl.Rectangle(cx - ES_GUARD_PILL_W / 2, cy - ES_GUARD_PILL_H / 2, ES_GUARD_PILL_W, ES_GUARD_PILL_H)

    bg = rl.fade(SPEED_LIMIT_RED, 0.92 * alpha)
    border = rl.Color(255, 255, 255, int(230 * alpha))
    txt_color = rl.Color(255, 255, 255, int(255 * alpha))

    rl.draw_rectangle_rounded(pill, 0.45, 8, bg)
    rl.draw_rectangle_rounded_lines_ex(pill, 0.45, 8, 1.5, border)
    _draw_text_centered(self._font_bold, "ES", 13, cx, cy, txt_color)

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

    rl.draw_rectangle_rounded(pill, LIVE_PILL_ROUNDNESS, 8, bg)
    rl.draw_rectangle_rounded_lines_ex(pill, LIVE_PILL_ROUNDNESS, 8, 2.5 if pending else 2.0, border)
    _draw_text_centered(self._font_bold, display_label, LIVE_PILL_FONT_SIZE, x + LIVE_PILL_W / 2, y + LIVE_PILL_H / 2, txt_color)

  def _draw_event_marked_toast(self, rect: rl.Rectangle) -> None:
    if not self._can_draw_top_icons:
      return
    rem = self._event_mark_until - rl.get_time()
    if rem <= 0.0:
      return
    alpha = min(1.0, rem / 0.4)
    label = "EVENT MARKED"
    font_size = 18
    text_sz = measure_text_cached(self._font_bold, label, font_size)
    pill_w = text_sz.x + 24
    pill_h = 30
    x = rect.x + (rect.width - pill_w) / 2
    y = rect.y + 10
    pill = rl.Rectangle(x, y, pill_w, pill_h)
    rl.draw_rectangle_rounded(pill, 0.45, 8, rl.Color(20, 24, 30, int(225 * alpha)))
    rl.draw_rectangle_rounded_lines_ex(pill, 0.45, 8, 2.0, rl.Color(*NAV_FORK_CYAN, int(245 * alpha)))
    _draw_text_centered(self._font_bold, label, font_size, x + pill_w / 2, y + pill_h / 2, rl.Color(255, 255, 255, int(255 * alpha)))

  def _render(self, rect: rl.Rectangle) -> None:
    torque_rect = rl.Rectangle(rect.x, rect.y, rect.width, max(0.0, rect.height - TORQUE_BAR_BOTTOM_PAD))
    self._torque_bar.render(torque_rect)
    if self.is_cruise_set:
      self._draw_set_speed(rect)
    self._draw_model_source(rect)
    self.blind_spot_indicators.render(rect)
    slowdown_x = self._draw_speed_limit(rect)
    self._draw_bottom_banner(rect, slowdown_x)
    self._draw_torque_uncalibrated_icon(rect)
    self._draw_es_guard_badge(rect)
    self._draw_event_marked_toast(rect)
    self._draw_live_long_pill(rect)
