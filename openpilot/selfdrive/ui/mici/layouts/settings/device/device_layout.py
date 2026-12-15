import math
import os
import raylib_nb as rl
from collections.abc import Callable
from typing import Union

from openpilot.cereal import log, messaging
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.common.time_helpers import system_time_valid
from openpilot.selfdrive.ui.mici.layouts.settings.device.prime import PrimeScroller
from openpilot.system.ui.widgets.scroller import NavRawScrollPanel, NavScroller
from openpilot.selfdrive.ui.mici.widgets.info import InfoLayoutMici
from openpilot.selfdrive.ui.mici.widgets.button import BigButton, BigCircleButton, BigToggle, BigParamControl
from openpilot.selfdrive.ui.mici.widgets.dialog import BigDialog, BigConfirmationDialog
from openpilot.selfdrive.ui.mici.onroad.cabin_camera_dialog import CabinCameraDialog
from openpilot.selfdrive.ui.mici.layouts.onboarding import TrainingGuide, TermsPage
from openpilot.selfdrive.ui.layouts.settings.common import restart_needed_callback
from openpilot.system.ui.lib.application import gui_app, MousePos
from openpilot.system.ui.lib.multilang import tr
from openpilot.selfdrive.ui.ui_state import device, ui_state
from openpilot.system.ui.widgets.html_render import HtmlRenderer
from openpilot.system.athena.registration import UNREGISTERED_DONGLE_ID
from openpilot.sunnypilot.system.user_defaults import apply_user_defaults


class ReviewTermsPage(TermsPage, NavScroller):
  """TermsPage with NavWidget swipe-to-dismiss for reviewing in device settings."""
  def __init__(self):
    super().__init__(on_accept=self.dismiss, on_decline=self.dismiss)
    self._terms_header.set_visible(False)
    self._must_accept_card.set_visible(False)
    self._accept_button.set_visible(False)
    self._decline_button.set_visible(False)


class ReviewTrainingGuide(TrainingGuide):
  def show_event(self):
    super().show_event()
    device.set_override_interactive_timeout(300)

  def hide_event(self):
    super().hide_event()
    device.set_override_interactive_timeout(None)
    ui_state.params.put_bool("IsDriverViewEnabled", False)


class MiciFccModal(NavRawScrollPanel):
  def __init__(self, file_path: str | None = None, text: str | None = None):
    super().__init__()
    self._content = HtmlRenderer(file_path=file_path, text=text)
    self._fcc_logo = gui_app.texture("icons_mici/settings/device/fcc_logo.png", 76, 64)

  def _render(self, rect: rl.Rectangle):
    content_height = self._content.get_total_height(int(rect.width))
    content_height += self._fcc_logo.height + 20

    scroll_content_rect = rl.Rectangle(rect.x, rect.y, rect.width, content_height)
    scroll_offset = round(self._scroll_panel.update(rect, scroll_content_rect.height))

    fcc_pos = rl.Vector2(rect.x + 20, rect.y + 20 + scroll_offset)

    scroll_content_rect.y += scroll_offset + self._fcc_logo.height + 20
    self._content.render(scroll_content_rect)

    rl.draw_texture_ex(self._fcc_logo, fcc_pos, 0.0, 1.0, rl.WHITE)


def _engaged_confirmation_click(callback: Callable, action_text: str, icon: rl.Texture, exit_on_confirm: bool = True, red: bool = False):
  if not ui_state.engaged:
    def confirm_callback():
      # Check engaged again in case it changed while the dialog was open
      # TODO: if true, we stay on the dialog if not exit_on_confirm until normal onroad timeout
      if not ui_state.engaged:
        callback()

    gui_app.push_widget(BigConfirmationDialog(f"slide to\n{action_text.lower()}", icon, confirm_callback, exit_on_confirm=exit_on_confirm, red=red))
  else:
    gui_app.push_widget(BigDialog("", f"Disengage to {action_text}"))


class EngagedConfirmationCircleButton(BigCircleButton):
  def __init__(self, title: str, icon: rl.Texture, callback: Callable[[], None], exit_on_confirm: bool = True,
               red: bool = False, icon_offset: tuple[int, int] = (0, 0), *, description: str = ""):
    super().__init__(icon, red, icon_offset, description=description, title=title)
    self.set_click_callback(lambda: _engaged_confirmation_click(callback, title, icon, exit_on_confirm=exit_on_confirm, red=red))


