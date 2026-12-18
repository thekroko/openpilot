from openpilot.cereal import log

from openpilot.system.ui.widgets.scroller import NavScroller
from openpilot.selfdrive.ui.mici.widgets.button import BigToggle, BigParamControl, BigMultiToggle, BigMultiParamToggle
from openpilot.system.ui.lib.application import gui_app
from openpilot.selfdrive.ui.layouts.settings.common import restart_needed_callback
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.mici.layouts.settings.initial_cruise_speed import InitialCruiseSpeedButton
from openpilot.sunnypilot.system.user_defaults import (
  SHOW_SPEED_LIMIT_SIGN_KEY,
  SUBARU_EYESIGHT_BRAKE_GUARD_KEY,
  SUBARU_HYBRID_STOP_SIGN_KEY,
  SUBARU_LIVE_LONG_SWITCH_KEY,
  get_subpilot_pref,
  set_subpilot_pref,
)

PERSONALITY_TO_INT = log.LongitudinalPersonality.schema.enumerants
SUBARU_LONG_MODES = ["None (ACC)", "ICBM", "ICBM+S", "Alpha"]
_LONG_DEPENDENT_PARAMS = ("CustomAccIncrementsEnabled", "SmartCruiseControlVision", "SmartCruiseControlMap")


def _ensure_icbm_scc_defaults(params) -> None:
  if not params.get_bool("SmartCruiseControlVision") and not params.get_bool("SmartCruiseControlMap"):
    params.put_bool("SmartCruiseControlVision", True, block=True)
    params.put_bool("SmartCruiseControlMap", True, block=True)


