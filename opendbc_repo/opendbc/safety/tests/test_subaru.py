#!/usr/bin/env python3
import enum
import unittest

from opendbc.car.subaru.values import SubaruSafetyFlags
from opendbc.sunnypilot.car.subaru.values_ext import SubaruSafetyFlagsSP
from opendbc.car.structs import CarParams
import opendbc.safety.tests.common as common
from functools import partial
class SubaruMsg(enum.IntEnum):
  Brake_Pressure_L_R = 0x138
  Brake_Status       = 0x13c
  CruiseControl     = 0x240
  Throttle          = 0x40
  Brake_Pedal       = 0x139
  Steering_Torque   = 0x119
  Wheel_Speeds      = 0x13a
  ES_LKAS           = 0x122
  ES_Brake          = 0x220
  ES_Distance       = 0x221
  ES_Status         = 0x222
  ES_DashStatus     = 0x321
  ES_LKAS_State     = 0x322
  ES_Infotainment   = 0x323
SUBARU_MAIN_BUS = 0
SUBARU_ALT_BUS  = 1
SUBARU_CAM_BUS  = 2


def lkas_tx_msgs(alt_bus):
  return [[SubaruMsg.ES_LKAS,           SUBARU_MAIN_BUS],
          [SubaruMsg.ES_Distance,       alt_bus],
          [SubaruMsg.ES_DashStatus,     SUBARU_MAIN_BUS],
          [SubaruMsg.ES_LKAS_State,     SUBARU_MAIN_BUS],
          [SubaruMsg.ES_Infotainment,   SUBARU_MAIN_BUS]]


def fwd_blacklisted_addr():
  return {SUBARU_CAM_BUS: [SubaruMsg.ES_LKAS, SubaruMsg.ES_DashStatus, SubaruMsg.ES_LKAS_State, SubaruMsg.ES_Infotainment]}


class TestSubaruSafetyBase(common.CarSafetyTest):
  DBC = "subaru_global_2017_generated"
  SAFETY_MODEL = CarParams.SafetyModel.subaru

  RELAY_MALFUNCTION_ADDRS = {SUBARU_MAIN_BUS: (SubaruMsg.ES_LKAS, SubaruMsg.ES_DashStatus, SubaruMsg.ES_LKAS_State,
                                               SubaruMsg.ES_Infotainment)}
  FWD_BLACKLISTED_ADDRS = fwd_blacklisted_addr()

  MAX_RT_DELTA = 940

  DRIVER_TORQUE_ALLOWANCE = 60
  DRIVER_TORQUE_FACTOR = 50

  ALT_MAIN_BUS = SUBARU_MAIN_BUS

  INACTIVE_GAS = 1818

  def _torque_driver_msg(self, torque):
    values = {"Steer_Torque_Sensor": torque}
    return self.packer.make_can_msg_safety("Steering_Torque", 0, values)

  def _speed_msg(self, speed):
    values = {s: speed for s in ["FR", "FL", "RR", "RL"]}
    return self.packer.make_can_msg_safety("Wheel_Speeds", self.ALT_MAIN_BUS, values)

  def _user_brake_msg(self, brake):
    values = {"Brake": brake}
    return self.packer.make_can_msg_safety("Brake_Status", self.ALT_MAIN_BUS, values)

  def _user_gas_msg(self, gas):
    values = {"Throttle_Pedal": gas}
    return self.packer.make_can_msg_safety("Throttle", 0, values)

  def _pcm_status_msg(self, enable):
    values = {"Cruise_Activated": enable}
    return self.packer.make_can_msg_safety("CruiseControl", self.ALT_MAIN_BUS, values)

  def _lkas_button_msg(self, lkas_pressed=False, lkas_hud=0):
    values = {"LKAS_Dash_State": 2 if lkas_pressed else lkas_hud}
    return self.packer.make_can_msg_safety("ES_LKAS_State", SUBARU_CAM_BUS, values)

  def test_enable_control_allowed_with_mads_button(self):
    for enable_mads in (True, False):
      with self.subTest("enable_mads", mads_enabled=enable_mads):
        for mads_button_press in range(4):
          with self.subTest("mads_button_press", button_state=mads_button_press):
            self.safety.set_mads_params(enable_mads, False, False)

            self._rx(self._lkas_button_msg(False, mads_button_press))
            self.assertEqual(enable_mads and mads_button_press in range(1, 4),
                             self.safety.get_controls_allowed_lateral())

  def test_mads_button_reenable_after_disengage(self):
    # Verify lkas_hud=0 resets mads_button_press to NOT_PRESSED so a subsequent 0->1 re-enables MADS
    self.safety.set_mads_params(True, False, False)
    self._rx(self._lkas_button_msg(False, 1))
    self.assertTrue(self.safety.get_controls_allowed_lateral())

    # Simulate disengage (e.g. Gear not D heartbeat mismatch clearing controls_allowed_lateral)
    self.safety.set_controls_allowed_lateral(False)
    self._rx(self._lkas_button_msg(False, 0))
    self.assertFalse(self.safety.get_controls_allowed_lateral())

    # Pressing LKAS button again (0 -> 1) must produce a rising edge and re-enable lateral controls
    self._rx(self._lkas_button_msg(False, 1))
    self.assertTrue(self.safety.get_controls_allowed_lateral())
class TestSubaruStockLongitudinalSafetyBase(TestSubaruSafetyBase):
  def _cancel_msg(self, cancel, cruise_throttle=0):
    values = {"Cruise_Cancel": cancel, "Cruise_Throttle": cruise_throttle}
    return self.packer.make_can_msg_safety("ES_Distance", self.ALT_MAIN_BUS, values)

  def test_cancel_message(self):
    # test that we can only send the cancel message (ES_Distance) with inactive throttle (1818) and Cruise_Cancel=1
    for cancel in [True, False]:
      self._generic_limit_safety_check(partial(self._cancel_msg, cancel), self.INACTIVE_GAS, self.INACTIVE_GAS, 0, 2**12, 1, self.INACTIVE_GAS, cancel)
