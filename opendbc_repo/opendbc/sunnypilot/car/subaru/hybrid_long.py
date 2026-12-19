"""Hybrid ICBM + conditional stop-sign/red-light longitudinal override for Subaru Global Gen 1 (Ascent).

Stays in verbatim EyeSight + ICBM passthrough for normal driving (preserving factory EyeSight ACC,
uphill torque, lead-car following, and AEB/FCW/RAB), and temporarily overrides ES_Brake / ES_Distance /
ES_Status only when approaching a stop sign or red light with no lead car on non-highway roads,
then bumplessly blends back to EyeSight + ICBM.
"""
from enum import IntEnum
import json
from pathlib import Path
import time
import numpy as np

from opendbc.car import structs
from opendbc.car.subaru import subarucan
from opendbc.car.subaru.values import CarControllerParams, SubaruFlags
from opendbc.sunnypilot.car.subaru.values_ext import SubaruFlagsSP

LongCtrlState = structs.CarControl.Actuators.LongControlState


class HybridState(IntEnum):
  PASSTHROUGH = 0
  OVERRIDE = 1
  BLENDING_OUT = 2


class LiveLongMode(IntEnum):
  ALPHA = 0
  ICBM = 1
  ACC = 2


LIVE_LONG_MODE_NAMES = {
  "alpha": LiveLongMode.ALPHA,
  "icbm": LiveLongMode.ICBM,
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


# Entry/exit thresholds (20 Hz ticks)
HYBRID_MAX_ENTRY_SPEED_MS = 16.5   # ~37 mph: residential/local stop-sign roads, never highway
HYBRID_ENTRY_ACCEL = -0.55         # m/s^2 e2e braking threshold (below A_CRUISE_MIN=-0.50; safe with PASSTHROUGH ui reset)
HYBRID_ENTRY_CONFIRM_TICKS = 4     # 200 ms debounce at 20 Hz
HYBRID_RELEASE_ACCEL = -0.15       # m/s^2 no longer braking
HYBRID_RELEASE_CONFIRM_TICKS = 20  # 1.0 s clear launch before blending back to EyeSight
HYBRID_RELEASE_MIN_SPEED_MS = 5.0  # ~11 mph minimum speed before handback
HYBRID_BLEND_TICKS = 30            # 1.5 s bumpless blend ramp
HYBRID_BLEND_MAX_TICKS = 60        # 3.0 s ceiling waiting for EyeSight throttle unwind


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
                                accel_grade: float = 0.0) -> tuple[int, int, int, bool]:
  """Compute empirically calibrated Subaru Ascent (throttle, rpm, brake, cruise_hold) with grade feedforward."""
  thr_cruise = float(np.interp(v_ego, CarControllerParams.ASCENT_V_BP, CarControllerParams.ASCENT_THROTTLE_CRUISE_V))
  rpm_cruise = float(np.interp(v_ego, CarControllerParams.ASCENT_V_BP, CarControllerParams.ASCENT_RPM_CRUISE_V))
  rpm_floor = float(np.interp(v_ego, CarControllerParams.ASCENT_V_BP, CarControllerParams.ASCENT_RPM_COAST_FLOOR_V))
  thr_gain = float(np.interp(v_ego, CarControllerParams.ASCENT_THROTTLE_GAIN_BP, CarControllerParams.ASCENT_THROTTLE_GAIN_V))
  thr_max = int(round(np.interp(v_ego, CarControllerParams.ASCENT_THROTTLE_MAX_BP, CarControllerParams.ASCENT_THROTTLE_MAX_V)))
  cruise_hold = False

  if long_state == LongCtrlState.stopping:
    # Add downhill grade braking, but never let an uphill grade reduce stopping brake below requested accel
    accel_eff = min(accel, accel + accel_grade)
    apply_throttle = CarControllerParams.THROTTLE_ENGINE_BRAKE
    apply_rpm = CarControllerParams.RPM_INACTIVE
    apply_brake = int(round(np.interp(accel_eff, [CarControllerParams.ASCENT_BRAKE_MAX_ACCEL, *CarControllerParams.ASCENT_BRAKE_BP, 0.0],
                                      [CarControllerParams.ASCENT_BRAKE_MAX, *CarControllerParams.ASCENT_BRAKE_V, CarControllerParams.BRAKE_MIN])))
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
      apply_throttle = int(round(thr_cruise + accel_eff * thr_gain))
      apply_rpm = int(round(rpm_cruise + accel_eff * CarControllerParams.ASCENT_RPM_GAIN))
      apply_brake = CarControllerParams.BRAKE_MIN
    else:
      # Continuous slope across accel_eff=0 prevents highway RPM/turbo oscillation; floor RPM at CVT overdrive floor
      # (matching Stock EyeSight) and taper throttle cleanly through 0% fuel (1818) to engine-brake (808) as brakes enter.
      eb_accel = float(np.interp(v_ego, CarControllerParams.ASCENT_ENGINE_BRAKE_ACCEL_BP,
                                 CarControllerParams.ASCENT_ENGINE_BRAKE_ACCEL_V))
      mid_accel = 0.5 * eb_accel
      thr_mid = max(float(CarControllerParams.THROTTLE_INACTIVE), thr_cruise + mid_accel * thr_gain)
      apply_throttle = int(round(np.interp(
        accel_eff,
        [eb_accel - 0.15, eb_accel, mid_accel, 0.0],
        [CarControllerParams.THROTTLE_ENGINE_BRAKE, CarControllerParams.THROTTLE_INACTIVE, thr_mid, thr_cruise],
      )))
      apply_rpm = int(round(max(rpm_floor, rpm_cruise + accel_eff * CarControllerParams.ASCENT_RPM_GAIN)))
      apply_brake = int(round(np.interp(accel_eff, [CarControllerParams.ASCENT_BRAKE_MAX_ACCEL, *CarControllerParams.ASCENT_BRAKE_BP, eb_accel],
                                        [CarControllerParams.ASCENT_BRAKE_MAX, *CarControllerParams.ASCENT_BRAKE_V, CarControllerParams.BRAKE_MIN])))

  cruise_throttle = int(np.clip(apply_throttle, CarControllerParams.THROTTLE_MIN, thr_max))
  cruise_rpm = int(np.clip(apply_rpm, CarControllerParams.RPM_MIN, CarControllerParams.RPM_MAX))
  cruise_brake = int(np.clip(apply_brake, CarControllerParams.BRAKE_MIN, CarControllerParams.ASCENT_BRAKE_MAX))
  return cruise_throttle, cruise_rpm, cruise_brake, cruise_hold


