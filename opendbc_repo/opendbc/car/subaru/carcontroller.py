import math
import numpy as np
from opendbc.can import CANPacker
from opendbc.car import ACCELERATION_DUE_TO_GRAVITY, Bus, DT_CTRL, make_tester_present_msg, structs
from opendbc.car.common.filter_simple import FirstOrderFilter
from opendbc.car.lateral import apply_driver_steer_torque_limits, common_fault_avoidance
from opendbc.car.interfaces import CarControllerBase
from opendbc.car.subaru import subarucan
from opendbc.car.subaru.values import CAR, DBC, GLOBAL_ES_ADDR, CanBus, CarControllerParams, SubaruFlags

LongCtrlState = structs.CarControl.Actuators.LongControlState

from opendbc.sunnypilot.car.subaru.ascent_long import (ASCENT_BRAKE_PRESSURE_ECHO_BP, ASCENT_BRAKE_PRESSURE_ECHO_V,
                                                       ASCENT_THROTTLE_ECHO_BP, ASCENT_THROTTLE_ECHO_V,
                                                       ASCENT_VDC_BRAKE_ACTIVE_BP, GAS_TAP_MAX_FRAMES, GAS_TAP_PEDAL,
                                                       LiveLongMode, compute_ascent_longitudinal,
                                                       parse_live_long_mode, read_live_long_mode_pref)
from opendbc.sunnypilot.car.subaru.stop_and_go import SnGCarController
from opendbc.sunnypilot.car.subaru.values_ext import SubaruFlagsSP

# FIXME: These limits aren't exact. The real limit is more than likely over a larger time period and
# involves the total steering angle change rather than rate, but these limits work well for now
MAX_STEER_RATE = 25  # deg/s
MAX_STEER_RATE_FRAMES = 7  # tx control frames needed before torque can be cut

# Gravity/pitch feedforward (same filter & clamp as Toyota/mpurnell1)
GRADE_FF_MAX = 1.5  # m/s^2
G_SENSOR_LONG_OFFSET = 0.13  # m/s^2 zero offset measured against GPS elevation grade on 2020 Ascent (0x13B reads -0.125 low)
LEAD_ON_DEBOUNCE_FRAMES = int(0.3 / DT_CTRL)  # 0.3 s ON-debounce to reject far-range single-frame blips
LEAD_HOLD_FRAMES = int(1.0 / DT_CTRL)  # 1.0 s dash-only OFF-hold to prevent cluster lead icon flicker

# Alpha Longitudinal EyeSight ACC stereo lead-braking guard thresholds (2020 Ascent Brake_Pressure units)
EYESIGHT_GUARD_ENTRY_BRAKE = 450    # ~-2.1 m/s^2 drastic stereo lead braking when openpilot is NOT braking for the lead
EYESIGHT_GUARD_TRACKED_BRAKE = 700  # higher bar when openpilot already sees & is actively braking for the lead
EYESIGHT_GUARD_EXIT_BRAKE = 180     # hysteresis floor to prevent chatter
EYESIGHT_GUARD_RATE_UP = 120        # max Brake_Pressure increase per 20 Hz tick (~0.2 s smooth entry ramp)
EYESIGHT_GUARD_LEAD_DECAY = 0.25    # m/s^2 per second decay of recent openpilot lead-braking memory
EYESIGHT_GUARD_LEAD_MIN_SEEN_FRAMES = int(0.3 / DT_CTRL)   # lead must be tracked >= 0.3 s to count as departing / clear lost grace
EYESIGHT_GUARD_LEAD_LOST_FRAMES = int(3.0 / DT_CTRL)       # 3.0 s grace window after openpilot clears a tracked lead