class TestSubaruTorqueSafetyBase(TestSubaruSafetyBase, common.DriverTorqueSteeringSafetyTest, common.SteerRequestCutSafetyTest):
  MAX_RATE_UP = 50
  MAX_RATE_DOWN = 70
  MAX_TORQUE_LOOKUP = [0], [2047]

  # Safety around steering req bit
  MIN_VALID_STEERING_FRAMES = 7
  MAX_INVALID_STEERING_FRAMES = 1
  STEER_STEP = 2

  def _torque_cmd_msg(self, torque, steer_req=1):
    values = {"LKAS_Output": torque, "LKAS_Request": steer_req}
    return self.packer.make_can_msg_safety("ES_LKAS", SUBARU_MAIN_BUS, values)
class TestSubaruGen1TorqueStockLongitudinalSafety(TestSubaruStockLongitudinalSafetyBase, TestSubaruTorqueSafetyBase):
  TX_MSGS = lkas_tx_msgs(SUBARU_MAIN_BUS)
class TestSubaruGen1TorqueStopAndGoSafety(TestSubaruGen1TorqueStockLongitudinalSafety):
  _safety_param_sp = SubaruSafetyFlagsSP.STOP_AND_GO

  TX_MSGS = lkas_tx_msgs(SUBARU_MAIN_BUS) + [[SubaruMsg.Throttle, SUBARU_CAM_BUS], [SubaruMsg.Brake_Pedal, SUBARU_CAM_BUS]]
  RELAY_MALFUNCTION_ADDRS = {**TestSubaruSafetyBase.RELAY_MALFUNCTION_ADDRS, SUBARU_CAM_BUS: (SubaruMsg.Throttle, SubaruMsg.Brake_Pedal)}
  FWD_BLACKLISTED_ADDRS = {**fwd_blacklisted_addr(), SUBARU_MAIN_BUS: [SubaruMsg.Throttle, SubaruMsg.Brake_Pedal]}


class TestSubaruGen1TorqueIcbmSafety(TestSubaruGen1TorqueStockLongitudinalSafety):
  _safety_param_sp = SubaruSafetyFlagsSP.ICBM

  RELAY_MALFUNCTION_ADDRS = {SUBARU_MAIN_BUS: (SubaruMsg.ES_LKAS, SubaruMsg.ES_Distance, SubaruMsg.ES_DashStatus,
                                               SubaruMsg.ES_LKAS_State, SubaruMsg.ES_Infotainment)}
  FWD_BLACKLISTED_ADDRS = {SUBARU_CAM_BUS: [SubaruMsg.ES_LKAS, SubaruMsg.ES_Distance, SubaruMsg.ES_DashStatus,
                                            SubaruMsg.ES_LKAS_State, SubaruMsg.ES_Infotainment]}

  def _es_distance_msg(self, bus=SUBARU_MAIN_BUS, **overrides):
    values = {
      "Cruise_Throttle": 2900,
      "Cruise_Brake_Active": 0,
      "Cruise_Fault": 0,
      "Cruise_EPB": 0,
      "Close_Distance": 2.0,
      "Cruise_Cancel": 0,
      "Cruise_Set": 0,
      "Cruise_Resume": 0,
      "Signal6": 0,
    }
    values.update(overrides)
    return self.packer.make_can_msg_safety("ES_Distance", bus, values)

  def test_icbm_es_distance_passthrough_and_buttons(self):
    # Before any Bus 2 ES_Distance RX, non-cancel TX must be blocked
    self.safety.set_controls_allowed(True)
    self.assertFalse(self._tx(self._es_distance_msg(SUBARU_MAIN_BUS)))

    # Receive live EyeSight ES_Distance on Bus 2
    self.assertTrue(self._rx(self._es_distance_msg(SUBARU_CAM_BUS, COUNTER=1, Cruise_Throttle=2900)))

    # Unmodified passthrough allowed whether controls_allowed is True or False
    for allowed in (False, True):
      self.safety.set_controls_allowed(allowed)
      self.assertTrue(self._tx(self._es_distance_msg(SUBARU_MAIN_BUS, Cruise_Throttle=2900)))

    # Button injection blocked when controls_allowed is False
    self.safety.set_controls_allowed(False)
    self.assertFalse(self._tx(self._es_distance_msg(SUBARU_MAIN_BUS, Cruise_Throttle=2900, Cruise_Resume=1)))
    self.assertFalse(self._tx(self._es_distance_msg(SUBARU_MAIN_BUS, Cruise_Throttle=2900, Cruise_Set=1)))

    # Button injection allowed when controls_allowed is True and non-button bytes match Bus 2
    self.safety.set_controls_allowed(True)
    self.assertTrue(self._tx(self._es_distance_msg(SUBARU_MAIN_BUS, Cruise_Throttle=2900, Cruise_Resume=1)))
    self.assertTrue(self._tx(self._es_distance_msg(SUBARU_MAIN_BUS, Cruise_Throttle=2900, Cruise_Set=1)))

    # Simultaneous Set + Resume must be blocked
    self.assertFalse(self._tx(self._es_distance_msg(SUBARU_MAIN_BUS, Cruise_Throttle=2900, Cruise_Set=1, Cruise_Resume=1)))

    # Modifying Cruise_Cancel with active throttle must be blocked
    self.assertFalse(self._tx(self._es_distance_msg(SUBARU_MAIN_BUS, Cruise_Throttle=2900, Cruise_Cancel=1)))

    # Any unauthorized edit to throttle, brake_active, fault, EPB, distance, or Signal6 must be blocked
    for field, bad_val in [
      ("Cruise_Throttle", 2901),
      ("Cruise_Throttle", 2899),
      ("Cruise_Brake_Active", 1),
      ("Cruise_Fault", 1),
      ("Cruise_EPB", 1),
      ("Close_Distance", 3.0),
      ("Signal6", 1),
    ]:
      with self.subTest(field=field, bad_val=bad_val):
        self.assertFalse(self._tx(self._es_distance_msg(SUBARU_MAIN_BUS, **{field: bad_val})))
        self.assertFalse(self._tx(self._es_distance_msg(SUBARU_MAIN_BUS, Cruise_Resume=1, **{field: bad_val})))

    # 2-slot RX ring absorbs 100 Hz <-> 20 Hz scheduling jitter without allowing unseen values
    self.assertTrue(self._rx(self._es_distance_msg(SUBARU_CAM_BUS, COUNTER=2, Cruise_Throttle=2910)))
    self.assertTrue(self._tx(self._es_distance_msg(SUBARU_MAIN_BUS, Cruise_Throttle=2900, Cruise_Resume=1)))
    self.assertTrue(self._tx(self._es_distance_msg(SUBARU_MAIN_BUS, Cruise_Throttle=2910, Cruise_Resume=1)))
    self.assertFalse(self._tx(self._es_distance_msg(SUBARU_MAIN_BUS, Cruise_Throttle=2905, Cruise_Resume=1)))

    # Stale Bus 2 ES_Distance (>250 ms) must expire and be blocked even for verbatim passthrough
    self.safety.set_timer(200000)
    self.assertTrue(self._tx(self._es_distance_msg(SUBARU_MAIN_BUS, Cruise_Throttle=2910)))
    self.safety.set_timer(260000)
    self.assertFalse(self._tx(self._es_distance_msg(SUBARU_MAIN_BUS, Cruise_Throttle=2910)))
    self.assertFalse(self._tx(self._es_distance_msg(SUBARU_MAIN_BUS, Cruise_Throttle=2910, Cruise_Resume=1)))


