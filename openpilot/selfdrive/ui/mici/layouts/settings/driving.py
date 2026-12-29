from openpilot.cereal import log

from openpilot.system.ui.widgets.scroller import NavScroller
from openpilot.selfdrive.ui.mici.widgets.button import BigToggle, BigParamControl, BigMultiToggle, BigMultiParamToggle
from openpilot.system.ui.lib.application import gui_app
from openpilot.selfdrive.ui.layouts.settings.common import restart_needed_callback
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.mici.layouts.settings.initial_cruise_speed import InitialCruiseSpeedButton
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

PERSONALITY_TO_INT = log.LongitudinalPersonality.schema.enumerants
SUBARU_LONG_MODES = ["None (ACC)", "Alpha"]


class SubaruLongModeToggle(BigMultiToggle):
  def __init__(self, on_change=None):
    self._on_change = on_change
    super().__init__(
      "long mode",
      list(SUBARU_LONG_MODES),
      select_callback=self._apply_mode,
      description="Toggle Subaru longitudinal mode (offroad only):\n" +
                  "None (ACC): Stock EyeSight ACC only.\n" +
                  "Alpha: Full openpilot longitudinal + factory EyeSight AEB.",
    )
    self.refresh()

  def _available_options(self) -> list[str]:
    CP = ui_state.CP
    if CP is None or CP.brand != "subaru":
      return []
    alpha_avail = CP.alphaLongitudinalAvailable and not ui_state.is_release
    return ["None (ACC)", "Alpha"] if alpha_avail else ["None (ACC)"]

  def _read_mode(self) -> str:
    params = ui_state.params
    if "Alpha" in self._options and params.get_bool("AlphaLongitudinalEnabled"):
      return "Alpha"
    return "None (ACC)"

  def refresh(self):
    opts = self._available_options()
    if len(opts) > 1:
      self._options = opts
      self.set_visible(True)
      self.set_value(self._read_mode())
    else:
      self.set_visible(False)

  def _apply_mode(self, mode: str):
    ui_state.params.put_bool("AlphaLongitudinalEnabled", mode == "Alpha", block=True)
    restart_needed_callback()
    if self._on_change is not None:
      self._on_change()


class SpeedLimitModeToggle(BigMultiParamToggle):
  def __init__(self):
    super().__init__(
      "speed limit",
      "SpeedLimitMode",
      ["off", "info", "warning"],
      description="Speed Limit Assist mode (synced with sunnylink).\n" +
                  "Warning highlights the speed limit sign red when speeding; Assist adjusts set speed automatically.",
    )

  def _load_value(self):
    can_assist = bool(ui_state.has_longitudinal_control or ui_state.has_icbm)
    self._options = ["off", "info", "warning", "assist"] if can_assist else ["off", "info", "warning"]
    val = self._params.get(self._param, return_default=True)
    idx = max(0, min(int(val or 0), len(self._options) - 1))
    self.set_value(self._options[idx])

  def _handle_mouse_release(self, mouse_pos):
    super()._handle_mouse_release(mouse_pos)
    ui_state.update_params()


