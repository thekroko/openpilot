"""Dedicated subpilot settings panel for Comma 3 / 3X (Big UI)."""
from openpilot.common.params import Params
from openpilot.selfdrive.ui.layouts.settings.common import restart_needed_callback
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.system.user_defaults import (
  ANDROID_AUTO_TELEMETRY_KEY,
  CAMERA_SPEED_LIMIT_DETECTOR_KEY,
  ONROAD_TELEMETRY_HOTSPOT_KEY,
  PHONE_NAV_ASSIST_KEY,
  SHOW_SPEED_LIMIT_SIGN_KEY,
  STRICT_SPEED_ZONES_KEY,
  SUBARU_EYESIGHT_BRAKE_GUARD_KEY,
  SUBARU_LIVE_LONG_SWITCH_KEY,
  get_subpilot_pref,
  set_subpilot_pref,
)
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.sunnypilot.widgets.list_view import multiple_button_item_sp, toggle_item_sp
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.scroller_tici import Scroller


class SubpilotLayout(Widget):
  def __init__(self):
    super().__init__()
    self._params = Params()
    self._scroller = Scroller(self._initialize_items(), line_separator=True, spacing=0)

    ui_state.add_engaged_transition_callback(self._refresh)
    ui_state.add_offroad_transition_callback(self._refresh)
    self._refresh()

  def _initialize_items(self):
    self._subaru_long_mode = multiple_button_item_sp(
      title=lambda: tr("Subaru Longitudinal Mode"),
      description=lambda: tr(
        "Toggle Subaru longitudinal mode (offroad only). "
        "None (ACC): Stock EyeSight ACC only. "
        "Alpha: Full openpilot longitudinal + factory EyeSight AEB."
      ),
      buttons=[lambda: tr("None (ACC)"), lambda: tr("Alpha")],
      selected_index=1 if self._params.get_bool("AlphaLongitudinalEnabled") else 0,
      callback=self._on_subaru_long_mode,
      button_width=320,
      inline=False,
    )

    self._eyesight_brake_guard = toggle_item_sp(
      title=lambda: tr("EyeSight Lead-Brake Guard"),
      description=lambda: tr(
        "In Alpha Longitudinal (offroad only), honor drastic Subaru EyeSight ACC braking when EyeSight tracks a lead car "
        "(~2.1 m/s² or harder, ramped). Factory EyeSight AEB always remains active."
      ),
      initial_state=bool(get_subpilot_pref(SUBARU_EYESIGHT_BRAKE_GUARD_KEY, False, params=self._params, force=True)),
      callback=self._on_eyesight_brake_guard,
      enabled=lambda: ui_state.is_offroad(),
    )

    self._live_long_switch = toggle_item_sp(
      title=lambda: tr("On-Road Live Long Switch"),
      description=lambda: tr(
        "In Alpha Longitudinal (offroad only), show an on-road HUD pill to switch live between Stock ACC (green) "
        "and Alpha (orange). Mode changes apply once ACC is disengaged."
      ),
      initial_state=bool(get_subpilot_pref(SUBARU_LIVE_LONG_SWITCH_KEY, False, params=self._params, force=True)),
      callback=self._on_live_long_switch,
      enabled=lambda: ui_state.is_offroad(),
    )

    self._scc_map = toggle_item_sp(
      title=lambda: tr("Smart Cruise Control - Map (SCC-M)"),
      description=lambda: tr("Slow down for curves ahead using offline map curvature data (used by Alpha Long)."),
      param="SmartCruiseControlMap",
      initial_state=self._params.get_bool("SmartCruiseControlMap"),
    )

    self._scc_vision = toggle_item_sp(
      title=lambda: tr("Smart Cruise Control - Vision (SCC-V)"),
      description=lambda: tr("Slow down for curves ahead using the vision model's predicted path (used by Alpha Long)."),
      param="SmartCruiseControlVision",
      initial_state=self._params.get_bool("SmartCruiseControlVision"),
    )

    self._speed_limit_mode = multiple_button_item_sp(
      title=lambda: tr("Speed Limit Mode"),
      description=lambda: tr(
        "Speed Limit Assist mode (synced with sunnylink). "
        "Warning highlights the sign red when speeding; Assist adjusts set speed automatically."
      ),
      buttons=[lambda: tr("Off"), lambda: tr("Info"), lambda: tr("Warning"), lambda: tr("Assist")],
      param="SpeedLimitMode",
      callback=lambda _: ui_state.update_params(),
      button_width=240,
      inline=False,
    )

    self._speed_limit_sign = toggle_item_sp(
      title=lambda: tr("Display Speed Limit Sign"),
      description=lambda: tr("Show or hide the map speed limit sign on the driving screen, independent of Speed Limit Mode."),
      initial_state=bool(get_subpilot_pref(SHOW_SPEED_LIMIT_SIGN_KEY, True, params=self._params, force=True)),
      callback=lambda s: set_subpilot_pref(SHOW_SPEED_LIMIT_SIGN_KEY, s, params=self._params, bump_version=True),
    )

    self._camera_speed_signs = toggle_item_sp(
      title=lambda: tr("Camera Speed Limit Signs"),
      description=lambda: tr(
        "Detect US speed limit signs from the narrow forward camera when missing or stale in map data. "
        "Camera-detected signs display a yellow border and log missing map limits for OSM."
      ),
      initial_state=bool(get_subpilot_pref(CAMERA_SPEED_LIMIT_DETECTOR_KEY, False, params=self._params, force=True)),
      callback=lambda s: set_subpilot_pref(CAMERA_SPEED_LIMIT_DETECTOR_KEY, s, params=self._params, bump_version=True),
    )

    self._strict_speed_zones = toggle_item_sp(
      title=lambda: tr("Strict Speed Enforcement Zones"),
      description=lambda: tr(
        "Temporarily cap cruise speed inside locally configured strict-enforcement geofence zones "
        "(/data/strict_speed_zones.json) when matching speed limits are active, with a red sign border."
      ),
      initial_state=bool(get_subpilot_pref(STRICT_SPEED_ZONES_KEY, True, params=self._params, force=True)),
      callback=lambda s: set_subpilot_pref(STRICT_SPEED_ZONES_KEY, s, params=self._params, bump_version=True),
    )

    self._aa_telemetry = toggle_item_sp(
      title=lambda: tr("Android Auto Telemetry"),
      description=lambda: tr(
        "Stream live 10 Hz CAN and openpilot telemetry over local Wi-Fi (:8765 / UDP :8766) "
        "for the subpilot AA companion app."
      ),
      initial_state=bool(get_subpilot_pref(ANDROID_AUTO_TELEMETRY_KEY, False, params=self._params, force=True)),
      callback=lambda s: set_subpilot_pref(ANDROID_AUTO_TELEMETRY_KEY, s, params=self._params, bump_version=True),
    )

    self._onroad_hotspot = toggle_item_sp(
      title=lambda: tr("Auto Onroad Wi-Fi Hotspot"),
      description=lambda: tr(
        "Automatically start the Comma Wi-Fi Hotspot (192.168.43.1, no internet) while driving "
        "so your phone auto-connects for subpilot AA, and switch back to home Wi-Fi when parked."
      ),
      initial_state=bool(get_subpilot_pref(ONROAD_TELEMETRY_HOTSPOT_KEY, True, params=self._params, force=True)),
      callback=lambda s: set_subpilot_pref(ONROAD_TELEMETRY_HOTSPOT_KEY, s, params=self._params, bump_version=True),
    )

    self._phone_nav_assist = toggle_item_sp(
      title=lambda: tr("Phone Navigation Assist"),
      description=lambda: tr(
        "Use live Google Maps directions from subpilot AA for gentle pre-turn slowdown in Alpha Long "
        "and keepLeft/keepRight highway fork bias (>= 25 mph)."
      ),
      initial_state=bool(get_subpilot_pref(PHONE_NAV_ASSIST_KEY, True, params=self._params, force=True)),
      callback=lambda s: set_subpilot_pref(PHONE_NAV_ASSIST_KEY, s, params=self._params, bump_version=True),
    )

    return [
      self._subaru_long_mode,
      self._eyesight_brake_guard,
      self._live_long_switch,
      self._scc_map,
      self._scc_vision,
      self._speed_limit_mode,
      self._speed_limit_sign,
      self._camera_speed_signs,
      self._strict_speed_zones,
      self._aa_telemetry,
      self._onroad_hotspot,
      self._phone_nav_assist,
    ]

  def _on_subaru_long_mode(self, idx: int):
    if not ui_state.is_offroad():
      self._refresh()
      return
    self._params.put_bool("AlphaLongitudinalEnabled", idx == 1, block=True)
    restart_needed_callback()
    self._refresh()

  def _on_eyesight_brake_guard(self, state: bool):
    set_subpilot_pref(SUBARU_EYESIGHT_BRAKE_GUARD_KEY, state, params=self._params, bump_version=True)
    restart_needed_callback()

  def _on_live_long_switch(self, state: bool):
    set_subpilot_pref(SUBARU_LIVE_LONG_SWITCH_KEY, state, params=self._params, bump_version=True)
    restart_needed_callback()

  def _refresh(self):
    ui_state.update_params()
    CP = ui_state.CP
    is_subaru_alpha_avail = bool(CP is not None and CP.brand == "subaru" and CP.alphaLongitudinalAvailable and not ui_state.is_release)
    is_ascent_alpha = bool(CP is not None and CP.carFingerprint == "SUBARU_ASCENT" and ui_state.has_longitudinal_control)
    can_scc = bool(ui_state.has_longitudinal_control or ui_state.has_icbm)

    self._subaru_long_mode.set_visible(is_subaru_alpha_avail)
    self._subaru_long_mode.action_item.set_enabled(ui_state.is_offroad())
    self._subaru_long_mode.action_item.set_selected_button(1 if self._params.get_bool("AlphaLongitudinalEnabled") else 0)

    self._eyesight_brake_guard.set_visible(is_ascent_alpha)
    self._eyesight_brake_guard.action_item.set_state(bool(get_subpilot_pref(SUBARU_EYESIGHT_BRAKE_GUARD_KEY, False, params=self._params, force=True)))
    self._live_long_switch.set_visible(is_ascent_alpha)
    self._live_long_switch.action_item.set_state(bool(get_subpilot_pref(SUBARU_LIVE_LONG_SWITCH_KEY, False, params=self._params, force=True)))

    self._scc_map.set_visible(can_scc)
    self._scc_map.action_item.set_state(self._params.get_bool("SmartCruiseControlMap"))
    self._scc_vision.set_visible(can_scc)
    self._scc_vision.action_item.set_state(self._params.get_bool("SmartCruiseControlVision"))

    self._speed_limit_mode.action_item.set_enabled_buttons({0, 1, 2, 3} if can_scc else {0, 1, 2})
    self._speed_limit_mode.action_item.set_selected_button(int(self._params.get("SpeedLimitMode", return_default=True) or 0))

    self._speed_limit_sign.action_item.set_state(bool(get_subpilot_pref(SHOW_SPEED_LIMIT_SIGN_KEY, True, params=self._params, force=True)))
    self._camera_speed_signs.action_item.set_state(bool(get_subpilot_pref(CAMERA_SPEED_LIMIT_DETECTOR_KEY, False, params=self._params, force=True)))
    self._strict_speed_zones.action_item.set_state(bool(get_subpilot_pref(STRICT_SPEED_ZONES_KEY, True, params=self._params, force=True)))
    self._aa_telemetry.action_item.set_state(bool(get_subpilot_pref(ANDROID_AUTO_TELEMETRY_KEY, False, params=self._params, force=True)))
    self._onroad_hotspot.action_item.set_state(bool(get_subpilot_pref(ONROAD_TELEMETRY_HOTSPOT_KEY, True, params=self._params, force=True)))
    self._phone_nav_assist.action_item.set_state(bool(get_subpilot_pref(PHONE_NAV_ASSIST_KEY, True, params=self._params, force=True)))

  def _update_state(self):
    super()._update_state()
    self._subaru_long_mode.action_item.set_enabled(ui_state.is_offroad())

  def _render(self, rect):
    self._scroller.render(rect)

  def show_event(self):
    self._scroller.show_event()
    self._refresh()
