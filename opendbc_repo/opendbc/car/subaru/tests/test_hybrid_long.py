from types import SimpleNamespace
import unittest

from opendbc.can import CANParser
from opendbc.car import Bus, gen_empty_fingerprint, structs
from opendbc.car.subaru.carcontroller import CarController
from opendbc.car.subaru.interface import CarInterface
from opendbc.car.subaru.values import CAR, DBC, CanBus, CarControllerParams
from opendbc.sunnypilot.car.subaru.hybrid_long import (
  HYBRID_BLEND_TICKS,
  HYBRID_ENTRY_CONFIRM_TICKS,
  HYBRID_RELEASE_CONFIRM_TICKS,
  HybridState,
)
from opendbc.sunnypilot.car.subaru.values_ext import SubaruFlagsSP

LongCtrlState = structs.CarControl.Actuators.LongControlState
SendButtonState = structs.IntelligentCruiseButtonManagement.SendButtonState


def _make_hybrid_ctrl():
  fp = gen_empty_fingerprint()
  cp = CarInterface.get_params(CAR.SUBARU_ASCENT, fp, [], alpha_long=False, is_release=False, docs=False)
  cp_sp = CarInterface.get_params_sp(cp, CAR.SUBARU_ASCENT, fp, [], alpha_long=False, is_release_sp=False, docs=False)
  # Mirror card.py ordering: CarController constructed before setup_interfaces mutates CP_SP
  ctrl = CarController(DBC[CAR.SUBARU_ASCENT], cp, cp_sp)
  cp_sp.pcmCruiseSpeed = False
  cp_sp.flags |= SubaruFlagsSP.HYBRID_LONG.value
  return ctrl


def _make_cs(v_ego=12.0, standstill=False, es_thr=2600, es_rpm=1550, es_bp=0, es_cba=0, es_aeb=0, car_follow=0, bs_es_brk=0):
  return SimpleNamespace(
    out=SimpleNamespace(
      vEgo=v_ego,
      standstill=standstill,
      steeringTorque=0.0,
      steeringRateDeg=0.0,
      carFaultedNonCritical=False,
      cruiseState=SimpleNamespace(enabled=True, available=True, speed=13.4),
    ),
    cruise_set_speed_cluster=30,
    es_distance_seen=True,
    brake_pressure_seen=True,
    brake_status_seen=True,
    brake_pressure_msg={
      "CHECKSUM": 0, "COUNTER": 0, "Signal1": 0, "Steering_Angle": 0.0, "Signal2": 0,
      "Brake_1": 20, "Brake_2": 20,
    },
    brake_status_msg={
      "CHECKSUM": 0, "COUNTER": 0, "Signal1": 0x123456789,
      "ES_Brake": bs_es_brk, "Signal2": 4, "Brake": 0, "Signal3": 0,
    },
    es_distance_msg={
      "CHECKSUM": 0, "COUNTER": 0, "Signal1": 0, "Cruise_Fault": 0,
      "Cruise_Throttle": es_thr, "Signal2": 0, "Car_Follow": car_follow, "Low_Speed_Follow": 0,
      "Cruise_Soft_Disable": 0, "Signal7": 0, "Cruise_Brake_Active": es_cba, "Distance_Swap": 0,
      "Cruise_EPB": 0, "Signal4": 0, "Close_Distance": 0, "Signal5": 0,
      "Cruise_Cancel": 0, "Cruise_Set": 0, "Cruise_Resume": 0, "Signal6": 0,
    },
    es_brake_msg={
      "CHECKSUM": 0, "COUNTER": 0, "Signal1": 0, "Brake_Pressure": es_bp,
      "AEB_Status": es_aeb, "Cruise_Brake_Lights": 0, "Cruise_Brake_Fault": 0,
      "Cruise_Brake_Active": es_cba, "Cruise_Activated": 1, "Signal3": 0,
    },
    es_status_msg={
      "CHECKSUM": 0, "COUNTER": 0, "Signal1": 0, "Cruise_Fault": 0,
      "Cruise_RPM": es_rpm, "Cruise_Activated": 1, "Brake_Lights": 0, "Cruise_Hold": 0, "Signal3": 0,
    },
    es_dashstatus_msg={
      "CHECKSUM": 0, "COUNTER": 0, "PCB_Off": 0, "LDW_Off": 0, "Signal1": 0,
      "Cruise_State_Msg": 0, "LKAS_State_Msg": 0, "Signal2": 0, "Cruise_Soft_Disable": 0,
      "Cruise_Status_Msg": 0, "Signal3": 0, "Cruise_Distance": 2, "Signal4": 0,
      "Conventional_Cruise": 0, "Signal5": 0, "Cruise_Disengaged_Dash": 0,
      "Cruise_Activated_Dash": 1, "Signal6": 0, "Cruise_Set_Speed": 30,
      "Cruise_Fault": 0, "Cruise_On": 1, "Display_Own_Car": 0, "Brake_Lights": 0,
      "Car_Follow": 0, "Signal7": 0, "Far_Distance": 0, "Cruise_State": 0,
    },
    es_lkas_state_msg={
      "CHECKSUM": 0, "COUNTER": 0, "LKAS_Alert_Msg": 0, "Signal1": 0, "LKAS_ACTIVE": 0,
      "LKAS_Dash_State": 0, "Signal2": 0, "Backward_Speed_Limit_Menu": 0,
      "LKAS_Left_Line_Enable": 0, "LKAS_Left_Line_Light_Blink": 0,
      "LKAS_Right_Line_Enable": 0, "LKAS_Right_Line_Light_Blink": 0,
      "LKAS_Left_Line_Visible": 0, "LKAS_Right_Line_Visible": 0, "LKAS_Alert": 0, "Signal3": 0,
    },
  )


