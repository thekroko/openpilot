"""Personal default parameter snapshot captured from 2020 Subaru Ascent Comma 4.

Used in two ways:
1. Boot-time seeding in manager.py (overwrite=False): populates unset params on
   fresh installs / factory resets before stock C++ defaults are applied.
2. Explicit restore (overwrite=True): triggered from either the sunnylink web
   settings ("Restore My Defaults") or Comma 4 Settings -> Device -> "restore defaults".
"""
from __future__ import annotations

from typing import Any

from openpilot.common.swaglog import cloudlog

RESTORE_USER_DEFAULTS_KEY = "RestoreUserDefaults"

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

  if overwrite and bump_version and applied > 0:
    try:
      current = int(params.get("ParamsVersion") or "0")
      params.put("ParamsVersion", str(current + 1), block=True)
    except Exception:
      pass

  return applied
