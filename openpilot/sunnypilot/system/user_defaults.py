"""Lightweight JSON preference storage for custom subpilot toggles.

Stores custom fork toggles in /data/params/subpilot_prefs.json without needing
C++ params_keys.h edits or recompiling prebuilt binaries.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from openpilot.common.swaglog import cloudlog

SHOW_SPEED_LIMIT_SIGN_KEY = "ShowSpeedLimitSign"
CAMERA_SPEED_LIMIT_DETECTOR_KEY = "CameraSpeedLimitDetector"
STRICT_SPEED_ZONES_KEY = "StrictSpeedZones"
ANDROID_AUTO_TELEMETRY_KEY = "AndroidAutoTelemetry"
ONROAD_TELEMETRY_HOTSPOT_KEY = "OnroadTelemetryHotspot"
PHONE_NAV_ASSIST_KEY = "PhoneNavAssist"
SUBARU_EYESIGHT_BRAKE_GUARD_KEY = "SubaruEyeSightBrakeGuard"
SUBARU_LIVE_LONG_SWITCH_KEY = "SubaruLiveLongSwitch"
SUBARU_LIVE_LONG_MODE_KEY = "SubaruLiveLongMode"

SUBPILOT_PREFS_DEFAULTS: dict[str, Any] = {
  SHOW_SPEED_LIMIT_SIGN_KEY: True,
  CAMERA_SPEED_LIMIT_DETECTOR_KEY: False,
  STRICT_SPEED_ZONES_KEY: True,
  ANDROID_AUTO_TELEMETRY_KEY: False,
  ONROAD_TELEMETRY_HOTSPOT_KEY: True,
  PHONE_NAV_ASSIST_KEY: True,
  SUBARU_EYESIGHT_BRAKE_GUARD_KEY: False,
  SUBARU_LIVE_LONG_SWITCH_KEY: False,
  SUBARU_LIVE_LONG_MODE_KEY: "alpha",
}

# (key, default, offroad_only) exposed to sunnylink web panel via sunnylinkd
SUBPILOT_WEB_BOOL_PREFS: tuple[tuple[str, bool, bool], ...] = (
  (SUBARU_EYESIGHT_BRAKE_GUARD_KEY, False, True),
  (SUBARU_LIVE_LONG_SWITCH_KEY, False, True),
  (SHOW_SPEED_LIMIT_SIGN_KEY, True, False),
  (CAMERA_SPEED_LIMIT_DETECTOR_KEY, False, False),
  (STRICT_SPEED_ZONES_KEY, True, False),
  (ANDROID_AUTO_TELEMETRY_KEY, False, False),
  (ONROAD_TELEMETRY_HOTSPOT_KEY, True, False),
  (PHONE_NAV_ASSIST_KEY, True, False),
)
SUBPILOT_WEB_BOOL_PREFS_MAP: dict[str, tuple[bool, bool]] = {
  k: (default, offroad_only) for k, default, offroad_only in SUBPILOT_WEB_BOOL_PREFS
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
