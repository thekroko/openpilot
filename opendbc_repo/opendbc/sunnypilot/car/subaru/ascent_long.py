"""Subaru Ascent (Global Gen 1) Alpha Longitudinal maps, Bus 2 camera echo tables, and live ACC/Alpha switch helpers."""
from enum import IntEnum
import json
from pathlib import Path
import time
import numpy as np

from opendbc.car import structs
from opendbc.car.subaru.values import CarControllerParams

LongCtrlState = structs.CarControl.Actuators.LongControlState


class LiveLongMode(IntEnum):
  ALPHA = 0
  ACC = 2


LIVE_LONG_MODE_NAMES = {
  "alpha": LiveLongMode.ALPHA,
  "acc": LiveLongMode.ACC,
}

_LIVE_PREFS_PATH = Path("/data/params/subpilot_prefs.json")
_LIVE_MODE_CACHE: LiveLongMode = LiveLongMode.ALPHA
_LIVE_MODE_MTIME: float | None = None
_LIVE_MODE_LAST_CHECK: float = 0.0
_LIVE_MODE_CHECK_INTERVAL_S = 0.5


def parse_live_long_mode(val) -> LiveLongMode:
  if isinstance(val, LiveLongMode):
    return val
  if isinstance(val, str):
    return LIVE_LONG_MODE_NAMES.get(val.strip().lower(), LiveLongMode.ALPHA)
  return LiveLongMode.ALPHA


def read_live_long_mode_pref(force: bool = False) -> LiveLongMode:
  """Read SubaruLiveLongMode from /data/params/subpilot_prefs.json without requiring openpilot imports."""
  global _LIVE_MODE_CACHE, _LIVE_MODE_MTIME, _LIVE_MODE_LAST_CHECK
  now = time.monotonic()
  if not force and (now - _LIVE_MODE_LAST_CHECK) < _LIVE_MODE_CHECK_INTERVAL_S:
    return _LIVE_MODE_CACHE
  _LIVE_MODE_LAST_CHECK = now
  try:
    st = _LIVE_PREFS_PATH.stat()
  except OSError:
    _LIVE_MODE_MTIME = None
    _LIVE_MODE_CACHE = LiveLongMode.ALPHA
    return _LIVE_MODE_CACHE
  if not force and _LIVE_MODE_MTIME is not None and st.st_mtime_ns == _LIVE_MODE_MTIME:
    return _LIVE_MODE_CACHE
  try:
    data = json.loads(_LIVE_PREFS_PATH.read_text(encoding="utf-8"))
    if isinstance(data, dict):
      _LIVE_MODE_CACHE = parse_live_long_mode(data.get("SubaruLiveLongMode", "alpha"))
      _LIVE_MODE_MTIME = st.st_mtime_ns
  except Exception:
    pass
  return _LIVE_MODE_CACHE


# Empirically measured Ascent ECM Throttle_Cruise response to EyeSight ES_Distance.Cruise_Throttle
ASCENT_THROTTLE_ECHO_BP = [808, 1818, 2000, 2200, 2400, 2600, 2800, 3000, 3200, 3450, 3900]
ASCENT_THROTTLE_ECHO_V = [0, 0, 3, 14, 21, 26, 31, 37, 43, 52, 70]
# Empirically measured Ascent VDC 0x138 Brake_Pressure_L_R (bar) vs EyeSight 0x220 ES_Brake.Brake_Pressure
ASCENT_BRAKE_PRESSURE_ECHO_BP = [0, 20, 40, 70, 100, 150, 220, 300, 400, 600, 800]
ASCENT_BRAKE_PRESSURE_ECHO_V = [0, 0, 1, 3, 5, 8, 13, 18, 25, 38, 51]
ASCENT_VDC_BRAKE_ACTIVE_BP = 50
GAS_TAP_PEDAL = 5
GAS_TAP_MAX_FRAMES = 200  # 2.0 s at 100 Hz