class EngagedConfirmationButton(BigButton):
  def __init__(self, text: str, action_text: str, icon: rl.Texture, callback: Callable[[], None],
               exit_on_confirm: bool = True, red: bool = False, *, description: str = "",
               description_icon: Union[rl.Texture, None] = None):
    super().__init__(text, "", icon, description=description, description_icon=description_icon)
    self.set_click_callback(lambda: _engaged_confirmation_click(callback, action_text, icon, exit_on_confirm=exit_on_confirm, red=red))


class DeviceInfoLayoutMici(InfoLayoutMici):
  def __init__(self):
    params = Params()
    super().__init__("device ID", params.get("DongleId") or 'N/A', "serial", params.get("HardwareSerial") or 'N/A', width=380)


def _get_calibration_params():
  if ui_state.started and ui_state.received_since_started("extrinsicsCalibration"):
    return ui_state.sm["extrinsicsCalibration"]
  calib_bytes = ui_state.params.get("CalibrationParams")
  if calib_bytes:
    try:
      return messaging.log_from_bytes(calib_bytes, log.Event).extrinsicsCalibration
    except Exception:
      cloudlog.exception("invalid CalibrationParams")
  return None


def _cal_status_label(status) -> str:
  name = str(status)
  return "calibrating" if name == "recalibrating" else name


class CalibrationInfoPage(NavScroller):
  def __init__(self):
    super().__init__()
    self._status_card = InfoLayoutMici("status", "N/A", "blocks", "N/A", width=360)
    self._angles_card = InfoLayoutMici("yaw", "N/A", "pitch", "N/A", width=400)
    self._extra_card = InfoLayoutMici("roll", "N/A", "limits", "yaw ±4°, pitch -5°/+9°", width=420)
    self._scroller.add_widgets([self._status_card, self._angles_card, self._extra_card])
    self._apply(_get_calibration_params())

  def _apply(self, calib):
    if calib is None or len(calib.rpyCalib) != 3:
      self._status_card.subtext1.set_text("not available")
      self._status_card.subtext2.set_text("N/A")
      self._angles_card.subtext1.set_text("N/A")
      self._angles_card.subtext2.set_text("N/A")
      self._extra_card.subtext1.set_text("N/A")
      return

    roll, pitch, yaw = (math.degrees(v) for v in calib.rpyCalib)
    status = _cal_status_label(calib.calStatus)
    yaw_dir = "left" if yaw >= 0 else "right"
    pitch_dir = "down" if pitch >= 0 else "up"
    self._status_card.subtext1.set_text(f"{status} ({calib.calPerc}%)")
    self._status_card.subtext2.set_text(f"{calib.validBlocks} blocks (cycle {calib.calCycle})")
    self._angles_card.subtext1.set_text(f"{yaw:+.2f}° ({abs(yaw):.1f}° {yaw_dir})")
    self._angles_card.subtext2.set_text(f"{pitch:+.2f}° ({abs(pitch):.1f}° {pitch_dir})")
    self._extra_card.subtext1.set_text(f"{roll:+.2f}°")

  def show_event(self):
    super().show_event()
    self._apply(_get_calibration_params())

  def _update_state(self):
    super()._update_state()
    if ui_state.started and ui_state.sm.updated["extrinsicsCalibration"]:
      self._apply(ui_state.sm["extrinsicsCalibration"])


class CalibrationInfoButton(BigButton):
  def __init__(self):
    super().__init__(
      "calibration",
      "not available",
      gui_app.texture("icons_mici/settings/device/info.png", 64, 64),
      description="Live mount calibration angles (yaw, pitch, roll) and status. Mount within ±4° yaw and -5° up / +9° down pitch. Tap for details.",
    )
    self.set_click_callback(lambda: gui_app.push_widget(CalibrationInfoPage()))
    self.refresh()

  def _apply(self, calib):
    if calib is None or len(calib.rpyCalib) != 3:
      self.set_value("not available")
      return
    _, pitch, yaw = (math.degrees(v) for v in calib.rpyCalib)
    status = _cal_status_label(calib.calStatus)
    yaw_dir = "L" if yaw >= 0 else "R"
    pitch_dir = "D" if pitch >= 0 else "U"
    self.set_value(f"{status} ({calib.calPerc}%)\nY {abs(yaw):.1f}°{yaw_dir}  P {abs(pitch):.1f}°{pitch_dir}")

  def refresh(self):
    self._apply(_get_calibration_params())

  def _update_state(self):
    super()._update_state()
    if ui_state.started and ui_state.sm.updated["extrinsicsCalibration"]:
      self._apply(ui_state.sm["extrinsicsCalibration"])


