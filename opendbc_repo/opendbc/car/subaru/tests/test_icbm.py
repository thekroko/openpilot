#!/usr/bin/env python3
import unittest
from types import SimpleNamespace

from opendbc.can import CANPacker, CANParser
from opendbc.car import structs
from opendbc.car.subaru.values import SubaruFlags
from opendbc.sunnypilot.car.subaru.icbm import (
  COOLDOWN_FRAMES,
  MAX_LONG_HOLD_FRAMES,
  SHORT_TAP_FRAMES,
  IntelligentCruiseButtonManagementInterface,
  PulseState,
  snap_down_5,
  snap_up_5,
)

SendButtonState = structs.IntelligentCruiseButtonManagement.SendButtonState


def _make_cp(pcm_cruise_speed=False, openpilot_long=False, flags=0):
  cp = SimpleNamespace(openpilotLongitudinalControl=openpilot_long, flags=flags)
  cp_sp = SimpleNamespace(pcmCruiseSpeed=pcm_cruise_speed)
  return cp, cp_sp


def _make_cs(speed_cluster=50, enabled=True, es_distance_seen=True, throttle=2900,
             cruise_set=0, cruise_resume=0, cruise_cancel=0):
  es_dist = {
    "CHECKSUM": 0,
    "COUNTER": 0,
    "Signal1": 0,
    "Cruise_Fault": 0,
    "Cruise_Throttle": throttle,
    "Signal2": 0,
    "Car_Follow": 0,
    "Low_Speed_Follow": 0,
    "Cruise_Soft_Disable": 0,
    "Signal7": 0,
    "Cruise_Brake_Active": 0,
    "Distance_Swap": 0,
    "Cruise_EPB": 0,
    "Signal4": 0,
    "Close_Distance": 0.0,
    "Signal5": 0,
    "Cruise_Cancel": cruise_cancel,
    "Cruise_Set": cruise_set,
    "Cruise_Resume": cruise_resume,
    "Signal6": 0,
  }
  out = SimpleNamespace(cruiseState=SimpleNamespace(enabled=enabled))
  return SimpleNamespace(
    out=out,
    es_distance_msg=es_dist,
    es_distance_seen=es_distance_seen,
    cruise_set_speed_cluster=speed_cluster,
  )


def _make_cc_sp(send_button=SendButtonState.none, v_target=50):
  return SimpleNamespace(
    intelligentCruiseButtonManagement=SimpleNamespace(sendButton=send_button, vTarget=v_target)
  )


def _decode_es_distance(can_data):
  parser = CANParser("subaru_global_2017_generated", [("ES_Distance", 20)], 0)
  parser.update([(0, [can_data])])
  return parser.vl["ES_Distance"]


