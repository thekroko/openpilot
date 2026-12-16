"""Personal default parameter snapshot captured from 2020 Subaru Ascent Comma 4.

Used in two ways:
1. Boot-time seeding in manager.py (overwrite=False): populates unset params on
   fresh installs / factory resets before stock C++ defaults are applied.
2. Explicit restore (overwrite=True): triggered from either the sunnylink web
   settings ("Restore My Defaults") or Comma 4 Settings -> Device -> "restore defaults".
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from openpilot.common.swaglog import cloudlog

RESTORE_USER_DEFAULTS_KEY = "RestoreUserDefaults"
SHOW_SPEED_LIMIT_SIGN_KEY = "ShowSpeedLimitSign"
SUBARU_HYBRID_STOP_SIGN_KEY = "SubaruHybridStopSign"
SUBARU_EYESIGHT_BRAKE_GUARD_KEY = "SubaruEyeSightBrakeGuard"

SUBPILOT_PREFS_DEFAULTS: dict[str, Any] = {
  SHOW_SPEED_LIMIT_SIGN_KEY: True,
  SUBARU_HYBRID_STOP_SIGN_KEY: False,
  SUBARU_EYESIGHT_BRAKE_GUARD_KEY: False,
}

_PREFS_CACHE: dict[str, Any] = {}
_PREFS_MTIME: float | None = None
_PREFS_LAST_CHECK: float = 0.0
_PREFS_CHECK_INTERVAL_S = 0.5


def _subpilot_prefs_path(params=None) -> Path:
  if params is not None:
    try:
      return Path(params.get_param_path()).parent / "subpilot_prefs.json"
    except Exception:
      pass
  default_dir = Path("/data/params")
  if default_dir.is_dir():
    return default_dir / "subpilot_prefs.json"
  return Path.home() / ".comma" / "params" / "subpilot_prefs.json"


def _load_subpilot_prefs(params=None, force: bool = False) -> dict[str, Any]:
  global _PREFS_CACHE, _PREFS_MTIME, _PREFS_LAST_CHECK
  now = time.monotonic()
  if not force and (now - _PREFS_LAST_CHECK) < _PREFS_CHECK_INTERVAL_S:
    return _PREFS_CACHE
  _PREFS_LAST_CHECK = now

  path = _subpilot_prefs_path(params)
  try:
    st = path.stat()
  except FileNotFoundError:
    _PREFS_MTIME = None
    _PREFS_CACHE = {}
    return _PREFS_CACHE
  except OSError:
    return _PREFS_CACHE

  if force or _PREFS_MTIME != st.st_mtime:
    try:
      data = json.loads(path.read_text(encoding="utf-8"))
      if isinstance(data, dict):
        _PREFS_CACHE = data
        _PREFS_MTIME = st.st_mtime
    except Exception as e:
      cloudlog.warning(f"user_defaults: failed reading {path}: {e}")
  return _PREFS_CACHE


def get_subpilot_pref(key: str, default: Any = None, params=None, force: bool = False) -> Any:
  prefs = _load_subpilot_prefs(params=params, force=force)
  if key in prefs:
    return prefs[key]
  if default is not None:
    return default
  return SUBPILOT_PREFS_DEFAULTS.get(key)


def set_subpilot_pref(key: str, value: Any, params=None, bump_version: bool = False) -> None:
  global _PREFS_CACHE, _PREFS_MTIME, _PREFS_LAST_CHECK
  path = _subpilot_prefs_path(params)
  prefs = dict(_load_subpilot_prefs(params=params, force=True))
  prefs[key] = value
  try:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(prefs, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)
    _PREFS_CACHE = prefs
    _PREFS_MTIME = path.stat().st_mtime
    _PREFS_LAST_CHECK = time.monotonic()
  except Exception as e:
    cloudlog.error(f"user_defaults: failed writing {path}: {e}")

  if bump_version and params is not None:
    try:
      current = int(params.get("ParamsVersion") or 0)
      params.put("ParamsVersion", current + 1, block=True)
    except Exception:
      pass

# Snapshot of clean preference params from Comma 4 (bd6ed454bdf92ad1, 2026-12-14).
# Intentionally excludes device identity, auth/SSH keys, calibration, learned live
# torque/delay state, active driving model, and transient runtime keys.
USER_DEFAULT_PARAMS: dict[str, Any] = {
  # Core / MADS / Steering / Lane Change
  "OpenpilotEnabledToggle": True,
  "Mads": True,
  "MadsMainCruiseAllowed": True,
  "MadsSteeringMode": 0,
  "MadsUnifiedEngagementMode": False,
  "AutoLaneChangeTimer": 2,
  "AutoLaneChangeBsmDelay": True,
  "BlindSpot": True,
  "BlinkerPauseLateralControl": 1,
  "BlinkerLateralReengageDelay": 2,
  "BlinkerMinLateralControlSpeed": 20,
  "LaneTurnDesire": True,
  "LaneTurnValue": 19.0,
  "RoadEdgeLaneChangeEnabled": False,

  # Lateral / Torque / Model Tuning
  "EnforceTorqueControl": True,
  "LiveTorqueParamsToggle": True,
  "LiveTorqueParamsRelaxedToggle": False,
  "CustomTorqueParams": False,
  "TorqueParamsOverrideEnabled": False,
  "TorqueParamsOverrideLatAccelFactor": 2.6,
  "TorqueParamsOverrideFriction": 0.11,
  "LateralJerkTorqueController": False,
  "NeuralNetworkLateralControl": False,
  "CameraOffset": 0.0,
  "LagdToggle": True,
  "LagdToggleDelay": 0.05,
  "PlanplusControl": 1.0,

  # Subaru / Cruise / Speed Limit
  "SubaruStopAndGo": True,
  "SubaruStopAndGoManualParkingBrake": False,
  "AlphaLongitudinalEnabled": False,
  "DisengageOnAccelerator": False,
  "LongitudinalPersonality": 1,
  "CustomAccIncrementsEnabled": False,
  "CustomAccShortPressIncrement": 1,
  "CustomAccLongPressIncrement": 5,
  "SpeedLimitMode": 1,
  "SpeedLimitPolicy": 3,
  "SpeedLimitOffsetType": 0,
  "SpeedLimitValueOffset": 0,
  "SmartCruiseControlMap": False,
  "SmartCruiseControlVision": False,

  # Display / Visuals / Device
  "TorqueBar": True,
  "ShowTurnSignals": True,
  "ChevronInfo": 4,
  "DevUIInfo": 0,
  "HideVEgoUI": False,
  "TrueVEgoUI": False,
  "RainbowMode": False,
  "RoadNameToggle": False,
  "StandstillTimer": False,
  "GreenLightAlert": False,
  "LeadDepartAlert": False,
  "MaxTimeOffroad": 120,
  "OnroadScreenOffTimer": 15,
  "OnroadScreenOffBrightness": 0,
  "Brightness": 0,
  "DeviceBootMode": 0,
  "InteractivityTimeout": 0,
  "OnroadUploads": True,
  "QuietMode": False,
  "QuickBootToggle": False,
  "RocketFuel": False,
  "ShowAdvancedControls": False,
  "DisableUpdates": False,
  "RecordFront": False,
  "IsMetric": False,
  "LanguageSetting": "en",
  "GsmMetered": True,
  "NetworkMetered": False,
  "SshEnabled": True,
  "SunnylinkEnabled": True,

  # Offline OSM Maps (US All States)
  "OsmLocal": True,
  "OsmLocationName": "US",
  "OsmStateName": "All",
  "OsmStateTitle": "All states (~6.0 GB)",
}


def apply_user_defaults(params, overwrite: bool = False, bump_version: bool = True) -> int:
  """Apply USER_DEFAULT_PARAMS to the given Params instance.

  Args:
    params: openpilot.common.params.Params instance.
    overwrite: If False, only writes keys that are currently unset (None).
               If True, overwrites every key in USER_DEFAULT_PARAMS.
    bump_version: If True and overwrite is True, increments ParamsVersion so
                  sunnylink web settings refreshes immediately.

  Returns:
    Number of parameters written.
  """
  applied = 0
  for key, value in USER_DEFAULT_PARAMS.items():
    try:
      if not params.check_key(key):
        cloudlog.warning(f"user_defaults: skipping unknown key '{key}'")
        continue
      if overwrite or params.get(key) is None:
        params.put(key, value, block=True)
        applied += 1
    except Exception as e:
      cloudlog.error(f"user_defaults: failed to set '{key}': {e}")

  for key, value in SUBPILOT_PREFS_DEFAULTS.items():
    try:
      existing = _load_subpilot_prefs(params=params, force=True)
      if overwrite or key not in existing:
        set_subpilot_pref(key, value, params=params, bump_version=False)
        applied += 1
    except Exception as e:
      cloudlog.error(f"user_defaults: failed to set subpilot pref '{key}': {e}")

  if overwrite and bump_version and applied > 0:
    try:
      current = int(params.get("ParamsVersion") or 0)
      params.put("ParamsVersion", current + 1, block=True)
    except Exception:
      pass

  return applied