def _make_cc(long_active=True, accel=0.0, long_state=LongCtrlState.pid, lead_visible=False, cancel=False):
  actuators = structs.CarControl.Actuators.new_message(
    torque=0.0, accel=accel, longControlState=long_state,
  ).as_reader()
  return SimpleNamespace(
    enabled=long_active,
    latActive=False,
    longActive=long_active,
    actuators=actuators,
    hudControl=SimpleNamespace(
      leadVisible=lead_visible,
      visualAlert=structs.CarControl.HUDControl.VisualAlert.none,
      leftLaneVisible=False,
      rightLaneVisible=False,
      leftLaneDepart=False,
      rightLaneDepart=False,
    ),
    cruiseControl=SimpleNamespace(cancel=cancel),
  )


def _make_cc_sp():
  return SimpleNamespace(
    intelligentCruiseButtonManagement=SimpleNamespace(sendButton=SendButtonState.none, vTarget=30)
  )


def _decode_main(can_sends):
  parser = CANParser(DBC[CAR.SUBARU_ASCENT][Bus.pt],
                     [("ES_Distance", 20), ("ES_Brake", 20), ("ES_Status", 20), ("ES_DashStatus", 10)], CanBus.main)
  parser.update([(0, [(a, d, b) for a, d, b in can_sends if b == CanBus.main])])
  return parser.vl


def _decode_cam(can_sends):
  parser = CANParser(DBC[CAR.SUBARU_ASCENT][Bus.pt], [("Brake_Status", 50)], CanBus.camera)
  parser.update([(0, [(a, d, b) for a, d, b in can_sends if b == CanBus.camera])])
  return parser.vl


