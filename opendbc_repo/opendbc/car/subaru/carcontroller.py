import numpy as np
from opendbc.can import CANPacker
from opendbc.car import Bus, make_tester_present_msg, structs
from opendbc.car.lateral import apply_driver_steer_torque_limits, common_fault_avoidance
from opendbc.car.interfaces import CarControllerBase
from opendbc.car.subaru import subarucan
from opendbc.car.subaru.values import CAR, DBC, GLOBAL_ES_ADDR, CanBus, CarControllerParams, SubaruFlags

LongCtrlState = structs.CarControl.Actuators.LongControlState

from opendbc.sunnypilot.car.subaru.hybrid_long import SubaruHybridLongController, compute_ascent_longitudinal
from opendbc.sunnypilot.car.subaru.icbm import IntelligentCruiseButtonManagementInterface
from opendbc.sunnypilot.car.subaru.stop_and_go import SnGCarController
from opendbc.sunnypilot.car.subaru.values_ext import SubaruFlagsSP

# FIXME: These limits aren't exact. The real limit is more than likely over a larger time period and
# involves the total steering angle change rather than rate, but these limits work well for now
MAX_STEER_RATE = 25  # deg/s
MAX_STEER_RATE_FRAMES = 7  # tx control frames needed before torque can be cut

# Alpha Longitudinal EyeSight ACC stereo lead-braking guard thresholds (2020 Ascent Brake_Pressure units)
EYESIGHT_GUARD_ENTRY_BRAKE = 450  # ~-2.1 m/s^2 drastic stereo lead braking (avoids mild follow-distance windup)
EYESIGHT_GUARD_EXIT_BRAKE = 180   # hysteresis floor to prevent chatter
EYESIGHT_GUARD_RATE_UP = 120      # max Brake_Pressure increase per 20 Hz tick (~0.2 s smooth entry ramp)