class CarController(CarControllerBase, SnGCarController):
  def __init__(self, dbc_names, CP, CP_SP):
    CarControllerBase.__init__(self, dbc_names, CP, CP_SP)
    SnGCarController.__init__(self, CP, CP_SP)
    self.apply_torque_last = 0

    self.cruise_button_prev = 0
    self.steer_rate_counter = 0
    self.grade = FirstOrderFilter(0.0, 1.0, DT_CTRL)
    self.stock_aeb = False
    self.brake_last = 0
    self.brake_lights = False
    self.throttle_last = CarControllerParams.THROTTLE_INACTIVE
    self._ascent_braking_active = False
    self._gas_tap_frames = 0
    self._lead_on_frames = 0
    self._lead_hold = 0
    self._dash_lead_visible = False
    self._es_brake_guard_latched = False
    self._es_brake_guard_bp = 0
    self._recent_lead_brake_a = 0.0
    self._op_lead_seen_frames = 0
    self._es_guard_lead_lost_frames = 0
    self._es_guard_gas_override = False
    self._live_long_mode = LiveLongMode.ALPHA
    self._live_long_mode_initialized = False
    self._live_long_mode_override: LiveLongMode | None = None

    self.p = CarControllerParams(CP)
    self.packer = CANPacker(DBC[CP.carFingerprint][Bus.pt])

  @property
  def live_long_switch_enabled(self) -> bool:
    return bool(
      self.CP.openpilotLongitudinalControl
      and (self.CP_SP.flags & SubaruFlagsSP.LIVE_LONG_SWITCH)
      and not (self.CP.flags & (SubaruFlags.PREGLOBAL | SubaruFlags.GLOBAL_GEN2 | SubaruFlags.HYBRID | SubaruFlags.DISABLE_EYESIGHT))
    )

  def _update_live_long_mode(self, CC, CS) -> bool:
    """Update active live longitudinal mode when gated toggle is enabled; commits only while ACC is disengaged."""
    if not self.live_long_switch_enabled:
      self._live_long_mode = LiveLongMode.ALPHA
      self._live_long_mode_initialized = False
      return bool(self.CP.openpilotLongitudinalControl)

    if self._live_long_mode_override is not None:
      req_mode = parse_live_long_mode(self._live_long_mode_override)
    elif not self._live_long_mode_initialized:
      req_mode = read_live_long_mode_pref(force=True)
    else:
      req_mode = read_live_long_mode_pref(force=False)

    acc_disengaged = (not CC.longActive) and (not bool(CS.out.cruiseState.enabled))
    if not self._live_long_mode_initialized:
      self._live_long_mode = req_mode if acc_disengaged else LiveLongMode.ALPHA
      self._live_long_mode_initialized = True
    elif acc_disengaged and req_mode != self._live_long_mode:
      self._live_long_mode = req_mode

    return self._live_long_mode == LiveLongMode.ALPHA

  def update(self, CC, CC_SP, CS, now_nanos):
    actuators = CC.actuators
    hud_control = CC.hudControl
    pcm_cancel_cmd = CC.cruiseControl.cancel

    can_sends = []

    # Track road grade every tick (even disengaged) so grade feedforward is converged at engagement.
    # Prefer the car's factory G_Sensor.Longitudinal - aEgo (immune to windshield mount bias and squat/dive);
    # fall back to device pitch when G_Sensor is unavailable.
    orientation_ned = getattr(CC, "orientationNED", ())
    if bool(getattr(CS, "g_sensor_seen", False)):
      self.grade.update(float(CS.g_sensor_long) + G_SENSOR_LONG_OFFSET - float(getattr(CS.out, "aEgo", 0.0)))
    elif len(orientation_ned) == 3:
      self.grade.update(math.sin(orientation_ned[1]) * ACCELERATION_DUE_TO_GRAVITY)
    accel_grade = float(np.clip(self.grade.x, -GRADE_FF_MAX, GRADE_FF_MAX))

    if hud_control.leadVisible:
      self._lead_on_frames = min(self._lead_on_frames + 1, LEAD_ON_DEBOUNCE_FRAMES)
      if self._dash_lead_visible or self._lead_on_frames >= LEAD_ON_DEBOUNCE_FRAMES:
        self._dash_lead_visible = True
        self._lead_hold = LEAD_HOLD_FRAMES
    else:
      self._lead_on_frames = 0
      if self._lead_hold > 0:
        self._lead_hold -= 1
      if self._lead_hold == 0:
        self._dash_lead_visible = False
    dash_lead_visible = self._dash_lead_visible if self.CP.openpilotLongitudinalControl else bool(hud_control.leadVisible)

    # *** steering ***
    if (self.frame % self.p.STEER_STEP) == 0:
      apply_torque = int(round(actuators.torque * self.p.STEER_MAX))

      # limits due to driver torque

      new_torque = int(round(apply_torque))
      apply_torque = apply_driver_steer_torque_limits(new_torque, self.apply_torque_last, CS.out.steeringTorque, self.p)

      if not CC.latActive:
        apply_torque = 0

      if self.CP.flags & SubaruFlags.PREGLOBAL:
        can_sends.append(subarucan.create_preglobal_steering_control(self.packer, self.frame // self.p.STEER_STEP, apply_torque, CC.latActive))
      else:
        apply_steer_req = CC.latActive

        if self.CP.flags & SubaruFlags.STEER_RATE_LIMITED:
          # Steering rate fault prevention
          self.steer_rate_counter, apply_steer_req = \
            common_fault_avoidance(abs(CS.out.steeringRateDeg) > MAX_STEER_RATE, apply_steer_req,
                                   self.steer_rate_counter, MAX_STEER_RATE_FRAMES)

        can_sends.append(subarucan.create_steering_control(self.packer, apply_torque, apply_steer_req))

      self.apply_torque_last = apply_torque

    # *** longitudinal ***
    cruise_hold = False
    if CC.longActive:
      if self.CP.carFingerprint == CAR.SUBARU_ASCENT:
        cruise_throttle, cruise_rpm, cruise_brake, cruise_hold, self._ascent_braking_active = compute_ascent_longitudinal(
          float(CS.out.vEgo), float(actuators.accel), actuators.longControlState, CS.out.standstill,
          accel_grade, braking_active=self._ascent_braking_active,
        )
      else:
        apply_throttle = int(round(np.interp(actuators.accel, CarControllerParams.THROTTLE_LOOKUP_BP, CarControllerParams.THROTTLE_LOOKUP_V)))
        apply_rpm = int(round(np.interp(actuators.accel, CarControllerParams.RPM_LOOKUP_BP, CarControllerParams.RPM_LOOKUP_V)))
        apply_brake = int(round(np.interp(actuators.accel, CarControllerParams.BRAKE_LOOKUP_BP, CarControllerParams.BRAKE_LOOKUP_V)))

        # limit min and max values
        cruise_throttle = int(np.clip(apply_throttle, CarControllerParams.THROTTLE_MIN, CarControllerParams.THROTTLE_MAX))
        cruise_rpm = int(np.clip(apply_rpm, CarControllerParams.RPM_MIN, CarControllerParams.RPM_MAX))
        cruise_brake = int(np.clip(apply_brake, CarControllerParams.BRAKE_MIN, CarControllerParams.BRAKE_MAX))
    else:
      cruise_throttle = CarControllerParams.THROTTLE_INACTIVE
      cruise_rpm = CarControllerParams.RPM_MIN
      cruise_brake = CarControllerParams.BRAKE_MIN
      self._ascent_braking_active = False

    # *** alerts and pcm cancel ***
    es_guard_applied = False
    if self.CP.flags & SubaruFlags.PREGLOBAL:
      if self.frame % 5 == 0:
        # 1 = main, 2 = set shallow, 3 = set deep, 4 = resume shallow, 5 = resume deep
        # disengage ACC when OP is disengaged
        if pcm_cancel_cmd:
          cruise_button = 1
        # turn main on if off and past start-up state
        elif not CS.out.cruiseState.available and CS.ready:
          cruise_button = 1
        else:
          cruise_button = CS.cruise_button

        # unstick previous mocked button press
        if cruise_button == 1 and self.cruise_button_prev == 1:
          cruise_button = 0
        self.cruise_button_prev = cruise_button

        can_sends.append(subarucan.create_preglobal_es_distance(self.packer, cruise_button, CS.es_distance_msg))

    else:
      effective_alpha = self._update_live_long_mode(CC, CS)
      es_brake_fresh = bool(getattr(CS, "es_brake_seen", CS.es_distance_seen))
      # Mirror Panda's subaru_stock_aeb latch (AEB_Status, FCW/pre-collision alerts, or camera brake while ACC off)
      if self.CP.openpilotLongitudinalControl and not (self.CP.flags & SubaruFlags.DISABLE_EYESIGHT) and es_brake_fresh:
        cam_brake_active = bool(CS.es_brake_msg.get("Cruise_Brake_Active", 0))
        cam_brake = int(CS.es_brake_msg.get("Brake_Pressure", 0))
        lkas_alert = int(CS.es_lkas_state_msg.get("LKAS_Alert", 0))
        lkas_alert_msg = int(CS.es_lkas_state_msg.get("LKAS_Alert_Msg", 0))
        cam_aeb = (int(CS.es_brake_msg.get("AEB_Status", 0)) != 0
                   or lkas_alert in (1, 2, 5)
                   or lkas_alert_msg == 6
                   or (cam_brake_active and not bool(CS.out.cruiseState.enabled)))
        op_brake_ref = self.brake_last if (effective_alpha and CC.longActive) else 0
        if self.stock_aeb:
          self.stock_aeb = cam_aeb or (cam_brake > op_brake_ref)
        else:
          self.stock_aeb = cam_aeb and (cam_brake > 0) and (cam_brake >= op_brake_ref)
      else:
        self.stock_aeb = False
      stock_aeb_active = self.stock_aeb
      if stock_aeb_active and effective_alpha and CC.longActive:
        # Never fight live factory EyeSight AEB with throttle
        cruise_throttle = CarControllerParams.THROTTLE_ENGINE_BRAKE
        cruise_rpm = CarControllerParams.RPM_INACTIVE
        self._es_brake_guard_latched = False
        self._es_brake_guard_bp = 0
      elif (effective_alpha
            and not (self.CP.flags & SubaruFlags.DISABLE_EYESIGHT)
            and (self.CP_SP.flags & SubaruFlagsSP.EYESIGHT_BRAKE_GUARD)
            and es_brake_fresh
            and CS.es_distance_seen
            and (CC.enabled or CC.longActive)):
        es_activated = bool(CS.es_brake_msg.get("Cruise_Activated", 0))
        es_brake_active = bool(CS.es_brake_msg.get("Cruise_Brake_Active", 0))
        es_car_follow = bool(CS.es_distance_msg.get("Car_Follow", 0))
        es_bp = int(CS.es_brake_msg.get("Brake_Pressure", 0))
        op_lead_visible = bool(hud_control.leadVisible)
        blinker_on = bool(getattr(CS.out, "leftBlinker", False)) or bool(getattr(CS.out, "rightBlinker", False))
        gas_pressed = bool(getattr(CS.out, "gasPressed", False))

        # Preserve lead-departure grace across brief gas-pedal overrides (longActive=False while enabled=True),
        # and latch gas override until the current EyeSight brake event clears below EXIT_BP so lifting off the gas
        # after overriding a phantom spike cannot immediately re-slam the brakes.
        if not es_brake_active or es_bp < EYESIGHT_GUARD_EXIT_BRAKE:
          self._es_guard_gas_override = False
        elif gas_pressed:
          self._es_guard_gas_override = True

        # Suppress phantom EyeSight braking when a tracked lead just exited the lane (3.0 s grace period —
        # immune to single-frame leadVisible flickers) or openpilot is already releasing brake pressure behind a
        # departing lead — while still firing immediately if openpilot NEVER saw a stopped/slow car ahead.
        if op_lead_visible:
          self._op_lead_seen_frames = min(self._op_lead_seen_frames + 1, EYESIGHT_GUARD_LEAD_MIN_SEEN_FRAMES)
          if self._op_lead_seen_frames >= EYESIGHT_GUARD_LEAD_MIN_SEEN_FRAMES:
            self._es_guard_lead_lost_frames = 0
          elif self._es_guard_lead_lost_frames > 0:
            self._es_guard_lead_lost_frames -= 1
          if CC.longActive and actuators.accel < self._recent_lead_brake_a:
            self._recent_lead_brake_a = float(actuators.accel)
          else:
            self._recent_lead_brake_a = min(0.0, self._recent_lead_brake_a + EYESIGHT_GUARD_LEAD_DECAY * DT_CTRL)
        else:
          if self._op_lead_seen_frames >= EYESIGHT_GUARD_LEAD_MIN_SEEN_FRAMES:
            self._es_guard_lead_lost_frames = EYESIGHT_GUARD_LEAD_LOST_FRAMES
          self._op_lead_seen_frames = 0
          if self._es_guard_lead_lost_frames > 0:
            self._es_guard_lead_lost_frames -= 1
          self._recent_lead_brake_a = min(0.0, self._recent_lead_brake_a + EYESIGHT_GUARD_LEAD_DECAY * DT_CTRL)

        if CC.longActive:
          lead_recently_lost = self._es_guard_lead_lost_frames > 0
          lead_releasing = (
            self._recent_lead_brake_a <= -0.60
            and float(actuators.accel) >= self._recent_lead_brake_a + 0.20
          )
          op_braking_tracked = op_lead_visible and float(actuators.accel) <= -0.50
          entry_bp = EYESIGHT_GUARD_TRACKED_BRAKE if op_braking_tracked else EYESIGHT_GUARD_ENTRY_BRAKE

          was_latched = self._es_brake_guard_latched
          if (es_activated and es_brake_active and es_car_follow and not blinker_on
              and not lead_recently_lost and not lead_releasing and not self._es_guard_gas_override):
            if es_bp >= entry_bp:
              self._es_brake_guard_latched = True
            elif es_bp < EYESIGHT_GUARD_EXIT_BRAKE:
              self._es_brake_guard_latched = False
          else:
            self._es_brake_guard_latched = False

          if self._es_brake_guard_latched:
            target_bp = int(np.clip(es_bp, CarControllerParams.BRAKE_MIN, CarControllerParams.ASCENT_BRAKE_MAX))
            if not was_latched:
              self._es_brake_guard_bp = cruise_brake
            if self.frame % 5 == 0:
              if target_bp > self._es_brake_guard_bp:
                self._es_brake_guard_bp = min(target_bp, self._es_brake_guard_bp + EYESIGHT_GUARD_RATE_UP)
              else:
                self._es_brake_guard_bp = target_bp
            if self._es_brake_guard_bp > cruise_brake:
              cruise_brake = self._es_brake_guard_bp
              cruise_throttle = CarControllerParams.THROTTLE_ENGINE_BRAKE
              cruise_rpm = CarControllerParams.RPM_INACTIVE
              es_guard_applied = True
          else:
            self._es_brake_guard_bp = 0
        else:
          self._es_brake_guard_latched = False
          self._es_brake_guard_bp = 0
      else:
        self._es_brake_guard_latched = False
        self._es_brake_guard_bp = 0
        self._recent_lead_brake_a = 0.0
        self._op_lead_seen_frames = 0
        self._es_guard_lead_lost_frames = 0
        self._es_guard_gas_override = False

      lights_thresh = CarControllerParams.BRAKE_LIGHTS_OFF if self.brake_lights else CarControllerParams.BRAKE_LIGHTS_ON
      self.brake_lights = (cruise_brake >= lights_thresh) if (effective_alpha and CC.longActive) else False

      if self.CP.openpilotLongitudinalControl:
        if effective_alpha:
          if not (self.CP.flags & SubaruFlags.DISABLE_EYESIGHT):
            if self.frame % 2 == 0:
              spoof_vdc_to_cam = CC.longActive and not stock_aeb_active and not bool(CS.out.brakePressed) and es_brake_fresh
              es_bp_cam = int(CS.es_brake_msg.get("Brake_Pressure", 0)) if bool(CS.es_brake_msg.get("Cruise_Brake_Active", 0)) else 0
              if CS.brake_status_seen:
                # During live AEB Panda's subaru_fwd_hook forwards genuine Bus 0 VDC feedback; otherwise mirror EyeSight's request
                es_brake_to_cam = bool(CS.brake_status_msg.get("ES_Brake", 0)) if stock_aeb_active else bool(CS.es_brake_msg.get("Cruise_Brake_Active", 0))
                vdc_brake_active = (es_bp_cam >= ASCENT_VDC_BRAKE_ACTIVE_BP) if spoof_vdc_to_cam else None
                can_sends.append(subarucan.create_brake_status(self.packer, self.frame // 2, CS.brake_status_msg, es_brake_to_cam,
                                                               vdc_brake_active=vdc_brake_active))
              if bool(getattr(CS, "brake_pressure_seen", False)):
                if spoof_vdc_to_cam:
                  bp_bar = int(round(np.interp(es_bp_cam, ASCENT_BRAKE_PRESSURE_ECHO_BP, ASCENT_BRAKE_PRESSURE_ECHO_V)))
                  can_sends.append(subarucan.create_brake_pressure_echo(self.packer, self.frame // 2, CS.brake_pressure_msg,
                                                                        brake_1=bp_bar, brake_2=bp_bar))
                else:
                  can_sends.append(subarucan.create_brake_pressure_echo(self.packer, self.frame // 2, CS.brake_pressure_msg))

            if bool(getattr(CS, "throttle_seen", False)):
              cam_brake_active = bool(CS.es_brake_msg.get("Cruise_Brake_Active", 0))
              leaving_hold = (CC.longActive and CS.out.standstill and cam_brake_active and
                              self.brake_last == 0 and self.throttle_last > CarControllerParams.THROTTLE_INACTIVE)
              self._gas_tap_frames = min(self._gas_tap_frames + 1, GAS_TAP_MAX_FRAMES) if leaving_hold else 0
              gas_tap = GAS_TAP_PEDAL if (0 < self._gas_tap_frames < GAS_TAP_MAX_FRAMES) else 0
              if CC.longActive and not stock_aeb_active and CS.es_distance_seen:
                thr_echo = int(round(np.interp(CS.es_distance_msg.get("Cruise_Throttle", CarControllerParams.THROTTLE_INACTIVE),
                                               ASCENT_THROTTLE_ECHO_BP, ASCENT_THROTTLE_ECHO_V)))
              else:
                thr_echo = int(CS.throttle_msg.get("Throttle_Cruise", 0))
              can_sends.append(subarucan.create_throttle_echo(self.packer, self.frame, CS.throttle_msg, thr_echo, gas_tap))

          if self.frame % 5 == 0 and (CS.es_distance_seen or bool(self.CP.flags & SubaruFlags.DISABLE_EYESIGHT)):
            can_sends.append(subarucan.create_es_status(self.packer, self.frame // 5, CS.es_status_msg,
                                                        True, CC.longActive, cruise_rpm,
                                                        self.brake_lights or stock_aeb_active, cruise_hold))

            can_sends.append(subarucan.create_es_brake(self.packer, self.frame // 5, CS.es_brake_msg,
                                                       True, CC.longActive, cruise_brake, brake_lights=self.brake_lights))
            self.brake_last = cruise_brake if CC.longActive else 0
            self.throttle_last = cruise_throttle if CC.longActive else CarControllerParams.THROTTLE_INACTIVE

            dash_cruise_on = bool(CS.es_dashstatus_msg.get("Cruise_On", 0))
            can_sends.append(subarucan.create_es_distance(self.packer, self.frame // 5, CS.es_distance_msg, 0, pcm_cancel_cmd,
                                                          True,
                                                          (cruise_brake > 0) or (stock_aeb_active and CC.longActive), cruise_throttle,
                                                          lead_visible=dash_lead_visible and dash_cruise_on))
        else:
          # Live-switched to Stock EyeSight ACC: verbatim Bus 0 <-> Bus 2 passthrough
          self._gas_tap_frames = 0
          self.brake_last = 0
          self.throttle_last = CarControllerParams.THROTTLE_INACTIVE
          if self.frame % 2 == 0:
            if CS.brake_status_seen:
              can_sends.append(subarucan.create_brake_status(self.packer, self.frame // 2, CS.brake_status_msg,
                                                             bool(CS.brake_status_msg.get("ES_Brake", 0))))
            if bool(getattr(CS, "brake_pressure_seen", False)):
              can_sends.append(subarucan.create_brake_pressure_echo(self.packer, self.frame // 2, CS.brake_pressure_msg))
          if bool(getattr(CS, "throttle_seen", False)):
            can_sends.append(subarucan.create_throttle_echo(self.packer, self.frame, CS.throttle_msg,
                                                            int(CS.throttle_msg.get("Throttle_Cruise", 0)), 0))
          if self.frame % 5 == 0:
            es_status_fresh = bool(getattr(CS, "es_status_seen", CS.es_distance_seen))
            if es_status_fresh:
              can_sends.append(subarucan.create_es_status(self.packer, self.frame // 5, CS.es_status_msg, False, False, 0))
            if es_brake_fresh:
              can_sends.append(subarucan.create_es_brake(self.packer, self.frame // 5, CS.es_brake_msg, False, False, 0))
            if CS.es_distance_seen:
              can_sends.append(subarucan.create_es_distance(self.packer, self.frame // 5, CS.es_distance_msg, CanBus.main, pcm_cancel_cmd, False))
      else:
        self._gas_tap_frames = 0
        if pcm_cancel_cmd:
          if not (self.CP.flags & SubaruFlags.HYBRID):
            bus = CanBus.alt if self.CP.flags & SubaruFlags.GLOBAL_GEN2 else CanBus.main
            can_sends.append(subarucan.create_es_distance(self.packer, CS.es_distance_msg["COUNTER"] + 1, CS.es_distance_msg, bus, pcm_cancel_cmd))

      if self.frame % 10 == 0:
        pcb_off = bool((self.CP.flags & SubaruFlags.DISABLE_EYESIGHT) or CS.out.carFaultedNonCritical or
                       CS.es_dashstatus_msg.get("PCB_Off", 0))
        dash_brake_lights = (self.brake_lights or stock_aeb_active) if effective_alpha else stock_aeb_active
        brake_pressed = bool(getattr(CS.out, "brakePressed", False))
        can_sends.append(subarucan.create_es_dashstatus(self.packer, self.frame // 10, CS.es_dashstatus_msg, CC.enabled,
                                                        effective_alpha, CC.longActive, dash_lead_visible,
                                                        CS.cruise_set_speed_cluster, dash_brake_lights, pcb_off,
                                                        brake_pressed=brake_pressed, standstill=CS.out.standstill))

        audible_alert = (
          getattr(hud_control, "audibleAlert", structs.CarControl.HUDControl.AudibleAlert.none)
          != structs.CarControl.HUDControl.AudibleAlert.none
        )
        can_sends.append(subarucan.create_es_lkas_state(self.packer, self.frame // 10, CS.es_lkas_state_msg, CC.enabled, hud_control.visualAlert,
                                                        hud_control.leftLaneVisible, hud_control.rightLaneVisible,
                                                        hud_control.leftLaneDepart, hud_control.rightLaneDepart,
                                                        long_enabled=effective_alpha,
                                                        long_active=CC.longActive, standstill=CS.out.standstill,
                                                        lat_active=CC.latActive, cruise_available=CS.out.cruiseState.available,
                                                        audible_alert=audible_alert))

        if self.CP.flags & SubaruFlags.SEND_INFOTAINMENT:
          can_sends.append(subarucan.create_es_infotainment(self.packer, self.frame // 10, CS.es_infotainment_msg, hud_control.visualAlert))

      if self.CP.flags & SubaruFlags.DISABLE_EYESIGHT:
        # Tester present (keeps eyesight disabled)
        if self.frame % 100 == 0:
          can_sends.append(make_tester_present_msg(GLOBAL_ES_ADDR, CanBus.camera, suppress_response=True))

        # Create all of the other eyesight messages to keep the rest of the car happy when eyesight is disabled
        if self.frame % 5 == 0:
          can_sends.append(subarucan.create_es_highbeamassist(self.packer))

        if self.frame % 10 == 0:
          can_sends.append(subarucan.create_es_static_1(self.packer))

        if self.frame % 2 == 0:
          can_sends.append(subarucan.create_es_static_2(self.packer))

    can_sends.extend(SnGCarController.create_stop_and_go(self, self.packer, CC, CS, self.frame))

    new_actuators = actuators.as_builder()
    new_actuators.torque = self.apply_torque_last / self.p.STEER_MAX
    new_actuators.torqueOutputCan = self.apply_torque_last
    if self.live_long_switch_enabled:
      if self._live_long_mode == LiveLongMode.ALPHA:
        new_actuators.speed = 1.0 if es_guard_applied else 0.0
      else:
        new_actuators.speed = float(int(self._live_long_mode) * 10)
    elif self.CP.openpilotLongitudinalControl and (self.CP_SP.flags & SubaruFlagsSP.EYESIGHT_BRAKE_GUARD):
      new_actuators.speed = 1.0 if es_guard_applied else 0.0

    self.frame += 1
    return new_actuators, can_sends