def _get_live_torque_params():
  if ui_state.started and ui_state.received_since_started("lateralTorqueParameters"):
    return ui_state.sm["lateralTorqueParameters"]
  torque_bytes = ui_state.params.get("LiveTorqueParameters")
  if torque_bytes:
    try:
      return messaging.log_from_bytes(torque_bytes, log.Event).lateralTorqueParameters
    except Exception:
      cloudlog.exception("invalid LiveTorqueParameters")
  return None


class TorqueInfoPage(NavScroller):
  def __init__(self):
    super().__init__()
    self._status_card = InfoLayoutMici("status", "N/A", "samples", "N/A", width=340)
    self._factor_card = InfoLayoutMici("latAccelFactor", "N/A", "friction", "N/A", width=420)
    self._offset_card = InfoLayoutMici("latAccelOffset", "N/A", "useParams", "N/A", width=420)
    self._scroller.add_widgets([self._status_card, self._factor_card, self._offset_card])
    self._apply(_get_live_torque_params())

  def _apply(self, ltp):
    if ltp is None:
      self._status_card.subtext1.set_text("not available")
      self._status_card.subtext2.set_text("N/A")
      self._factor_card.subtext1.set_text("N/A")
      self._factor_card.subtext2.set_text("N/A")
      self._offset_card.subtext1.set_text("N/A")
      self._offset_card.subtext2.set_text("N/A")
      return

    status = "valid" if ltp.valid else "invalid"
    self._status_card.subtext1.set_text(f"{status} ({ltp.calPerc}%)")
    self._status_card.subtext2.set_text(f"{int(ltp.totalBucketPoints)} pts")
    self._factor_card.subtext1.set_text(f"{ltp.latAccelFactorFiltered:.3f} (raw {ltp.latAccelFactorRaw:.3f})")
    self._factor_card.subtext2.set_text(f"{ltp.frictionCoefficientFiltered:.3f} (raw {ltp.frictionCoefficientRaw:.3f})")
    self._offset_card.subtext1.set_text(f"{ltp.latAccelOffsetFiltered:+.3f} (raw {ltp.latAccelOffsetRaw:+.3f})")
    self._offset_card.subtext2.set_text("yes" if ltp.useParams else "no")

  def show_event(self):
    super().show_event()
    self._apply(_get_live_torque_params())

  def _update_state(self):
    super()._update_state()
    if ui_state.started and ui_state.sm.updated["lateralTorqueParameters"]:
      self._apply(ui_state.sm["lateralTorqueParameters"])


class TorqueInfoButton(BigButton):
  def __init__(self):
    super().__init__(
      "torque",
      "not available",
      gui_app.texture("icons_mici/settings/device/info.png", 64, 64),
      description="Live learned torque parameters (latAccelFactor, friction, offset) and whether live tuning is valid. Tap for full raw and filtered values.",
    )
    self.set_click_callback(lambda: gui_app.push_widget(TorqueInfoPage()))
    self.refresh()

  def _apply(self, ltp):
    if ltp is None:
      self.set_value("not available")
      return
    status = "valid" if ltp.valid else "invalid"
    self.set_value(f"{status} ({ltp.calPerc}%)\nLAF {ltp.latAccelFactorFiltered:.2f}, F {ltp.frictionCoefficientFiltered:.2f}")

  def refresh(self):
    self._apply(_get_live_torque_params())

  def _update_state(self):
    super()._update_state()
    if ui_state.started and ui_state.sm.updated["lateralTorqueParameters"]:
      self._apply(ui_state.sm["lateralTorqueParameters"])