class SubaruLongModeToggle(BigMultiToggle):
  def __init__(self, on_change=None):
    self._on_change = on_change
    self._stashed_long_prefs: dict[str, bool] | None = None
    super().__init__(
      "long mode",
      list(SUBARU_LONG_MODES),
      select_callback=self._apply_mode,
      description="Cycle Subaru longitudinal mode (offroad only):\n" +
                  "None (ACC): Stock EyeSight ACC only.\n" +
                  "ICBM: Stock EyeSight ACC + cruise button control (SCC-V/M, SLA).\n" +
                  "ICBM+S: Stock EyeSight + ICBM + stop-sign/red-light override.\n" +
                  "Alpha: Full openpilot longitudinal + factory EyeSight AEB.",
    )
    self.refresh()

  def clear_stash(self):
    self._stashed_long_prefs = None

  def _available_options(self) -> list[str]:
    CP = ui_state.CP
    if CP is None or CP.brand != "subaru":
      return []
    is_ascent = CP.carFingerprint == "SUBARU_ASCENT"
    icbm_avail = is_ascent or (ui_state.CP_SP is not None and ui_state.CP_SP.intelligentCruiseButtonManagementAvailable)
    alpha_avail = CP.alphaLongitudinalAvailable and not ui_state.is_release

    opts = ["None (ACC)"]
    if icbm_avail:
      opts.append("ICBM")
      if is_ascent:
        opts.append("ICBM+S")
    if alpha_avail:
      opts.append("Alpha")
    return opts

  def _read_mode(self) -> str:
    params = ui_state.params
    if "Alpha" in self._options and params.get_bool("AlphaLongitudinalEnabled"):
      return "Alpha"
    if "ICBM" in self._options and params.get_bool("IntelligentCruiseButtonManagement"):
      if "ICBM+S" in self._options and bool(get_subpilot_pref(SUBARU_HYBRID_STOP_SIGN_KEY, False, params=params, force=True)):
        return "ICBM+S"
      return "ICBM"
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
    params = ui_state.params

    if mode == "None (ACC)":
      # Preserve SCC-V/M & custom ACC prefs if the user is just tapping past None (ACC) to ICBM/ICBM+S
      if self._stashed_long_prefs is None:
        cur = {k: params.get_bool(k) for k in _LONG_DEPENDENT_PARAMS}
        if any(cur.values()):
          self._stashed_long_prefs = cur
      params.put_bool("AlphaLongitudinalEnabled", False, block=True)
      params.put_bool("IntelligentCruiseButtonManagement", False, block=True)
      set_subpilot_pref(SUBARU_HYBRID_STOP_SIGN_KEY, False, params=params, bump_version=True)
    elif mode == "ICBM":
      params.put_bool("AlphaLongitudinalEnabled", False, block=True)
      params.put_bool("IntelligentCruiseButtonManagement", True, block=True)
      set_subpilot_pref(SUBARU_HYBRID_STOP_SIGN_KEY, False, params=params, bump_version=True)
    elif mode == "ICBM+S":
      params.put_bool("AlphaLongitudinalEnabled", False, block=True)
      params.put_bool("IntelligentCruiseButtonManagement", True, block=True)
      set_subpilot_pref(SUBARU_HYBRID_STOP_SIGN_KEY, True, params=params, bump_version=True)
    elif mode == "Alpha":
      set_subpilot_pref(SUBARU_HYBRID_STOP_SIGN_KEY, False, params=params, bump_version=True)
      params.put_bool("IntelligentCruiseButtonManagement", False, block=True)
      params.put_bool("AlphaLongitudinalEnabled", True, block=True)

    if mode != "None (ACC)" and self._stashed_long_prefs:
      for k, v in self._stashed_long_prefs.items():
        if v:
          params.put_bool(k, True, block=True)
      self._stashed_long_prefs = None

    if mode in ("ICBM", "ICBM+S"):
      _ensure_icbm_scc_defaults(params)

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
      description="In Alpha Longitudinal (offroad toggle), show an on-road HUD pill to cycle live through Stock ACC (green), " +
                  "ICBM (yellow), and Alpha (orange). Mode changes apply once ACC is disengaged.",
    )
    self._scc_vision_toggle = BigParamControl(
      "scc vision",
      "SmartCruiseControlVision",
      description="Slow down for curves ahead using the vision model's predicted path (used by ICBM and Alpha).",
    )
    self._scc_map_toggle = BigParamControl(
      "scc map",
      "SmartCruiseControlMap",
      description="Slow down for curves ahead using offline map curvature data (used by ICBM and Alpha).",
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
    self._subaru_long_mode_toggle.clear_stash()
    self._update_toggles()

  def _on_speed_limit_sign_toggle(self, state: bool):
    set_subpilot_pref(SHOW_SPEED_LIMIT_SIGN_KEY, state, params=ui_state.params, bump_version=True)

  def _on_eyesight_brake_guard_toggle(self, state: bool):
    set_subpilot_pref(SUBARU_EYESIGHT_BRAKE_GUARD_KEY, state, params=ui_state.params, bump_version=True)
    restart_needed_callback()

  def _on_live_long_switch_toggle(self, state: bool):
    set_subpilot_pref(SUBARU_LIVE_LONG_SWITCH_KEY, state, params=ui_state.params, bump_version=True)
    if state:
      _ensure_icbm_scc_defaults(ui_state.params)
      self._update_toggles()
    restart_needed_callback()

  def _update_toggles(self):
    ui_state.update_params()
    self._subaru_long_mode_toggle.refresh()
    self._eyesight_brake_guard_toggle.set_checked(bool(get_subpilot_pref(SUBARU_EYESIGHT_BRAKE_GUARD_KEY, False, params=ui_state.params, force=True)))
    self._live_long_switch_toggle.set_checked(bool(get_subpilot_pref(SUBARU_LIVE_LONG_SWITCH_KEY, False, params=ui_state.params, force=True)))
    self._initial_cruise_speed.refresh()
    self._speed_limit_toggle._load_value()
    self._speed_limit_sign_toggle.set_checked(bool(get_subpilot_pref(SHOW_SPEED_LIMIT_SIGN_KEY, True, params=ui_state.params, force=True)))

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
