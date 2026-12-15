from openpilot.cereal import log

from openpilot.system.ui.widgets.scroller import NavScroller
from openpilot.selfdrive.ui.mici.widgets.button import BigToggle, BigParamControl, BigMultiParamToggle
from openpilot.system.ui.lib.application import gui_app
from openpilot.selfdrive.ui.layouts.settings.common import restart_needed_callback
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.mici.layouts.settings.initial_cruise_speed import InitialCruiseSpeedButton
from openpilot.sunnypilot.system.user_defaults import (
  SHOW_SPEED_LIMIT_SIGN_KEY,
  SUBARU_HYBRID_STOP_SIGN_KEY,
  get_subpilot_pref,
  set_subpilot_pref,
)

PERSONALITY_TO_INT = log.LongitudinalPersonality.schema.enumerants


class SpeedLimitModeToggle(BigMultiParamToggle):
  def __init__(self):
    super().__init__(
      "speed limit",
      "SpeedLimitMode",
      ["off", "info", "warning"],
      description="Speed Limit Assist mode (synced with sunnylink).\n" +
                  "Warning highlights the speed limit sign red when speeding.",
    )

  def _load_value(self):
    val = self._params.get(self._param, return_default=True)
    idx = max(0, min(int(val or 0), len(self._options) - 1))
    self.set_value(self._options[idx])

  def _handle_mouse_release(self, mouse_pos):
    super()._handle_mouse_release(mouse_pos)
    ui_state.update_params()


class DrivingLayoutMici(NavScroller):
  def __init__(self):
    super().__init__()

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
    self._hybrid_stop_sign_toggle = BigToggle(
      "hybrid stop-sign icbm",
      initial_state=bool(get_subpilot_pref(SUBARU_HYBRID_STOP_SIGN_KEY, False, params=ui_state.params, force=True)),
      toggle_callback=self._on_hybrid_stop_sign_toggle,
      description="Keep stock EyeSight ACC + ICBM + AEB for normal driving, and temporarily override braking/throttle " +
                  "only at residential stop signs and red lights (mutually exclusive with Alpha Longitudinal).",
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
      self._personality_toggle,
      self._initial_cruise_speed,
      self._speed_limit_toggle,
      self._speed_limit_sign_toggle,
      self._hybrid_stop_sign_toggle,
      always_on_dm_toggle,
      ldw_toggle,
      enable_openpilot,
    ])

    # Toggle lists
    self._refresh_toggles = (
      ("IsLdwEnabled", ldw_toggle),
      ("AlwaysOnDM", always_on_dm_toggle),
      ("OpenpilotEnabledToggle", enable_openpilot),
    )

    enable_openpilot.set_enabled(lambda: not ui_state.engaged)
    self._hybrid_stop_sign_toggle.set_enabled(lambda: not ui_state.engaged)
    always_on_dm_toggle.set_enabled(not ui_state.params.get_bool("AlwaysOnDMLock"))

    if ui_state.params.get_bool("ShowDebugInfo"):
      gui_app.set_show_touches(True)
      gui_app.set_show_fps(True)

    ui_state.add_engaged_transition_callback(self._update_toggles)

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

  def _on_hybrid_stop_sign_toggle(self, state: bool):
    set_subpilot_pref(SUBARU_HYBRID_STOP_SIGN_KEY, state, params=ui_state.params, bump_version=True)
    if state:
      ui_state.params.put_bool("IntelligentCruiseButtonManagement", True, block=True)
    restart_needed_callback()

  def _update_toggles(self):
    ui_state.update_params()
    self._initial_cruise_speed.refresh()
    self._speed_limit_toggle._load_value()
    self._speed_limit_sign_toggle.set_checked(bool(get_subpilot_pref(SHOW_SPEED_LIMIT_SIGN_KEY, True, params=ui_state.params, force=True)))
    self._hybrid_stop_sign_toggle.set_checked(bool(get_subpilot_pref(SUBARU_HYBRID_STOP_SIGN_KEY, False, params=ui_state.params, force=True)))

    if ui_state.CP is not None:
      self._personality_toggle.set_visible(ui_state.has_longitudinal_control)
      self._hybrid_stop_sign_toggle.set_visible(ui_state.CP.brand == "subaru" and not ui_state.has_longitudinal_control)
    else:
      self._hybrid_stop_sign_toggle.set_visible(False)

    # Refresh toggles from params to mirror external changes
    for key, item in self._refresh_toggles:
      item.set_checked(ui_state.params.get_bool(key))