class PairBigButton(BigButton):
  def __init__(self):
    self._commacare_badge = gui_app.texture("icons_mici/settings/device/commacare.png", 27, 32)
    self._show_commacare = False
    self._comma_icon = gui_app.texture("icons_mici/settings/comma_icon.png", 33, 60)
    self._provider_icons = {provider: gui_app.texture(f"icons_mici/settings/device/paired_{provider}.png", 64, 64)
                           for provider in ("github", "google", "apple")}
    super().__init__("pair to connect", "connect.comma.ai", self._comma_icon)

  def _update_state(self):
    super()._update_state()

    self._show_commacare = (ui_state.prime_state.is_paired() and ui_state.prime_state.is_prime()
                            and ui_state.prime_state.has_commacare())
    if ui_state.prime_state.is_paired():
      self.set_icon(self._provider_icons.get(ui_state.prime_state.get_pairing_provider(), self._comma_icon))
      self.set_text("paired")
      if ui_state.prime_state.is_prime():
        self.set_value("prime" if ui_state.prime_state.is_full_prime() else "prime lite")
      else:
        self.set_value("claim prime trial" if ui_state.prime_state.can_claim_prime_trial() else "upgrade to prime")
    else:
      self.set_icon(self._comma_icon)
      self.set_text("pair to connect")
      self.set_value("connect.comma.ai")

  def _draw_subtitle(self, rect: rl.Rectangle):
    if self._show_commacare:
      y = rect.y + rect.height - self._commacare_badge.height
      rl.draw_texture_v(self._commacare_badge, rl.Vector2(rect.x, y), rl.WHITE)
      offset = self._commacare_badge.width + 14
      rect = rl.Rectangle(rect.x + offset, rect.y, rect.width - offset, rect.height)
    super()._draw_subtitle(rect)

  def _handle_mouse_release(self, mouse_pos: MousePos):
    super()._handle_mouse_release(mouse_pos)

    dlg: BigDialog | PrimeScroller
    if not system_time_valid():
      dlg = BigDialog("", tr("Please connect to Wi-Fi to complete initial pairing."))
    elif UNREGISTERED_DONGLE_ID == (ui_state.params.get("DongleId") or UNREGISTERED_DONGLE_ID):
      dlg = BigDialog("", tr("Device must be registered with the comma.ai backend to pair."))
    else:
      dlg = PrimeScroller()
    gui_app.push_widget(dlg)