class TestSubaruIcbm(unittest.TestCase):
  def setUp(self):
    self.packer = CANPacker("subaru_global_2017_generated")

  def test_snap_helpers(self):
    self.assertEqual(snap_up_5(46), 50)
    self.assertEqual(snap_up_5(50), 55)
    self.assertEqual(snap_up_5(68), 70)
    self.assertEqual(snap_down_5(41), 40)
    self.assertEqual(snap_down_5(40), 35)
    self.assertEqual(snap_down_5(45), 40)

  def test_disabled_or_unseen_emits_nothing(self):
    cp, cp_sp = _make_cp(pcm_cruise_speed=True)
    icbm = IntelligentCruiseButtonManagementInterface(cp, cp_sp)
    self.assertFalse(icbm.icbm_enabled)
    self.assertEqual(icbm.update_icbm(_make_cs(), _make_cc_sp(), self.packer, 0, False), [])

    cp, cp_sp = _make_cp(pcm_cruise_speed=False, flags=SubaruFlags.GLOBAL_GEN2)
    self.assertFalse(IntelligentCruiseButtonManagementInterface(cp, cp_sp).icbm_enabled)

    cp, cp_sp = _make_cp(pcm_cruise_speed=False)
    icbm = IntelligentCruiseButtonManagementInterface(cp, cp_sp)
    self.assertEqual(icbm.update_icbm(_make_cs(es_distance_seen=False), _make_cc_sp(), self.packer, 0, False), [])

  def test_short_tap_increase_and_cooldown(self):
    cp, cp_sp = _make_cp()
    icbm = IntelligentCruiseButtonManagementInterface(cp, cp_sp)
    cs = _make_cs(speed_cluster=46, throttle=2894)
    cc_sp = _make_cc_sp(SendButtonState.increase, v_target=55)

    # First 2 frames @ 20 Hz hold Cruise_Resume=1 while preserving exact Cruise_Throttle
    for i in range(SHORT_TAP_FRAMES):
      sends = icbm.update_icbm(cs, cc_sp, self.packer, i * 5, False)
      self.assertEqual(len(sends), 1)
      vl = _decode_es_distance(sends[0])
      self.assertEqual(vl["Cruise_Resume"], 1)
      self.assertEqual(vl["Cruise_Set"], 0)
      self.assertEqual(vl["Cruise_Throttle"], 2894)
      self.assertEqual(icbm.pulse_state, PulseState.SHORT_TAP)

    # Next tick releases button and enters COOLDOWN for COOLDOWN_FRAMES ticks
    sends = icbm.update_icbm(cs, cc_sp, self.packer, SHORT_TAP_FRAMES * 5, False)
    vl = _decode_es_distance(sends[0])
    self.assertEqual(vl["Cruise_Resume"], 0)
    self.assertEqual(icbm.pulse_state, PulseState.COOLDOWN)

    for j in range(1, COOLDOWN_FRAMES + 1):
      sends = icbm.update_icbm(cs, cc_sp, self.packer, (SHORT_TAP_FRAMES + j) * 5, False)
      vl = _decode_es_distance(sends[0])
      self.assertEqual(vl["Cruise_Resume"], 0)
    self.assertEqual(icbm.pulse_state, PulseState.IDLE)

  def test_short_tap_decrease_snap(self):
    cp, cp_sp = _make_cp()
    icbm = IntelligentCruiseButtonManagementInterface(cp, cp_sp)
    cs = _make_cs(speed_cluster=41)
    cc_sp = _make_cc_sp(SendButtonState.decrease, v_target=40)

    sends = icbm.update_icbm(cs, cc_sp, self.packer, 0, False)
    vl = _decode_es_distance(sends[0])
    self.assertEqual(vl["Cruise_Set"], 1)
    self.assertEqual(vl["Cruise_Resume"], 0)
    self.assertEqual(icbm.pulse_state, PulseState.SHORT_TAP)

  def test_long_hold_for_1mph_steps_and_release_on_target(self):
    cp, cp_sp = _make_cp()
    icbm = IntelligentCruiseButtonManagementInterface(cp, cp_sp)
    cc_sp = _make_cc_sp(SendButtonState.decrease, v_target=68)

    # 70 -> 68: snap_down_5(70)=65 < 68, must choose LONG_HOLD
    for i in range(15):
      cs = _make_cs(speed_cluster=70)
      sends = icbm.update_icbm(cs, cc_sp, self.packer, i * 5, False)
      vl = _decode_es_distance(sends[0])
      self.assertEqual(vl["Cruise_Set"], 1)
      self.assertEqual(icbm.pulse_state, PulseState.LONG_HOLD)

    # ECM ticks down to 68 -> must release immediately on next 20 Hz tick
    cs_done = _make_cs(speed_cluster=68)
    sends = icbm.update_icbm(cs_done, cc_sp, self.packer, 15 * 5, False)
    vl = _decode_es_distance(sends[0])
    self.assertEqual(vl["Cruise_Set"], 0)
    self.assertEqual(icbm.pulse_state, PulseState.COOLDOWN)

  def test_long_hold_max_duration_cap(self):
    cp, cp_sp = _make_cp()
    icbm = IntelligentCruiseButtonManagementInterface(cp, cp_sp)
    cs = _make_cs(speed_cluster=70)
    cc_sp = _make_cc_sp(SendButtonState.increase, v_target=72)

    for i in range(MAX_LONG_HOLD_FRAMES):
      sends = icbm.update_icbm(cs, cc_sp, self.packer, i * 5, False)
      self.assertEqual(_decode_es_distance(sends[0])["Cruise_Resume"], 1)

    # Exceeding cap forces release + cooldown so switch can never appear stuck
    sends = icbm.update_icbm(cs, cc_sp, self.packer, MAX_LONG_HOLD_FRAMES * 5, False)
    self.assertEqual(_decode_es_distance(sends[0])["Cruise_Resume"], 0)
    self.assertEqual(icbm.pulse_state, PulseState.COOLDOWN)

  def test_driver_press_yields_immediately(self):
    cp, cp_sp = _make_cp()
    icbm = IntelligentCruiseButtonManagementInterface(cp, cp_sp)
    cc_sp = _make_cc_sp(SendButtonState.increase, v_target=72)

    # Start LONG_HOLD increase
    icbm.update_icbm(_make_cs(speed_cluster=70), cc_sp, self.packer, 0, False)
    self.assertEqual(icbm.pulse_state, PulseState.LONG_HOLD)

    # Driver physically presses Cruise_Set -> pass driver's Cruise_Set through untouched & enter COOLDOWN
    sends = icbm.update_icbm(_make_cs(speed_cluster=70, cruise_set=1), cc_sp, self.packer, 5, False)
    vl = _decode_es_distance(sends[0])
    self.assertEqual(vl["Cruise_Set"], 1)
    self.assertEqual(vl["Cruise_Resume"], 0)
    self.assertEqual(icbm.pulse_state, PulseState.COOLDOWN)

  def test_cancel_passes_inactive_throttle_and_resets(self):
    cp, cp_sp = _make_cp()
    icbm = IntelligentCruiseButtonManagementInterface(cp, cp_sp)
    cc_sp = _make_cc_sp(SendButtonState.increase, v_target=72)

    icbm.update_icbm(_make_cs(speed_cluster=70), cc_sp, self.packer, 0, False)
    sends = icbm.update_icbm(_make_cs(speed_cluster=70, throttle=3000), cc_sp, self.packer, 5, True)
    vl = _decode_es_distance(sends[0])
    self.assertEqual(vl["Cruise_Cancel"], 1)
    self.assertEqual(vl["Cruise_Throttle"], 1818)
    self.assertEqual(icbm.pulse_state, PulseState.IDLE)

  def test_enabled_after_setup_interfaces_mutates_pcm_cruise_speed(self):
    # Regression: card.py constructs CarController inside get_car() while pcmCruiseSpeed is
    # still True, then setup_interfaces() mutates CP_SP.pcmCruiseSpeed = False afterward.
    cp, cp_sp = _make_cp(pcm_cruise_speed=True)
    icbm = IntelligentCruiseButtonManagementInterface(cp, cp_sp)
    self.assertFalse(icbm.icbm_enabled)
    self.assertEqual(icbm.update_icbm(_make_cs(), _make_cc_sp(), self.packer, 0, False), [])

    cp_sp.pcmCruiseSpeed = False
    self.assertTrue(icbm.icbm_enabled)
    sends = icbm.update_icbm(_make_cs(throttle=2345), _make_cc_sp(), self.packer, 0, False)
    self.assertEqual(len(sends), 1)
    self.assertEqual(_decode_es_distance(sends[0])["Cruise_Throttle"], 2345)


if __name__ == "__main__":
  unittest.main()