class TestSubaruGen1TorqueIcbmStopAndGoSafety(TestSubaruGen1TorqueIcbmSafety):
  _safety_param_sp = SubaruSafetyFlagsSP.ICBM | SubaruSafetyFlagsSP.STOP_AND_GO

  TX_MSGS = lkas_tx_msgs(SUBARU_MAIN_BUS) + [[SubaruMsg.Throttle, SUBARU_CAM_BUS], [SubaruMsg.Brake_Pedal, SUBARU_CAM_BUS]]
  RELAY_MALFUNCTION_ADDRS = {**TestSubaruGen1TorqueIcbmSafety.RELAY_MALFUNCTION_ADDRS,
                             SUBARU_CAM_BUS: (SubaruMsg.Throttle, SubaruMsg.Brake_Pedal)}
  FWD_BLACKLISTED_ADDRS = {**TestSubaruGen1TorqueIcbmSafety.FWD_BLACKLISTED_ADDRS,
                           SUBARU_MAIN_BUS: [SubaruMsg.Throttle, SubaruMsg.Brake_Pedal]}


class TestSubaruGen1TorqueLongitudinalSafety(TestSubaruTorqueSafetyBase, common.LongitudinalGasBrakeSafetyTest):
  SAFETY_PARAM = SubaruSafetyFlags.LONG

  TX_MSGS = lkas_tx_msgs(SUBARU_MAIN_BUS) + [
    [SubaruMsg.ES_Brake, SUBARU_MAIN_BUS],
    [SubaruMsg.ES_Status, SUBARU_MAIN_BUS],
    [SubaruMsg.Brake_Pressure_L_R, SUBARU_CAM_BUS],
    [SubaruMsg.Brake_Status, SUBARU_CAM_BUS],
    [SubaruMsg.Throttle, SUBARU_CAM_BUS],
  ]
  RELAY_MALFUNCTION_ADDRS = {
    SUBARU_MAIN_BUS: (SubaruMsg.ES_LKAS, SubaruMsg.ES_Brake, SubaruMsg.ES_Distance,
                      SubaruMsg.ES_Status, SubaruMsg.ES_DashStatus, SubaruMsg.ES_LKAS_State,
                      SubaruMsg.ES_Infotainment),
    SUBARU_CAM_BUS: (SubaruMsg.Brake_Pressure_L_R, SubaruMsg.Brake_Status, SubaruMsg.Throttle),
  }
  FWD_BLACKLISTED_ADDRS = {
    SUBARU_CAM_BUS: [SubaruMsg.ES_LKAS, SubaruMsg.ES_Brake, SubaruMsg.ES_Distance,
                     SubaruMsg.ES_Status, SubaruMsg.ES_DashStatus, SubaruMsg.ES_LKAS_State,
                     SubaruMsg.ES_Infotainment],
    SUBARU_MAIN_BUS: [SubaruMsg.Brake_Pressure_L_R, SubaruMsg.Brake_Status, SubaruMsg.Throttle],
  }

  MIN_GAS = 808
  MAX_GAS = 3600  # at default speed (0 m/s); scales up to 5000 at >= 30 m/s
  INACTIVE_GAS = 1818
  MIN_POSSIBLE_GAS = 0
  MAX_POSSIBLE_GAS = 8191

  MIN_BRAKE = 0
  MAX_BRAKE = 800
  MAX_POSSIBLE_BRAKE = 1200

  MAX_RPM = 3600
  INACTIVE_RPM = 0

  def _send_gas_msg(self, gas, signal2=1):
    values = {"Cruise_Throttle": gas, "Signal2": signal2, "Cruise_Brake_Active": 0, "Cruise_Cancel": 0}
    return self.packer.make_can_msg_safety("ES_Distance", SUBARU_MAIN_BUS, values)

  def test_es_distance_signal2_top_bits(self):
    # Upper 3 bits of the 16-bit throttle word (Signal2) must be 1 under openpilot longitudinal
    for controls_allowed in (False, True):
      self.safety.set_controls_allowed(controls_allowed)
      gases = (self.INACTIVE_GAS, self.MAX_GAS) if controls_allowed else (self.INACTIVE_GAS,)
      for gas in gases:
        for signal2 in range(8):
          self.assertEqual(signal2 == 1, self._tx(self._send_gas_msg(gas, signal2)), (controls_allowed, gas, signal2))

  def _send_brake_msg(self, brake):
    values = {"Brake_Pressure": brake, "AEB_Status": 0, "Cruise_Brake_Active": 0}
    return self.packer.make_can_msg_safety("ES_Brake", SUBARU_MAIN_BUS, values)

  def _send_status_msg(self, rpm, cruise_hold=0):
    values = {"Cruise_RPM": rpm, "Cruise_Hold": cruise_hold}
    return self.packer.make_can_msg_safety("ES_Status", SUBARU_MAIN_BUS, values)

  def _set_speed_ms(self, speed_ms):
    for _ in range(common.MAX_SAMPLE_VALS):
      self._rx(self._speed_msg(speed_ms * 3.6))

  def test_speed_dependent_max_gas(self):
    self.safety.set_controls_allowed(True)
    for speed_ms, expected_max_gas in [
      (0.0, 3600),
      (10.0, 3600),
      (15.0, 3600),
      (22.5, 4300),
      (30.0, 5000),
      (35.0, 5000),
    ]:
      with self.subTest(speed_ms=speed_ms, expected_max_gas=expected_max_gas):
        self._set_speed_ms(speed_ms)
        # Allow small 0.057 kph wheel-speed quantization tolerance (+/- 1 throttle count) on interpolated midpoint
        self.assertTrue(self._tx(self._send_gas_msg(expected_max_gas - 2)))
        self.assertFalse(self._tx(self._send_gas_msg(expected_max_gas + 2)))
        self.assertFalse(self._tx(self._send_gas_msg(5001)))

  def test_aeb_and_brake_active_safety(self):
    for controls_allowed in (False, True):
      self.safety.set_controls_allowed(controls_allowed)
      # Forged AEB status must always be blocked
      for aeb in (1, 8, 15):
        msg = self.packer.make_can_msg_safety("ES_Brake", SUBARU_MAIN_BUS,
                                              {"Brake_Pressure": 0, "AEB_Status": aeb, "Cruise_Brake_Active": 0})
        self.assertFalse(self._tx(msg))

      # Cruise_Brake_Active only allowed when longitudinal is allowed
      es_brk_active = self.packer.make_can_msg_safety("ES_Brake", SUBARU_MAIN_BUS,
                                                      {"Brake_Pressure": 0, "AEB_Status": 0, "Cruise_Brake_Active": 1})
      es_dist_active = self.packer.make_can_msg_safety("ES_Distance", SUBARU_MAIN_BUS,
                                                       {"Cruise_Throttle": self.INACTIVE_GAS, "Signal2": 1, "Cruise_Brake_Active": 1, "Cruise_Cancel": 0})
      self.assertEqual(controls_allowed, self._tx(es_brk_active))
      self.assertEqual(controls_allowed, self._tx(es_dist_active))

  def test_es_status_rpm_and_hold(self):
    self._generic_limit_safety_check(self._send_status_msg, 0, self.MAX_RPM, 0, 5000, 1, self.INACTIVE_RPM)
    for controls_allowed in (False, True):
      self.safety.set_controls_allowed(controls_allowed)
      self.assertEqual(controls_allowed, self._tx(self._send_status_msg(0, cruise_hold=1)))

  def test_cancel_always_allowed(self):
    for controls_allowed in (False, True):
      self.safety.set_controls_allowed(controls_allowed)
      msg = self.packer.make_can_msg_safety("ES_Distance", SUBARU_MAIN_BUS,
                                            {"Cruise_Throttle": self.INACTIVE_GAS, "Cruise_Cancel": 1, "Cruise_Brake_Active": 0})
      self.assertTrue(self._tx(msg))

  def test_cruise_epb_blocked_while_moving(self):
    self.safety.set_controls_allowed(True)
    # Moving: Cruise_EPB=1 must be blocked for both long and cancel frames
    self._rx(self._speed_msg(10.0))
    self.assertFalse(self._tx(self.packer.make_can_msg_safety("ES_Distance", SUBARU_MAIN_BUS,
                                                              {"Cruise_Throttle": self.INACTIVE_GAS, "Signal2": 1, "Cruise_EPB": 1})))
    self.assertFalse(self._tx(self.packer.make_can_msg_safety("ES_Distance", SUBARU_MAIN_BUS,
                                                              {"Cruise_Throttle": self.INACTIVE_GAS, "Signal2": 1, "Cruise_Cancel": 1, "Cruise_EPB": 1})))
    # Standstill: Cruise_EPB=1 allowed under valid_long
    self._rx(self._speed_msg(0.0))
    self.assertTrue(self._tx(self.packer.make_can_msg_safety("ES_Distance", SUBARU_MAIN_BUS,
                                                             {"Cruise_Throttle": self.INACTIVE_GAS, "Signal2": 1, "Cruise_EPB": 1})))

  def test_forged_set_resume_blocked_and_fresh_driver_press_allowed(self):
    # Forged Cruise_Set / Cruise_Resume must be blocked both disengaged and engaged when Bus 2 didn't press them
    for allowed in (False, True):
      self.safety.set_controls_allowed(allowed)
      for btn in ("Cruise_Set", "Cruise_Resume"):
        self.assertFalse(self._tx(self.packer.make_can_msg_safety("ES_Distance", SUBARU_MAIN_BUS,
                                                                  {"Cruise_Throttle": self.INACTIVE_GAS, "Signal2": 1, btn: 1})))
        self.assertFalse(self._tx(self.packer.make_can_msg_safety("ES_Distance", SUBARU_MAIN_BUS,
                                                                  {"Cruise_Throttle": self.INACTIVE_GAS, "Signal2": 1, "Cruise_Cancel": 1, btn: 1})))

    # Receive genuine Bus 2 driver press (Cruise_Resume=1) at t=1_000_000 us
    self.safety.set_timer(1000000)
    self.assertTrue(self._rx(self.packer.make_can_msg_safety("ES_Distance", SUBARU_CAM_BUS,
                                                             {"Cruise_Throttle": 1818, "Signal2": 1, "Cruise_Resume": 1})))
    # Mirroring Cruise_Resume=1 works within 250 ms (even disengaged to engage ACC); forging Cruise_Set=1 stays blocked
    self.safety.set_controls_allowed(False)
    self.safety.set_timer(1200000)
    self.assertTrue(self._tx(self.packer.make_can_msg_safety("ES_Distance", SUBARU_MAIN_BUS,
                                                             {"Cruise_Throttle": self.INACTIVE_GAS, "Signal2": 1, "Cruise_Resume": 1})))
    self.assertFalse(self._tx(self.packer.make_can_msg_safety("ES_Distance", SUBARU_MAIN_BUS,
                                                              {"Cruise_Throttle": self.INACTIVE_GAS, "Signal2": 1, "Cruise_Set": 1})))
    # After 250 ms without fresh Bus 2 RX, buffered driver press expires and is blocked
    self.safety.set_timer(1260000)
    self.assertFalse(self._tx(self.packer.make_can_msg_safety("ES_Distance", SUBARU_MAIN_BUS,
                                                              {"Cruise_Throttle": self.INACTIVE_GAS, "Signal2": 1, "Cruise_Resume": 1})))

  def test_ring_buffer_freshness_expiry_and_wraparound(self):
    def make_bs(bus, es_brk=0):
      return self.packer.make_can_msg_safety("Brake_Status", bus, {
        "Signal1": 0x123456789, "ES_Brake": es_brk, "Signal2": 4, "Brake": 0, "Signal3": 0,
      })

    def make_thr(bus, pedal=0, cruise=15, combo=15):
      return self.packer.make_can_msg_safety("Throttle", bus, {
        "Signal1": 3, "Engine_RPM": 1800, "Neutral": 0, "Throttle_Pedal": pedal,
        "Throttle_Cruise": cruise, "Throttle_Combo": combo, "Signal3": 5, "Off_Accel": 1,
      })

    def make_bp(bus, b1=20, b2=20):
      return self.packer.make_can_msg_safety("Brake_Pressure_L_R", bus, {
        "Signal1": 0, "Steering_Angle": -12.3, "Signal2": 0xFFFE, "Brake_1": b1, "Brake_2": b2,
      })

    # Verify 32-bit microsecond timer wraparound works within 250 ms and expires past 250 ms
    self.safety.set_timer(0xFFFFFE00)
    self.assertTrue(self._rx(make_bs(SUBARU_MAIN_BUS, es_brk=1)))
    self.assertTrue(self._rx(make_bp(SUBARU_MAIN_BUS, b1=30, b2=30)))
    self.assertTrue(self._rx(make_thr(SUBARU_MAIN_BUS, pedal=0, cruise=10, combo=10)))

    # 768 us later across uint32 wraparound -> fresh and allowed
    self.safety.set_timer(0x00000100)
    self.safety.set_controls_allowed(False)
    self.assertTrue(self._tx(make_bs(SUBARU_CAM_BUS, es_brk=0)))
    self.assertTrue(self._tx(make_bp(SUBARU_CAM_BUS, b1=5, b2=5)))
    self.assertTrue(self._tx(make_thr(SUBARU_CAM_BUS, pedal=0, cruise=42, combo=42)))

    # >250 ms later -> expired and blocked (no stale Brake_Status, Brake_Pressure_L_R, or Throttle replay)
    self.safety.set_timer(260000)
    self.safety.set_controls_allowed(True)
    self.assertFalse(self._tx(make_bs(SUBARU_CAM_BUS, es_brk=0)))
    self.assertFalse(self._tx(make_bp(SUBARU_CAM_BUS, b1=5, b2=5)))
    self.assertFalse(self._tx(make_thr(SUBARU_CAM_BUS, pedal=0, cruise=42, combo=42)))

  def test_brake_status_es_brake_mirror_safety(self):
    def make_bs(bus, **overrides):
      vals = {"Signal1": 0x123456789, "ES_Brake": 0, "Signal2": 4, "Brake": 0, "Signal3": 0}
      vals.update(overrides)
      return self.packer.make_can_msg_safety("Brake_Status", bus, vals)

    # Blocked before any Bus 0 Brake_Status RX
    self.safety.set_controls_allowed(True)
    self.assertFalse(self._tx(make_bs(SUBARU_CAM_BUS)))

    # Receive live Bus 0 Brake_Status with ES_Brake=1
    self.assertTrue(self._rx(make_bs(SUBARU_MAIN_BUS, ES_Brake=1)))

    # Mirroring to Bus 2 with ES_Brake=0/1 and VDC active brake bits (Signal1 bits 2..3 = 0x0 or 0xC) allowed
    for allowed in (False, True):
      self.safety.set_controls_allowed(allowed)
      self.assertTrue(self._tx(make_bs(SUBARU_CAM_BUS, ES_Brake=0)))
      self.assertTrue(self._tx(make_bs(SUBARU_CAM_BUS, ES_Brake=1)))
      self.assertTrue(self._tx(make_bs(SUBARU_CAM_BUS, ES_Brake=0, Signal1=(0x123456789 & ~0xC))))
      self.assertTrue(self._tx(make_bs(SUBARU_CAM_BUS, ES_Brake=1, Signal1=(0x123456789 | 0xC))))

    # Modifying driver Brake pedal bit, partial Signal1 bits 2..3 (0x4), or any other field must be blocked
    self.safety.set_controls_allowed(True)
    for field, bad_val in [("Brake", 1), ("Signal1", 0x12345678A), ("Signal1", (0x123456789 & ~0xC) | 0x4), ("Signal2", 3), ("Signal3", 1)]:
      with self.subTest(field=field, bad_val=bad_val):
        self.assertFalse(self._tx(make_bs(SUBARU_CAM_BUS, **{field: bad_val})))

    # 4-slot RX ring absorbs 50 Hz scheduling jitter
    self.assertTrue(self._rx(make_bs(SUBARU_MAIN_BUS, Signal1=0x222222222, ES_Brake=0)))
    self.assertTrue(self._tx(make_bs(SUBARU_CAM_BUS, Signal1=0x123456789, ES_Brake=0)))
    self.assertTrue(self._tx(make_bs(SUBARU_CAM_BUS, Signal1=0x222222222, ES_Brake=1)))
    self.assertFalse(self._tx(make_bs(SUBARU_CAM_BUS, Signal1=0x333333333, ES_Brake=0)))

  def test_brake_pressure_camera_echo_safety(self):
    def make_bp(bus, **overrides):
      vals = {"Signal1": 0, "Steering_Angle": 15.6, "Signal2": 0x0005, "Brake_1": 35, "Brake_2": 34}
      vals.update(overrides)
      return self.packer.make_can_msg_safety("Brake_Pressure_L_R", bus, vals)

    # Blocked before any Bus 0 Brake_Pressure_L_R RX
    self.safety.set_controls_allowed(True)
    self.assertFalse(self._tx(make_bp(SUBARU_CAM_BUS)))

    # Receive live Bus 0 Brake_Pressure_L_R
    self.assertTrue(self._rx(make_bp(SUBARU_MAIN_BUS, Brake_1=35, Brake_2=34)))

    # Editing only Brake_1/Brake_2 within 0..80 bar or passing Bus 0 verbatim allowed regardless of controls_allowed
    for allowed in (False, True):
      self.safety.set_controls_allowed(allowed)
      self.assertTrue(self._tx(make_bp(SUBARU_CAM_BUS, Brake_1=0, Brake_2=0)))
      self.assertTrue(self._tx(make_bp(SUBARU_CAM_BUS, Brake_1=25, Brake_2=25)))
      self.assertTrue(self._tx(make_bp(SUBARU_CAM_BUS, Brake_1=80, Brake_2=80)))

    # Synthetic pressure >80 bar blocked, while verbatim Bus 0 >80 bar (e.g. driver panic brake) is allowed
    self.assertFalse(self._tx(make_bp(SUBARU_CAM_BUS, Brake_1=81, Brake_2=80)))
    self.assertTrue(self._rx(make_bp(SUBARU_MAIN_BUS, Brake_1=120, Brake_2=120)))
    self.assertTrue(self._tx(make_bp(SUBARU_CAM_BUS, Brake_1=120, Brake_2=120)))
    self.assertFalse(self._tx(make_bp(SUBARU_CAM_BUS, Brake_1=119, Brake_2=120)))

    # Tampering with Steering_Angle, Signal1, or Signal2 must be blocked
    self.safety.set_controls_allowed(True)
    for field, bad_val in [("Steering_Angle", 15.7), ("Signal1", 1), ("Signal2", 0x0006)]:
      with self.subTest(field=field, bad_val=bad_val):
        self.assertFalse(self._tx(make_bp(SUBARU_CAM_BUS, **{field: bad_val})))

  def test_throttle_camera_echo_safety(self):
    def make_thr(bus, **overrides):
      vals = {
        "Signal1": 3, "Engine_RPM": 1800, "Neutral": 0, "Throttle_Pedal": 0,
        "Throttle_Cruise": 10, "Throttle_Combo": 10, "Signal3": 5, "Off_Accel": 1,
      }
      vals.update(overrides)
      return self.packer.make_can_msg_safety("Throttle", bus, vals)

    # Blocked before any Bus 0 Throttle RX
    self.safety.set_controls_allowed(True)
    self.assertFalse(self._tx(make_thr(SUBARU_CAM_BUS)))

    # Receive live Bus 0 Throttle frame
    self.assertTrue(self._rx(make_thr(SUBARU_MAIN_BUS, Throttle_Pedal=0, Throttle_Cruise=10, Throttle_Combo=10)))

    # Editing only Throttle_Cruise / Throttle_Combo allowed regardless of controls_allowed
    for allowed in (False, True):
      self.safety.set_controls_allowed(allowed)
      self.assertTrue(self._tx(make_thr(SUBARU_CAM_BUS, Throttle_Cruise=52, Throttle_Combo=52)))

    # Tampering with Engine_RPM, Neutral, Signal1, Signal3, or Off_Accel must be blocked
    self.safety.set_controls_allowed(True)
    for field, bad_val in [("Engine_RPM", 1801), ("Neutral", 1), ("Signal1", 4), ("Signal3", 6), ("Off_Accel", 2)]:
      with self.subTest(field=field, bad_val=bad_val):
        self.assertFalse(self._tx(make_thr(SUBARU_CAM_BUS, **{field: bad_val})))

    # Standstill hold release tap (Throttle_Pedal=5) allowed only when controls_allowed & speed < 2 m/s & driver pedal=0
    self._set_speed_ms(0.0)
    self.safety.set_controls_allowed(True)
    self.assertTrue(self._tx(make_thr(SUBARU_CAM_BUS, Throttle_Pedal=5, Throttle_Combo=5)))
    self.assertFalse(self._tx(make_thr(SUBARU_CAM_BUS, Throttle_Pedal=6, Throttle_Combo=6)))
    self.safety.set_controls_allowed(False)
    self.assertFalse(self._tx(make_thr(SUBARU_CAM_BUS, Throttle_Pedal=5, Throttle_Combo=5)))

    # Above 2 m/s, forged Throttle_Pedal=5 is blocked
    self._set_speed_ms(5.0)
    self.safety.set_controls_allowed(True)
    self.assertFalse(self._tx(make_thr(SUBARU_CAM_BUS, Throttle_Pedal=5, Throttle_Combo=5)))

    # When driver presses gas, flush all 4 ring slots so old pedal=0 frames are evicted; pedal cannot be altered
    for cnt in range(1, 5):
      self.assertTrue(self._rx(make_thr(SUBARU_MAIN_BUS, COUNTER=cnt, Throttle_Pedal=40, Throttle_Cruise=0, Throttle_Combo=40)))
    self.assertTrue(self._tx(make_thr(SUBARU_CAM_BUS, Throttle_Pedal=40, Throttle_Cruise=25, Throttle_Combo=40)))
    self.assertFalse(self._tx(make_thr(SUBARU_CAM_BUS, Throttle_Pedal=0, Throttle_Cruise=25, Throttle_Combo=25)))

  def test_stock_aeb_fwd_handoff_safety(self):
    es_brk_cnt = 0
    lkas_cnt = 0

    def make_es_brake(bus, bp=1500, aeb=8, cba=1, cbl=1, ca=0):
      nonlocal es_brk_cnt
      if bus == SUBARU_CAM_BUS:
        es_brk_cnt = (es_brk_cnt + 1) % 16
      return self.packer.make_can_msg_safety("ES_Brake", bus, {
        "COUNTER": es_brk_cnt, "Brake_Pressure": bp, "AEB_Status": aeb,
        "Cruise_Brake_Active": cba, "Cruise_Brake_Lights": cbl, "Cruise_Activated": ca,
      })

    def make_lkas_state(alert=0, alert_msg=0):
      nonlocal lkas_cnt
      lkas_cnt = (lkas_cnt + 1) % 16
      return self.packer.make_can_msg_safety("ES_LKAS_State", SUBARU_CAM_BUS, {
        "COUNTER": lkas_cnt, "LKAS_Alert": alert, "LKAS_Alert_Msg": alert_msg,
      })

    def make_bs(bus, es_brk=0):
      return self.packer.make_can_msg_safety("Brake_Status", bus, {
        "Signal1": 0x123456789, "ES_Brake": es_brk, "Signal2": 4, "Brake": 0, "Signal3": 0,
      })

    def make_bp(bus, b1=0, b2=0):
      return self.packer.make_can_msg_safety("Brake_Pressure_L_R", bus, {
        "Signal1": 0, "Steering_Angle": 0.0, "Signal2": 0, "Brake_1": b1, "Brake_2": b2,
      })

    def make_thr(bus):
      return self.packer.make_can_msg_safety("Throttle", bus, {
        "Signal1": 3, "Engine_RPM": 1800, "Neutral": 0, "Throttle_Pedal": 0,
        "Throttle_Cruise": 10, "Throttle_Combo": 10, "Signal3": 5, "Off_Accel": 1,
      })

    # Prime Bus 0 Brake_Status, Brake_Pressure_L_R & Throttle and engage cruise (controls_allowed=True)
    self.assertTrue(self._rx(self._pcm_status_msg(True)))
    self.assertTrue(self._rx(make_bs(SUBARU_MAIN_BUS, es_brk=0)))
    self.assertTrue(self._rx(make_bp(SUBARU_MAIN_BUS, b1=10, b2=10)))
    self.assertTrue(self._rx(make_thr(SUBARU_MAIN_BUS)))
    self.safety.set_controls_allowed(True)

    # Normal operation: Panda blocks all 3 ES longitudinal msgs (Bus 2->0) and Bus 0->2 echoes; openpilot TX allowed
    for addr in (SubaruMsg.ES_Brake, SubaruMsg.ES_Distance, SubaruMsg.ES_Status):
      self.assertEqual(-1, self.safety.safety_fwd_hook(SUBARU_CAM_BUS, addr))
    for addr in (SubaruMsg.Brake_Pressure_L_R, SubaruMsg.Brake_Status, SubaruMsg.Throttle):
      self.assertEqual(-1, self.safety.safety_fwd_hook(SUBARU_MAIN_BUS, addr))
    self.assertTrue(self._tx(self._send_brake_msg(200)))
    self.assertTrue(self._tx(self._send_gas_msg(2200)))
    self.assertTrue(self._tx(self._send_status_msg(1500)))

    # Forged AEB TX from openpilot is always blocked
    self.assertFalse(self._tx(make_es_brake(SUBARU_MAIN_BUS, bp=1500, aeb=8)))

    # Ordinary EyeSight ACC braking while cruise is engaged (no FCW, AEB_Status=0) must NOT trigger AEB handoff
    self.assertTrue(self._rx(make_es_brake(SUBARU_CAM_BUS, bp=500, aeb=0, cba=1, ca=1)))
    self.assertEqual(-1, self.safety.safety_fwd_hook(SUBARU_CAM_BUS, SubaruMsg.ES_Brake))
    self.assertTrue(self._tx(self._send_brake_msg(200)))

    # Trigger 1: Live AEB_Status=8 with Brake_Pressure=1500 (>= op 200) -> atomic hardware handoff of all 6 messages
    self.assertTrue(self._rx(make_es_brake(SUBARU_CAM_BUS, bp=1500, aeb=8, cba=1, cbl=1, ca=0)))
    for addr in (SubaruMsg.ES_Brake, SubaruMsg.ES_Distance, SubaruMsg.ES_Status):
      self.assertEqual(SUBARU_MAIN_BUS, self.safety.safety_fwd_hook(SUBARU_CAM_BUS, addr))
    for addr in (SubaruMsg.Brake_Pressure_L_R, SubaruMsg.Brake_Status, SubaruMsg.Throttle):
      self.assertEqual(SUBARU_CAM_BUS, self.safety.safety_fwd_hook(SUBARU_MAIN_BUS, addr))
    # Openpilot TX to all 6 messages blocked while hardware AEB forwarding is active
    self.assertFalse(self._tx(self._send_brake_msg(200)))
    self.assertFalse(self._tx(self._send_gas_msg(1818)))
    self.assertFalse(self._tx(self._send_status_msg(0)))
    self.assertFalse(self._tx(make_bp(SUBARU_CAM_BUS, b1=10, b2=10)))
    self.assertFalse(self._tx(make_bs(SUBARU_CAM_BUS, es_brk=1)))
    self.assertFalse(self._tx(make_thr(SUBARU_CAM_BUS)))

    # Holds latch while AEB_Status clears if camera brake (300) still exceeds openpilot brake (200)
    self.assertTrue(self._rx(make_es_brake(SUBARU_CAM_BUS, bp=300, aeb=0, cba=1, cbl=1, ca=0)))
    self.assertEqual(SUBARU_MAIN_BUS, self.safety.safety_fwd_hook(SUBARU_CAM_BUS, SubaruMsg.ES_Brake))

    # Releases cleanly once AEB clears and camera brake drops <= openpilot brake (150 <= 200)
    self.assertTrue(self._rx(make_es_brake(SUBARU_CAM_BUS, bp=150, aeb=0, cba=1, cbl=0, ca=0)))
    for addr in (SubaruMsg.ES_Brake, SubaruMsg.ES_Distance, SubaruMsg.ES_Status):
      self.assertEqual(-1, self.safety.safety_fwd_hook(SUBARU_CAM_BUS, addr))
    self.assertTrue(self._tx(self._send_brake_msg(200)))

    # Trigger 2: FCW alert (LKAS_Alert=1) with AEB_Status=0 and pre-charge brake (250 >= 200) latches AEB handoff
    self.assertTrue(self._rx(make_lkas_state(alert=1)))
    self.assertTrue(self._rx(make_es_brake(SUBARU_CAM_BUS, bp=250, aeb=0, cba=1, cbl=0, ca=0)))
    self.assertEqual(SUBARU_MAIN_BUS, self.safety.safety_fwd_hook(SUBARU_CAM_BUS, SubaruMsg.ES_Brake))
    self.assertTrue(self._rx(make_lkas_state(alert=0)))
    self.assertTrue(self._rx(make_es_brake(SUBARU_CAM_BUS, bp=0, aeb=0, cba=0, cbl=0, ca=0)))
    self.assertEqual(-1, self.safety.safety_fwd_hook(SUBARU_CAM_BUS, SubaruMsg.ES_Brake))

    # Trigger 3: Pre-charge braking while cruise is OFF (AEB_Status=0, LKAS_Alert=0, Cruise_Brake_Active=1)
    self.assertTrue(self._rx(self._pcm_status_msg(False)))
    self.assertFalse(self._tx(self._send_brake_msg(100)))  # disengaged -> op subaru_brake resets to 0
    self.assertTrue(self._rx(make_es_brake(SUBARU_CAM_BUS, bp=80, aeb=0, cba=1, cbl=0, ca=0)))
    self.assertEqual(SUBARU_MAIN_BUS, self.safety.safety_fwd_hook(SUBARU_CAM_BUS, SubaruMsg.ES_Brake))
    self.assertTrue(self._rx(make_es_brake(SUBARU_CAM_BUS, bp=0, aeb=0, cba=0, cbl=0, ca=0)))
    self.assertEqual(-1, self.safety.safety_fwd_hook(SUBARU_CAM_BUS, SubaruMsg.ES_Brake))