class DrivingLayoutMici(NavScroller):
  def __init__(self):
    super().__init__()

    self._subaru_long_mode_toggle = SubaruLongModeToggle(on_change=self._update_toggles)
    self._eyesight_brake_guard_toggle = BigToggle(
      "eyesight brake guard",
      initial_state=bool(get_subpilot_pref(SUBARU_EYESIGHT_BRAKE_GUARD_KEY, False, params=ui_state.params, force=True)),
      toggle_callback=self._on_eyesight_brake_guard_toggle,
      description="In Alpha Longitudinal (offroad toggle), honor drastic Subaru EyeSight ACC braking when EyeSight tracks a lead car " +
                  "(~2.1 m/s² or harder, ramped). Factory EyeSight AEB always remains active.",
    )
    self._live_long_switch_toggle = BigToggle(
      "live long switch",
      initial_state=bool(get_subpilot_pref(SUBARU_LIVE_LONG_SWITCH_KEY, False, params=ui_state.params, force=True)),
      toggle_callback=self._on_live_long_switch_toggle,
      description="In Alpha Longitudinal (offroad toggle), show an on-road HUD pill to switch live between Stock ACC (green) " +
                  "and Alpha (orange). Mode changes apply once ACC is disengaged.",
    )
    self._scc_vision_toggle = BigParamControl(
      "scc vision",
      "SmartCruiseControlVision",
      description="Slow down for curves ahead using the vision model's predicted path (used by Alpha Long).",
    )
    self._scc_map_toggle = BigParamControl(
      "scc map",
      "SmartCruiseControlMap",
      description="Slow down for curves ahead using offline map curvature data (used by Alpha Long).",
    )
    self._personality_toggle = BigMultiParamToggle("driving personality", "LongitudinalPersonality", ["aggressive", "standard", "relaxed"],
                                                   description="Standard is recommended.\n" +
                                                               "Aggressive follows closer, with firmer gas and braking.\n" +
                                                               "Relaxed follows at the same distance as Standard, with gentler acceleration.\n" +
                                                               "Use the steering wheel distance button on supported cars.")
    self._speed_limit_toggle = SpeedLimitModeToggle()
    self._speed_limit_sign_toggle = BigToggle(
      "speed limit sign",
      initial_state=bool(get_subpilot_pref(SHOW_SPEED_LIMIT_SIGN_KEY, True, params=ui_state.params, force=True)),
      toggle_callback=self._on_speed_limit_sign_toggle,
      description="Show or hide the map speed limit sign on the driving screen.\n" +
                  "Independent of Speed Limit Assist Mode (synced with sunnylink Visuals).",
    )
    self._camera_speed_sign_toggle = BigToggle(
      "camera speed signs",
      initial_state=bool(get_subpilot_pref(CAMERA_SPEED_LIMIT_DETECTOR_KEY, False, params=ui_state.params, force=True)),
      toggle_callback=self._on_camera_speed_sign_toggle,
      description="Detect US speed limit signs from the narrow forward camera when missing from map data.\n" +
                  "Camera-detected signs display a yellow border and log missing map limits for OSM.",
    )
    self._strict_speed_zones_toggle = BigToggle(
      "strict speed zones",
      initial_state=bool(get_subpilot_pref(STRICT_SPEED_ZONES_KEY, True, params=ui_state.params, force=True)),
      toggle_callback=self._on_strict_speed_zones_toggle,
      description="Temporarily cap cruise speed inside locally configured strict-enforcement geofence zones " +
                  "(/data/strict_speed_zones.json) when matching speed limits are active, with a red sign border.",
    )
    self._aa_telemetry_toggle = BigToggle(
      "android auto telemetry",
      initial_state=bool(get_subpilot_pref(ANDROID_AUTO_TELEMETRY_KEY, False, params=ui_state.params, force=True)),
      toggle_callback=self._on_aa_telemetry_toggle,
      description="Stream live 10 Hz CAN and openpilot telemetry over local Wi-Fi (:8765 / UDP :8766) " +
                  "for the subpilot AA companion app.",
    )
    self._onroad_hotspot_toggle = BigToggle(
      "auto onroad hotspot",
      initial_state=bool(get_subpilot_pref(ONROAD_TELEMETRY_HOTSPOT_KEY, True, params=ui_state.params, force=True)),
      toggle_callback=self._on_onroad_hotspot_toggle,
      description="Automatically start the Comma 4 Wi-Fi Hotspot (192.168.43.1, no internet) while driving " +
                  "so your phone auto-connects for subpilot AA, and switch back to home Wi-Fi when parked.",
    )
    self._phone_nav_assist_toggle = BigToggle(
      "phone nav assist",
      initial_state=bool(get_subpilot_pref(PHONE_NAV_ASSIST_KEY, True, params=ui_state.params, force=True)),
      toggle_callback=self._on_phone_nav_assist_toggle,
      description="Use live Google Maps directions from subpilot AA for gentle pre-turn slowdown in Alpha Long " +
                  "and keepLeft/keepRight highway fork bias (>= 25 mph).",
    )
    self._initial_cruise_speed = InitialCruiseSpeedButton()
    self._initial_cruise_speed.set_visible(lambda: ui_state.CP is not None and ui_state.has_longitudinal_control and not ui_state.CP.pcmCruise)
    ldw_toggle = BigParamControl("lane departure warnings", "IsLdwEnabled",
                                 description="Warn when you drift across a detected lane line.\n" +
                                             "Only above 31 mph (50 km/h), with no turn signal.")
    always_on_dm_toggle = BigParamControl("always-on driver monitor", "AlwaysOnDM", description="Monitor the driver even when sunnypilot is not engaged.")
    enable_openpilot = BigParamControl("enable sunnypilot", "OpenpilotEnabledToggle", toggle_callback=restart_needed_callback,
                                       description="Enable to use sunnypilot driver assistance.\n" +
                                                   "Disable to use your car's stock driver assistance.")


    self._scroller.add_widgets([
      self._subaru_long_mode_toggle,
      self._eyesight_brake_guard_toggle,
      self._live_long_switch_toggle,
      self._scc_vision_toggle,
      self._scc_map_toggle,
      self._personality_toggle,
      self._initial_cruise_speed,
      self._speed_limit_toggle,
      self._speed_limit_sign_toggle,
      self._camera_speed_sign_toggle,
      self._strict_speed_zones_toggle,
      self._aa_telemetry_toggle,
      self._onroad_hotspot_toggle,
      self._phone_nav_assist_toggle,
      always_on_dm_toggle,
      ldw_toggle,
      enable_openpilot,
    ])

    # Toggle lists
    self._refresh_toggles = (
      ("SmartCruiseControlVision", self._scc_vision_toggle),
      ("SmartCruiseControlMap", self._scc_map_toggle),
      ("IsLdwEnabled", ldw_toggle),
      ("AlwaysOnDM", always_on_dm_toggle),
      ("OpenpilotEnabledToggle", enable_openpilot),
    )

    self._subaru_long_mode_toggle.set_enabled(lambda: ui_state.is_offroad())
    self._eyesight_brake_guard_toggle.set_enabled(lambda: ui_state.is_offroad())
    self._live_long_switch_toggle.set_enabled(lambda: ui_state.is_offroad())
    enable_openpilot.set_enabled(lambda: not ui_state.engaged)
    always_on_dm_toggle.set_enabled(not ui_state.params.get_bool("AlwaysOnDMLock"))

    if ui_state.params.get_bool("ShowDebugInfo"):
      gui_app.set_show_touches(True)
      gui_app.set_show_fps(True)

    ui_state.add_engaged_transition_callback(self._update_toggles)
    ui_state.add_offroad_transition_callback(self._update_toggles)

  def _update_state(self):
    super()._update_state()

    if ui_state.sm.updated["selfdriveState"]:
      personality = PERSONALITY_TO_INT[ui_state.sm["selfdriveState"].personality]
      if personality != ui_state.personality and ui_state.started:
        self._personality_toggle.set_value(self._personality_toggle._options[personality])
      ui_state.personality = personality

  def show_event(self):
    super().show_event()
    self._update_toggles()

  def _on_speed_limit_sign_toggle(self, state: bool):
    set_subpilot_pref(SHOW_SPEED_LIMIT_SIGN_KEY, state, params=ui_state.params, bump_version=True)

  def _on_camera_speed_sign_toggle(self, state: bool):
    set_subpilot_pref(CAMERA_SPEED_LIMIT_DETECTOR_KEY, state, params=ui_state.params, bump_version=True)

  def _on_strict_speed_zones_toggle(self, state: bool):
    set_subpilot_pref(STRICT_SPEED_ZONES_KEY, state, params=ui_state.params, bump_version=True)

  def _on_aa_telemetry_toggle(self, state: bool):
    set_subpilot_pref(ANDROID_AUTO_TELEMETRY_KEY, state, params=ui_state.params, bump_version=True)

  def _on_onroad_hotspot_toggle(self, state: bool):
    set_subpilot_pref(ONROAD_TELEMETRY_HOTSPOT_KEY, state, params=ui_state.params, bump_version=True)

  def _on_phone_nav_assist_toggle(self, state: bool):
    set_subpilot_pref(PHONE_NAV_ASSIST_KEY, state, params=ui_state.params, bump_version=True)

  def _on_eyesight_brake_guard_toggle(self, state: bool):
    set_subpilot_pref(SUBARU_EYESIGHT_BRAKE_GUARD_KEY, state, params=ui_state.params, bump_version=True)
    restart_needed_callback()

  def _on_live_long_switch_toggle(self, state: bool):
    set_subpilot_pref(SUBARU_LIVE_LONG_SWITCH_KEY, state, params=ui_state.params, bump_version=True)
    restart_needed_callback()

  def _update_toggles(self):
    ui_state.update_params()
    self._subaru_long_mode_toggle.refresh()
    self._eyesight_brake_guard_toggle.set_checked(bool(get_subpilot_pref(SUBARU_EYESIGHT_BRAKE_GUARD_KEY, False, params=ui_state.params, force=True)))
    self._live_long_switch_toggle.set_checked(bool(get_subpilot_pref(SUBARU_LIVE_LONG_SWITCH_KEY, False, params=ui_state.params, force=True)))
    self._initial_cruise_speed.refresh()
    self._speed_limit_toggle._load_value()
    self._speed_limit_sign_toggle.set_checked(bool(get_subpilot_pref(SHOW_SPEED_LIMIT_SIGN_KEY, True, params=ui_state.params, force=True)))
    self._camera_speed_sign_toggle.set_checked(bool(get_subpilot_pref(CAMERA_SPEED_LIMIT_DETECTOR_KEY, False, params=ui_state.params, force=True)))
    self._strict_speed_zones_toggle.set_checked(bool(get_subpilot_pref(STRICT_SPEED_ZONES_KEY, True, params=ui_state.params, force=True)))
    self._aa_telemetry_toggle.set_checked(bool(get_subpilot_pref(ANDROID_AUTO_TELEMETRY_KEY, False, params=ui_state.params, force=True)))
    self._onroad_hotspot_toggle.set_checked(bool(get_subpilot_pref(ONROAD_TELEMETRY_HOTSPOT_KEY, True, params=ui_state.params, force=True)))
    self._phone_nav_assist_toggle.set_checked(bool(get_subpilot_pref(PHONE_NAV_ASSIST_KEY, True, params=ui_state.params, force=True)))

    can_scc = bool(ui_state.has_longitudinal_control or ui_state.has_icbm)
    self._scc_vision_toggle.set_visible(can_scc)
    self._scc_map_toggle.set_visible(can_scc)

    if ui_state.CP is not None:
      is_ascent_alpha = ui_state.CP.carFingerprint == "SUBARU_ASCENT" and ui_state.has_longitudinal_control
      self._personality_toggle.set_visible(ui_state.has_longitudinal_control)
      self._eyesight_brake_guard_toggle.set_visible(is_ascent_alpha)
      self._live_long_switch_toggle.set_visible(is_ascent_alpha)
    else:
      self._eyesight_brake_guard_toggle.set_visible(False)
      self._live_long_switch_toggle.set_visible(False)

    # Refresh toggles from params to mirror external changes
    for key, item in self._refresh_toggles:
      item.set_checked(ui_state.params.get_bool(key))
