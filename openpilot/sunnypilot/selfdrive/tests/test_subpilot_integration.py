"""On-device integration smoke tests for custom subpilot onroad daemons & controllers.

Instantiates and ticks the real classes used by plannerd, controlsd, modeld, telemetryd,
and manager so AttributeErrors, missing params, or bad SubMaster/Cap'n Proto wiring are
caught BEFORE rebooting the Comma 4.

Run on-device:
  PYTHONPATH=/data/openpilot /usr/local/venv/bin/python -m unittest -v \
    openpilot/sunnypilot/selfdrive/tests/test_subpilot_integration.py
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from opendbc.car.structs import car
from opendbc.car.subaru.interface import CarInterface
from opendbc.car.subaru.values import CAR
from opendbc.car.vehicle_model import VehicleModel
from openpilot.cereal import custom, log
import openpilot.cereal.messaging as messaging
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper
from openpilot.selfdrive.controls.lib.latcontrol_torque import ASCENT_FRICTION_THRESHOLD, LatControlTorque
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.sunnypilot.modeld_v2.blendful import (
  Blendful,
  TwoWayRoadDetector,
  detect_double_yellow_center_line,
)
from openpilot.sunnypilot.selfdrive.controls.lib.nav_assist import (
  nav_maneuver_shm_path,
  write_phone_nav_maneuver,
)
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver import (
  SpeedLimitResolver,
  SpeedLimitSource,
  camera_speed_limit_overrides_map,
)
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.strict_zones import (
  StrictSpeedZoneController,
  parse_strict_speed_zones,
  read_strict_zone_state,
)
from openpilot.sunnypilot.selfdrive.telemetryd import build_zones_telemetry, handle_client_command
from openpilot.sunnypilot.system.user_defaults import (
  CAMERA_SPEED_LIMIT_DETECTOR_KEY,
  PHONE_NAV_ASSIST_KEY,
  STRICT_SPEED_ZONES_KEY,
)
from openpilot.system.manager import process_config


def _ascent_car_params(alpha_long: bool = True):
  fp = {0: {0x040: 8, 0x048: 8, 0x138: 8, 0x13b: 8, 0x13c: 8, 0x240: 8}, 1: {}, 2: {0x220: 8, 0x221: 8, 0x322: 8}}
  cp = CarInterface.get_params(CAR.SUBARU_ASCENT, fp, [], alpha_long=alpha_long, is_release=False, docs=False)
  CarInterface.configure_torque_tune(CAR.SUBARU_ASCENT, cp.lateralTuning)
  cp_sp = CarInterface.get_params_sp(cp, CAR.SUBARU_ASCENT, fp, [], alpha_long=alpha_long, is_release_sp=False, docs=False)
  return cp.as_reader(), cp_sp


class _MockSubMaster:
  """Minimal SubMaster stub matching cereal.messaging.SubMaster (no __contains__ / dict methods)."""

  def __init__(self, msgs: dict):
    self.data = dict(msgs)
    self.seen = {k: True for k in msgs}
    self.updated = {k: True for k in msgs}
    self.valid = {k: True for k in msgs}
    self.alive = {k: True for k in msgs}
    self.recv_time = {k: 0.0 for k in msgs}
    self.logMonoTime = {k: 0 for k in msgs}

  def __getitem__(self, s: str):
    return self.data[s]

  def all_checks(self, service_list=None) -> bool:
    return True


class TestSubpilotIntegration(unittest.TestCase):
  def setUp(self):
    self.cp, self.cp_sp = _ascent_car_params(alpha_long=True)
    write_phone_nav_maneuver({"active": False})

  def tearDown(self):
    write_phone_nav_maneuver({"active": False})
    nav_maneuver_shm_path().unlink(missing_ok=True)

  def test_longitudinal_planner_init_and_update_targets(self):
    lp = LongitudinalPlanner(self.cp, self.cp_sp)
    self.assertAlmostEqual(lp.dt, 0.05, places=3)

    cs = car.CarState.new_message(vEgo=22.0, aEgo=0.0, vCruiseCluster=100.0)
    cc = car.CarControl.new_message(enabled=True, longActive=True)
    ctrl = log.ControlsState.new_message()
    ss = log.SelfdriveState.new_message(enabled=True)
    ss_sp = custom.SelfdriveStateSP.new_message()
    cs_sp = custom.CarStateSP.new_message()
    lmd = custom.LiveMapDataSP.new_message()
    model = log.ModelDataV2.new_message()
    model.orientationRate.z = [0.0] * 33
    model.velocity.x = [22.0] * 33
    model.position.x = [float(i * 3) for i in range(33)]
    gps = log.GpsLocationData.new_message()
    sm = _MockSubMaster({
      "carState": cs,
      "carControl": cc,
      "controlsState": ctrl,
      "selfdriveState": ss,
      "selfdriveStateSP": ss_sp,
      "carStateSP": cs_sp,
      "liveMapDataSP": lmd,
      "modelV2": model,
      "gpsLocationExternal": gps,
      "gpsLocation": gps,
    })

    # 1. Idle (no phone nav maneuver)
    vt_idle, _ = lp.update_targets(sm, 22.0, 0.0, 26.0)
    self.assertGreater(vt_idle, 20.0)

    # 2. Active phone nav turn_right @ 80 m should cleanly slow down without AttributeError
    write_phone_nav_maneuver({"active": True, "maneuver": "turn_right", "dist_m": 80.0, "road": "Highway 1"})
    with patch("openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner.get_subpilot_pref",
               side_effect=lambda k, default=None, **kw: True if k == PHONE_NAV_ASSIST_KEY else default):
      vt_nav, at_nav = lp.update_targets(sm, 22.0, 0.0, 26.0)
    self.assertLess(vt_nav, vt_idle)
    self.assertLessEqual(at_nav, 0.0)

    # 3. Verify cruise decel floor (-0.80) and matched curve decel floor (-0.90)
    from openpilot.selfdrive.controls.lib.longitudinal_planner import A_CRUISE_CURVE_MIN, A_CRUISE_MIN, get_cruise_accel
    from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control.map_controller import TARGET_ACCEL as MAP_TARGET_ACCEL
    self.assertAlmostEqual(A_CRUISE_MIN, -0.80, places=2)
    self.assertAlmostEqual(A_CRUISE_CURVE_MIN, -0.90, places=2)
    self.assertAlmostEqual(MAP_TARGET_ACCEL, -0.85, places=2)
    self.assertAlmostEqual(get_cruise_accel(15.0, 27.0, -0.80, -0.80, 0.05, A_CRUISE_MIN), -0.80, places=2)
    self.assertAlmostEqual(get_cruise_accel(15.0, 27.0, -0.90, -0.90, 0.05, A_CRUISE_CURVE_MIN), -0.90, places=2)

    # 4. Tick real cereal.messaging.SubMaster (exact plannerd service list) through LongitudinalPlanner.update()
    from openpilot.common.gps import get_gps_location_service
    gps_svc = get_gps_location_service(Params())
    real_sm = messaging.SubMaster([
      "carControl", "carState", "controlsState", "radarState", "modelV2", "selfdriveState",
      "vehicleParameters", "liveMapDataSP", "carStateSP", "selfdriveStateSP", gps_svc,
    ])
    real_sm.update(0)
    real_model = log.ModelDataV2.new_message()
    real_model.position.t = [float(i) * 0.3 for i in range(33)]
    real_model.position.x = [float(i * 3) for i in range(33)]
    real_model.velocity.x = [20.0] * 33
    real_model.acceleration.x = [0.0] * 33
    real_model.orientationRate.z = [0.0] * 33
    real_model.init("leadsV3", 3)
    for lead in real_model.leadsV3:
      lead.x = [50.0] * 6
      lead.v = [20.0] * 6
      lead.a = [0.0] * 6
      lead.prob = 0.0
    real_sm.data["modelV2"] = real_model.as_reader()
    real_sm.seen[gps_svc] = True
    real_sm.seen["liveMapDataSP"] = True
    lp.update(real_sm)

  def test_desire_helper_init_and_nav_fork_bias(self):
    dh = DesireHelper()
    cs = car.CarState.new_message(vEgo=25.0, leftBlinker=False, rightBlinker=False)

    # Idle -> none
    dh.update(cs, True, 0.0)
    self.assertEqual(dh.desire, log.Desire.none)

    # Highway keep_right @ 100 m -> keepRight
    write_phone_nav_maneuver({"active": True, "maneuver": "keep_right", "dist_m": 100.0, "road": "I-10"})
    with patch("openpilot.selfdrive.controls.lib.desire_helper.get_subpilot_pref",
               side_effect=lambda k, default=None, **kw: True if k == PHONE_NAV_ASSIST_KEY else default):
      dh.update(cs, True, 0.0)
    self.assertEqual(dh.desire, log.Desire.keepRight)

    # Driver blinker overrides fork bias
    cs_blink = car.CarState.new_message(vEgo=25.0, leftBlinker=True, rightBlinker=False)
    dh.update(cs_blink, True, 0.0)
    self.assertNotEqual(dh.desire, log.Desire.keepRight)

  def test_latcontrol_torque_ascent_init_and_tick(self):
    ci = CarInterface(self.cp, self.cp_sp)
    vm = VehicleModel(self.cp)
    lac = LatControlTorque(self.cp, self.cp_sp, ci, 0.01)
    self.assertAlmostEqual(lac.friction_threshold, ASCENT_FRICTION_THRESHOLD, places=3)
    self.assertAlmostEqual(lac.sat_check_min_speed, 5.0, places=2)

    lp_msg = log.VehicleParameters.new_message(valid=True, roll=0.0)
    for speed in (12.0, 30.0):
      cs = car.CarState.new_message(vEgo=speed, steeringAngleDeg=2.0)
      out, _, state = lac.update(True, cs, vm, lp_msg, False, 0.002, None, False, 0.35)
      self.assertTrue(-1.0 <= out <= 1.0)
      self.assertIsNotNone(state)

  def test_process_config_predicates_and_telemetryd_submaster(self):
    params = Params()
    for proc in process_config.procs:
      # Exercise every process start predicate both offroad and onroad
      res_off = proc.should_run(False, params, self.cp)
      res_on = proc.should_run(True, params, self.cp)
      self.assertIsInstance(res_off, bool, msg=f"{proc.name} offroad predicate returned non-bool")
      self.assertIsInstance(res_on, bool, msg=f"{proc.name} onroad predicate returned non-bool")

    # Verify telemetryd's full cereal SubMaster service list matches live schemas (including GPS)
    from openpilot.common.gps import get_gps_location_service
    gps_svc = get_gps_location_service(params)
    sm = messaging.SubMaster([
      "can", "carState", "carControl", "carOutput", "controlsState",
      "longitudinalPlan", "longitudinalPlanSP", "drivingModelData", "modelDataV2SP", "radarState",
      "liveMapDataSP", "lateralTorqueParameters", "lateralDelay", "extrinsicsCalibration",
      "deviceState", "pandaStates", "selfdriveState", "selfdriveStateSP", gps_svc,
    ])
    sm.update(0)
    self.assertTrue(hasattr(sm[gps_svc], "latitude"))
    self.assertTrue(hasattr(sm[gps_svc], "longitude"))
    self.assertTrue(hasattr(sm["drivingModelData"], "laneLineMeta"))

  def test_blendful_init(self):
    bf = Blendful()
    self.assertEqual(bf.curvature, 0.0)
    self.assertEqual(bf.trust, 0.0)

  def test_two_way_road_detector_rural_vs_interstate(self):
    def _make_out(y_l: float, y_r: float, re_l: float, re_r: float, probs=(0.95, 0.99, 0.99, 0.01)):
      lines = np.zeros((1, 4, 33, 2), dtype=np.float32)
      lines[0, 1, :, 0] = y_l
      lines[0, 2, :, 0] = y_r
      lprobs = np.zeros((1, 8), dtype=np.float32)
      lprobs[0, 1::2] = probs
      edges = np.zeros((1, 2, 33, 2), dtype=np.float32)
      edges[0, 0, :, 0] = re_l
      edges[0, 1, :, 0] = re_r
      return {"lane_lines": lines, "lane_lines_prob": lprobs, "road_edges": edges}

    det = TwoWayRoadDetector(dt=0.05)
    # 1. Rural 2-way geometry: lane_w=2.96m, r_gap=0.85m, l_gap=3.6m
    rural = _make_out(-1.48, 1.48, -5.08, 2.33)
    for _ in range(49):
      self.assertFalse(det.update(rural, 20.0, "Rural Highway"))
    self.assertTrue(det.update(rural, 20.0, "Rural Highway"))

    # 2. Brief intersection gap (2.0 s < 4.0 s hold) keeps Blendful active
    unmarked = _make_out(-1.5, 1.5, -5.0, 2.5, probs=(0.1, 0.2, 0.2, 0.0))
    for _ in range(40):
      self.assertTrue(det.update(unmarked, 20.0, "Rural Highway"))

    # 3. Interstate name clears immediately
    self.assertFalse(det.update(rural, 30.0, "I-10"))

    # 4. Wide paved bike shoulder (2.75 m) triggers WITH double-yellow, stays OFF with white line (Interstate right lane)
    wide_shoulder = _make_out(-1.68, 1.68, -5.55, 4.43)
    det_wide = TwoWayRoadDetector(dt=0.05)
    for _ in range(60):
      self.assertFalse(det_wide.update(wide_shoulder, 25.0, "", double_yellow=False))
    for _ in range(50):
      det_wide.update(wide_shoulder, 9.0, "Rural Highway", double_yellow=True)  # ~20 mph slow traffic
    self.assertTrue(det_wide.active)

    # 4b. Interstate fast lane (outer-right lane present + narrow left shoulder) never triggers even with solid yellow left line
    interstate_left_lane = _make_out(-1.68, 1.68, -2.80, 5.20, probs=(0.01, 0.99, 0.99, 0.95))
    det_fast = TwoWayRoadDetector(dt=0.05)
    for _ in range(100):
      self.assertFalse(det_fast.update(interstate_left_lane, 30.0, "", double_yellow=True))

    # 5. Two-way geometry WITHOUT double-yellow center line (double_yellow=False) never triggers
    det_no_yel = TwoWayRoadDetector(dt=0.05)
    for _ in range(100):
      self.assertFalse(det_no_yel.update(rural, 20.0, "Rural Highway", double_yellow=False))

    # 6. Synthetic NV12 camera test: continuous yellow left line -> True; white left line -> False; dashed yellow -> False
    w, h = 640, 360
    K = np.array([[540.0, 0.0, w / 2.0], [0.0, 540.0, h / 2.0], [0.0, 0.0, 1.0]], dtype=np.float32)
    V = np.array([[0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]], dtype=np.float32)
    cam_m = (K @ V).astype(np.float32)
    out_cam = _make_out(-1.5, 1.5, -5.0, 2.5)
    out_cam["lane_lines"][0, :, :, 1] = 1.3  # camera height z=1.3 m

    def _paint_line(u_val: int, v_val: int, y_val: int, dashed: bool = False):
      yp = np.full((h, w), 90, dtype=np.uint8)
      uv = np.full((h // 2, w), 128, dtype=np.uint8)
      from openpilot.sunnypilot.modeld_v2.blendful import X_IDXS
      for idx in range(6, 14):
        if dashed and (idx % 4 != 0):
          continue
        x0 = float(X_IDXS[idx])
        p = cam_m @ np.array([x0, -1.5, 1.3], dtype=np.float32)
        uc, vc = int(round(float(p[0] / p[2]))), int(round(float(p[1] / p[2])))
        if 3 <= vc < h - 3 and 6 <= uc < w - 6:
          yp[vc - 2:vc + 3, uc - 4:uc + 5] = y_val
          uv[vc // 2, (uc - 4) // 2 * 2:(uc + 5) // 2 * 2:2] = u_val
          uv[vc // 2, (uc - 4) // 2 * 2 + 1:(uc + 5) // 2 * 2 + 1:2] = v_val
      return yp, uv

    yp_yel, uv_yel = _paint_line(u_val=100, v_val=142, y_val=140, dashed=False)
    self.assertTrue(detect_double_yellow_center_line(yp_yel, uv_yel, out_cam, cam_m))
    yp_wht, uv_wht = _paint_line(u_val=128, v_val=128, y_val=200, dashed=False)
    self.assertFalse(detect_double_yellow_center_line(yp_wht, uv_wht, out_cam, cam_m))
    yp_dsh, uv_dsh = _paint_line(u_val=100, v_val=142, y_val=140, dashed=True)
    self.assertFalse(detect_double_yellow_center_line(yp_dsh, uv_dsh, out_cam, cam_m))

  def test_camera_speed_limit_override_and_resolver(self):
    cam_hi = {"speed_limit_ms": 45.0 * CV.MPH_TO_MS, "speed_limit_mph": 45, "frames": 2, "confidence": 0.78}
    cam_lo = {"speed_limit_ms": 45.0 * CV.MPH_TO_MS, "speed_limit_mph": 45, "frames": 1, "confidence": 0.85}
    # Missing map limit: any valid camera detection fills in
    self.assertTrue(camera_speed_limit_overrides_map(cam_lo, 0.0))
    # Existing map limit (40 mph): only high-conf >=2-frame detection overrides
    self.assertFalse(camera_speed_limit_overrides_map(cam_lo, 40.0 * CV.MPH_TO_MS))
    self.assertTrue(camera_speed_limit_overrides_map(cam_hi, 40.0 * CV.MPH_TO_MS))
    # Same speed limit (45 vs 45): does not override map
    self.assertFalse(camera_speed_limit_overrides_map(cam_hi, 45.0 * CV.MPH_TO_MS))

    resolver = SpeedLimitResolver()
    lmd = custom.LiveMapDataSP.new_message(speedLimitValid=True, speedLimit=40.0 * CV.MPH_TO_MS)
    cs_sp = custom.CarStateSP.new_message()
    gps = log.GpsLocationData.new_message(unixTimestampMillis=int(1e15))
    sm = _MockSubMaster({
      "carStateSP": cs_sp,
      "liveMapDataSP": lmd,
      "gpsLocationExternal": gps,
      "gpsLocation": gps,
    })
    with patch("openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver.get_subpilot_pref",
               side_effect=lambda k, default=None, **kw: True if k == CAMERA_SPEED_LIMIT_DETECTOR_KEY else default), \
         patch("openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver.read_camera_speed_limit",
               return_value=cam_hi):
      resolver.update(20.0, sm)
    self.assertEqual(resolver.source, SpeedLimitSource.car)
    self.assertAlmostEqual(resolver.speed_limit * CV.MS_TO_MPH, 45.0, places=1)

    # Verify SpeedLimitResolver lookahead triggers early using monotonic clock (not unixTimestampMillis)
    resolver_ahd = SpeedLimitResolver()
    lmd_ahd = custom.LiveMapDataSP.new_message(
      speedLimitValid=True, speedLimit=50.0 * CV.MPH_TO_MS,
      speedLimitAheadValid=True, speedLimitAhead=35.0 * CV.MPH_TO_MS,
      speedLimitAheadDistance=220.0,
    )
    gps_live = log.GpsLocationData.new_message(unixTimestampMillis=int(1.8e12), hasFix=True)
    sm_ahd = _MockSubMaster({
      "carStateSP": cs_sp,
      "liveMapDataSP": lmd_ahd,
      "gpsLocationExternal": gps_live,
      "gpsLocation": gps_live,
    })
    import time as _time
    now_mono = _time.monotonic()
    now_ns = int(now_mono * 1e9)
    sm_ahd.recv_time["gpsLocationExternal"] = now_mono
    sm_ahd.recv_time["gpsLocation"] = now_mono
    sm_ahd.recv_time["liveMapDataSP"] = now_mono
    sm_ahd.logMonoTime["gpsLocationExternal"] = now_ns
    sm_ahd.logMonoTime["gpsLocation"] = now_ns
    sm_ahd.logMonoTime["liveMapDataSP"] = now_ns
    with patch("openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver.get_subpilot_pref",
               return_value=False):
      resolver_ahd.update(50.0 * CV.MPH_TO_MS, sm_ahd)
    self.assertEqual(resolver_ahd.source, SpeedLimitSource.map)
    self.assertAlmostEqual(resolver_ahd.speed_limit * CV.MS_TO_MPH, 35.0, places=1)
    self.assertAlmostEqual(resolver_ahd.ahead_speed_limit * CV.MS_TO_MPH, 35.0, places=1)
    self.assertGreater(resolver_ahd.ahead_distance, 180.0)

    # Anti-flicker latch: as v_ego slows to 40 mph at 160 m (past instantaneous adapt_dist ~133 m), limit stays 35 mph
    lmd_mid = custom.LiveMapDataSP.new_message(
      speedLimitValid=True, speedLimit=50.0 * CV.MPH_TO_MS,
      speedLimitAheadValid=True, speedLimitAhead=35.0 * CV.MPH_TO_MS,
      speedLimitAheadDistance=160.0,
    )
    sm_ahd.data["liveMapDataSP"] = lmd_mid
    with patch("openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver.get_subpilot_pref",
               return_value=False):
      resolver_ahd.update(40.0 * CV.MPH_TO_MS, sm_ahd)
    self.assertAlmostEqual(resolver_ahd.speed_limit * CV.MS_TO_MPH, 35.0, places=1)

    # Far-away upcoming limit (800 m) does NOT switch early
    lmd_far = custom.LiveMapDataSP.new_message(
      speedLimitValid=True, speedLimit=50.0 * CV.MPH_TO_MS,
      speedLimitAheadValid=True, speedLimitAhead=35.0 * CV.MPH_TO_MS,
      speedLimitAheadDistance=800.0,
    )
    sm_ahd.data["liveMapDataSP"] = lmd_far
    with patch("openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver.get_subpilot_pref",
               return_value=False):
      resolver_ahd.update(50.0 * CV.MPH_TO_MS, sm_ahd)
    self.assertAlmostEqual(resolver_ahd.speed_limit * CV.MS_TO_MPH, 50.0, places=1)

    # Verify speedsignd clears stale camera sign when crossing an OSM speed-limit boundary
    from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speedsignd import should_clear_camera_limit_on_map_change
    active_cam = {"speed_limit_ms": 25.0 * CV.MPH_TO_MS, "map_at_detect_ms": 25.0 * CV.MPH_TO_MS, "detected_mono": 100.0}
    # Within 5 s grace: adopts OSM boundary transition right after sign without prematurely clearing
    early_sign = {"speed_limit_ms": 45.0 * CV.MPH_TO_MS, "map_at_detect_ms": 50.0 * CV.MPH_TO_MS, "detected_mono": 100.0}
    self.assertFalse(should_clear_camera_limit_on_map_change(early_sign, 40.0 * CV.MPH_TO_MS, 103.0))
    self.assertFalse(should_clear_camera_limit_on_map_change(early_sign, 40.0 * CV.MPH_TO_MS, 108.0))
    self.assertTrue(should_clear_camera_limit_on_map_change(early_sign, 50.0 * CV.MPH_TO_MS, 108.0))
    # After 5 s: unchanged OSM map (25 mph) stays active, changed OSM map (40 mph leaving village) clears!
    self.assertFalse(should_clear_camera_limit_on_map_change(active_cam, 25.0 * CV.MPH_TO_MS, 106.0))
    self.assertTrue(should_clear_camera_limit_on_map_change(active_cam, 40.0 * CV.MPH_TO_MS, 106.0))
    # Constant stale OSM (40 mph) vs camera override (45 mph) stays active until OSM changes (50 mph)
    override_cam = {"speed_limit_ms": 45.0 * CV.MPH_TO_MS, "map_at_detect_ms": 40.0 * CV.MPH_TO_MS, "detected_mono": 100.0}
    self.assertFalse(should_clear_camera_limit_on_map_change(override_cam, 40.0 * CV.MPH_TO_MS, 120.0))
    self.assertTrue(should_clear_camera_limit_on_map_change(override_cam, 50.0 * CV.MPH_TO_MS, 120.0))

  def test_telemetryd_mark_event_writes_jsonl(self):
    with tempfile.TemporaryDirectory() as tmp:
      marks_file = Path(tmp) / "event_marks.jsonl"
      snap = {
        "lat": 10.1234,
        "lon": 20.5678,
        "car": {"v_mph": 48.5},
        "comma": {
          "road": "State Route 1",
          "v_cruise": 50.0,
          "v_target": 44.0,
          "long_mode": "ALPHA",
          "limiter": "SCC-Map",
          "speed_limit": 45,
          "sl_src": "camera",
          "op_thr": 2200,
          "op_brk": 0,
          "es_brk": 0,
          "act_lat": 1.15,
          "bf_trust": 92.0,
          "nav_maneuver": "none",
          "nav_dist_m": 0.0,
        },
      }
      res = handle_client_command(
        json.dumps({"type": "mark_event", "source": "aa", "note": "driver_mark"}),
        snapshot_ref=snap,
        marks_path=marks_file,
      )
      self.assertEqual(res, "mark_event")
      lines = marks_file.read_text(encoding="utf-8").strip().splitlines()
      self.assertEqual(len(lines), 1)
      rec = json.loads(lines[0])
      self.assertEqual(rec["road"], "State Route 1")
      self.assertEqual(rec["speed_limiter"], "SCC-Map")
      self.assertEqual(rec["speed_limit"], 45)
      self.assertEqual(rec["sl_src"], "camera")
      self.assertAlmostEqual(rec["v_mph"], 48.5, places=1)
      self.assertAlmostEqual(rec["backdate_s"], 1.5, places=2)
      self.assertAlmostEqual(rec["triggered_wall"] - rec["wall"], 1.5, places=1)

  def test_event_marker_wheel_combo_double_tap_and_backdate(self):
    from opendbc.car.structs import car
    from openpilot.sunnypilot.selfdrive.event_marker import (
      CenterDoubleTapDetector,
      CruiseComboDetector,
      EventMarkObserver,
      WHEEL_MARK_BACKDATE_S,
      record_marked_event,
    )

    BT = car.CarState.ButtonEvent.Type
    def _btn(btype, pressed=True):
      return car.CarState.ButtonEvent(type=btype, pressed=pressed)

    # 1. Cruise combo: Up -> Down -> Up -> Down within window triggers once, ignores releases
    combo = CruiseComboDetector(max_step_gap_s=1.2, max_total_s=3.0, cooldown_s=3.0)
    self.assertFalse(combo.update([_btn(BT.accelCruise, True)], 10.0))
    self.assertFalse(combo.update([_btn(BT.accelCruise, False)], 10.1))
    self.assertFalse(combo.update([_btn(BT.decelCruise, True)], 10.4))
    self.assertFalse(combo.update([_btn(BT.accelCruise, True)], 10.8))
    self.assertTrue(combo.update([_btn(BT.decelCruise, True)], 11.2))
    # Cooldown prevents immediate re-trigger
    self.assertFalse(combo.update([_btn(BT.accelCruise), _btn(BT.decelCruise), _btn(BT.accelCruise), _btn(BT.decelCruise)], 12.0))
    # Leading extra 'up' still recovers into Up->Down->Up->Down after cooldown
    self.assertFalse(combo.update([_btn(BT.accelCruise)], 15.0))
    self.assertFalse(combo.update([_btn(BT.accelCruise)], 15.3))
    self.assertFalse(combo.update([_btn(BT.decelCruise)], 15.6))
    self.assertFalse(combo.update([_btn(BT.accelCruise)], 15.9))
    self.assertTrue(combo.update([_btn(BT.decelCruise)], 16.2))
    # Intervening cancel button or too-slow gap resets
    self.assertFalse(combo.update([_btn(BT.accelCruise)], 20.0))
    self.assertFalse(combo.update([_btn(BT.decelCruise)], 20.3))
    self.assertFalse(combo.update([_btn(BT.cancel)], 20.5))
    self.assertFalse(combo.update([_btn(BT.accelCruise)], 20.7))
    self.assertFalse(combo.update([_btn(BT.decelCruise)], 20.9))
    # Slow gap (>1.2 s) resets
    self.assertFalse(combo.update([_btn(BT.accelCruise)], 25.0))
    self.assertFalse(combo.update([_btn(BT.decelCruise)], 26.5))
    self.assertFalse(combo.update([_btn(BT.accelCruise)], 26.8))
    self.assertFalse(combo.update([_btn(BT.decelCruise)], 27.0))

    # 2. Center double-tap detector on 456x240 content rect (x=80..536, y=0..240)
    tap = CenterDoubleTapDetector(double_tap_window_s=0.40, max_dist_px=80.0, cooldown_s=1.5)
    rx, ry, rw, rh = 80.0, 0.0, 456.0, 240.0
    # Edge tap -> immediate single_tap (scroll to Home)
    self.assertEqual(tap.on_tap(100.0, 20.0, rx, ry, rw, rh, 1.0, onroad=True), "single_tap")
    # Offroad center tap -> immediate single_tap
    self.assertEqual(tap.on_tap(308.0, 120.0, rx, ry, rw, rh, 2.0, onroad=False), "single_tap")
    # Center single tap -> pending, then expires after 0.40 s into single_tap
    self.assertEqual(tap.on_tap(308.0, 120.0, rx, ry, rw, rh, 5.0, onroad=True), "pending")
    self.assertFalse(tap.poll_expired_single_tap(5.30, active=True))
    self.assertTrue(tap.poll_expired_single_tap(5.45, active=True))
    self.assertFalse(tap.poll_expired_single_tap(5.60, active=True))
    # Center double tap -> double_tap and no pending single_tap fires
    self.assertEqual(tap.on_tap(300.0, 115.0, rx, ry, rw, rh, 10.0, onroad=True), "pending")
    self.assertEqual(tap.on_tap(315.0, 125.0, rx, ry, rw, rh, 10.22, onroad=True), "double_tap")
    self.assertFalse(tap.poll_expired_single_tap(11.0, active=True))
    # Rapid 3rd+4th tap within cooldown does not re-fire double_tap
    self.assertEqual(tap.on_tap(300.0, 115.0, rx, ry, rw, rh, 10.5, onroad=True), "pending")
    self.assertEqual(tap.on_tap(305.0, 118.0, rx, ry, rw, rh, 10.7, onroad=True), "consumed")
    # Becoming inactive (swipe/offroad) cancels pending single tap
    self.assertEqual(tap.on_tap(308.0, 120.0, rx, ry, rw, rh, 15.0, onroad=True), "pending")
    self.assertFalse(tap.poll_expired_single_tap(15.5, active=False))

    # 3. Backdated record + SHM observer notification
    with tempfile.TemporaryDirectory() as tmp:
      marks_file = Path(tmp) / "event_marks.jsonl"
      shm_file = Path(tmp) / "subpilot_event_mark.json"
      obs = EventMarkObserver(shm_path=shm_file, max_age_s=3.0)
      self.assertIsNone(obs.poll(now_wall=1700000100.0))
      rec = record_marked_event(
        source="wheel",
        note="cruise_up_down_combo",
        backdate_s=WHEEL_MARK_BACKDATE_S,
        marks_path=marks_file,
        shm_path=shm_file,
        now_wall=1700000100.0,
      )
      self.assertEqual(rec["source"], "wheel")
      self.assertAlmostEqual(rec["wall"], 1700000098.0, places=2)
      self.assertAlmostEqual(rec["triggered_wall"], 1700000100.0, places=2)
      self.assertEqual(rec["timestamp_utc"], "2023-11-14T22:14:58Z")
      notif = obs.poll(now_wall=1700000100.5)
      self.assertIsNotNone(notif)
      self.assertEqual(notif["source"], "wheel")
      # Polling again without a new mark returns None
      self.assertIsNone(obs.poll(now_wall=1700000100.6))

  def test_strict_speed_zone_controller_and_release(self):
    zones = parse_strict_speed_zones({
      "zones": [
        {"name": "zone_a", "lat": 10.0, "lon": 20.0, "radius_m": 1000, "trigger_limit_mph": 25, "max_cruise_mph": 25},
        {"name": "zone_b", "lat": 11.0, "lon": 21.0, "radius_m": 1000, "trigger_limit_mph": 30, "max_cruise_mph": 35},
        {"name": "zone_c", "lat": 12.0, "lon": 22.0, "radius_m": 1000, "trigger_limit_mph": 35, "max_over_limit_mph": 0},
      ]
    })
    self.assertEqual(len(zones), 3)

    with tempfile.TemporaryDirectory() as tmp:
      shm_path = Path(tmp) / "strict_zone.json"
      ctrl = StrictSpeedZoneController(dt=0.05, shm_path=shm_path)
      v_cruise = 50.0 * CV.MPH_TO_MS
      v_ego = 45.0 * CV.MPH_TO_MS

      # Outside radius with 25 mph sign -> inactive
      lim, vt, _ = ctrl.update(True, True, False, v_ego, v_cruise, 10.5, 20.5, 25.0 * CV.MPH_TO_MS, zones=zones)
      self.assertFalse(lim)
      self.assertFalse(ctrl.zone_active)
      self.assertAlmostEqual(vt, v_cruise, places=2)

      # Inside zone_a with 40 mph sign -> inactive (does not match trigger_limit_mph=25)
      lim, vt, _ = ctrl.update(True, True, False, v_ego, v_cruise, 10.001, 20.001, 40.0 * CV.MPH_TO_MS, zones=zones)
      self.assertFalse(lim)
      self.assertFalse(ctrl.zone_active)

      # Inside zone_a with 25 mph sign -> active, caps smoothly toward 25 mph, publishes SHM for red border
      for _ in range(250):
        lim, vt, at = ctrl.update(True, True, False, v_ego, v_cruise, 10.001, 20.001, 25.0 * CV.MPH_TO_MS, zones=zones)
        v_ego = vt
      self.assertTrue(lim)
      self.assertTrue(ctrl.zone_active)
      self.assertAlmostEqual(vt * CV.MS_TO_MPH, 25.0, places=1)
      shm = read_strict_zone_state(path=shm_path, force=True)
      self.assertIsNotNone(shm)
      self.assertTrue(shm["active"])
      self.assertTrue(shm["limiting"])
      self.assertAlmostEqual(shm["max_cruise_mph"], 25.0, places=1)

      # Brief 1.0 s speed-limit dropout inside radius holds active
      for _ in range(20):
        lim, vt, _ = ctrl.update(True, True, False, vt, v_cruise, 10.001, 20.001, 0.0, zones=zones)
      self.assertTrue(ctrl.zone_active)
      self.assertTrue(lim)

      # Driver gas override stops limiting while keeping red border active
      lim, vt_ov, _ = ctrl.update(True, True, True, vt, v_cruise, 10.001, 20.001, 25.0 * CV.MPH_TO_MS, zones=zones)
      self.assertFalse(lim)
      self.assertTrue(ctrl.zone_active)
      self.assertAlmostEqual(vt_ov, v_cruise, places=2)

      # Re-engage inside zone_a then exit via higher speed limit (45 mph) -> red border clears & ramps back to 50 mph
      ctrl.update(True, True, False, 25.0 * CV.MPH_TO_MS, v_cruise, 10.001, 20.001, 25.0 * CV.MPH_TO_MS, zones=zones)
      lim_exit, vt_exit, _ = ctrl.update(True, True, False, 25.0 * CV.MPH_TO_MS, v_cruise, 10.001, 20.001, 45.0 * CV.MPH_TO_MS, zones=zones)
      self.assertFalse(ctrl.zone_active)
      self.assertIsNone(read_strict_zone_state(path=shm_path, force=True))
      self.assertTrue(lim_exit)
      self.assertGreater(vt_exit, 25.0 * CV.MPH_TO_MS)
      for _ in range(200):
        lim_exit, vt_exit, _ = ctrl.update(True, True, False, vt_exit, v_cruise, 10.001, 20.001, 45.0 * CV.MPH_TO_MS, zones=zones)
      self.assertFalse(lim_exit)
      self.assertAlmostEqual(vt_exit, v_cruise, places=2)

      # Zone B (30 mph trigger -> 35 mph cap) and Zone C (35 mph trigger -> limit+0 = 30 mph on 30 mph sign)
      lim_b, vt_b, _ = ctrl.update(True, True, False, 40.0 * CV.MPH_TO_MS, v_cruise, 11.0, 21.0, 30.0 * CV.MPH_TO_MS, zones=zones)
      self.assertTrue(ctrl.zone_active)
      self.assertAlmostEqual(ctrl.active_cap_mph, 35.0, places=1)
      ctrl.reset()
      lim_c, vt_c, _ = ctrl.update(True, True, False, 40.0 * CV.MPH_TO_MS, v_cruise, 12.0, 22.0, 30.0 * CV.MPH_TO_MS, zones=zones)
      self.assertTrue(ctrl.zone_active)
      self.assertAlmostEqual(ctrl.active_cap_mph, 30.0, places=1)

      # Verify directional lookahead pre-activates strict zone ahead of sign & radius, and ignores opposite heading
      ctrl.reset()
      # Zone A centered at (10.0, 20.0), r=1000 m, trig<=25, cap=25.
      # Place car ~1150 m west of center (d_lon ~ -0.0105 deg at lat 10), heading EAST (bearing=90 deg) at 50 mph
      # with 25 mph sign 220 m ahead -> projected point lands ~900 m from center (inside r=1000 m) -> pre-activates!
      lat_w, lon_w = 10.0, 20.0 - 0.0105
      lim_ahd, vt_ahd, _ = ctrl.update(
        True, True, False, 50.0 * CV.MPH_TO_MS, v_cruise,
        lat_w, lon_w, 45.0 * CV.MPH_TO_MS, zones=zones,
        bearing_deg=90.0, ahead_speed_limit_ms=25.0 * CV.MPH_TO_MS, ahead_dist_m=220.0,
      )
      self.assertTrue(ctrl.zone_active)
      self.assertTrue(lim_ahd)
      self.assertAlmostEqual(ctrl.active_cap_mph, 25.0, places=1)
      self.assertLess(vt_ahd, v_cruise)

      # Brief 1.0 s mapd speedLimitAhead dropout during lookahead-to-entry handoff holds active without throttle pulse
      for _ in range(20):
        lim_hold, vt_hold, _ = ctrl.update(
          True, True, False, vt_ahd, v_cruise,
          lat_w, lon_w, 45.0 * CV.MPH_TO_MS, zones=zones,
          bearing_deg=90.0, ahead_speed_limit_ms=0.0, ahead_dist_m=0.0,
        )
      self.assertTrue(ctrl.zone_active)
      self.assertTrue(lim_hold)

      # Unset/high cruise (90 mph) while MADS-only (long_enabled=False) at 40 mph must NOT pre-activate 400 m early
      ctrl.reset()
      lat_far, lon_far = 10.0, 20.0 - 0.0122
      ctrl.update(
        True, False, False, 40.0 * CV.MPH_TO_MS, 90.0 * CV.MPH_TO_MS,
        lat_far, lon_far, 45.0 * CV.MPH_TO_MS, zones=zones,
        bearing_deg=90.0, ahead_speed_limit_ms=25.0 * CV.MPH_TO_MS, ahead_dist_m=400.0,
      )
      self.assertFalse(ctrl.zone_active)

      # Same spot heading WEST (bearing=270 deg, away from zone) -> must NOT pre-activate!
      ctrl.reset()
      lim_away, vt_away, _ = ctrl.update(
        True, True, False, 50.0 * CV.MPH_TO_MS, v_cruise,
        lat_w, lon_w, 45.0 * CV.MPH_TO_MS, zones=zones,
        bearing_deg=270.0, ahead_speed_limit_ms=25.0 * CV.MPH_TO_MS, ahead_dist_m=220.0,
      )
      self.assertFalse(ctrl.zone_active)
      self.assertFalse(lim_away)
      self.assertAlmostEqual(vt_away, v_cruise, places=2)

      # Verify MADS-only (enabled=True, longActive=False) does NOT limit speed while keeping red border active
      lim_mads, vt_mads, _ = ctrl.update(True, False, False, 40.0 * CV.MPH_TO_MS, v_cruise, 10.001, 20.001, 25.0 * CV.MPH_TO_MS, zones=zones)
      self.assertFalse(lim_mads)
      self.assertTrue(ctrl.zone_active)
      self.assertAlmostEqual(vt_mads, v_cruise, places=2)
      shm_mads = read_strict_zone_state(path=shm_path, force=True)
      self.assertIsNotNone(shm_mads)
      self.assertTrue(shm_mads["active"])
      self.assertFalse(shm_mads["limiting"])

      # Verify telemetryd zones + missing OSM sign payload builder (pure synthetic paths)
      zpath = Path(tmp) / "zones.json"
      zpath.write_text(json.dumps({
        "zones": [
          {"name": "zone_a", "lat": 10.0, "lon": 20.0, "radius_m": 1500, "trigger_limit_mph": 25, "max_cruise_mph": 25},
          {"name": "zone_c", "lat": 12.0, "lon": 22.0, "radius_m": 1000, "trigger_limit_mph": 35, "max_over_limit_mph": 0},
        ]
      }), encoding="utf-8")
      mpath = Path(tmp) / "missing.jsonl"
      mpath.write_text(
        json.dumps({"timestamp_utc": "2026-12-27T14:22:00Z", "road_name": "Sample Rd", "speed_limit_mph": 30, "confidence": 0.85, "frames": 3, "map_had_limit": False}) + "\n"
        + json.dumps({"timestamp_utc": "2026-12-27T15:05:00Z", "road_name": "Test Ave", "speed_limit_mph": 45, "osm_speed_limit_mph": 40, "confidence": 0.78, "frames": 2, "map_had_limit": True}) + "\n",
        encoding="utf-8",
      )
      zp = build_zones_telemetry(10.001, 20.001, True, {"active": True, "limiting": True, "name": "zone_a"}, zones_path=zpath, missing_path=mpath)
      self.assertEqual(zp["active_name"], "zone_a")
      self.assertEqual(len(zp["items"]), 2)
      self.assertTrue(zp["items"][0]["active"])
      self.assertEqual(zp["items"][0]["cap_text"], "25 mph")
      self.assertEqual(zp["items"][1]["cap_text"], "limit")
      self.assertEqual(zp["missing_total"], 2)
      self.assertEqual(zp["missing_signs"][0]["road"], "Test Ave")
      self.assertEqual(zp["missing_signs"][0]["osm_mph"], 40)
      self.assertEqual(zp["missing_signs"][1]["osm_mph"], 0)

      # Verify Slowdown banner triggers Why.LIMIT on None -> strict_limit transition and resets cleanly
      from openpilot.sunnypilot.selfdrive.ui.speed_notes import Slowdown, Why
      sd = Slowdown()
      sd.update(10.0, False, 20.0, 20.0, 22.0, None)
      self.assertIsNone(sd.why)
      sd.update(10.5, False, 11.2, 18.0, 22.0, 11.2)
      self.assertEqual(sd.why, Why.LIMIT)
      sd.update(15.0, False, 20.0, 20.0, 22.0, None)
      self.assertIsNone(sd.why)
      sd.update(16.0, False, 11.2, 18.0, 22.0, 11.2)
      self.assertEqual(sd.why, Why.LIMIT)

  def test_highway_e2e_cruise_floor(self):
    from openpilot.selfdrive.controls.lib.longitudinal_planner import (
      HWY_E2E_RECOVERY_V,
      apply_highway_e2e_cruise_floor,
    )
    # <= 30 mph (13.4 m/s): untouched (town / residential / stop-sign driving)
    self.assertAlmostEqual(
      apply_highway_e2e_cruise_floor(13.4, 22.3, 1.2, 0.02, 0.02, False, 0.0),
      0.02, places=3,
    )
    # Exiting 35 mph village zone (~34.2 mph = 15.3 m/s -> 50 mph = 22.3 m/s, open road): lifts smoothly near 0.45 cap
    out_exit = apply_highway_e2e_cruise_floor(15.3, 22.3, 1.19, 0.02, 0.02, False, 0.0)
    self.assertGreater(out_exit, 0.38)
    self.assertLessEqual(out_exit, HWY_E2E_RECOVERY_V[-1] + 1e-6)
    # Cruising just 1.3 mph below a 35 mph limit (15.06 -> 15.65 m/s) with mild negative E2E (-0.07): stays calm (no surge)
    out_hold = apply_highway_e2e_cruise_floor(15.06, 15.65, 0.58, -0.07, -0.07, False, 0.0)
    self.assertLess(out_hold, 0.12)
    # Full open-highway recovery (>= 15.5 m/s, large deficit, neutral E2E): hits 0.45 m/s^2 cap
    self.assertAlmostEqual(
      apply_highway_e2e_cruise_floor(18.0, 25.0, 1.2, 0.0, 0.0, False, 0.0),
      HWY_E2E_RECOVERY_V[-1], places=3,
    )
    # Lead car present: 100% untouched (never fights E2E behind traffic)
    self.assertAlmostEqual(
      apply_highway_e2e_cruise_floor(18.0, 25.0, 1.2, 0.0, 0.0, False, 0.0, has_lead=True),
      0.0, places=3,
    )
    # Active E2E braking (<= -0.20 m/s^2), stop, SCC curve active, curve_offset < 0, or high lat accel: untouched
    self.assertAlmostEqual(apply_highway_e2e_cruise_floor(20.0, 25.0, 1.2, -0.25, -0.25, False, 0.0), -0.25, places=3)
    self.assertAlmostEqual(apply_highway_e2e_cruise_floor(20.0, 25.0, 1.2, 0.0, 0.0, True, 0.0), 0.0, places=3)
    self.assertAlmostEqual(apply_highway_e2e_cruise_floor(20.0, 25.0, 1.2, 0.0, 0.0, False, -0.2), 0.0, places=3)
    self.assertAlmostEqual(apply_highway_e2e_cruise_floor(20.0, 25.0, 1.2, 0.0, 0.0, False, 0.0, curve_active=True), 0.0, places=3)
    self.assertAlmostEqual(apply_highway_e2e_cruise_floor(20.0, 25.0, 1.2, 0.0, 0.0, False, 0.0, curve_lat_accel=2.0), 0.0, places=3)

  def test_subaru_lead_indicator_debounce_and_eyesight_chime_filter(self):
    from opendbc.can import CANPacker
    from opendbc.car import Bus
    from opendbc.car.subaru import subarucan
    from opendbc.car.subaru.carcontroller import CarController, LEAD_HOLD_FRAMES, LEAD_ON_DEBOUNCE_FRAMES
    from opendbc.car.subaru.values import DBC

    packer = CANPacker(DBC[CAR.SUBARU_ASCENT][Bus.pt])

    # 1. create_es_dashstatus: Car_Follow must stay 0 when Cruise_On == 0, and mirror lead_visible when Cruise_On == 1
    base_dash = {k: 0 for k in (
      "CHECKSUM", "PCB_Off", "LDW_Off", "Signal1", "Cruise_State_Msg", "LKAS_State_Msg", "Signal2",
      "Cruise_Soft_Disable", "Cruise_Status_Msg", "Signal3", "Cruise_Distance", "Signal4",
      "Conventional_Cruise", "Signal5", "Cruise_Disengaged_Dash", "Cruise_Activated_Dash", "Signal6",
      "Cruise_Set_Speed", "Cruise_Fault", "Cruise_On", "Display_Own_Car", "Brake_Lights", "Car_Follow",
      "Signal7", "Far_Distance", "Cruise_State",
    )}
    _, dat_off, _ = subarucan.create_es_dashstatus(packer, 0, {**base_dash, "Cruise_On": 0}, False, True, False, True)
    self.assertEqual((dat_off[6] >> 4) & 1, 0)
    _, dat_on, _ = subarucan.create_es_dashstatus(packer, 0, {**base_dash, "Cruise_On": 1}, True, True, True, True)
    self.assertEqual((dat_on[6] >> 4) & 1, 1)

    # 2. create_es_distance: overrides Car_Follow under Alpha Long, preserves Bus 2 verbatim under Stock ACC
    base_dist = {k: 0 for k in (
      "CHECKSUM", "Signal1", "Cruise_Fault", "Cruise_Throttle", "Signal2", "Car_Follow", "Low_Speed_Follow",
      "Cruise_Soft_Disable", "Signal7", "Cruise_Brake_Active", "Distance_Swap", "Cruise_EPB", "Signal4",
      "Close_Distance", "Signal5", "Cruise_Cancel", "Cruise_Set", "Cruise_Resume", "Signal6",
    )}
    _, dist_alpha_1, _ = subarucan.create_es_distance(packer, 0, {**base_dist, "Car_Follow": 0}, 0, False, True, False, 1818, lead_visible=True)
    self.assertEqual(dist_alpha_1[4] & 1, 1)
    _, dist_alpha_0, _ = subarucan.create_es_distance(packer, 0, {**base_dist, "Car_Follow": 1}, 0, False, True, False, 1818, lead_visible=False)
    self.assertEqual(dist_alpha_0[4] & 1, 0)
    _, dist_stock, _ = subarucan.create_es_distance(packer, 0, {**base_dist, "Car_Follow": 1}, 0, False, False)
    self.assertEqual(dist_stock[4] & 1, 1)

    # 3. create_es_lkas_state: filters LKAS_Alert==25 (lead chime) under Alpha Long, preserves under Stock ACC & preserves FCW (2)
    base_lkas = {k: 0 for k in (
      "CHECKSUM", "LKAS_Alert_Msg", "Signal1", "LKAS_ACTIVE", "LKAS_Dash_State", "Signal2",
      "Backward_Speed_Limit_Menu", "LKAS_Left_Line_Enable", "LKAS_Left_Line_Light_Blink",
      "LKAS_Right_Line_Enable", "LKAS_Right_Line_Light_Blink", "LKAS_Left_Line_Visible",
      "LKAS_Right_Line_Visible", "LKAS_Alert", "Signal3",
    )}
    _, lkas_alpha_25, _ = subarucan.create_es_lkas_state(packer, 0, {**base_lkas, "LKAS_Alert": 25}, True, 0, True, True, False, False, long_enabled=True)
    self.assertEqual(lkas_alpha_25[4] & 0x1F, 0)
    _, lkas_stock_25, _ = subarucan.create_es_lkas_state(packer, 0, {**base_lkas, "LKAS_Alert": 25}, True, 0, True, True, False, False, long_enabled=False)
    self.assertEqual(lkas_stock_25[4] & 0x1F, 25)
    _, lkas_alpha_fcw, _ = subarucan.create_es_lkas_state(packer, 0, {**base_lkas, "LKAS_Alert": 2}, True, 0, True, True, False, False, long_enabled=True)
    self.assertEqual(lkas_alpha_fcw[4] & 0x1F, 2)

    # 4. CarController: 0.3 s ON-debounce rejects brief blips, 1.0 s OFF-hold bridges short dropouts
    ctrl = CarController(DBC[CAR.SUBARU_ASCENT], self.cp, self.cp_sp)
    ctrl._live_long_mode_override = 0  # LiveLongMode.ALPHA

    class _StubCS:
      out = car.CarState.new_message(vEgo=20.0).as_reader()
      es_distance_msg = {**base_dist, "Car_Follow": 0}
      es_brake_msg = {k: 0 for k in ("CHECKSUM", "Signal1", "Brake_Pressure", "AEB_Status", "Cruise_Brake_Lights", "Cruise_Brake_Fault", "Cruise_Brake_Active", "Cruise_Activated", "Signal3")}
      es_status_msg = {k: 0 for k in ("CHECKSUM", "Signal1", "Cruise_Fault", "Cruise_RPM", "Cruise_Activated", "Brake_Lights", "Cruise_Hold", "Signal3")}
      es_dashstatus_msg = {**base_dash, "Cruise_On": 1}
      es_lkas_state_msg = {**base_lkas, "LKAS_Alert": 25}
      brake_status_msg = {k: 0 for k in ("CHECKSUM", "Signal1", "ES_Brake", "Signal2", "Brake", "Signal3")}
      brake_pressure_msg = {k: 0 for k in ("CHECKSUM", "Signal1", "Steering_Angle", "Signal2", "Brake_1", "Brake_2")}
      throttle_msg = {k: 0 for k in ("CHECKSUM", "Signal1", "Engine_RPM", "Neutral", "Throttle_Pedal", "Throttle_Cruise", "Throttle_Combo", "Signal3", "Off_Accel")}
      es_distance_seen = True
      es_brake_seen = True
      es_status_seen = True
      brake_status_seen = False
      brake_pressure_seen = False
      throttle_seen = False
      g_sensor_seen = False
      cruise_set_speed_cluster = 45

    cs_stub = _StubCS()
    cc_sp = custom.CarControlSP.new_message().as_reader()

    def _tick(lead_vis: bool, cruise_on: int = 1):
      cs_stub.es_dashstatus_msg["Cruise_On"] = cruise_on
      cc = car.CarControl.new_message(enabled=bool(cruise_on), longActive=bool(cruise_on))
      cc.hudControl.leadVisible = lead_vis
      _, sends = ctrl.update(cc.as_reader(), cc_sp, cs_stub, 0)
      return {addr: dat for addr, dat, _ in sends}

    # Brief blip (< 0.3 s) must NOT latch dash_lead_visible ON
    for _ in range(LEAD_ON_DEBOUNCE_FRAMES - 1):
      _tick(True)
    self.assertFalse(ctrl._dash_lead_visible)
    _tick(False)
    self.assertFalse(ctrl._dash_lead_visible)

    # Sustained ON (>= 0.3 s) latches dash_lead_visible ON, and sends Car_Follow=1 on both 0x221 and 0x321
    seen_221 = seen_321 = seen_322 = None
    for _ in range(LEAD_ON_DEBOUNCE_FRAMES + 10):
      sends = _tick(True, cruise_on=1)
      if 0x221 in sends: seen_221 = sends[0x221]
      if 0x321 in sends: seen_321 = sends[0x321]
      if 0x322 in sends: seen_322 = sends[0x322]
    self.assertTrue(ctrl._dash_lead_visible)
    self.assertEqual(seen_221[4] & 1, 1)
    self.assertEqual((seen_321[6] >> 4) & 1, 1)
    self.assertEqual(seen_322[4] & 0x1F, 0)

    # With Cruise_On == 0, both 0x221 and 0x321 Car_Follow stay 0 even while _dash_lead_visible is True
    seen_221_off = seen_321_off = None
    for _ in range(10):
      sends = _tick(True, cruise_on=0)
      if 0x221 in sends: seen_221_off = sends[0x221]
      if 0x321 in sends: seen_321_off = sends[0x321]
    self.assertEqual(seen_221_off[4] & 1, 0)
    self.assertEqual((seen_321_off[6] >> 4) & 1, 0)

    # Brief OFF dropout (< 1.0 s) stays latched ON; re-appearance resets hold without re-debouncing
    for _ in range(LEAD_HOLD_FRAMES // 2):
      _tick(False)
    self.assertTrue(ctrl._dash_lead_visible)
    _tick(True)
    self.assertEqual(ctrl._lead_hold, LEAD_HOLD_FRAMES)

    # Sustained OFF (== 1.0 s) turns dash_lead_visible OFF
    for _ in range(LEAD_HOLD_FRAMES):
      _tick(False)
    self.assertFalse(ctrl._dash_lead_visible)

    # 5. Silent steerRequired DM pre-warning must NOT send LKAS_Alert_Msg=1 (yellow HUD LED); audible steerRequired MUST
    _, lkas_silent_dm, _ = subarucan.create_es_lkas_state(
      packer, 0, base_lkas, True, car.CarControl.HUDControl.VisualAlert.steerRequired,
      True, True, False, False, long_enabled=True, audible_alert=False,
    )
    self.assertEqual((lkas_silent_dm[1] >> 4) & 0x7, 0)
    _, lkas_audible_dm, _ = subarucan.create_es_lkas_state(
      packer, 0, base_lkas, True, car.CarControl.HUDControl.VisualAlert.steerRequired,
      True, True, False, False, long_enabled=True, audible_alert=True,
    )
    self.assertEqual((lkas_audible_dm[1] >> 4) & 0x7, 1)

  def test_scc_map_velocity_median_smoothing(self):
    import json
    import math
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from openpilot.selfdrive.controls.lib.drive_helpers import MAX_LATERAL_ACCEL_NO_ROLL, clip_curvature
    from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control.map_controller import (
      MAP_CURVE_SPEED_SCALE,
      R,
      SmartCruiseControlMap,
      smooth_map_velocities,
    )
    from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control.vision_controller import (
      _A_LAT_REG_MAX,
      _ENTERING_PRED_LAT_ACC_TH,
    )
    self.assertAlmostEqual(MAP_CURVE_SPEED_SCALE, 1.27, places=2)
    self.assertAlmostEqual(_ENTERING_PRED_LAT_ACC_TH, 2.3, places=2)
    self.assertAlmostEqual(_A_LAT_REG_MAX, 2.85, places=2)
    self.assertAlmostEqual(MAX_LATERAL_ACCEL_NO_ROLL, 3.3, places=2)
    # Banked downhill left hairpin (roll=+0.03 rad -> +0.294 m/s^2 roll comp) allows -3.006 m/s^2 instead of -2.706
    v_hp = 9.5  # ~21.3 mph
    curv_clamped, limited = clip_curvature(v_hp, -0.0332, -0.0336, 0.03)
    self.assertTrue(limited)
    self.assertAlmostEqual(curv_clamped * (v_hp ** 2), -3.3 + 0.03 * 9.81, places=2)
    # Single kinky OSM vertex (14 m/s between 22 m/s neighbors) is rejected even after shifting to index 0
    pts_kink = [{"velocity": v} for v in (22.0, 22.0, 14.0, 22.0, 22.0)]
    sm_kink = smooth_map_velocities(pts_kink, scale=1.35)
    self.assertAlmostEqual(min(sm_kink), 22.0 * 1.35, places=2)
    sm_kink_front = smooth_map_velocities([{"velocity": v} for v in (14.0, 22.0, 22.0)], scale=1.35)
    self.assertAlmostEqual(min(sm_kink_front), 22.0 * 1.35, places=2)
    # Genuine highway multi-point curve (15 m/s >= 15 m/s raw) gets full 1.35x scale
    pts_curve = [{"velocity": v} for v in (22.0, 15.0, 15.0, 15.0, 22.0)]
    sm_curve = smooth_map_velocities(pts_curve, scale=1.35)
    self.assertAlmostEqual(min(sm_curve), 15.0 * 1.35, places=2)
    # Tight mountain curves & hairpins (<= 12 m/s raw, ~27 mph) keep 1.00x scale so EPS clears them hands-off
    pts_hp = [{"velocity": v} for v in (15.0, 7.5, 7.5, 7.5, 15.0)]
    sm_hp = smooth_map_velocities(pts_hp, scale=1.35)
    self.assertAlmostEqual(min(sm_hp), 7.5, places=2)
    self.assertAlmostEqual(smooth_map_velocities([{"velocity": 11.8}], scale=1.35)[0], 11.8, places=2)
    # Mid-band (13.5 m/s raw, halfway between 12 and 15 m/s) interpolates cleanly to 1.175x
    sm_mid = smooth_map_velocities([{"velocity": 13.5}], scale=1.35)
    self.assertAlmostEqual(sm_mid[0], 13.5 * 1.175, places=2)
    # 1-element highway list stays intact
    self.assertAlmostEqual(smooth_map_velocities([{"velocity": 20.0}], scale=1.35)[0], 27.0, places=2)

    # Apex hold: slight undershoot below v_target before apex must NOT flicker off, and passing apex must release
    scc = SmartCruiseControlMap()
    scc.enabled = True
    scc.frame = 1  # avoid periodic Params reload overriding scc.enabled
    def lon_at(meters):
      return (meters / R) * (180.0 / math.pi)
    waypoints = [
      {"latitude": 0.0, "longitude": lon_at(0.0), "velocity": 16.0},
      {"latitude": 0.0, "longitude": lon_at(25.0), "velocity": 7.5},
      {"latitude": 0.0, "longitude": lon_at(35.0), "velocity": 7.5},
      {"latitude": 0.0, "longitude": lon_at(45.0), "velocity": 7.5},
      {"latitude": 0.0, "longitude": lon_at(70.0), "velocity": 16.0},
    ]
    prev_map_tv = scc.mem_params.get("MapTargetVelocities")
    try:
      scc.mem_params.put("MapTargetVelocities", json.dumps(waypoints))
      sm = MagicMock()
      # 1) Approaching at 12 m/s (d=25m to hairpin): 2 ticks transition disabled -> enabled -> turning at 7.5 m/s
      sm.__getitem__.return_value = SimpleNamespace(latitude=0.0, longitude=lon_at(0.0))
      scc.update(sm, True, False, 12.0, 0.0, 20.0)
      scc.update(sm, True, False, 12.0, 0.0, 20.0)
      self.assertTrue(scc.is_active)
      self.assertAlmostEqual(scc.v_target, 7.5, places=2)
      # 2) Slight undershoot (v_ego=7.2 < 7.5) while still approaching/at apex (15m & 35m): MUST stay active
      for pos_m in (15.0, 35.0):
        sm.__getitem__.return_value = SimpleNamespace(latitude=0.0, longitude=lon_at(pos_m))
        scc.update(sm, True, False, 7.2, 0.0, 20.0)
        self.assertTrue(scc.is_active, f"SCC-Map flickered off before apex at pos={pos_m}m")
        self.assertAlmostEqual(scc.v_target, 7.5, places=2)
      # 3) Past apex (pos=65m, nearest is 70m @ 16 m/s): MUST release immediately
      sm.__getitem__.return_value = SimpleNamespace(latitude=0.0, longitude=lon_at(65.0))
      scc.update(sm, True, False, 7.2, 0.0, 20.0)
      self.assertFalse(scc.is_active)
      # 4) Inactive approach below curve speed (v_ego = tv - 1.0 within 1.5 m/s): must NOT falsely activate
      v_below = 16.0 * MAP_CURVE_SPEED_SCALE - 1.0
      sm.__getitem__.return_value = SimpleNamespace(latitude=0.0, longitude=lon_at(65.0))
      scc.update(sm, True, False, v_below, 0.0, 29.0)
      scc.update(sm, True, False, v_below, 0.0, 29.0)
      self.assertFalse(scc.is_active)
    finally:
      if prev_map_tv is None:
        scc.mem_params.remove("MapTargetVelocities")
      else:
        scc.mem_params.put("MapTargetVelocities", prev_map_tv)

  def test_alpha_long_odometer_integration_and_formatting(self):
    from openpilot.sunnypilot.system.alpha_long_odometer import (
      AlphaLongOdometer,
      METERS_PER_MILE,
      format_alpha_long_miles,
      read_alpha_long_miles,
    )
    with tempfile.TemporaryDirectory() as tmp:
      stats_path = Path(tmp) / "subpilot_stats.json"
      odo = AlphaLongOdometer(path=stats_path, start_worker=False)
      self.assertEqual(read_alpha_long_miles(path=stats_path, force=True), 0.0)

      # 10 s at 20 m/s with Alpha Long active -> 200 m (< 1 mi: must NOT trigger mid-drive flash flush)
      t = 100.0
      odo.update(t, 20.0, True)
      for _ in range(100):
        t += 0.1
        odo.update(t, 20.0, True)
      for _ in range(50):
        t += 0.1
        odo.update(t, 20.0, False)
      self.assertFalse(odo._flush_event.is_set())
      t += 5.0  # > 0.5 s stall must be ignored
      odo.update(t, 30.0, True)
      odo.close()

      miles = read_alpha_long_miles(path=stats_path, force=True)
      self.assertAlmostEqual(miles, 200.0 / METERS_PER_MILE, places=4)

      # Second session appends cleanly on top of persisted total
      odo2 = AlphaLongOdometer(path=stats_path, start_worker=False)
      t2 = 200.0
      odo2.update(t2, 20.0, True)
      for _ in range(100):
        t2 += 0.1
        odo2.update(t2, 20.0, True)
      odo2.close()
      self.assertAlmostEqual(read_alpha_long_miles(path=stats_path, force=True), 400.0 / METERS_PER_MILE, places=4)

      self.assertEqual(format_alpha_long_miles(0.0), "0.0 mi")
      self.assertEqual(format_alpha_long_miles(142.34), "142.3 mi")
      self.assertEqual(format_alpha_long_miles(1245.7), "1,246 mi")

  def test_subpilot_submenu_schema_and_ui_imports(self):
    import json
    from openpilot.sunnypilot.sunnylink.tools.generate_settings_schema import collect_all_keys, generate_schema
    from openpilot.sunnypilot.system.user_defaults import SUBPILOT_WEB_BOOL_PREFS
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.subpilot import SubpilotLayoutMici
    from openpilot.selfdrive.ui.sunnypilot.layouts.settings.subpilot import SubpilotLayout
    from openpilot.selfdrive.ui.sunnypilot.layouts.home import HomeLayoutSP
    from openpilot.selfdrive.ui.sunnypilot.onroad.hud_renderer import HudRendererSP

    self.assertIsNotNone(SubpilotLayoutMici)
    self.assertIsNotNone(SubpilotLayout)
    self.assertIsNotNone(HomeLayoutSP)
    self.assertIsNotNone(HudRendererSP)

    schema = generate_schema()
    panels = schema.get("panels", [])
    self.assertGreater(len(panels), 0)
    self.assertEqual(panels[0].get("id"), "subpilot")
    subpilot_keys = {
      item["key"]
      for sec in panels[0].get("sections", [])
      for item in sec.get("items", [])
    }
    expected_web_keys = {k for k, _, _ in SUBPILOT_WEB_BOOL_PREFS}
    self.assertEqual(subpilot_keys, expected_web_keys)
    # Every custom web key must appear in global schema keys with zero duplicates
    all_keys = collect_all_keys(schema)
    self.assertTrue(expected_web_keys.issubset(all_keys))
    # Ensure compiled JSON is valid and serializable
    self.assertTrue(len(json.dumps(schema)) > 1000)


if __name__ == "__main__":
  unittest.main()