class TestSubaruGen1TorqueLongitudinalMutualExclusionSafety(TestSubaruGen1TorqueLongitudinalSafety):
  # Even if ICBM/Stop-and-Go/Hybrid SP flags are passed alongside LONG, Panda forces longitudinal-only mode
  _safety_param_sp = SubaruSafetyFlagsSP.ICBM | SubaruSafetyFlagsSP.STOP_AND_GO | SubaruSafetyFlagsSP.HYBRID_LONG


class TestSubaruGen1TorqueHybridLongSafety(TestSubaruGen1TorqueLongitudinalSafety):
  # Hybrid mode: SAFETY_PARAM=0 (not LONG) with SP flag HYBRID_LONG (+ ICBM)
  SAFETY_PARAM = 0
  _safety_param_sp = SubaruSafetyFlagsSP.ICBM | SubaruSafetyFlagsSP.HYBRID_LONG

  def test_hybrid_eyesight_passthrough_and_icbm_buttons(self):
    # Cruise engaged on PCM so non-AEB EyeSight ACC braking (Cruise_Brake_Active=1) is normal ACC, not pre-charge AEB
    self.assertTrue(self._rx(self._pcm_status_msg(True)))
    es_dist = self.packer.make_can_msg_safety("ES_Distance", SUBARU_CAM_BUS, {"Cruise_Throttle": 4200, "Cruise_Set": 0, "Cruise_Resume": 0})
    es_brk = self.packer.make_can_msg_safety("ES_Brake", SUBARU_CAM_BUS, {"Brake_Pressure": 950, "AEB_Status": 0, "Cruise_Brake_Active": 1})
    es_st = self.packer.make_can_msg_safety("ES_Status", SUBARU_CAM_BUS, {"Cruise_RPM": 2400, "Cruise_Hold": 1})

    # Receive live Bus 2 EyeSight frames
    self.assertTrue(self._rx(es_dist))
    self.assertTrue(self._rx(es_brk))
    self.assertTrue(self._rx(es_st))

    # Verbatim EyeSight passthrough allowed even when controls_allowed=False and above openpilot low-speed limits
    self.safety.set_controls_allowed(False)
    self.assertTrue(self._tx(self.packer.make_can_msg_safety("ES_Distance", SUBARU_MAIN_BUS, {"Cruise_Throttle": 4200})))
    self.assertTrue(self._tx(self.packer.make_can_msg_safety("ES_Brake", SUBARU_MAIN_BUS, {"Brake_Pressure": 950, "AEB_Status": 0, "Cruise_Brake_Active": 1})))
    self.assertTrue(self._tx(self.packer.make_can_msg_safety("ES_Status", SUBARU_MAIN_BUS, {"Cruise_RPM": 2400, "Cruise_Hold": 1})))

    # Forged non-matching values above limits or when disallowed must still be blocked
    self.assertFalse(self._tx(self.packer.make_can_msg_safety("ES_Distance", SUBARU_MAIN_BUS, {"Cruise_Throttle": 4201})))
    self.assertFalse(self._tx(self.packer.make_can_msg_safety("ES_Brake", SUBARU_MAIN_BUS, {"Brake_Pressure": 951, "AEB_Status": 0, "Cruise_Brake_Active": 1})))
    self.assertFalse(self._tx(self.packer.make_can_msg_safety("ES_Status", SUBARU_MAIN_BUS, {"Cruise_RPM": 2401, "Cruise_Hold": 1})))

    # ICBM Resume button edit on Bus 2 ES_Distance allowed when controls_allowed=True
    self.safety.set_controls_allowed(True)
    self.assertTrue(self._tx(self.packer.make_can_msg_safety("ES_Distance", SUBARU_MAIN_BUS, {"Cruise_Throttle": 4200, "Cruise_Resume": 1})))
    self.assertFalse(self._tx(self.packer.make_can_msg_safety("ES_Distance", SUBARU_MAIN_BUS, {"Cruise_Throttle": 4200, "Cruise_Set": 1, "Cruise_Resume": 1})))

    # After 250 ms without fresh Bus 2 RX, all three Hybrid passthrough rings expire and block stale replay
    self.safety.set_timer(260000)
    self.safety.set_controls_allowed(False)
    self.assertFalse(self._tx(self.packer.make_can_msg_safety("ES_Distance", SUBARU_MAIN_BUS, {"Cruise_Throttle": 4200})))
    self.assertFalse(self._tx(self.packer.make_can_msg_safety("ES_Brake", SUBARU_MAIN_BUS, {"Brake_Pressure": 950, "AEB_Status": 0, "Cruise_Brake_Active": 1})))
    self.assertFalse(self._tx(self.packer.make_can_msg_safety("ES_Status", SUBARU_MAIN_BUS, {"Cruise_RPM": 2400, "Cruise_Hold": 1})))


class TestSubaruGen1TorqueLiveLongSwitchSafety(TestSubaruGen1TorqueHybridLongSafety):
  # Live mode switch: LONG + LIVE_LONG_SWITCH enables both full Alpha Long AND verbatim Bus 2 EyeSight/ICBM passthrough
  SAFETY_PARAM = SubaruSafetyFlags.LONG
  _safety_param_sp = SubaruSafetyFlagsSP.LIVE_LONG_SWITCH


class TestSubaruGen2TorqueSafetyBase(TestSubaruTorqueSafetyBase):
  ALT_MAIN_BUS = SUBARU_ALT_BUS

  MAX_RATE_UP = 35
  MAX_RATE_DOWN = 50
  MAX_TORQUE_LOOKUP = [0], [1500]
class TestSubaruGen2TorqueStockLongitudinalSafety(TestSubaruStockLongitudinalSafetyBase, TestSubaruGen2TorqueSafetyBase):
  SAFETY_PARAM = SubaruSafetyFlags.GEN2

  TX_MSGS = lkas_tx_msgs(SUBARU_ALT_BUS)
if __name__ == "__main__":
  unittest.main()