class TestSubaruHybridStopSign(unittest.TestCase):
  def test_stays_passthrough_on_highway_or_with_lead(self):
    ctrl = _make_hybrid_ctrl()
    self.assertTrue(ctrl.hybrid_enabled)

    # Highway speed (25 m/s = 56 mph) with strong decel must stay PASSTHROUGH
    for i in range(10):
      ctrl.frame = i * 5
      _, sends = ctrl.update(_make_cc(accel=-1.5), _make_cc_sp(), _make_cs(v_ego=25.0, es_thr=3100, es_rpm=1900), 0)
    self.assertEqual(ctrl.hybrid_state, HybridState.PASSTHROUGH)
    vl = _decode_main(sends)
    self.assertEqual(vl["ES_Distance"]["Cruise_Throttle"], 3100)
    self.assertEqual(vl["ES_Status"]["Cruise_RPM"], 1900)

    # Low speed with lead car visible must also stay PASSTHROUGH (let EyeSight handle lead car)
    for i in range(10):
      ctrl.frame = (10 + i) * 5
      ctrl.update(_make_cc(accel=-1.5, lead_visible=True), _make_cc_sp(), _make_cs(v_ego=10.0), 0)
    self.assertEqual(ctrl.hybrid_state, HybridState.PASSTHROUGH)

    # Normal cruise speed-overshoot floor (A_CRUISE_MIN = -0.50) must NOT trigger OVERRIDE
    for i in range(10):
      ctrl.frame = (20 + i) * 5
      ctrl.update(_make_cc(accel=-0.50), _make_cc_sp(), _make_cs(v_ego=12.0), 0)
    self.assertEqual(ctrl.hybrid_state, HybridState.PASSTHROUGH)

    # Genuine e2e stop-sign braking (-0.60 < HYBRID_ENTRY_ACCEL = -0.55) triggers OVERRIDE after debounce
    for i in range(HYBRID_ENTRY_CONFIRM_TICKS):
      ctrl.frame = (30 + i) * 5
      ctrl.update(_make_cc(accel=-0.60), _make_cc_sp(), _make_cs(v_ego=12.0), 0)
    self.assertEqual(ctrl.hybrid_state, HybridState.OVERRIDE)

  def test_stop_sign_override_standstill_and_bumpless_blend_back(self):
    ctrl = _make_hybrid_ctrl()
    tick = 0

    # Approach stop sign at 12 m/s (27 mph), no lead, e2e braking -1.2 m/s^2 -> enters OVERRIDE after debounce
    for _ in range(HYBRID_ENTRY_CONFIRM_TICKS):
      ctrl.frame = tick * 5
      _, sends = ctrl.update(_make_cc(accel=-1.2), _make_cc_sp(), _make_cs(v_ego=12.0, es_thr=2500, bs_es_brk=1), 0)
      tick += 1
    self.assertEqual(ctrl.hybrid_state, HybridState.OVERRIDE)
    vl = _decode_main(sends)
    self.assertEqual(vl["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_ENGINE_BRAKE)
    self.assertGreater(vl["ES_Brake"]["Brake_Pressure"], 200)
    # 0x13c ES_Brake masked to 0 (EyeSight's Cruise_Brake_Active) on Bus 2 while overriding
    ctrl.frame = tick * 10  # divisible by both 2 and 5
    new_act, sends_both = ctrl.update(_make_cc(accel=-2.0, long_state=LongCtrlState.stopping), _make_cc_sp(),
                                      _make_cs(v_ego=0.0, standstill=True, es_thr=5500, bs_es_brk=1), 0)
    vl_both = _decode_main(sends_both)
    self.assertEqual(vl_both["ES_Status"]["Cruise_Hold"], 1)
    self.assertGreaterEqual(vl_both["ES_Brake"]["Brake_Pressure"], CarControllerParams.ASCENT_STANDSTILL_MIN_BRAKE)
    self.assertEqual(vl_both["ES_DashStatus"]["Brake_Lights"], 1)
    self.assertEqual(int(new_act.speed), int(HybridState.OVERRIDE))
    self.assertEqual(_decode_cam(sends_both)["Brake_Status"]["ES_Brake"], 0)

    # Clear stop sign & launch: release_confirm ticks -> BLENDING_OUT
    for _ in range(HYBRID_RELEASE_CONFIRM_TICKS):
      tick += 1
      ctrl.frame = tick * 5
      new_act, _ = ctrl.update(_make_cc(accel=0.8), _make_cc_sp(), _make_cs(v_ego=8.0, es_thr=3200, es_rpm=1800), 0)
    self.assertEqual(ctrl.hybrid_state, HybridState.BLENDING_OUT)
    self.assertEqual(int(new_act.speed), int(HybridState.BLENDING_OUT))

    # Blend ticks -> returns cleanly to PASSTHROUGH
    for _ in range(HYBRID_BLEND_TICKS):
      tick += 1
      ctrl.frame = tick * 5
      new_act, sends = ctrl.update(_make_cc(accel=0.2), _make_cc_sp(), _make_cs(v_ego=10.0, es_thr=2400, es_rpm=1450), 0)
    self.assertEqual(ctrl.hybrid_state, HybridState.PASSTHROUGH)
    self.assertEqual(int(new_act.speed), int(HybridState.PASSTHROUGH))
    self.assertEqual(_decode_main(sends)["ES_Distance"]["Cruise_Throttle"], 2400)

  def test_immediate_yield_to_factory_aeb(self):
    ctrl = _make_hybrid_ctrl()
    for i in range(HYBRID_ENTRY_CONFIRM_TICKS):
      ctrl.frame = i * 5
      ctrl.update(_make_cc(accel=-1.2), _make_cc_sp(), _make_cs(v_ego=12.0), 0)
    self.assertEqual(ctrl.hybrid_state, HybridState.OVERRIDE)

    # Factory EyeSight AEB fires -> immediately yields to PASSTHROUGH and forwards AEB verbatim
    ctrl.frame = 100
    _, sends = ctrl.update(_make_cc(accel=0.5), _make_cc_sp(),
                           _make_cs(v_ego=10.0, es_aeb=8, es_bp=1500, es_cba=1, bs_es_brk=1), 0)
    self.assertEqual(ctrl.hybrid_state, HybridState.PASSTHROUGH)
    self.assertEqual(_decode_main(sends)["ES_Brake"]["AEB_Status"], 8)
    self.assertEqual(_decode_main(sends)["ES_Brake"]["Brake_Pressure"], 1500)
    self.assertEqual(_decode_cam(sends)["Brake_Status"]["ES_Brake"], 1)

  def test_gas_override_during_stop_sign_holds_neutral_instead_of_surging(self):
    ctrl = _make_hybrid_ctrl()
    for i in range(HYBRID_ENTRY_CONFIRM_TICKS):
      ctrl.frame = i * 5
      ctrl.update(_make_cc(accel=-1.2), _make_cc_sp(), _make_cs(v_ego=8.0, es_thr=4200), 0)
    self.assertEqual(ctrl.hybrid_state, HybridState.OVERRIDE)

    # Driver lightly taps gas pedal (CC.longActive=False, gasPressed=True) while EyeSight wound up to 4400:
    # must hold neutral Panda-safe idle (1818/0/0) and enter BLENDING_OUT rather than surging 4400 to ECM
    cs_gas = _make_cs(v_ego=8.0, es_thr=4400, es_rpm=2400)
    cs_gas.out.gasPressed = True
    cs_gas.out.brakePressed = False
    ctrl.frame = 50
    _, sends = ctrl.update(_make_cc(long_active=False, accel=0.0), _make_cc_sp(), cs_gas, 0)
    self.assertEqual(ctrl.hybrid_state, HybridState.BLENDING_OUT)
    vl = _decode_main(sends)
    self.assertEqual(vl["ES_Distance"]["Cruise_Throttle"], CarControllerParams.THROTTLE_INACTIVE)
    self.assertEqual(vl["ES_Brake"]["Brake_Pressure"], 0)
    self.assertEqual(vl["ES_Status"]["Cruise_RPM"], 0)

    # Brake press immediately drops to verbatim PASSTHROUGH (stock ACC disengages)
    cs_brk = _make_cs(v_ego=8.0, es_thr=1818)
    cs_brk.out.gasPressed = False
    cs_brk.out.brakePressed = True
    ctrl.frame = 55
    ctrl.update(_make_cc(long_active=False, accel=0.0), _make_cc_sp(), cs_brk, 0)
    self.assertEqual(ctrl.hybrid_state, HybridState.PASSTHROUGH)

  def test_stale_bus2_dropout_resets_hybrid_and_stops_tx(self):
    ctrl = _make_hybrid_ctrl()
    for i in range(HYBRID_ENTRY_CONFIRM_TICKS):
      ctrl.frame = i * 5
      ctrl.update(_make_cc(accel=-1.2), _make_cc_sp(), _make_cs(v_ego=10.0), 0)
    self.assertEqual(ctrl.hybrid_state, HybridState.OVERRIDE)

    # Bus 2 ES_Distance goes stale -> immediately resets to PASSTHROUGH and emits no 0x220/0x221/0x222
    cs_stale = _make_cs(v_ego=10.0, bs_es_brk=1)
    cs_stale.es_distance_seen = False
    ctrl.frame = 100
    _, sends = ctrl.update(_make_cc(accel=-1.2), _make_cc_sp(), cs_stale, 0)
    self.assertEqual(ctrl.hybrid_state, HybridState.PASSTHROUGH)
    self.assertEqual([a for a, _, b in sends if b == CanBus.main and a in (0x220, 0x221, 0x222)], [])
    # 0x13c on camera bus passes genuine VDC ES_Brake=1 after reset
    self.assertEqual(_decode_cam(sends)["Brake_Status"]["ES_Brake"], 1)


if __name__ == "__main__":
  unittest.main()
