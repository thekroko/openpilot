"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import raylib_nb as rl

from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.selfdrive.ui.mici.onroad.hud_renderer import HudRenderer
from openpilot.selfdrive.ui.sunnypilot.onroad.blind_spot_indicators import BlindSpotIndicators
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app

TORQUE_ICON_SIZE = 20
TORQUE_RING_RADIUS = 16.0
TORQUE_RING_THICKNESS = 2.5


class HudRendererSP(HudRenderer):
  def __init__(self):
    super().__init__()
    self.blind_spot_indicators = BlindSpotIndicators()
    self._sp_engaged: bool = False
    self._txt_torque_wheel: rl.Texture = gui_app.texture('icons_mici/wheel.png', TORQUE_ICON_SIZE, TORQUE_ICON_SIZE)
    self._torque_cal_alpha_filter = FirstOrderFilter(0.0, 0.15, 1 / gui_app.target_fps)
    self._torque_cal_perc: int = 0
    self._show_torque_uncalibrated: bool = False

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

  def _render(self, rect: rl.Rectangle) -> None:
    super()._render(rect)
    self.blind_spot_indicators.render(rect)
    self._draw_torque_uncalibrated_icon(rect)
