from types import SimpleNamespace
import unittest

from opendbc.can import CANPacker, CANParser
from opendbc.car import Bus, gen_empty_fingerprint, structs
from opendbc.car.subaru.carcontroller import CarController
from opendbc.car.subaru.carstate import CarState
from opendbc.car.subaru.interface import CarInterface
from opendbc.car.subaru.values import CAR, DBC, CanBus, CarControllerParams, SubaruSafetyFlags
from opendbc.sunnypilot.car.subaru.values_ext import SubaruFlagsSP


LongCtrlState = structs.CarControl.Actuators.LongControlState


def _make_ascent_cp(alpha_long: bool):
  fp = gen_empty_fingerprint()
  cp = CarInterface.get_params(CAR.SUBARU_ASCENT, fp, [], alpha_long=alpha_long, is_release=False, docs=False)
  cp_sp = CarInterface.get_params_sp(cp, CAR.SUBARU_ASCENT, fp, [], alpha_long=alpha_long, is_release_sp=False, docs=False)
  return cp, cp_sp


def _make_cs(v_ego=0.0, standstill=False, set_speed_cluster=55, brake_pressed=False):
  out = SimpleNamespace(
    vEgo=v_ego,
    standstill=standstill,
    brakePressed=brake_pressed,
    steeringTorque=0.0,
    steeringRateDeg=0.0,
    carFaultedNonCritical=False,
    cruiseState=SimpleNamespace(enabled=True, available=True, speed=set_speed_cluster / 2.23694),
  )
  return SimpleNamespace(
    out=out,
    cruise_set_speed_cluster=set_speed_cluster,
    es_distance_seen=True,
    brake_pressure_seen=True,
    brake_status_seen=True,
    throttle_seen=True,
    throttle_msg={
      "CHECKSUM": 0, "COUNTER": 0, "Signal1": 3, "Engine_RPM": 1800, "Neutral": 0,
      "Throttle_Pedal": 0, "Throttle_Cruise": 10, "Throttle_Combo": 10, "Signal3": 5, "Off_Accel": 1,
    },
    brake_pressure_msg={
      "CHECKSUM": 0, "COUNTER": 0, "Signal1": 0, "Steering_Angle": -12.3, "Signal2": 0xFFFE,
      "Brake_1": 35, "Brake_2": 34,
    },
    brake_status_msg={
      "CHECKSUM": 0, "COUNTER": 0, "Signal1": 0x123456789,
      "ES_Brake": 1, "Signal2": 4, "Brake": 0, "Signal3": 0,
    },
    es_distance_msg={
      "CHECKSUM": 0, "COUNTER": 0, "Signal1": 0, "Cruise_Fault": 0,
      "Cruise_Throttle": 1818, "Signal2": 1, "Car_Follow": 0, "Low_Speed_Follow": 0,
      "Cruise_Soft_Disable": 0, "Signal7": 0, "Cruise_Brake_Active": 0, "Distance_Swap": 0,
      "Cruise_EPB": 0, "Signal4": 0, "Close_Distance": 0, "Signal5": 0,
      "Cruise_Cancel": 0, "Cruise_Set": 0, "Cruise_Resume": 0, "Signal6": 0,
    },
    es_brake_msg={
      "CHECKSUM": 0, "COUNTER": 0, "Signal1": 0, "Brake_Pressure": 0,
      "AEB_Status": 0, "Cruise_Brake_Lights": 0, "Cruise_Brake_Fault": 1,
      "Cruise_Brake_Active": 0, "Cruise_Activated": 0, "Signal3": 0,
    },
    es_status_msg={
      "CHECKSUM": 0, "COUNTER": 0, "Signal1": 0, "Cruise_Fault": 1,
      "Cruise_RPM": 0, "Cruise_Activated": 0, "Brake_Lights": 0, "Cruise_Hold": 0, "Signal3": 0,
    },
    es_dashstatus_msg={
      "CHECKSUM": 0, "COUNTER": 0, "PCB_Off": 0, "LDW_Off": 0, "Signal1": 0,
      "Cruise_State_Msg": 0, "LKAS_State_Msg": 0, "Signal2": 0, "Cruise_Soft_Disable": 0,
      "Cruise_Status_Msg": 0, "Signal3": 0, "Cruise_Distance": 2, "Signal4": 0,
      "Conventional_Cruise": 0, "Signal5": 0, "Cruise_Disengaged_Dash": 0,
      "Cruise_Activated_Dash": 0, "Signal6": 0, "Cruise_Set_Speed": 0,
      "Cruise_Fault": 1, "Cruise_On": 1, "Display_Own_Car": 0, "Brake_Lights": 0,
      "Car_Follow": 0, "Signal7": 0, "Far_Distance": 0, "Cruise_State": 3,
    },
    es_lkas_state_msg={
      "CHECKSUM": 0, "COUNTER": 0, "LKAS_Alert_Msg": 0, "Signal1": 0, "LKAS_ACTIVE": 0,
      "LKAS_Dash_State": 0, "Signal2": 0, "Backward_Speed_Limit_Menu": 0,
      "LKAS_Left_Line_Enable": 0, "LKAS_Left_Line_Light_Blink": 0,
      "LKAS_Right_Line_Enable": 0, "LKAS_Right_Line_Light_Blink": 0,
      "LKAS_Left_Line_Visible": 0, "LKAS_Right_Line_Visible": 0, "LKAS_Alert": 0, "Signal3": 0,
    },
  )


def _make_cc(long_active=True, accel=0.0, long_state=LongCtrlState.pid, cancel=False, orientation_ned=(),
             lat_active=False, left_lane=False, right_lane=False, lead_visible=False,
             visual_alert=structs.CarControl.HUDControl.VisualAlert.none):
  actuators = structs.CarControl.Actuators.new_message(
    torque=0.0,
    accel=accel,
    longControlState=long_state,
  ).as_reader()
  return SimpleNamespace(
    enabled=long_active,
    latActive=lat_active,
    longActive=long_active,
    orientationNED=orientation_ned,
    actuators=actuators,
    hudControl=SimpleNamespace(
      leadVisible=lead_visible,
      visualAlert=visual_alert,
      leftLaneVisible=left_lane,
      rightLaneVisible=right_lane,
      leftLaneDepart=False,
      rightLaneDepart=False,
    ),
    cruiseControl=SimpleNamespace(cancel=cancel),
  )


def _decode_sends(can_sends):
  msgs_spec = [
    ("ES_Distance", 20),
    ("ES_Brake", 20),
    ("ES_Status", 20),
    ("ES_DashStatus", 10),
  ]
  parser = CANParser(DBC[CAR.SUBARU_ASCENT][Bus.pt], msgs_spec, CanBus.main)
  msgs = [(addr, dat, bus) for addr, dat, bus in can_sends if bus == CanBus.main]
  parser.update([(0, msgs)])
  return parser.vl


