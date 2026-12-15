import numpy as np
from opendbc.can import CANPacker
from opendbc.car import Bus, make_tester_present_msg, structs
from opendbc.car.lateral import apply_driver_steer_torque_limits, common_fault_avoidance
from opendbc.car.interfaces import CarControllerBase
from opendbc.car.subaru import subarucan
from opendbc.car.subaru.values import CAR, DBC, GLOBAL_ES_ADDR, CanBus, CarControllerParams, SubaruFlags

LongCtrlState = structs.CarControl.Actuators.LongControlState

from opendbc.sunnypilot.car.subaru.icbm import IntelligentCruiseButtonManagementInterface
from opendbc.sunnypilot.car.subaru.stop_and_go import SnGCarController

# FIXME: These limits aren't exact. The real limit is more than likely over a larger time period and
# involves the total steering angle change rather than rate, but these limits work well for now
MAX_STEER_RATE = 25  # deg/s
MAX_STEER_RATE_FRAMES = 7  # tx control frames needed before torque can be cut


class CarController(CarControllerBase, SnGCarController, IntelligentCruiseButtonManagementInterface):
  def __init__(self, dbc_names, CP, CP_SP):
    CarControllerBase.__init__(self, dbc_names, CP, CP_SP)
    SnGCarController.__init__(self, CP, CP_SP)
    IntelligentCruiseButtonManagementInterface.__init__(self, CP, CP_SP)
    self.apply_torque_last = 0

    self.cruise_button_prev = 0
    self.steer_rate_counter = 0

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
        v_ego = float(CS.out.vEgo)
        accel = float(actuators.accel)
        thr_cruise = float(np.interp(v_ego, CarControllerParams.ASCENT_V_BP, CarControllerParams.ASCENT_THROTTLE_CRUISE_V))
        rpm_cruise = float(np.interp(v_ego, CarControllerParams.ASCENT_V_BP, CarControllerParams.ASCENT_RPM_CRUISE_V))
        thr_max = int(round(np.interp(v_ego, CarControllerParams.ASCENT_THROTTLE_MAX_BP, CarControllerParams.ASCENT_THROTTLE_MAX_V)))

        stopping = actuators.longControlState == LongCtrlState.stopping
        if stopping:
          apply_throttle = CarControllerParams.THROTTLE_ENGINE_BRAKE
          apply_rpm = CarControllerParams.RPM_INACTIVE
          apply_brake = int(round(np.interp(accel, [-3.5, 0.0],
                                            [CarControllerParams.ASCENT_BRAKE_MAX, CarControllerParams.BRAKE_MIN])))
          if CS.out.standstill:
            apply_brake = max(apply_brake, CarControllerParams.ASCENT_STANDSTILL_MIN_BRAKE)
            cruise_hold = True
        elif accel >= 0.0:
          thr_gain = float(np.interp(v_ego, CarControllerParams.ASCENT_THROTTLE_GAIN_BP, CarControllerParams.ASCENT_THROTTLE_GAIN_V))
          apply_throttle = int(round(thr_cruise + accel * thr_gain))
          apply_rpm = int(round(rpm_cruise + accel * CarControllerParams.ASCENT_RPM_GAIN))
          apply_brake = CarControllerParams.BRAKE_MIN
        else:
          eb_accel = float(np.interp(v_ego, CarControllerParams.ASCENT_ENGINE_BRAKE_ACCEL_BP,
                                     CarControllerParams.ASCENT_ENGINE_BRAKE_ACCEL_V))
          apply_throttle = int(round(np.interp(accel, [eb_accel, 0.0],
                                               [CarControllerParams.THROTTLE_ENGINE_BRAKE, thr_cruise])))
          apply_rpm = int(round(np.interp(accel, [eb_accel, 0.0],
                                          [CarControllerParams.RPM_INACTIVE, rpm_cruise])))
          apply_brake = int(round(np.interp(accel, [-3.5, eb_accel],
                                            [CarControllerParams.ASCENT_BRAKE_MAX, CarControllerParams.BRAKE_MIN])))

        cruise_throttle = int(np.clip(apply_throttle, CarControllerParams.THROTTLE_MIN, thr_max))
        cruise_rpm = int(np.clip(apply_rpm, CarControllerParams.RPM_MIN, CarControllerParams.RPM_MAX))
        cruise_brake = int(np.clip(apply_brake, CarControllerParams.BRAKE_MIN, CarControllerParams.ASCENT_BRAKE_MAX))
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
      stock_aeb_active = bool(self.CP.openpilotLongitudinalControl and not (self.CP.flags & SubaruFlags.DISABLE_EYESIGHT) and
                              int(CS.es_brake_msg.get("AEB_Status", 0)) != 0)
      if stock_aeb_active and CC.longActive:
        # Never fight live factory EyeSight AEB with throttle
        cruise_throttle = CarControllerParams.THROTTLE_ENGINE_BRAKE
        cruise_rpm = CarControllerParams.RPM_INACTIVE

      if self.frame % 10 == 0:
        pcb_off = bool((self.CP.flags & SubaruFlags.DISABLE_EYESIGHT) or CS.out.carFaultedNonCritical or
                       CS.es_dashstatus_msg.get("PCB_Off", 0))
        can_sends.append(subarucan.create_es_dashstatus(self.packer, self.frame // 10, CS.es_dashstatus_msg, CC.enabled,
                                                        self.CP.openpilotLongitudinalControl, CC.longActive, hud_control.leadVisible,
                                                        CS.cruise_set_speed_cluster, (cruise_brake >= 70) or stock_aeb_active, pcb_off))

        can_sends.append(subarucan.create_es_lkas_state(self.packer, self.frame // 10, CS.es_lkas_state_msg, CC.enabled, hud_control.visualAlert,
                                                        hud_control.leftLaneVisible, hud_control.rightLaneVisible,
                                                        hud_control.leftLaneDepart, hud_control.rightLaneDepart))

        if self.CP.flags & SubaruFlags.SEND_INFOTAINMENT:
          can_sends.append(subarucan.create_es_infotainment(self.packer, self.frame // 10, CS.es_infotainment_msg, hud_control.visualAlert))

      if self.CP.openpilotLongitudinalControl:
        if self.frame % 2 == 0 and CS.brake_status_seen and not (self.CP.flags & SubaruFlags.DISABLE_EYESIGHT):
          # During live AEB pass genuine Bus 0 VDC ES_Brake feedback; otherwise mirror EyeSight's own request
          es_brake_to_cam = bool(CS.brake_status_msg.get("ES_Brake", 0)) if stock_aeb_active else bool(CS.es_brake_msg.get("Cruise_Brake_Active", 0))
          can_sends.append(subarucan.create_brake_status(self.packer, self.frame // 2, CS.brake_status_msg, es_brake_to_cam))

        if self.frame % 5 == 0:
          can_sends.append(subarucan.create_es_status(self.packer, self.frame // 5, CS.es_status_msg,
                                                      self.CP.openpilotLongitudinalControl, CC.longActive, cruise_rpm,
                                                      (cruise_brake >= 70) or (stock_aeb_active and CC.longActive), cruise_hold))

          can_sends.append(subarucan.create_es_brake(self.packer, self.frame // 5, CS.es_brake_msg,
                                                     self.CP.openpilotLongitudinalControl, CC.longActive, cruise_brake))

          can_sends.append(subarucan.create_es_distance(self.packer, self.frame // 5, CS.es_distance_msg, 0, pcm_cancel_cmd,
                                                        self.CP.openpilotLongitudinalControl, cruise_brake > 0, cruise_throttle))
      else:
        if self.icbm_enabled:
          can_sends.extend(IntelligentCruiseButtonManagementInterface.update_icbm(self, CS, CC_SP, self.packer, self.frame, pcm_cancel_cmd))
        elif pcm_cancel_cmd:
          if not (self.CP.flags & SubaruFlags.HYBRID):
            bus = CanBus.alt if self.CP.flags & SubaruFlags.GLOBAL_GEN2 else CanBus.main
            can_sends.append(subarucan.create_es_distance(self.packer, CS.es_distance_msg["COUNTER"] + 1, CS.es_distance_msg, bus, pcm_cancel_cmd))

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

    self.frame += 1
    return new_actuators, can_sends