class DeviceLayoutMici(NavScroller):
  def __init__(self):
    super().__init__()

    self._fcc_dialog: MiciFccModal | None = None
    self._pairing_button = PairBigButton()
    self._calib_info_btn = CalibrationInfoButton()
    self._torque_info_btn = TorqueInfoButton()
    self._pending_pairing_grow_animation = False

    def power_off_callback():
      ui_state.params.put_bool("DoShutdown", True, block=True)

    def reboot_callback():
      ui_state.params.put_bool("DoReboot", True, block=True)

    def reset_calibration_callback():
      params = ui_state.params
      if ui_state.started:
        # Restart only calibrationd/locationd/torqued/paramsd/lagd in manager.py so card/pandad
        # keep transmitting CAN (avoids Subaru EPS ~270 ms ES_LKAS timeout during an onroad cycle).
        with open("/var/tmp/reset_calibration_requested", "wb"):
          pass
      else:
        params.remove("CalibrationParams")
        params.remove("LiveTorqueParameters")
        params.remove("LiveParametersV2")
        params.remove("LiveDelay")
        self._calib_info_btn.refresh()
        self._torque_info_btn.refresh()

    def restore_defaults_callback():
      applied = apply_user_defaults(ui_state.params, overwrite=True)
      ui_state.update_params()
      self._update_toggles()
      gui_app.push_widget(BigDialog("defaults restored", f"Restored {applied} saved settings."))

    restore_defaults_btn = EngagedConfirmationButton("restore\ndefaults", "restore", gui_app.texture("icons_mici/settings/device/update.png", 64, 64),
                                                     restore_defaults_callback,
                                                     description="Restore your saved Subaru Ascent default settings. Does not affect calibration, learned torque, or account keys.")
    restore_defaults_btn.set_enabled(lambda: ui_state.is_offroad())

    reset_calibration_btn = EngagedConfirmationButton("reset calibration", "reset", gui_app.texture("icons_mici/settings/device/lkas.png", 122, 64),
                                                      reset_calibration_callback,
                                                      description="Mount the device within 4° left or right and 5° up or 9° down. openpilot calibrates " +
                                                                  "continuously; resetting is rarely needed. Resetting clears learned calibration.")

    reboot_btn = EngagedConfirmationCircleButton("reboot", gui_app.texture("icons_mici/settings/device/reboot.png", 64, 70),
                                                 reboot_callback, exit_on_confirm=False)

    self._power_off_btn = EngagedConfirmationCircleButton("power off", gui_app.texture("icons_mici/settings/device/power.png", 64, 66),
                                                          power_off_callback, exit_on_confirm=False, red=True)
    self._power_off_btn.set_visible(lambda: not ui_state.ignition)

    self._metric_toggle = BigToggle("use metric units", initial_state=ui_state.params.get_bool("IsMetric"), toggle_callback=self._on_metric_toggle)
    record_front = BigParamControl("record & upload cabin camera", "RecordFront",
                                   description_icon=gui_app.texture("icons_mici/settings/device/cameras.png", 64, 64),
                                   toggle_callback=restart_needed_callback, description="Upload cabin camera data to help improve driver monitoring.")
    record_front.set_enabled(False if ui_state.params.get_bool("RecordFrontLock") else (lambda: not ui_state.engaged))
    record_mic = BigParamControl("record & upload mic audio", "RecordAudio", description_icon=gui_app.texture("icons_mici/microphone.png", 64, 64),
                                 toggle_callback=restart_needed_callback,
                                 description="Record microphone audio while driving.\n" +
                                             "Audio is included in dashcam videos in sunnylink.")
    record_mic.set_enabled(lambda: not ui_state.engaged)
    self._param_toggles = (("RecordFront", record_front), ("RecordAudio", record_mic))

    regulatory_btn = BigButton("regulatory info", "", gui_app.texture("icons_mici/settings/device/info.png", 64, 64))
    regulatory_btn.set_click_callback(self._on_regulatory)

    cabin_cam_btn = BigButton("driver\ncamera preview", "", gui_app.texture("icons_mici/settings/device/cameras.png", 64, 64),
                              description="Preview the cabin camera to check driver monitoring visibility. The vehicle must be off.")
    cabin_cam_btn.set_click_callback(lambda: gui_app.push_widget(CabinCameraDialog()))
    cabin_cam_btn.set_enabled(lambda: ui_state.is_offroad())

    review_training_guide_btn = BigButton("review\ntraining guide", "", gui_app.texture("icons_mici/settings/device/info.png", 64, 64))
    review_training_guide_btn.set_click_callback(lambda: gui_app.push_widget(
      ReviewTrainingGuide(completed_callback=lambda: gui_app.pop_widgets_to(self, self._update_toggles))))
    review_training_guide_btn.set_enabled(lambda: ui_state.is_offroad())

    terms_btn = BigButton("terms &\nconditions", "", gui_app.texture("icons_mici/settings/device/info.png", 64, 64))
    terms_btn.set_click_callback(lambda: gui_app.push_widget(ReviewTermsPage()))

    self._scroller.add_widgets([
      DeviceInfoLayoutMici(),
      self._calib_info_btn,
      self._torque_info_btn,
      self._pairing_button,
      self._metric_toggle,
      record_front,
      record_mic,
      review_training_guide_btn,
      cabin_cam_btn,
      terms_btn,
      regulatory_btn,
      restore_defaults_btn,
      reset_calibration_btn,
      reboot_btn,
      self._power_off_btn,
    ])

    ui_state.add_engaged_transition_callback(self._update_toggles)

  def _on_metric_toggle(self, state: bool):
    ui_state.params.put_bool("IsMetric", state, block=True)
    ui_state.update_params()

  def _update_toggles(self):
    # mirror external param changes
    self._metric_toggle.set_checked(ui_state.params.get_bool("IsMetric"))
    for key, item in self._param_toggles:
      item.set_checked(ui_state.params.get_bool(key))

  def _update_state(self):
    super()._update_state()
    if self._pending_pairing_grow_animation:
      btn_right = self._pairing_button.rect.x + self._pairing_button.rect.width
      visible_right = self._rect.x + self._rect.width
      if btn_right < visible_right + 50:
        self._pending_pairing_grow_animation = False
        self._pairing_button.trigger_grow_animation()

  def show_event(self):
    super().show_event()
    self._update_toggles()
    ui_state.prime_state.start_onroad_fetch_window()
    self._calib_info_btn.refresh()
    self._torque_info_btn.refresh()
    if not ui_state.prime_state.is_paired():
      self.set_shown_callback(self._pairing_button.trigger_grow_animation)

  def hide_event(self):
    super().hide_event()
    self.set_shown_callback(None)
    self._pending_pairing_grow_animation = False

  def scroll_to_pairing(self):
    self._scroller._layout()
    offset = (self._pairing_button.rect.x + self._pairing_button.rect.width / 2) - (self._rect.x + self._rect.width / 2)
    self._scroller.scroll_to(offset, smooth=True, block_interrupt=True, block_widget_interaction=True)
    self._pending_pairing_grow_animation = True

  def _on_regulatory(self):
    if not self._fcc_dialog:
      self._fcc_dialog = MiciFccModal(os.path.join(BASEDIR, "openpilot/selfdrive/assets/offroad/mici_fcc.html"))
    gui_app.push_widget(self._fcc_dialog)