class TestSubaruAscentLongitudinal(unittest.TestCase):
  def test_interface_toggle_and_mutual_exclusion(self):
    cp_off, cp_sp_off = _make_ascent_cp(alpha_long=False)
    self.assertTrue(cp_off.alphaLongitudinalAvailable)
    self.assertFalse(cp_off.openpilotLongitudinalControl)
    self.assertFalse(cp_off.safetyConfigs[0].safetyParam & SubaruSafetyFlags.LONG.value)
    self.assertFalse(cp_sp_off.intelligentCruiseButtonManagementAvailable)

    cp_on, cp_sp_on = _make_ascent_cp(alpha_long=True)
    self.assertTrue(cp_on.alphaLongitudinalAvailable)
    self.assertTrue(cp_on.openpilotLongitudinalControl)
    self.assertTrue(cp_on.safetyConfigs[0].safetyParam & SubaruSafetyFlags.LONG.value)
    self.assertFalse(cp_sp_on.intelligentCruiseButtonManagementAvailable)
    self.assertTrue(cp_sp_on.pcmCruiseSpeed)
    self.assertAlmostEqual(cp_on.longitudinalActuatorDelay, 0.5)
    self.assertGreater(max(cp_on.longitudinalTuning.kiV), 0.0)

    # Other Subarus remain untouched
    cp_forester = CarInterface.get_params(CAR.SUBARU_FORESTER, gen_empty_fingerprint(), [],
                                          alpha_long=True, is_release=False, docs=False)
    self.assertFalse(cp_forester.alphaLongitudinalAvailable)
    self.assertFalse(cp_forester.openpilotLongitudinalControl)

  def _step_long(self, cc_obj, cs_obj):
    cp, cp_sp = _make_ascent_cp(alpha_long=True)
    ctrl = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    ctrl.frame = 0  # triggers 20 Hz (frame % 5 == 0) and 10 Hz (frame % 10 == 0)
    _, can_sends = ctrl.update(cc_obj, SimpleNamespace(), cs_obj, 0)
    return _decode_sends(can_sends)

  def test_inactive_sends_safe_idle_values(self):
    vl = self._step_long(_make_cc(long_active=False, accel=1.5), _make_cs(v_ego=25.0))
    self.assertEqual(vl["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_INACTIVE)
    self.assertEqual(vl["ES_Distance"]["Cruise_Brake_Active"], 0)
    self.assertEqual(vl["ES_Status"]["Cruise_RPM"], 0)
    self.assertEqual(vl["ES_Status"]["Cruise_Hold"], 0)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 0)
    self.assertEqual(vl["ES_Brake"]["AEB_Status"], 0)
    self.assertEqual(vl["ES_Brake"]["Cruise_Brake_Active"], 0)

  def test_highway_cruise_and_uphill_climb(self):
    # Flat 70 mph cruise: matches calibrated Ascent equilibrium (~2880-2950 throttle, ~2006 RPM)
    vl_flat = self._step_long(_make_cc(long_active=True, accel=0.0), _make_cs(v_ego=31.3))
    self.assertGreater(vl_flat["ES_Distance"]["Cruise_Throttle"], 2750)
    self.assertLess(vl_flat["ES_Distance"]["Cruise_Throttle"], 3100)
    self.assertGreater(vl_flat["ES_Status"]["Cruise_RPM"], 1850)
    self.assertLess(vl_flat["ES_Status"]["Cruise_RPM"], 2150)
    self.assertEqual(vl_flat["ES_Brake"]["Brake_Pressure"], 0)

    # Steep highway uphill at 70 mph: exceeds legacy 3400 cap, stays under Panda's 5000 limit
    vl_hill = self._step_long(_make_cc(long_active=True, accel=0.8), _make_cs(v_ego=31.3))
    self.assertGreater(vl_hill["ES_Distance"]["Cruise_Throttle"], 4000)
    self.assertLessEqual(vl_hill["ES_Distance"]["Cruise_Throttle"], 4900)
    self.assertLessEqual(vl_hill["ES_Status"]["Cruise_RPM"], CarControllerParams.RPM_MAX)
    self.assertEqual(vl_hill["ES_Brake"]["Brake_Pressure"], 0)

    # Low-speed launch stays inside Panda's 3600 low-speed cap
    vl_low = self._step_long(_make_cc(long_active=True, accel=2.0), _make_cs(v_ego=5.0))
    self.assertLessEqual(vl_low["ES_Distance"]["Cruise_Throttle"], 3550)

    # Steep mountain climb at 30 mph (13.4 m/s): exceeds legacy 3550 cap while staying well below Panda's ~4440 limit
    vl_mtn = self._step_long(_make_cc(long_active=True, accel=2.0), _make_cs(v_ego=13.4))
    self.assertGreater(vl_mtn["ES_Distance"]["Cruise_Throttle"], 3800)
    self.assertLessEqual(vl_mtn["ES_Distance"]["Cruise_Throttle"], 4260)
    vl_mtn_cap = self._step_long(_make_cc(long_active=True, accel=3.0), _make_cs(v_ego=13.4))
    self.assertGreater(vl_mtn_cap["ES_Distance"]["Cruise_Throttle"], 4200)
    self.assertLessEqual(vl_mtn_cap["ES_Distance"]["Cruise_Throttle"], 4260)

  def test_highway_continuity_and_cvt_overdrive_floor(self):
    # Across 65-75 mph (29.0-33.5 m/s), small negative trims around accel=0 must have smooth symmetric slope
    # (no cliff into 600 RPM / 808 throttle) and hold the CVT overdrive floor during coasting/decel.
    for v_ego in (29.1, 31.3, 33.5):
      vl_pos = self._step_long(_make_cc(long_active=True, accel=0.05), _make_cs(v_ego=v_ego))
      vl_zero = self._step_long(_make_cc(long_active=True, accel=0.0), _make_cs(v_ego=v_ego))
      vl_neg = self._step_long(_make_cc(long_active=True, accel=-0.05), _make_cs(v_ego=v_ego))

      d_thr_pos = vl_pos["ES_Distance"]["Cruise_Throttle"] - vl_zero["ES_Distance"]["Cruise_Throttle"]
      d_thr_neg = vl_zero["ES_Distance"]["Cruise_Throttle"] - vl_neg["ES_Distance"]["Cruise_Throttle"]
      d_rpm_pos = vl_pos["ES_Status"]["Cruise_RPM"] - vl_zero["ES_Status"]["Cruise_RPM"]
      d_rpm_neg = vl_zero["ES_Status"]["Cruise_RPM"] - vl_neg["ES_Status"]["Cruise_RPM"]
      self.assertLessEqual(abs(d_thr_pos - d_thr_neg), 5)
      self.assertLessEqual(abs(d_rpm_pos - d_rpm_neg), 5)
      self.assertEqual(vl_neg["ES_Brake"]["Brake_Pressure"], 0)

      # Mild highway trim (-0.25 m/s^2) stays on smooth throttle reduction with no brake chatter or RPM plunge
      vl_trim = self._step_long(_make_cc(long_active=True, accel=-0.25), _make_cs(v_ego=v_ego))
      self.assertGreater(vl_trim["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_INACTIVE)
      self.assertGreaterEqual(vl_trim["ES_Status"]["Cruise_RPM"], 1500)
      self.assertEqual(vl_trim["ES_Brake"]["Brake_Pressure"], 0)

      # Deeper highway braking (-0.70 m/s^2) cuts throttle to 808, engages hydraulic brake, and holds CVT overdrive floor
      vl_dec = self._step_long(_make_cc(long_active=True, accel=-0.70), _make_cs(v_ego=v_ego))
      self.assertEqual(vl_dec["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_ENGINE_BRAKE)
      self.assertGreater(vl_dec["ES_Brake"]["Brake_Pressure"], 0)
      self.assertGreaterEqual(vl_dec["ES_Status"]["Cruise_RPM"], 1500)

  def test_engine_brake_to_hydraulic_brake_and_standstill_hold(self):
    # Highway light coasting: engine braking only (no hydraulic brake yet)
    vl_coast = self._step_long(_make_cc(long_active=True, accel=-0.15), _make_cs(v_ego=22.5))
    self.assertGreater(vl_coast["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_ENGINE_BRAKE)
    self.assertLess(vl_coast["ES_Distance"]["Cruise_Throttle"], 3000)
    self.assertEqual(vl_coast["ES_Brake"]["Brake_Pressure"], 0)

    # Low-speed gentle braking (3 m/s, -0.2 m/s^2): hydraulic brake engages promptly to overcome CVT creep
    vl_low_brk = self._step_long(_make_cc(long_active=True, accel=-0.2), _make_cs(v_ego=3.0))
    self.assertEqual(vl_low_brk["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_ENGINE_BRAKE)
    self.assertGreater(vl_low_brk["ES_Brake"]["Brake_Pressure"], 0)

    # Moderate braking: throttle drops to 808, recalibrated ~225 bp/(m/s^2) Ascent brake pressure, AEB zeroed
    vl_brk = self._step_long(_make_cc(long_active=True, accel=-1.5), _make_cs(v_ego=20.0))
    self.assertEqual(vl_brk["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_ENGINE_BRAKE)
    self.assertEqual(vl_brk["ES_Distance"]["Cruise_Brake_Active"], 1)
    self.assertEqual(vl_brk["ES_Brake"]["Brake_Pressure"], CarControllerParams.ASCENT_BRAKE_V[1])
    self.assertEqual(vl_brk["ES_Brake"]["Cruise_Brake_Active"], 1)
    self.assertEqual(vl_brk["ES_Brake"]["Cruise_Brake_Lights"], 1)
    self.assertEqual(vl_brk["ES_Brake"]["AEB_Status"], 0)
    self.assertEqual(vl_brk["ES_Status"]["Brake_Lights"], 1)
    self.assertEqual(vl_brk["ES_DashStatus"]["Brake_Lights"], 1)
    self.assertEqual(vl_brk["ES_Status"]["Cruise_Hold"], 0)

    # Full emergency braking maps to calibrated 680 BP (-3.5 m/s^2) and hits ASCENT_BRAKE_MAX (780) at -4.2 m/s^2
    vl_max_brk = self._step_long(_make_cc(long_active=True, accel=-3.5), _make_cs(v_ego=20.0))
    self.assertEqual(vl_max_brk["ES_Brake"]["Brake_Pressure"], CarControllerParams.ASCENT_BRAKE_V[0])
    vl_ceil_brk = self._step_long(_make_cc(long_active=True, accel=-4.2), _make_cs(v_ego=20.0))
    self.assertEqual(vl_ceil_brk["ES_Brake"]["Brake_Pressure"], CarControllerParams.ASCENT_BRAKE_MAX)

  def test_brake_status_mirrors_eyesight_brake_active_to_cam_bus(self):
    cp, cp_sp = _make_ascent_cp(alpha_long=True)
    ctrl = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    for es_active, es_bp, exp_bar, exp_b1_hi in (
      (0, 0, 0, 0x00),
      (1, 20, 0, 0x00),
      (1, 300, 18, 0xC0),
    ):
      cs = _make_cs(v_ego=20.0)
      cs.es_brake_msg["Cruise_Brake_Active"] = es_active
      cs.es_brake_msg["Brake_Pressure"] = es_bp
      cs.brake_status_msg["ES_Brake"] = 1 - es_active  # opposite of EyeSight
      ctrl.frame = 0
      _, can_sends = ctrl.update(_make_cc(long_active=True, accel=-1.0), SimpleNamespace(), cs, 0)
      cam_msgs = [(addr, dat, bus) for addr, dat, bus in can_sends if bus == CanBus.camera]
      parser = CANParser(DBC[CAR.SUBARU_ASCENT][Bus.pt], [("Brake_Status", 50), ("Brake_Pressure_L_R", 50)], CanBus.camera)
      parser.update([(0, cam_msgs)])
      self.assertEqual(parser.vl["Brake_Status"]["ES_Brake"], es_active)
      self.assertEqual(int(parser.vl["Brake_Status"]["Signal1"]) & ~0xC, 0x123456789 & ~0xC)
      bs_raw = [dat for addr, dat, _ in cam_msgs if addr == 0x13c][0]
      self.assertEqual(bs_raw[1] & 0xC0, exp_b1_hi)
      self.assertEqual(parser.vl["Brake_Status"]["Brake"], 0)
      self.assertEqual(parser.vl["Brake_Pressure_L_R"]["Brake_1"], exp_bar)
      self.assertEqual(parser.vl["Brake_Pressure_L_R"]["Brake_2"], exp_bar)
      self.assertAlmostEqual(parser.vl["Brake_Pressure_L_R"]["Steering_Angle"], -12.3, places=3)
      self.assertEqual(parser.vl["Brake_Pressure_L_R"]["Signal2"], 0xFFFE)

    # Driver brake pedal pressed -> forward genuine Bus 0 Brake_Pressure_L_R and Brake_Status byte 1 verbatim
    cs_drv = _make_cs(v_ego=20.0, brake_pressed=True)
    cs_drv.es_brake_msg["Cruise_Brake_Active"] = 0
    cs_drv.es_brake_msg["Brake_Pressure"] = 0
    cs_drv.brake_status_msg["Signal1"] = 0x123456789 | 0xC
    ctrl.frame = 0
    _, sends_drv = ctrl.update(_make_cc(long_active=True, accel=-1.0), SimpleNamespace(), cs_drv, 0)
    cam_drv = [(addr, dat, bus) for addr, dat, bus in sends_drv if bus == CanBus.camera]
    p_drv = CANParser(DBC[CAR.SUBARU_ASCENT][Bus.pt], [("Brake_Status", 50), ("Brake_Pressure_L_R", 50)], CanBus.camera)
    p_drv.update([(0, cam_drv)])
    self.assertEqual(p_drv.vl["Brake_Pressure_L_R"]["Brake_1"], 35)
    self.assertEqual(p_drv.vl["Brake_Pressure_L_R"]["Brake_2"], 34)
    bs_drv_raw = [dat for addr, dat, _ in cam_drv if addr == 0x13c][0]
    self.assertEqual(bs_drv_raw[1] & 0xC0, 0xC0)

    # Stopping before standstill: immediate hydraulic brake with zero coasting deadzone
    vl_stopping = self._step_long(
      _make_cc(long_active=True, accel=-0.2, long_state=LongCtrlState.stopping),
      _make_cs(v_ego=1.0, standstill=False),
    )
    self.assertEqual(vl_stopping["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_ENGINE_BRAKE)
    self.assertGreater(vl_stopping["ES_Brake"]["Brake_Pressure"], 0)
    self.assertEqual(vl_stopping["ES_Status"]["Cruise_Hold"], 0)

    # Full stop hold: enforces minimum holding brake pressure even before stopAccel finishes ramping
    vl_hold = self._step_long(
      _make_cc(long_active=True, accel=-0.3, long_state=LongCtrlState.stopping),
      _make_cs(v_ego=0.0, standstill=True),
    )
    self.assertEqual(vl_hold["ES_Status"]["Cruise_Hold"], 1)
    self.assertEqual(vl_hold["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_ENGINE_BRAKE)
    self.assertGreaterEqual(vl_hold["ES_Brake"]["Brake_Pressure"], CarControllerParams.ASCENT_STANDSTILL_MIN_BRAKE)

  def test_cancel_clears_brake_active_and_sets_inactive_throttle(self):
    cs = _make_cs(v_ego=20.0)
    cs.es_distance_msg["Signal2"] = 2
    cs.es_distance_msg["Cruise_EPB"] = 1
    cs.es_distance_msg["Cruise_Set"] = 1
    cs.es_distance_msg["Cruise_Resume"] = 1
    vl = self._step_long(_make_cc(long_active=True, accel=-1.5, cancel=True), cs)
    self.assertEqual(vl["ES_Distance"]["Cruise_Cancel"], 1)
    self.assertEqual(vl["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_INACTIVE)
    self.assertEqual(vl["ES_Distance"]["Signal2"], 1)
    self.assertEqual(vl["ES_Distance"]["Cruise_Brake_Active"], 0)
    self.assertEqual(vl["ES_Distance"]["Cruise_Set"], 0)
    self.assertEqual(vl["ES_Distance"]["Cruise_Resume"], 0)
    self.assertEqual(vl["ES_Distance"]["Cruise_EPB"], 0)

  def test_es_distance_pins_signal2_against_camera_wraparound(self):
    # Even if an ignored EyeSight camera wraps Signal2 from 1 -> 2 (or 0), openpilot longitudinal pins Signal2 = 1
    for cam_s2 in (0, 2, 7):
      for active in (False, True):
        cs = _make_cs(v_ego=30.0)
        cs.es_distance_msg["Signal2"] = cam_s2
        vl = self._step_long(_make_cc(long_active=active, accel=0.0), cs)
        self.assertEqual(vl["ES_Distance"]["Signal2"], 1)

  def test_dashstatus_preserves_cluster_set_speed_on_eyesight_zero(self):
    vl = self._step_long(_make_cc(long_active=True, accel=0.0), _make_cs(v_ego=25.0, set_speed_cluster=65))
    self.assertEqual(vl["ES_DashStatus"]["Cruise_Set_Speed"], 65)
    self.assertEqual(vl["ES_DashStatus"]["PCB_Off"], 0)  # EyeSight healthy -> factory AEB preserved
    self.assertEqual(vl["ES_DashStatus"]["Cruise_Fault"], 0)

    # If EyeSight faults, dash faithfully shows PCB_Off=1
    cs_flt = _make_cs(v_ego=25.0, set_speed_cluster=65)
    cs_flt.out.carFaultedNonCritical = True
    vl_flt = self._step_long(_make_cc(long_active=True, accel=0.0), cs_flt)
    self.assertEqual(vl_flt["ES_DashStatus"]["PCB_Off"], 1)

  def test_stock_aeb_passthrough_overrides_openpilot_and_cuts_throttle(self):
    cp, cp_sp = _make_ascent_cp(alpha_long=True)
    ctrl = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    cs = _make_cs(v_ego=20.0)
    cs.es_brake_msg.update({"AEB_Status": 8, "Brake_Pressure": 1500, "Cruise_Brake_Active": 1, "Cruise_Brake_Lights": 1})
    cs.brake_status_msg["ES_Brake"] = 1
    ctrl.frame = 0
    _, can_sends = ctrl.update(_make_cc(long_active=True, accel=1.0), SimpleNamespace(), cs, 0)
    vl = _decode_sends(can_sends)
    # Panda's subaru_fwd_hook handles hardware 3-message AEB forwarding; Python latches stock_aeb,
    # never synthesizes AEB_Status!=0, cuts throttle, and lights brake lights.
    self.assertTrue(ctrl.stock_aeb)
    self.assertEqual(vl["ES_Brake"]["AEB_Status"], 0)
    self.assertEqual(vl["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_ENGINE_BRAKE)
    self.assertEqual(vl["ES_Distance"]["Cruise_Brake_Active"], 1)
    self.assertEqual(vl["ES_Status"]["Brake_Lights"], 1)
    self.assertEqual(vl["ES_DashStatus"]["Brake_Lights"], 1)
    # Disengaged AEB still lights ES_Status and ES_DashStatus brake lights
    ctrl.frame = 0
    _, can_sends_dis = ctrl.update(_make_cc(long_active=False, accel=0.0), SimpleNamespace(), cs, 0)
    vl_dis = _decode_sends(can_sends_dis)
    self.assertTrue(ctrl.stock_aeb)
    self.assertEqual(vl_dis["ES_Status"]["Brake_Lights"], 1)
    self.assertEqual(vl_dis["ES_DashStatus"]["Brake_Lights"], 1)
    # Bus 2 0x13c passes real VDC ES_Brake=1 during AEB
    cam_msgs = [(addr, dat, bus) for addr, dat, bus in can_sends if bus == CanBus.camera]
    parser = CANParser(DBC[CAR.SUBARU_ASCENT][Bus.pt], [("Brake_Status", 50)], CanBus.camera)
    parser.update([(0, cam_msgs)])
    self.assertEqual(parser.vl["Brake_Status"]["ES_Brake"], 1)

    # FCW pre-charge (AEB_Status=0, LKAS_Alert=1, Brake_Pressure=80) also latches stock_aeb
    ctrl_fcw = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    cs_fcw = _make_cs(v_ego=20.0)
    cs_fcw.es_lkas_state_msg["LKAS_Alert"] = 1
    cs_fcw.es_brake_msg.update({"AEB_Status": 0, "Brake_Pressure": 80, "Cruise_Brake_Active": 1})
    ctrl_fcw.frame = 0
    _, sends_fcw = ctrl_fcw.update(_make_cc(long_active=True, accel=0.5), SimpleNamespace(), cs_fcw, 0)
    self.assertTrue(ctrl_fcw.stock_aeb)
    self.assertEqual(_decode_sends(sends_fcw)["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_ENGINE_BRAKE)

  def test_pitch_grade_feedforward(self):
    cp, cp_sp = _make_ascent_cp(alpha_long=True)
    # Converge pitch filter on uphill (+0.08 rad ~ +8% grade) vs flat vs downhill (-0.08 rad)
    def _run_grade(pitch_rad, accel=0.0, long_state=LongCtrlState.pid, v_ego=15.0):
      ctrl = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
      cs = _make_cs(v_ego=v_ego)
      for _ in range(300):
        ctrl.update(_make_cc(long_active=False, orientation_ned=(0.0, pitch_rad, 0.0)), SimpleNamespace(), cs, 0)
      ctrl.frame = 0
      _, sends = ctrl.update(_make_cc(long_active=True, accel=accel, long_state=long_state, orientation_ned=(0.0, pitch_rad, 0.0)), SimpleNamespace(), cs, 0)
      return _decode_sends(sends)

    vl_flat = _run_grade(0.0, accel=0.0)
    vl_up = _run_grade(0.08, accel=0.0)
    vl_down = _run_grade(-0.08, accel=0.0)
    self.assertGreater(vl_up["ES_Distance"]["Cruise_Throttle"], vl_flat["ES_Distance"]["Cruise_Throttle"] + 300)
    # Ascent 2.4L turbo uphill cruise RPM stays calm (~1800-2100 at 33 mph, +8% grade) rather than pegging 3600
    self.assertGreater(vl_up["ES_Status"]["Cruise_RPM"], vl_flat["ES_Status"]["Cruise_RPM"] + 400)
    self.assertLess(vl_up["ES_Status"]["Cruise_RPM"], 2300)
    self.assertLess(vl_down["ES_Distance"]["Cruise_Throttle"], vl_flat["ES_Distance"]["Cruise_Throttle"] - 300)
    self.assertGreater(vl_down["ES_Brake"]["Brake_Pressure"], 0)

    # Mild uphill speed trim (-0.2 m/s^2 on +8% hill) stays smoothly on reduced throttle without stabbing brakes
    vl_up_trim = _run_grade(0.08, accel=-0.2, long_state=LongCtrlState.pid, v_ego=14.0)
    self.assertEqual(vl_up_trim["ES_Brake"]["Brake_Pressure"], 0)
    self.assertGreater(vl_up_trim["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_INACTIVE)

    # Firm uphill braking approach (accel=-1.5 in pid on +8% hill) applies 0.5x uphill grade credit:
    # crisp hydraulic bite (>200 BP) without double-counting full hill gravity (so less than flat 310 BP)
    vl_brk_flat = _run_grade(0.0, accel=-1.5, long_state=LongCtrlState.pid, v_ego=12.0)
    vl_brk_up = _run_grade(0.08, accel=-1.5, long_state=LongCtrlState.pid, v_ego=12.0)
    vl_brk_down = _run_grade(-0.08, accel=-1.5, long_state=LongCtrlState.pid, v_ego=12.0)
    self.assertGreater(vl_brk_up["ES_Brake"]["Brake_Pressure"], 200)
    self.assertLess(vl_brk_up["ES_Brake"]["Brake_Pressure"], vl_brk_flat["ES_Brake"]["Brake_Pressure"])
    self.assertGreater(vl_brk_down["ES_Brake"]["Brake_Pressure"], vl_brk_flat["ES_Brake"]["Brake_Pressure"])

    # Uphill during stopping must never reduce stopping brake below flat stopping brake
    vl_stop_flat = _run_grade(0.0, accel=-1.5, long_state=LongCtrlState.stopping, v_ego=5.0)
    vl_stop_up = _run_grade(0.08, accel=-1.5, long_state=LongCtrlState.stopping, v_ego=5.0)
    vl_stop_down = _run_grade(-0.08, accel=-1.5, long_state=LongCtrlState.stopping, v_ego=5.0)
    self.assertEqual(vl_stop_up["ES_Brake"]["Brake_Pressure"], vl_stop_flat["ES_Brake"]["Brake_Pressure"])
    self.assertGreater(vl_stop_down["ES_Brake"]["Brake_Pressure"], vl_stop_flat["ES_Brake"]["Brake_Pressure"])

  def test_throttle_echo_and_standstill_gas_tap(self):
    cp, cp_sp = _make_ascent_cp(alpha_long=True)
    ctrl = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    cs = _make_cs(v_ego=20.0)
    cs.es_distance_msg["Cruise_Throttle"] = 3000  # Ascent echo maps 3000 -> 37
    ctrl.frame = 0
    _, can_sends = ctrl.update(_make_cc(long_active=True, accel=0.0), SimpleNamespace(), cs, 0)
    cam_msgs = [(a, d, b) for a, d, b in can_sends if b == CanBus.camera]
    parser = CANParser(DBC[CAR.SUBARU_ASCENT][Bus.pt], [("Throttle", 100)], CanBus.camera)
    parser.update([(0, cam_msgs)])
    self.assertEqual(parser.vl["Throttle"]["Throttle_Cruise"], 37)
    self.assertEqual(parser.vl["Throttle"]["Throttle_Combo"], 37)
    self.assertEqual(parser.vl["Throttle"]["Throttle_Pedal"], 0)

    # Launching from standstill against EyeSight hold triggers 5-count gas tap
    cs_hold = _make_cs(v_ego=0.0, standstill=True)
    cs_hold.es_brake_msg["Cruise_Brake_Active"] = 1
    ctrl.brake_last = 0
    ctrl.throttle_last = 2200
    ctrl.frame = 1
    _, sends_tap = ctrl.update(_make_cc(long_active=True, accel=0.8), SimpleNamespace(), cs_hold, 0)
    parser.update([(1, [(a, d, b) for a, d, b in sends_tap if b == CanBus.camera])])
    self.assertEqual(parser.vl["Throttle"]["Throttle_Pedal"], 5)
    self.assertEqual(parser.vl["Throttle"]["Throttle_Combo"], 5)

  def test_lkas_state_filters_spurious_alpha_long_beeps(self):
    cp, cp_sp = _make_ascent_cp(alpha_long=True)
    ctrl = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    parser = CANParser(DBC[CAR.SUBARU_ASCENT][Bus.pt], [("ES_LKAS_State", 10)], CanBus.main)

    # LKAS_Alert=26 (spurious ACC disengage beep) filtered in Alpha Long
    cs = _make_cs(v_ego=15.0)
    cs.es_lkas_state_msg["LKAS_Alert"] = 26
    ctrl.frame = 0
    _, sends = ctrl.update(_make_cc(long_active=False), SimpleNamespace(), cs, 0)
    parser.update([(0, [(a, d, b) for a, d, b in sends if b == CanBus.main])])
    self.assertEqual(parser.vl["ES_LKAS_State"]["LKAS_Alert"], 0)

    # LKAS_Alert=24 filtered during active standstill hold, but preserved while moving
    cs_stop = _make_cs(v_ego=0.0, standstill=True)
    cs_stop.es_lkas_state_msg["LKAS_Alert"] = 24
    ctrl.frame = 0
    _, sends_stop = ctrl.update(_make_cc(long_active=True), SimpleNamespace(), cs_stop, 0)
    parser.update([(1, [(a, d, b) for a, d, b in sends_stop if b == CanBus.main])])
    self.assertEqual(parser.vl["ES_LKAS_State"]["LKAS_Alert"], 0)

    cs_mov = _make_cs(v_ego=10.0, standstill=False)
    cs_mov.es_lkas_state_msg["LKAS_Alert"] = 24
    ctrl.frame = 0
    _, sends_mov = ctrl.update(_make_cc(long_active=True), SimpleNamespace(), cs_mov, 0)
    parser.update([(2, [(a, d, b) for a, d, b in sends_mov if b == CanBus.main])])
    self.assertEqual(parser.vl["ES_LKAS_State"]["LKAS_Alert"], 24)

  def test_cluster_dash_and_lkas_indicators(self):
    cp, cp_sp = _make_ascent_cp(alpha_long=True)
    ctrl = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    parser = CANParser(DBC[CAR.SUBARU_ASCENT][Bus.pt], [("ES_DashStatus", 10), ("ES_LKAS_State", 10)], CanBus.main)

    # Active steering + Alpha Long moving: green LKAS icon, green lane lines, green cruise, no HOLD
    cs = _make_cs(v_ego=15.0, standstill=False, brake_pressed=False)
    ctrl.frame = 0
    _, sends = ctrl.update(_make_cc(long_active=True, lat_active=True, left_lane=True, right_lane=True), SimpleNamespace(), cs, 0)
    parser.update([(0, [(a, d, b) for a, d, b in sends if b == CanBus.main])])
    self.assertEqual(parser.vl["ES_LKAS_State"]["LKAS_Dash_State"], 2)
    self.assertEqual(parser.vl["ES_LKAS_State"]["LKAS_Left_Line_Enable"], 1)
    self.assertEqual(parser.vl["ES_LKAS_State"]["LKAS_Right_Line_Enable"], 1)
    self.assertEqual(parser.vl["ES_LKAS_State"]["LKAS_Left_Line_Visible"], 2)
    self.assertEqual(parser.vl["ES_LKAS_State"]["LKAS_Right_Line_Visible"], 2)
    self.assertEqual(parser.vl["ES_DashStatus"]["Cruise_Activated_Dash"], 1)
    self.assertEqual(parser.vl["ES_DashStatus"]["Cruise_Disengaged_Dash"], 0)
    self.assertEqual(parser.vl["ES_DashStatus"]["Cruise_State"], 0)
    self.assertEqual(parser.vl["ES_DashStatus"]["Brake_Lights"], 0)

    # Standstill hold with Alpha Long active -> Cruise_State=1 (HOLD badge)
    cs_stop = _make_cs(v_ego=0.0, standstill=True, brake_pressed=False)
    ctrl.frame = 0
    _, sends_stop = ctrl.update(_make_cc(long_active=True, accel=-0.5, long_state=LongCtrlState.stopping), SimpleNamespace(), cs_stop, 0)
    parser.update([(1, [(a, d, b) for a, d, b in sends_stop if b == CanBus.main])])
    self.assertEqual(parser.vl["ES_DashStatus"]["Cruise_State"], 1)

    # Cruise Main ON standby + manual brake pedal + FCW -> white LKAS/cruise icons, cluster brake lights ON, FCW alert=2
    cs_brk = _make_cs(v_ego=15.0, standstill=False, brake_pressed=True)
    ctrl.frame = 0
    _, sends_brk = ctrl.update(
      _make_cc(long_active=False, lat_active=False, visual_alert=structs.CarControl.HUDControl.VisualAlert.fcw),
      SimpleNamespace(), cs_brk, 0,
    )
    parser.update([(2, [(a, d, b) for a, d, b in sends_brk if b == CanBus.main])])
    self.assertEqual(parser.vl["ES_LKAS_State"]["LKAS_Dash_State"], 1)
    self.assertEqual(parser.vl["ES_LKAS_State"]["LKAS_Alert"], 2)
    self.assertEqual(parser.vl["ES_DashStatus"]["Cruise_Activated_Dash"], 0)
    self.assertEqual(parser.vl["ES_DashStatus"]["Cruise_Disengaged_Dash"], 1)
    self.assertEqual(parser.vl["ES_DashStatus"]["Brake_Lights"], 1)

  def test_live_long_switch_alpha_acc_and_off_acc_gate(self):
    from opendbc.sunnypilot.car.subaru.ascent_long import LiveLongMode

    cp, cp_sp = _make_ascent_cp(alpha_long=True)
    cp_sp.flags |= SubaruFlagsSP.LIVE_LONG_SWITCH.value
    ctrl = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    self.assertTrue(ctrl.live_long_switch_enabled)

    # Start in ALPHA while engaged
    ctrl._live_long_mode_override = LiveLongMode.ALPHA
    cs = _make_cs(v_ego=20.0, set_speed_cluster=55)
    cs.es_distance_msg["Cruise_Throttle"] = 4100
    cs.es_brake_msg.update({"Brake_Pressure": 450, "Cruise_Brake_Active": 1})
    cs.es_status_msg["Cruise_RPM"] = 2500
    cs.brake_status_msg["ES_Brake"] = 0
    ctrl.frame = 0
    act, sends = ctrl.update(_make_cc(long_active=True, accel=-1.5), SimpleNamespace(), cs, 0)
    self.assertEqual(act.speed, 0.0)
    vl = _decode_sends(sends)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], CarControllerParams.ASCENT_BRAKE_V[1])  # openpilot controls brake

    # Request ACC while ACC is still engaged -> must NOT switch mid-ACC
    ctrl._live_long_mode_override = LiveLongMode.ACC
    ctrl.frame = 0
    act_hold, sends_hold = ctrl.update(_make_cc(long_active=True, accel=-1.5), SimpleNamespace(), cs, 0)
    self.assertEqual(act_hold.speed, 0.0)
    self.assertEqual(_decode_sends(sends_hold)["ES_Brake"]["Brake_Pressure"], CarControllerParams.ASCENT_BRAKE_V[1])

    # Disengage ACC -> commits immediately to ACC (act.speed=20.0, verbatim Bus 2 EyeSight passthrough)
    cs_off = _make_cs(v_ego=20.0, set_speed_cluster=55)
    cs_off.out.cruiseState.enabled = False
    cs_off.es_distance_msg["Cruise_Throttle"] = 4100
    cs_off.es_brake_msg.update({"Brake_Pressure": 450, "Cruise_Brake_Active": 1})
    cs_off.es_status_msg["Cruise_RPM"] = 2500
    ctrl.frame = 0
    act_acc, sends_acc = ctrl.update(_make_cc(long_active=False, accel=0.0, lat_active=True, left_lane=True), SimpleNamespace(), cs_off, 0)
    self.assertEqual(act_acc.speed, 20.0)
    vl_acc = _decode_sends(sends_acc)
    self.assertEqual(vl_acc["ES_Distance"]["Cruise_Throttle"], 4100)
    self.assertEqual(vl_acc["ES_Brake"]["Brake_Pressure"], 450)
    self.assertEqual(vl_acc["ES_Status"]["Cruise_RPM"], 2500)

    # Re-engage ACC while in ACC mode -> stays verbatim EyeSight passthrough, ignores openpilot accel
    ctrl.frame = 0
    act_acc2, sends_acc2 = ctrl.update(_make_cc(long_active=True, accel=-2.0), SimpleNamespace(), cs, 0)
    self.assertEqual(act_acc2.speed, 20.0)
    self.assertEqual(_decode_sends(sends_acc2)["ES_Distance"]["Cruise_Throttle"], 4100)
    self.assertEqual(_decode_sends(sends_acc2)["ES_Brake"]["Brake_Pressure"], 450)

    # Disengage -> switch back to ALPHA -> full openpilot longitudinal restored
    ctrl._live_long_mode_override = LiveLongMode.ALPHA
    ctrl.frame = 0
    act_back_off, _ = ctrl.update(_make_cc(long_active=False, accel=0.0), SimpleNamespace(), cs_off, 0)
    self.assertEqual(act_back_off.speed, 0.0)
    ctrl.frame = 0
    act_back, sends_back = ctrl.update(_make_cc(long_active=True, accel=-1.5), SimpleNamespace(), cs, 0)
    self.assertEqual(act_back.speed, 0.0)
    self.assertEqual(_decode_sends(sends_back)["ES_Brake"]["Brake_Pressure"], CarControllerParams.ASCENT_BRAKE_V[1])

  def test_carstate_ignores_eyesight_standstill_in_openpilot_long(self):
    packer = CANPacker(DBC[CAR.SUBARU_ASCENT][Bus.pt])
    addr, dat, _ = packer.make_can_msg("ES_DashStatus", CanBus.camera, {"Cruise_State": 3})

    for alpha_long, expected_standstill in ((False, True), (True, False)):
      cp, cp_sp = _make_ascent_cp(alpha_long=alpha_long)
      cs = CarState(cp, cp_sp)
      parsers = CarState.get_can_parsers(cp, cp_sp)
      cs.update(parsers)  # subscribe lazy CANParser signals
      parsers[Bus.cam].update([(0, [(addr, dat, CanBus.camera)])])
      ret, _ = cs.update(parsers)
      self.assertEqual(ret.cruiseState.standstill, expected_standstill)

  def test_eyesight_lead_brake_guard(self):
    def _run(ctrl, accel, es_bp, car_follow=1, es_cact=1, es_cba=1, lead_visible=True, left_blinker=False):
      cs = _make_cs(v_ego=20.0)
      cs.out.leftBlinker = left_blinker
      cs.out.rightBlinker = False
      cs.es_distance_msg["Car_Follow"] = car_follow
      cs.es_brake_msg.update({"Cruise_Activated": es_cact, "Cruise_Brake_Active": es_cba, "Brake_Pressure": es_bp})
      ctrl.frame = 0
      act, sends = ctrl.update(_make_cc(long_active=True, accel=accel, lead_visible=lead_visible), SimpleNamespace(), cs, 0)
      return act, _decode_sends(sends)

    # Disabled when flag is unset: ignores drastic EyeSight ACC lead braking
    cp_off, cp_sp_off = _make_ascent_cp(alpha_long=True)
    ctrl_off = CarController(DBC[CAR.SUBARU_ASCENT], cp_off, cp_sp_off)
    act, vl = _run(ctrl_off, accel=0.2, es_bp=550, car_follow=1)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 0)
    self.assertGreater(vl["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_INACTIVE)

    # Enabled via SubaruFlagsSP.EYESIGHT_BRAKE_GUARD
    cp, cp_sp = _make_ascent_cp(alpha_long=True)
    ctrl = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    cp_sp.flags |= SubaruFlagsSP.EYESIGHT_BRAKE_GUARD.value

    # Open-road downhill windup (Car_Follow=0) is ignored even at bp=511
    act, vl = _run(ctrl, accel=0.0, es_bp=511, car_follow=0)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 0)
    self.assertEqual(act.speed, 0.0)

    # Unseen stopped/slow car ahead (leadVisible has stayed False, NOT recently departed):
    # EyeSight Lead-Brake Guard MUST still fire so missed-lead emergencies are protected!
    ctrl_unseen = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    act, vl = _run(ctrl_unseen, accel=0.2, es_bp=560, car_follow=1, lead_visible=False)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 120)
    self.assertEqual(act.speed, 1.0)

    # Turning-out / departed lead (tracked >= 0.3 s then cleared -> leadVisible goes True -> False):
    # 3.0 s grace period suppresses EyeSight's lagging phantom brake spike (bp=560)
    ctrl_lost = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    for _ in range(35):
      _run(ctrl_lost, accel=-0.2, es_bp=250, car_follow=1, lead_visible=True)
    act, vl = _run(ctrl_lost, accel=0.2, es_bp=560, car_follow=1, lead_visible=False)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 0)
    self.assertEqual(act.speed, 0.0)
    # After 3.0 s grace period expires, a genuine unseen lead can trigger the guard again
    for _ in range(305):
      _run(ctrl_lost, accel=0.0, es_bp=0, car_follow=0, lead_visible=False)
    act, vl = _run(ctrl_lost, accel=0.2, es_bp=560, car_follow=1, lead_visible=False)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 120)
    self.assertEqual(act.speed, 1.0)

    # Driver signaling lane change / pass suppresses guard
    act, vl = _run(ctrl, accel=0.0, es_bp=560, car_follow=1, lead_visible=True, left_blinker=True)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 0)
    self.assertEqual(act.speed, 0.0)

    # Mild/moderate lead braking below entry threshold (bp=400 < 450) is ignored
    act, vl = _run(ctrl, accel=0.0, es_bp=400, car_follow=1)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 0)
    self.assertEqual(act.speed, 0.0)

    # Drastic stereo lead braking (bp=520 >= 450) with confirmed openpilot lead latches guard and ramps smoothly
    act, vl = _run(ctrl, accel=0.3, es_bp=520, car_follow=1)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 120)
    self.assertEqual(vl["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_ENGINE_BRAKE)
    self.assertEqual(vl["ES_Status"]["Cruise_RPM"], CarControllerParams.RPM_INACTIVE)
    self.assertEqual(vl["ES_DashStatus"]["Brake_Lights"], 1)
    self.assertEqual(act.speed, 1.0)

    # Continues ramping smoothly up to full 520 across 20 Hz ticks (120 -> 240 -> 360 -> 480 -> 520)
    for expected in (240, 360, 480, 520):
      act, vl = _run(ctrl, accel=0.3, es_bp=520, car_follow=1)
      self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], expected)
      self.assertEqual(act.speed, 1.0)

    # Hysteresis: tracks downward immediately and stays latched down to 250 (>= 180) without chatter
    act, vl = _run(ctrl, accel=0.0, es_bp=250, car_follow=1)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 250)
    self.assertEqual(act.speed, 1.0)

    # Openpilot stronger braking wins seamlessly over EyeSight
    act, vl = _run(ctrl, accel=-2.8, es_bp=250, car_follow=1)
    self.assertGreater(vl["ES_Brake"]["Brake_Pressure"], 450)
    self.assertEqual(act.speed, 0.0)

    # Fresh controller: clips non-AEB EyeSight request to ASCENT_BRAKE_MAX (safely below Panda 800 cap) after ramp
    ctrl_clip = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    for _ in range(7):
      act, vl = _run(ctrl_clip, accel=0.0, es_bp=950, car_follow=1)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], CarControllerParams.ASCENT_BRAKE_MAX)
    self.assertEqual(act.speed, 1.0)

    # Releases cleanly when es_bp drops below exit floor (150 < 180)
    act, vl = _run(ctrl_clip, accel=0.0, es_bp=150, car_follow=1)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 0)
    self.assertEqual(act.speed, 0.0)

    # Departing right-turn lead (openpilot braked -1.05 m/s^2 then released to -0.15 m/s^2 while EyeSight lags
    # and spikes to 560 BP): guard stays suppressed instead of phantom-braking
    ctrl_turn = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    _run(ctrl_turn, accel=-1.05, es_bp=280, car_follow=1, lead_visible=True)
    act, vl = _run(ctrl_turn, accel=-0.15, es_bp=560, car_follow=1, lead_visible=True)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 0)
    self.assertEqual(act.speed, 0.0)

    # Turning-out lead with partial release (-0.92 -> -0.67 m/s^2, still negative): suppressed by lead_releasing
    ctrl_partial = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    _run(ctrl_partial, accel=-0.92, es_bp=405, car_follow=1, lead_visible=True)
    act, vl = _run(ctrl_partial, accel=-0.67, es_bp=520, car_follow=1, lead_visible=True)
    self.assertEqual(act.speed, 0.0)

    # Single-frame leadVisible flicker during 3.0 s grace window must NOT wipe grace and allow phantom re-latch
    ctrl_flick = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    for _ in range(35):
      _run(ctrl_flick, accel=-0.2, es_bp=250, car_follow=1, lead_visible=True)
    _run(ctrl_flick, accel=0.0, es_bp=560, car_follow=1, lead_visible=False)
    _run(ctrl_flick, accel=0.0, es_bp=560, car_follow=1, lead_visible=True)  # 1-frame flicker
    act, vl = _run(ctrl_flick, accel=0.0, es_bp=560, car_follow=1, lead_visible=False)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 0)
    self.assertEqual(act.speed, 0.0)

    # Tracked lead while openpilot is already actively braking (-1.3 m/s^2): EyeSight 651 ignored, extreme 700 fires
    ctrl_brk = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    act, vl = _run(ctrl_brk, accel=-1.3, es_bp=651, car_follow=1, lead_visible=True)
    self.assertEqual(act.speed, 0.0)
    act, vl = _run(ctrl_brk, accel=-1.3, es_bp=700, car_follow=1, lead_visible=True)
    self.assertEqual(act.speed, 1.0)

    # Brief gas-pedal override during phantom EyeSight brake must NOT wipe grace or re-slam on lift-off
    ctrl_gas = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    for _ in range(35):
      _run(ctrl_gas, accel=-0.2, es_bp=250, car_follow=1, lead_visible=True)
    cs_gas = _make_cs(v_ego=20.0)
    cs_gas.out.gasPressed = True
    cs_gas.es_distance_msg["Car_Follow"] = 1
    cs_gas.es_brake_msg.update({"Cruise_Activated": 1, "Cruise_Brake_Active": 1, "Brake_Pressure": 697})
    cc_gas = _make_cc(long_active=False, accel=0.0, lead_visible=False)
    cc_gas.enabled = True
    ctrl_gas.frame = 0
    ctrl_gas.update(cc_gas, SimpleNamespace(), cs_gas, 0)
    act, vl = _run(ctrl_gas, accel=0.0, es_bp=697, car_follow=1, lead_visible=False)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 0)
    self.assertEqual(act.speed, 0.0)
    # Once EyeSight brake clears below EXIT_BP and grace expires, future unseen emergencies fire normally
    for _ in range(305):
      _run(ctrl_gas, accel=0.0, es_bp=0, car_follow=0, es_cba=0, lead_visible=False)
    act, vl = _run(ctrl_gas, accel=0.0, es_bp=560, car_follow=1, lead_visible=False)
    self.assertEqual(act.speed, 1.0)

  def test_stale_bus2_blocks_alpha_long_tx_and_aeb_guard(self):
    cp, cp_sp = _make_ascent_cp(alpha_long=True)
    cp_sp.flags |= SubaruFlagsSP.EYESIGHT_BRAKE_GUARD.value
    ctrl = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)

    # Before first Bus 2 ES_Distance arrives (or after >250 ms dropout), Alpha Long must not send 0x220/0x221/0x222
    cs_unseen = _make_cs(v_ego=20.0)
    cs_unseen.es_distance_seen = False
    cs_unseen.es_brake_seen = False
    ctrl.frame = 0
    _, sends = ctrl.update(_make_cc(long_active=True, accel=0.2), SimpleNamespace(), cs_unseen, 0)
    self.assertEqual([a for a, _, b in sends if b == CanBus.main and a in (0x220, 0x221, 0x222)], [])

    # Stale ES_Brake must never trigger EyeSight Lead-Brake Guard or stale AEB passthrough
    cs_stale_brk = _make_cs(v_ego=20.0)
    cs_stale_brk.es_distance_seen = True
    cs_stale_brk.es_brake_seen = False
    cs_stale_brk.es_distance_msg["Car_Follow"] = 1
    cs_stale_brk.es_brake_msg.update({"AEB_Status": 8, "Cruise_Activated": 1, "Cruise_Brake_Active": 1, "Brake_Pressure": 1500})
    ctrl.frame = 0
    act, sends_brk = ctrl.update(_make_cc(long_active=True, accel=0.2), SimpleNamespace(), cs_stale_brk, 0)
    vl = _decode_sends(sends_brk)
    self.assertEqual(vl["ES_Brake"]["AEB_Status"], 0)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 0)
    self.assertEqual(act.speed, 0.0)

  def test_carstate_rx_freshness_expiry(self):
    from opendbc.car.subaru.carstate import RX_STALE_FRAMES
    cp, cp_sp = _make_ascent_cp(alpha_long=True)
    cs = CarState(cp, cp_sp)
    parsers = CarState.get_can_parsers(cp, cp_sp)
    cs.update(parsers)  # subscribe lazy CANParser signals
    self.assertFalse(cs.es_distance_seen)
    self.assertFalse(cs.es_brake_seen)
    self.assertFalse(cs.es_status_seen)
    self.assertFalse(cs.brake_pressure_seen)
    self.assertFalse(cs.brake_status_seen)
    self.assertFalse(cs.throttle_seen)
    self.assertFalse(cs.g_sensor_seen)

    packer = CANPacker(DBC[CAR.SUBARU_ASCENT][Bus.pt])
    a_d, d_d, _ = packer.make_can_msg("ES_Distance", CanBus.camera, {"COUNTER": 1})
    a_b, d_b, _ = packer.make_can_msg("ES_Brake", CanBus.camera, {"COUNTER": 1})
    a_es, d_es, _ = packer.make_can_msg("ES_Status", CanBus.camera, {"COUNTER": 1})
    a_p, d_p, _ = packer.make_can_msg("Brake_Pressure_L_R", CanBus.main, {"COUNTER": 1})
    a_s, d_s, _ = packer.make_can_msg("Brake_Status", CanBus.main, {"COUNTER": 1})
    a_t, d_t, _ = packer.make_can_msg("Throttle", CanBus.main, {"COUNTER": 1})
    a_g, d_g, _ = packer.make_can_msg("G_Sensor", CanBus.main, {"Longitudinal": 0.8})
    parsers[Bus.cam].update([(0, [(a_d, d_d, CanBus.camera), (a_b, d_b, CanBus.camera), (a_es, d_es, CanBus.camera)])])
    parsers[Bus.pt].update([(0, [(a_p, d_p, CanBus.main), (a_s, d_s, CanBus.main), (a_t, d_t, CanBus.main), (a_g, d_g, CanBus.main)])])
    cs.update(parsers)
    self.assertTrue(cs.es_distance_seen)
    self.assertTrue(cs.es_brake_seen)
    self.assertTrue(cs.es_status_seen)
    self.assertTrue(cs.brake_pressure_seen)
    self.assertTrue(cs.brake_status_seen)
    self.assertTrue(cs.throttle_seen)
    self.assertTrue(cs.g_sensor_seen)
    self.assertAlmostEqual(cs.g_sensor_long, 0.8, places=2)

    # Without new RX for RX_STALE_FRAMES+1 ticks (>250 ms), all seven expire to False
    for _ in range(RX_STALE_FRAMES + 1):
      parsers[Bus.cam].update([(0, [])])
      parsers[Bus.pt].update([(0, [])])
      cs.update(parsers)
    self.assertFalse(cs.es_distance_seen)
    self.assertFalse(cs.es_brake_seen)
    self.assertFalse(cs.es_status_seen)
    self.assertFalse(cs.brake_pressure_seen)
    self.assertFalse(cs.brake_status_seen)
    self.assertFalse(cs.throttle_seen)
    self.assertFalse(cs.g_sensor_seen)

  def test_carstate_cruise_distance_bar_sync(self):
    packer = CANPacker(DBC[CAR.SUBARU_ASCENT][Bus.pt])

    def _send_dist(cs_obj, parsers_obj, dist, counter):
      addr, dat, _ = packer.make_can_msg("ES_DashStatus", CanBus.camera, {"Cruise_Distance": dist, "COUNTER": counter % 16})
      parsers_obj[Bus.cam].update([(0, [(addr, dat, CanBus.camera)])])
      cs_obj.update(parsers_obj)
      return cs_obj.consume_cruise_distance_personality()

    # Disabled when openpilotLongitudinalControl is False (Stock ACC / ICBM / ICBM+S)
    cp_off, cp_sp_off = _make_ascent_cp(alpha_long=False)
    cs_off = CarState(cp_off, cp_sp_off)
    parsers_off = CarState.get_can_parsers(cp_off, cp_sp_off)
    cs_off.update(parsers_off)
    self.assertIsNone(_send_dist(cs_off, parsers_off, 1, 1))
    self.assertIsNone(_send_dist(cs_off, parsers_off, 3, 2))

    # Enabled in Alpha Longitudinal: 1->Aggressive(0), 2->Standard(1), 3/4->Relaxed(2); 0 (Main OFF) ignored
    cp, cp_sp = _make_ascent_cp(alpha_long=True)
    cs = CarState(cp, cp_sp)
    parsers = CarState.get_can_parsers(cp, cp_sp)
    cs.update(parsers)  # subscribe lazy signals; no RX yet -> None
    self.assertIsNone(cs.consume_cruise_distance_personality())

    # Cruise Main OFF (dist=0) ignored
    self.assertIsNone(_send_dist(cs, parsers, 0, 1))
    # Initial sync to 1 bar -> Aggressive (0), consumed once
    self.assertEqual(_send_dist(cs, parsers, 1, 2), 0)
    self.assertIsNone(cs.consume_cruise_distance_personality())
    # Steady 1 bar -> no re-trigger (preserves UI overrides)
    self.assertIsNone(_send_dist(cs, parsers, 1, 3))
    # Distance Up: 1 -> 2 -> 3 -> 4
    self.assertEqual(_send_dist(cs, parsers, 2, 4), 1)
    self.assertEqual(_send_dist(cs, parsers, 3, 5), 2)
    self.assertEqual(_send_dist(cs, parsers, 4, 6), 2)
    # Cruise Main OFF (0) then back ON at 4 -> preserves prev_cruise_distance=4, no re-trigger
    self.assertIsNone(_send_dist(cs, parsers, 0, 7))
    self.assertIsNone(_send_dist(cs, parsers, 4, 8))
    # Distance Down: 4 -> 3 -> 2 -> 1
    self.assertEqual(_send_dist(cs, parsers, 3, 9), 2)
    self.assertEqual(_send_dist(cs, parsers, 2, 10), 1)
    self.assertEqual(_send_dist(cs, parsers, 1, 11), 0)

  def test_g_sensor_grade_overrides_device_pitch_and_rejects_squat(self):
    cp, cp_sp = _make_ascent_cp(alpha_long=True)

    def _run_gs(g_long, a_ego, pitch_rad=0.0):
      ctrl = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
      cs = _make_cs(v_ego=15.0)
      cs.out.aEgo = a_ego
      cs.g_sensor_seen = True
      cs.g_sensor_long = g_long
      for _ in range(300):
        ctrl.update(_make_cc(long_active=False, orientation_ned=(0.0, pitch_rad, 0.0)), SimpleNamespace(), cs, 0)
      ctrl.frame = 0
      _, sends = ctrl.update(_make_cc(long_active=True, accel=0.0, orientation_ned=(0.0, pitch_rad, 0.0)), SimpleNamespace(), cs, 0)
      return _decode_sends(sends)

    # Flat road accelerating hard (+1.5 m/s^2) with windshield squat (+0.05 rad):
    # G_Sensor.Longitudinal == aEgo -> net grade 0.0, completely ignoring device pitch bias/squat
    vl_flat = _run_gs(g_long=0.0, a_ego=0.0, pitch_rad=0.0)
    vl_squat = _run_gs(g_long=1.5, a_ego=1.5, pitch_rad=0.05)
    self.assertEqual(vl_squat["ES_Distance"]["Cruise_Throttle"], vl_flat["ES_Distance"]["Cruise_Throttle"])

    # True +0.8 m/s^2 (~8%) uphill at steady speed -> adds significant throttle even if device pitch reads 0
    vl_up = _run_gs(g_long=0.8, a_ego=0.0, pitch_rad=0.0)
    self.assertGreater(vl_up["ES_Distance"]["Cruise_Throttle"], vl_flat["ES_Distance"]["Cruise_Throttle"] + 300)

    # True -0.8 m/s^2 (~-8%) downhill -> reduces throttle and enters hydraulic braking
    vl_down = _run_gs(g_long=-0.8, a_ego=0.0, pitch_rad=0.0)
    self.assertLess(vl_down["ES_Distance"]["Cruise_Throttle"], vl_flat["ES_Distance"]["Cruise_Throttle"] - 300)
    self.assertGreater(vl_down["ES_Brake"]["Brake_Pressure"], 0)

  def test_brake_light_hysteresis(self):
    cp, cp_sp = _make_ascent_cp(alpha_long=True)
    ctrl = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    cs = _make_cs(v_ego=15.0)

    def _step(accel, long_active=True):
      ctrl.frame = 0
      _, sends = ctrl.update(_make_cc(long_active=long_active, accel=accel), SimpleNamespace(), cs, 0)
      return _decode_sends(sends)

    # Light braking below ON threshold (70 BP): lights stay OFF
    vl1 = _step(-0.45)  # ~50 BP
    self.assertGreater(vl1["ES_Brake"]["Brake_Pressure"], 25)
    self.assertLess(vl1["ES_Brake"]["Brake_Pressure"], CarControllerParams.BRAKE_LIGHTS_ON)
    self.assertEqual(vl1["ES_Brake"]["Cruise_Brake_Lights"], 0)
    self.assertEqual(vl1["ES_Status"]["Brake_Lights"], 0)
    self.assertEqual(vl1["ES_DashStatus"]["Brake_Lights"], 0)

    # Crossing >= 70 BP turns lights ON across ES_Brake, ES_Status, and ES_DashStatus
    vl2 = _step(-0.8)  # > 100 BP
    self.assertGreaterEqual(vl2["ES_Brake"]["Brake_Pressure"], CarControllerParams.BRAKE_LIGHTS_ON)
    self.assertEqual(vl2["ES_Brake"]["Cruise_Brake_Lights"], 1)
    self.assertEqual(vl2["ES_Status"]["Brake_Lights"], 1)
    self.assertEqual(vl2["ES_DashStatus"]["Brake_Lights"], 1)

    # Easing back to ~50 BP (between OFF=25 and ON=70) keeps lights ON without flicker
    vl3 = _step(-0.45)
    self.assertGreaterEqual(vl3["ES_Brake"]["Brake_Pressure"], CarControllerParams.BRAKE_LIGHTS_OFF)
    self.assertLess(vl3["ES_Brake"]["Brake_Pressure"], CarControllerParams.BRAKE_LIGHTS_ON)
    self.assertEqual(vl3["ES_Brake"]["Cruise_Brake_Lights"], 1)
    self.assertEqual(vl3["ES_Status"]["Brake_Lights"], 1)
    self.assertEqual(vl3["ES_DashStatus"]["Brake_Lights"], 1)

    # Dropping below OFF threshold (< 25 BP) turns lights OFF cleanly
    vl4 = _step(-0.30)  # < 25 BP
    self.assertLess(vl4["ES_Brake"]["Brake_Pressure"], CarControllerParams.BRAKE_LIGHTS_OFF)
    self.assertEqual(vl4["ES_Brake"]["Cruise_Brake_Lights"], 0)
    self.assertEqual(vl4["ES_Status"]["Brake_Lights"], 0)
    self.assertEqual(vl4["ES_DashStatus"]["Brake_Lights"], 0)

    # Disengaging immediately clears brake lights even if latched ON
    _step(-0.8)
    vl5 = _step(-0.8, long_active=False)
    self.assertEqual(vl5["ES_Brake"]["Cruise_Brake_Lights"], 0)
    self.assertEqual(vl5["ES_Status"]["Brake_Lights"], 0)
    self.assertEqual(vl5["ES_DashStatus"]["Brake_Lights"], 0)

  def test_cruise_coasting_deadband_and_brake_hysteresis(self):
    cp, cp_sp = _make_ascent_cp(alpha_long=True)
    ctrl = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
    cs = _make_cs(v_ego=22.4)  # 50 mph -> eb_accel ~ -0.324, coast_band = 0.08, brk_enter ~ -0.404

    def _step(accel):
      ctrl.frame = 0
      _, sends = ctrl.update(_make_cc(long_active=True, accel=accel), SimpleNamespace(), cs, 0)
      return _decode_sends(sends)

    # Inside coasting band (-0.33..-0.39): zero-fuel coast (1818), zero brake, no chatter
    for a in (-0.33, -0.36, -0.39, -0.34, -0.38):
      vl = _step(a)
      self.assertEqual(vl["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_INACTIVE)
      self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 0)

    # Crossing below brk_enter (-0.45): latches braking_active, engages light hydraulic brake & engine brake
    vl_in = _step(-0.45)
    self.assertTrue(ctrl._ascent_braking_active)
    self.assertGreater(vl_in["ES_Brake"]["Brake_Pressure"], 0)
    self.assertLess(vl_in["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_INACTIVE)

    # Small ripple back into [-0.40, -0.33] stays latched without firing positive throttle bursts (>1818)
    for a in (-0.38, -0.35, -0.39):
      vl_hold = _step(a)
      self.assertTrue(ctrl._ascent_braking_active)
      self.assertLessEqual(vl_hold["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_INACTIVE)

    # Climbing back above eb_accel (-0.30) cleanly releases braking latch and resumes smooth throttle
    vl_out = _step(-0.30)
    self.assertFalse(ctrl._ascent_braking_active)
    self.assertEqual(vl_out["ES_Brake"]["Brake_Pressure"], 0)
    self.assertGreater(vl_out["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_INACTIVE)

  def test_paddle_shift_manual_gears_drivable(self):
    cp, cp_sp = _make_ascent_cp(alpha_long=True)
    cs = CarState(cp, cp_sp)
    parsers = CarState.get_can_parsers(cp, cp_sp)
    packer = CANPacker(DBC[CAR.SUBARU_ASCENT][Bus.pt])

    self.assertIn(structs.CarState.GearShifter.manumatic, CarInterface.DRIVABLE_GEARS)

    # Trigger lazy CANParser signal registration before feeding synthetic CAN frames
    cs.update(parsers)
    cnt = 0

    def _gear_state(raw_gear: int):
      nonlocal cnt
      cnt = (cnt + 1) % 16
      a_t, d_t, _ = packer.make_can_msg("Transmission", CanBus.main, {"Gear": raw_gear, "COUNTER": cnt})
      parsers[Bus.pt].update([(cnt * 10_000_000, [(a_t, d_t, CanBus.main)])])
      out, _ = cs.update(parsers)
      return out.gearShifter

    # Standard PRND
    self.assertEqual(_gear_state(4), structs.CarState.GearShifter.park)
    self.assertEqual(_gear_state(3), structs.CarState.GearShifter.reverse)
    self.assertEqual(_gear_state(2), structs.CarState.GearShifter.neutral)
    self.assertEqual(_gear_state(121), structs.CarState.GearShifter.drive)
    # Forward paddle-shift / manual CVT gears 1..8 all map to manumatic (drivable)
    for raw in (137, 145, 153, 161, 169, 177, 185, 193):
      self.assertEqual(_gear_state(raw), structs.CarState.GearShifter.manumatic, raw)
    # Invalid / transition values stay unknown
    for raw in (0, 1, 5, 99, 255):
      self.assertEqual(_gear_state(raw), structs.CarState.GearShifter.unknown, raw)


if __name__ == "__main__":
  unittest.main()