class CarController(CarControllerBase, SnGCarController, IntelligentCruiseButtonManagementInterface, SubaruHybridLongController):
  def __init__(self, dbc_names, CP, CP_SP):
    CarControllerBase.__init__(self, dbc_names, CP, CP_SP)
    SnGCarController.__init__(self, CP, CP_SP)
    IntelligentCruiseButtonManagementInterface.__init__(self, CP, CP_SP)
    SubaruHybridLongController.__init__(self, CP, CP_SP)
    self.apply_torque_last = 0

    self.cruise_button_prev = 0
    self.steer_rate_counter = 0
    self._es_brake_guard_latched = False
    self._es_brake_guard_bp = 0

    self.p = CarControllerParams(CP)
    self.packer = CANPacker(DBC[CP.carFingerprint][Bus.pt])

  def update(self, CC, CC_SP, CS, now_nanos):
    actuators = CC.actuators
    hud_control = CC.hudControl
    pcm_cancel_cmd = CC.cruiseControl.cancel

    can_sends = []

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
        cruise_throttle, cruise_rpm, cruise_brake, cruise_hold = compute_ascent_longitudinal(
          float(CS.out.vEgo), float(actuators.accel), actuators.longControlState, CS.out.standstill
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
      es_brake_fresh = bool(getattr(CS, "es_brake_seen", CS.es_distance_seen))
      stock_aeb_active = bool(self.CP.openpilotLongitudinalControl and not (self.CP.flags & SubaruFlags.DISABLE_EYESIGHT) and
                              es_brake_fresh and int(CS.es_brake_msg.get("AEB_Status", 0)) != 0)
      if stock_aeb_active and CC.longActive:
        # Never fight live factory EyeSight AEB with throttle
        cruise_throttle = CarControllerParams.THROTTLE_ENGINE_BRAKE
        cruise_rpm = CarControllerParams.RPM_INACTIVE
        self._es_brake_guard_latched = False
        self._es_brake_guard_bp = 0
      elif (self.CP.openpilotLongitudinalControl
            and not (self.CP.flags & SubaruFlags.DISABLE_EYESIGHT)
            and (self.CP_SP.flags & SubaruFlagsSP.EYESIGHT_BRAKE_GUARD)
            and es_brake_fresh
            and CS.es_distance_seen
            and CC.longActive):
        es_activated = bool(CS.es_brake_msg.get("Cruise_Activated", 0))
        es_brake_active = bool(CS.es_brake_msg.get("Cruise_Brake_Active", 0))
        es_car_follow = bool(CS.es_distance_msg.get("Car_Follow", 0))
        es_bp = int(CS.es_brake_msg.get("Brake_Pressure", 0))

        was_latched = self._es_brake_guard_latched
        if es_activated and es_brake_active and es_car_follow:
          if es_bp >= EYESIGHT_GUARD_ENTRY_BRAKE:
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

      if self.CP.openpilotLongitudinalControl:
        if self.frame % 2 == 0 and CS.brake_status_seen and not (self.CP.flags & SubaruFlags.DISABLE_EYESIGHT):
          # During live AEB pass genuine Bus 0 VDC ES_Brake feedback; otherwise mirror EyeSight's own request
          es_brake_to_cam = bool(CS.brake_status_msg.get("ES_Brake", 0)) if stock_aeb_active else bool(CS.es_brake_msg.get("Cruise_Brake_Active", 0))
          can_sends.append(subarucan.create_brake_status(self.packer, self.frame // 2, CS.brake_status_msg, es_brake_to_cam))

        if self.frame % 5 == 0 and (CS.es_distance_seen or bool(self.CP.flags & SubaruFlags.DISABLE_EYESIGHT)):
          can_sends.append(subarucan.create_es_status(self.packer, self.frame // 5, CS.es_status_msg,
                                                      self.CP.openpilotLongitudinalControl, CC.longActive, cruise_rpm,
                                                      (cruise_brake >= 70) or stock_aeb_active, cruise_hold))

          can_sends.append(subarucan.create_es_brake(self.packer, self.frame // 5, CS.es_brake_msg,
                                                     self.CP.openpilotLongitudinalControl, CC.longActive, cruise_brake,
                                                     allow_stock_aeb=es_brake_fresh))

          can_sends.append(subarucan.create_es_distance(self.packer, self.frame // 5, CS.es_distance_msg, 0, pcm_cancel_cmd,
                                                        self.CP.openpilotLongitudinalControl,
                                                        (cruise_brake > 0) or (stock_aeb_active and CC.longActive), cruise_throttle))
      else:
        if self.hybrid_enabled:
          can_sends.extend(SubaruHybridLongController.update_hybrid(
            self, CC, CC_SP, CS, self.packer, self.frame, pcm_cancel_cmd,
            lambda _cs, _cc_sp, _packer, _frame, _cancel: IntelligentCruiseButtonManagementInterface.update_icbm(self, _cs, _cc_sp, _packer, _frame, _cancel),
          ))
        elif self.icbm_enabled:
          can_sends.extend(IntelligentCruiseButtonManagementInterface.update_icbm(self, CS, CC_SP, self.packer, self.frame, pcm_cancel_cmd))
        elif pcm_cancel_cmd:
          if not (self.CP.flags & SubaruFlags.HYBRID):
            bus = CanBus.alt if self.CP.flags & SubaruFlags.GLOBAL_GEN2 else CanBus.main
            can_sends.append(subarucan.create_es_distance(self.packer, CS.es_distance_msg["COUNTER"] + 1, CS.es_distance_msg, bus, pcm_cancel_cmd))

      if self.frame % 10 == 0:
        pcb_off = bool((self.CP.flags & SubaruFlags.DISABLE_EYESIGHT) or CS.out.carFaultedNonCritical or
                       CS.es_dashstatus_msg.get("PCB_Off", 0))
        dash_brake_lights = (cruise_brake >= 70) or stock_aeb_active if self.CP.openpilotLongitudinalControl else self.hybrid_braking
        can_sends.append(subarucan.create_es_dashstatus(self.packer, self.frame // 10, CS.es_dashstatus_msg, CC.enabled,
                                                        self.CP.openpilotLongitudinalControl, CC.longActive, hud_control.leadVisible,
                                                        CS.cruise_set_speed_cluster, dash_brake_lights, pcb_off))

        can_sends.append(subarucan.create_es_lkas_state(self.packer, self.frame // 10, CS.es_lkas_state_msg, CC.enabled, hud_control.visualAlert,
                                                        hud_control.leftLaneVisible, hud_control.rightLaneVisible,
                                                        hud_control.leftLaneDepart, hud_control.rightLaneDepart))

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
    if self.hybrid_enabled:
      new_actuators.speed = float(int(self.hybrid_state))
    elif self.CP.openpilotLongitudinalControl and (self.CP_SP.flags & SubaruFlagsSP.EYESIGHT_BRAKE_GUARD):
      new_actuators.speed = 1.0 if es_guard_applied else 0.0

    self.frame += 1
    return new_actuators, can_sends