class SubaruHybridLongController:
  def __init__(self, CP, CP_SP):
    self.CP = CP
    self.CP_SP = CP_SP
    self.hybrid_state = HybridState.PASSTHROUGH
    self.hybrid_braking = False
    self._entry_ticks = 0
    self._release_ticks = 0
    self._blend_ticks = 0

  @property
  def hybrid_enabled(self) -> bool:
    return bool(
      not self.CP.openpilotLongitudinalControl
      and not self.CP_SP.pcmCruiseSpeed
      and (self.CP_SP.flags & SubaruFlagsSP.HYBRID_LONG)
      and not (self.CP.flags & (SubaruFlags.PREGLOBAL | SubaruFlags.GLOBAL_GEN2 | SubaruFlags.HYBRID | SubaruFlags.DISABLE_EYESIGHT))
    )

  def _reset_hybrid(self):
    self.hybrid_state = HybridState.PASSTHROUGH
    self.hybrid_braking = False
    self._entry_ticks = 0
    self._release_ticks = 0
    self._blend_ticks = 0

  def update_hybrid(self, CC, CC_SP, CS, packer, frame: int, pcm_cancel_cmd: bool, icbm_update_fn,
                    accel_grade: float = 0.0):
    can_sends = []
    if not self.hybrid_enabled:
      return can_sends

    es_brake_fresh = bool(getattr(CS, "es_brake_seen", CS.es_distance_seen))
    lkas_alert = int(CS.es_lkas_state_msg.get("LKAS_Alert", 0))
    lkas_alert_msg = int(CS.es_lkas_state_msg.get("LKAS_Alert_Msg", 0))
    cam_precharge = bool(CS.es_brake_msg.get("Cruise_Brake_Active", 0)) and not bool(CS.out.cruiseState.enabled)
    stock_aeb_active = es_brake_fresh and (
      int(CS.es_brake_msg.get("AEB_Status", 0)) != 0
      or lkas_alert in (1, 2, 5)
      or lkas_alert_msg == 6
      or cam_precharge
    ) and int(CS.es_brake_msg.get("Brake_Pressure", 0)) > 0

    if not CS.es_distance_seen:
      self._reset_hybrid()

    # 50 Hz: Bus 0 -> Bus 2 Brake_Status & Brake_Pressure_L_R mirror (EyeSight-matched while overriding, genuine VDC otherwise)
    if frame % 2 == 0:
      spoof_vdc_to_cam = (
        self.hybrid_state != HybridState.PASSTHROUGH
        and not stock_aeb_active
        and not bool(getattr(CS.out, "brakePressed", False))
        and es_brake_fresh
      )
      es_bp = int(CS.es_brake_msg.get("Brake_Pressure", 0)) if bool(CS.es_brake_msg.get("Cruise_Brake_Active", 0)) else 0
      if CS.brake_status_seen:
        if self.hybrid_state != HybridState.PASSTHROUGH and not stock_aeb_active:
          es_brake_to_cam = bool(CS.es_brake_msg.get("Cruise_Brake_Active", 0))
        else:
          es_brake_to_cam = bool(CS.brake_status_msg.get("ES_Brake", 0))
        vdc_brake_active = (es_bp >= ASCENT_VDC_BRAKE_ACTIVE_BP) if spoof_vdc_to_cam else None
        can_sends.append(subarucan.create_brake_status(packer, frame // 2, CS.brake_status_msg, es_brake_to_cam,
                                                       vdc_brake_active=vdc_brake_active))
      if bool(getattr(CS, "brake_pressure_seen", False)):
        if spoof_vdc_to_cam:
          bp_bar = int(round(np.interp(es_bp, ASCENT_BRAKE_PRESSURE_ECHO_BP, ASCENT_BRAKE_PRESSURE_ECHO_V)))
          can_sends.append(subarucan.create_brake_pressure_echo(packer, frame // 2, CS.brake_pressure_msg,
                                                                brake_1=bp_bar, brake_2=bp_bar))
        else:
          can_sends.append(subarucan.create_brake_pressure_echo(packer, frame // 2, CS.brake_pressure_msg))

    # 100 Hz: Bus 0 -> Bus 2 Throttle echo (verbatim in PASSTHROUGH, EyeSight-matched during OVERRIDE/BLENDING_OUT)
    if bool(getattr(CS, "throttle_seen", False)):
      if self.hybrid_state != HybridState.PASSTHROUGH and not stock_aeb_active and CS.es_distance_seen:
        thr_echo = int(round(np.interp(CS.es_distance_msg.get("Cruise_Throttle", CarControllerParams.THROTTLE_INACTIVE),
                                       ASCENT_THROTTLE_ECHO_BP, ASCENT_THROTTLE_ECHO_V)))
      else:
        thr_echo = int(CS.throttle_msg.get("Throttle_Cruise", 0))
      can_sends.append(subarucan.create_throttle_echo(packer, frame, CS.throttle_msg, thr_echo))

    if frame % 5 != 0 or not CS.es_distance_seen:
      return can_sends

    # Always yield immediately to factory EyeSight AEB, brake/cancel, or full cruise disengage
    gas_override_active = (
      self.hybrid_state != HybridState.PASSTHROUGH
      and not stock_aeb_active
      and not pcm_cancel_cmd
      and not CC.longActive
      and bool(getattr(CS.out, "gasPressed", False))
      and not bool(getattr(CS.out, "brakePressed", False))
      and bool(CS.out.cruiseState.enabled)
    )
    if gas_override_active:
      # Driver tapped gas during OVERRIDE/BLENDING_OUT: hold neutral Panda-safe idle commands so
      # EyeSight's wound-up background throttle cannot surge the car, then blend out cleanly on release.
      self.hybrid_state = HybridState.BLENDING_OUT
      self._blend_ticks = 0
      self._release_ticks = 0
      self.hybrid_braking = False
      can_sends.append(subarucan.create_es_status(packer, frame // 5, CS.es_status_msg, True, False,
                                                  CarControllerParams.RPM_MIN, False, False))
      can_sends.append(subarucan.create_es_brake(packer, frame // 5, CS.es_brake_msg, True, False,
                                                 CarControllerParams.BRAKE_MIN))
      can_sends.append(subarucan.create_es_distance(packer, frame // 5, CS.es_distance_msg, 0, False,
                                                    True, False, CarControllerParams.THROTTLE_INACTIVE))
      return can_sends

    if stock_aeb_active or not CC.longActive or pcm_cancel_cmd:
      self._reset_hybrid()
      can_sends.append(subarucan.create_es_status(packer, frame // 5, CS.es_status_msg, False, False, 0))
      can_sends.append(subarucan.create_es_brake(packer, frame // 5, CS.es_brake_msg, False, False, 0))
      can_sends.extend(icbm_update_fn(CS, CC_SP, packer, frame, pcm_cancel_cmd))
      return can_sends

    v_ego = float(CS.out.vEgo)
    accel = float(CC.actuators.accel)
    long_state = CC.actuators.longControlState
    no_lead = (not CC.hudControl.leadVisible) and (not bool(CS.es_distance_msg.get("Car_Follow", 0)))
    es_braking = bool(CS.es_brake_msg.get("Cruise_Brake_Active", 0))
    wants_stop = (long_state == LongCtrlState.stopping) or (accel < HYBRID_ENTRY_ACCEL and not es_braking)

    if self.hybrid_state == HybridState.PASSTHROUGH:
      if no_lead and v_ego < HYBRID_MAX_ENTRY_SPEED_MS and wants_stop:
        self._entry_ticks += 1
        if self._entry_ticks >= HYBRID_ENTRY_CONFIRM_TICKS:
          self.hybrid_state = HybridState.OVERRIDE
          self._entry_ticks = 0
          self._release_ticks = 0
      else:
        self._entry_ticks = 0

    if self.hybrid_state == HybridState.PASSTHROUGH:
      can_sends.append(subarucan.create_es_status(packer, frame // 5, CS.es_status_msg, False, False, 0))
      can_sends.append(subarucan.create_es_brake(packer, frame // 5, CS.es_brake_msg, False, False, 0))
      can_sends.extend(icbm_update_fn(CS, CC_SP, packer, frame, pcm_cancel_cmd))
      return can_sends

    op_thr, op_rpm, op_brk, op_hold = compute_ascent_longitudinal(v_ego, accel, long_state, CS.out.standstill, accel_grade)

    if self.hybrid_state == HybridState.OVERRIDE:
      if long_state != LongCtrlState.stopping and accel >= HYBRID_RELEASE_ACCEL and op_brk == 0:
        self._release_ticks += 1
        if self._release_ticks >= HYBRID_RELEASE_CONFIRM_TICKS and v_ego >= HYBRID_RELEASE_MIN_SPEED_MS:
          self.hybrid_state = HybridState.BLENDING_OUT
          self._blend_ticks = 0
      else:
        self._release_ticks = 0

      cmd_thr, cmd_rpm, cmd_brk, cmd_hold = op_thr, op_rpm, op_brk, op_hold
    else:  # HybridState.BLENDING_OUT
      if long_state == LongCtrlState.stopping or accel < -0.50:
        self.hybrid_state = HybridState.OVERRIDE
        self._release_ticks = 0
        cmd_thr, cmd_rpm, cmd_brk, cmd_hold = op_thr, op_rpm, op_brk, op_hold
      else:
        self._blend_ticks += 1
        thr_max = int(round(np.interp(v_ego, CarControllerParams.ASCENT_THROTTLE_MAX_BP, CarControllerParams.ASCENT_THROTTLE_MAX_V)))
        es_thr = int(CS.es_distance_msg.get("Cruise_Throttle", CarControllerParams.THROTTLE_INACTIVE))
        es_rpm = int(CS.es_status_msg.get("Cruise_RPM", CarControllerParams.RPM_INACTIVE))
        alpha = min(1.0, self._blend_ticks / float(HYBRID_BLEND_TICKS))
        target_thr = int(np.clip(es_thr, CarControllerParams.THROTTLE_MIN, thr_max))
        target_rpm = int(np.clip(es_rpm, CarControllerParams.RPM_MIN, CarControllerParams.RPM_MAX))
        cmd_thr = int(np.clip(round((1.0 - alpha) * op_thr + alpha * target_thr), CarControllerParams.THROTTLE_MIN, thr_max))
        cmd_rpm = int(np.clip(round((1.0 - alpha) * op_rpm + alpha * target_rpm), CarControllerParams.RPM_MIN, CarControllerParams.RPM_MAX))
        cmd_brk = 0
        cmd_hold = False

        if self._blend_ticks >= HYBRID_BLEND_TICKS and (es_thr <= thr_max + 200 or self._blend_ticks >= HYBRID_BLEND_MAX_TICKS):
          self._reset_hybrid()
          can_sends.append(subarucan.create_es_status(packer, frame // 5, CS.es_status_msg, False, False, 0))
          can_sends.append(subarucan.create_es_brake(packer, frame // 5, CS.es_brake_msg, False, False, 0))
          can_sends.extend(icbm_update_fn(CS, CC_SP, packer, frame, pcm_cancel_cmd))
          return can_sends

    can_sends.append(subarucan.create_es_status(packer, frame // 5, CS.es_status_msg, True, True, cmd_rpm,
                                                cmd_brk >= 70, cmd_hold))
    can_sends.append(subarucan.create_es_brake(packer, frame // 5, CS.es_brake_msg, True, True, cmd_brk))
    can_sends.append(subarucan.create_es_distance(packer, frame // 5, CS.es_distance_msg, 0, False,
                                                  True, cmd_brk > 0, cmd_thr))
    self.hybrid_braking = cmd_brk >= 70
    return can_sends