def compute_ascent_longitudinal(v_ego: float, accel: float, long_state, standstill: bool,
                                accel_grade: float = 0.0,
                                braking_active: bool = False) -> tuple[int, int, int, bool, bool]:
  """Compute empirically calibrated Subaru Ascent (throttle, rpm, brake, cruise_hold, braking_active)."""
  thr_cruise = float(np.interp(v_ego, CarControllerParams.ASCENT_V_BP, CarControllerParams.ASCENT_THROTTLE_CRUISE_V))
  rpm_cruise = float(np.interp(v_ego, CarControllerParams.ASCENT_V_BP, CarControllerParams.ASCENT_RPM_CRUISE_V))
  rpm_floor = float(np.interp(v_ego, CarControllerParams.ASCENT_V_BP, CarControllerParams.ASCENT_RPM_COAST_FLOOR_V))
  thr_gain = float(np.interp(v_ego, CarControllerParams.ASCENT_THROTTLE_GAIN_BP, CarControllerParams.ASCENT_THROTTLE_GAIN_V))
  thr_max = int(round(np.interp(v_ego, CarControllerParams.ASCENT_THROTTLE_MAX_BP, CarControllerParams.ASCENT_THROTTLE_MAX_V)))
  cruise_hold = False
  next_braking_active = braking_active

  if long_state == LongCtrlState.stopping:
    # Add downhill grade braking, but never let an uphill grade reduce stopping brake below requested accel
    accel_eff = min(accel, accel + accel_grade)
    apply_throttle = CarControllerParams.THROTTLE_ENGINE_BRAKE
    apply_rpm = CarControllerParams.RPM_INACTIVE
    apply_brake = int(round(np.interp(accel_eff, [CarControllerParams.ASCENT_BRAKE_MAX_ACCEL, *CarControllerParams.ASCENT_BRAKE_BP, 0.0],
                                      [CarControllerParams.ASCENT_BRAKE_MAX, *CarControllerParams.ASCENT_BRAKE_V, CarControllerParams.BRAKE_MIN])))
    next_braking_active = True
    if standstill:
      apply_brake = max(apply_brake, CarControllerParams.ASCENT_STANDSTILL_MIN_BRAKE)
      cruise_hold = True
  else:
    # Smoothly taper uphill grade relief from 1.0x down to 0.5x as braking deepens (0.0 -> -1.0 m/s^2):
    # keeps mild uphill cruise trims smooth, avoids delayed uphill stop-sign bite, and prevents double-counting
    # full hill gravity on steep uphill stops (LongCtrlState.stopping still keeps 0.0x uphill relief).
    if accel_grade > 0.0 and accel < 0.0:
      grade_eff = accel_grade * float(np.interp(accel, [-1.0, 0.0], [0.5, 1.0]))
    else:
      grade_eff = accel_grade
    accel_eff = accel + grade_eff
    if accel_eff >= 0.0:
      next_braking_active = False
      apply_throttle = int(round(thr_cruise + accel_eff * thr_gain))
      apply_rpm = int(round(rpm_cruise + accel_eff * CarControllerParams.ASCENT_RPM_GAIN))
      apply_brake = CarControllerParams.BRAKE_MIN
    else:
      # Continuous slope across accel_eff=0 prevents highway RPM/turbo oscillation; floor RPM at CVT overdrive floor
      # (matching Stock EyeSight). Above 11 mph, keep a flat zero-fuel coasting band [brk_enter, eb_accel] and
      # hysteresis latch (enter <= brk_enter, exit >= eb_accel) so road-bump grade ripple never chatters gas <-> brake.
      eb_accel = float(np.interp(v_ego, CarControllerParams.ASCENT_ENGINE_BRAKE_ACCEL_BP,
                                 CarControllerParams.ASCENT_ENGINE_BRAKE_ACCEL_V))
      coast_band = float(np.interp(v_ego, [5.0, 10.0], [0.0, 0.08]))
      brk_enter = eb_accel - coast_band
      brk_exit = eb_accel
      if next_braking_active:
        if accel_eff >= brk_exit:
          next_braking_active = False
      elif accel_eff <= brk_enter:
        next_braking_active = True

      apply_rpm = int(round(max(rpm_floor, rpm_cruise + accel_eff * CarControllerParams.ASCENT_RPM_GAIN)))
      if next_braking_active:
        # While latched in braking, never fire positive fuel (> 1818); ease smoothly into engine brake & hydraulic brake
        apply_throttle = int(round(np.interp(
          accel_eff,
          [brk_enter - 0.15, brk_enter, brk_exit],
          [CarControllerParams.THROTTLE_ENGINE_BRAKE, CarControllerParams.THROTTLE_INACTIVE, CarControllerParams.THROTTLE_INACTIVE],
        )))
        apply_brake = int(round(np.interp(
          accel_eff,
          [CarControllerParams.ASCENT_BRAKE_MAX_ACCEL, *CarControllerParams.ASCENT_BRAKE_BP, brk_enter],
          [CarControllerParams.ASCENT_BRAKE_MAX, *CarControllerParams.ASCENT_BRAKE_V, CarControllerParams.BRAKE_MIN],
        )))
      else:
        mid_accel = 0.5 * eb_accel
        thr_mid = max(float(CarControllerParams.THROTTLE_INACTIVE), thr_cruise + mid_accel * thr_gain)
        apply_throttle = int(round(np.interp(
          accel_eff,
          [eb_accel, mid_accel, 0.0],
          [CarControllerParams.THROTTLE_INACTIVE, thr_mid, thr_cruise],
        )))
        apply_brake = CarControllerParams.BRAKE_MIN

  cruise_throttle = int(np.clip(apply_throttle, CarControllerParams.THROTTLE_MIN, thr_max))
  cruise_rpm = int(np.clip(apply_rpm, CarControllerParams.RPM_MIN, CarControllerParams.RPM_MAX))
  cruise_brake = int(np.clip(apply_brake, CarControllerParams.BRAKE_MIN, CarControllerParams.ASCENT_BRAKE_MAX))
  return cruise_throttle, cruise_rpm, cruise_brake, cruise_hold, next_braking_active
