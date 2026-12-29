"""Geofenced strict speed-enforcement zones with temporary cruise speed caps.

Zone definitions are loaded exclusively from a local on-device JSON config
(/data/strict_speed_zones.json) so no location data lives in the repository:

  {
    "zones": [
      {
        "name": "zone_1",
        "lat": 10.0,
        "lon": 20.0,
        "radius_m": 1500,
        "trigger_limit_mph": 25,
        "max_cruise_mph": 25
      }
    ]
  }

Optional per-zone fields:
  - trigger_limit_mph (float, default 0): if > 0, zone activates only when the
    resolved speed limit (map or camera) is valid and <= trigger_limit_mph + 0.5.
  - max_cruise_mph (float, default 0): explicit temporary cruise cap in mph.
  - max_over_limit_mph (float | None): relative cap (resolved_limit + offset).
    If both max_cruise_mph and max_over_limit_mph are set, the lower cap wins.
  - enabled (bool, default True): disable a zone without removing it.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import time
from typing import Any

from openpilot.common.constants import CV
from openpilot.common.swaglog import cloudlog

STRICT_ZONES_CONFIG_PATH = (
  Path("/data/strict_speed_zones.json")
  if os.name != "nt"
  else Path.home() / ".comma" / "strict_speed_zones.json"
)
STRICT_ZONE_SHM_PATH = (
  Path("/dev/shm/subpilot_strict_zone.json")
  if os.name != "nt"
  else Path.home() / ".comma" / "subpilot_strict_zone.json"
)
STRICT_ZONE_SNOOZE_SHM_PATH = (
  Path("/dev/shm/subpilot_strict_zone_snooze.json")
  if os.name != "nt"
  else Path.home() / ".comma" / "subpilot_strict_zone_snooze.json"
)

STRICT_ZONE_EXIT_HYSTERESIS_M = 30.0
STRICT_ZONE_LIMIT_DROPOUT_HOLD_S = 3.0
STRICT_ZONE_DECEL_MPS2 = 0.85
STRICT_ZONE_LOOKAHEAD_DECEL_MPS2 = 0.80
STRICT_ZONE_MAX_LOOKAHEAD_M = 450.0
STRICT_ZONE_LOOKAHEAD_PROJ_PAD_M = 30.0
STRICT_ZONE_LOOKAHEAD_HYSTERESIS_M = 40.0
STRICT_ZONE_LOOKAHEAD_HANDOFF_HOLD_S = 1.5
STRICT_ZONE_SNOOZE_DURATION_S = 300.0
STRICT_ZONE_RELEASE_ACCEL_MPS2 = 1.5
STRICT_ZONE_SHM_FRESH_S = 3.0
STRICT_ZONE_SHM_REFRESH_S = 0.5

_ZONES_CACHE: list[StrictSpeedZone] = []
_ZONES_MTIME: float | None = None
_ZONES_LAST_CHECK: float = 0.0
_ZONES_CHECK_INTERVAL_S = 2.0

_SHM_CACHE: dict[str, Any] | None = None
_SHM_MTIME: float | None = None
_SHM_LAST_CHECK: float = 0.0
_SHM_CHECK_INTERVAL_S = 0.2

_SNOOZE_CACHE: dict[str, Any] | None = None
_SNOOZE_MTIME: float | None = None
_SNOOZE_LAST_CHECK: float = 0.0


@dataclass(frozen=True)
class StrictSpeedZone:
  name: str
  lat: float
  lon: float
  radius_m: float
  trigger_limit_mph: float = 0.0
  max_cruise_mph: float = 0.0
  max_over_limit_mph: float | None = None
  enabled: bool = True

  def effective_cap_mph(self, speed_limit_mph: float) -> float:
    caps: list[float] = []
    if self.max_cruise_mph > 0.0:
      caps.append(self.max_cruise_mph)
    if self.max_over_limit_mph is not None and speed_limit_mph > 0.0:
      rel = speed_limit_mph + self.max_over_limit_mph
      if rel > 0.0:
        caps.append(rel)
    if not caps:
      return 0.0
    return min(caps)


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
  r = 6371000.0
  p1, p2 = math.radians(lat1), math.radians(lat2)
  dp = math.radians(lat2 - lat1)
  dl = math.radians(lon2 - lon1)
  a = math.sin(dp * 0.5) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl * 0.5) ** 2
  return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _project_lat_lon(lat: float, lon: float, bearing_deg: float, dist_m: float) -> tuple[float, float]:
  if dist_m <= 0.0:
    return lat, lon
  r = 6371000.0
  rad_lat = math.radians(lat)
  rad_brg = math.radians(bearing_deg)
  d_lat = (dist_m * math.cos(rad_brg)) / r
  cos_lat = max(0.01, math.cos(rad_lat))
  d_lon = (dist_m * math.sin(rad_brg)) / (r * cos_lat)
  return lat + math.degrees(d_lat), lon + math.degrees(d_lon)


def _lookahead_trigger_dist_m(v_ref: float, cap_mph: float) -> float:
  v_ref = max(0.0, v_ref)
  v_cap = max(0.0, cap_mph * CV.MPH_TO_MS)
  lead_buffer = min(120.0, max(50.0, 4.5 * v_ref))
  if v_ref <= v_cap:
    return lead_buffer
  brake_dist = (v_ref ** 2 - v_cap ** 2) / (2.0 * STRICT_ZONE_LOOKAHEAD_DECEL_MPS2)
  return min(STRICT_ZONE_MAX_LOOKAHEAD_M, brake_dist + lead_buffer)


def parse_strict_speed_zones(raw: Any) -> list[StrictSpeedZone]:
  items = raw.get("zones", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
  zones: list[StrictSpeedZone] = []
  for idx, item in enumerate(items):
    if not isinstance(item, dict):
      continue
    if not bool(item.get("enabled", True)):
      continue
    try:
      lat = float(item["lat"])
      lon = float(item["lon"])
      radius_m = float(item["radius_m"])
      if radius_m <= 0.0 or not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        continue
      trig = float(item.get("trigger_limit_mph", 0.0) or 0.0)
      max_mph = float(item.get("max_cruise_mph", 0.0) or 0.0)
      raw_over = item.get("max_over_limit_mph", None)
      max_over = float(raw_over) if raw_over is not None else None
      if max_mph <= 0.0 and max_over is None:
        continue
      name = str(item.get("name") or f"zone_{idx + 1}")[:48]
      zones.append(StrictSpeedZone(
        name=name,
        lat=lat,
        lon=lon,
        radius_m=radius_m,
        trigger_limit_mph=max(0.0, trig),
        max_cruise_mph=max(0.0, max_mph),
        max_over_limit_mph=max_over,
        enabled=True,
      ))
    except (KeyError, TypeError, ValueError):
      continue
  return zones


def load_strict_speed_zones(path: Path = STRICT_ZONES_CONFIG_PATH, force: bool = False) -> list[StrictSpeedZone]:
  """Load on-device strict speed zone config (fast mtime-cached)."""
  global _ZONES_CACHE, _ZONES_MTIME, _ZONES_LAST_CHECK
  use_cache = (path == STRICT_ZONES_CONFIG_PATH)
  now = time.monotonic()
  if use_cache and not force and (now - _ZONES_LAST_CHECK) < _ZONES_CHECK_INTERVAL_S:
    return _ZONES_CACHE
  if use_cache:
    _ZONES_LAST_CHECK = now

  try:
    st = path.stat()
  except FileNotFoundError:
    if use_cache:
      _ZONES_CACHE = []
      _ZONES_MTIME = None
    return []
  except OSError:
    return _ZONES_CACHE if use_cache else []

  if not use_cache or force or _ZONES_MTIME != st.st_mtime:
    try:
      parsed = json.loads(path.read_text(encoding="utf-8"))
      zones = parse_strict_speed_zones(parsed)
    except Exception as e:
      cloudlog.warning(f"strict_zones: failed reading {path}: {e}")
      zones = []
    if use_cache:
      _ZONES_CACHE = zones
      _ZONES_MTIME = st.st_mtime
    return zones
  return _ZONES_CACHE


def write_strict_zone_state(payload: dict[str, Any], path: Path = STRICT_ZONE_SHM_PATH) -> None:
  try:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)
  except OSError:
    pass


def clear_strict_zone_state(path: Path = STRICT_ZONE_SHM_PATH) -> None:
  global _SHM_CACHE, _SHM_MTIME
  try:
    path.unlink(missing_ok=True)
  except OSError:
    pass
  if path == STRICT_ZONE_SHM_PATH:
    _SHM_CACHE = None
    _SHM_MTIME = None


def read_strict_zone_state(max_age_s: float = STRICT_ZONE_SHM_FRESH_S,
                           path: Path = STRICT_ZONE_SHM_PATH,
                           force: bool = False) -> dict[str, Any] | None:
  """Read active strict speed zone state from /dev/shm (fast mtime-cached)."""
  global _SHM_CACHE, _SHM_MTIME, _SHM_LAST_CHECK
  now = time.monotonic()
  use_cache = (path == STRICT_ZONE_SHM_PATH)
  if use_cache and not force and (now - _SHM_LAST_CHECK) < _SHM_CHECK_INTERVAL_S:
    data = _SHM_CACHE
  else:
    if use_cache:
      _SHM_LAST_CHECK = now
    try:
      st = path.stat()
    except OSError:
      if use_cache:
        _SHM_CACHE = None
        _SHM_MTIME = None
      return None
    if not use_cache or force or _SHM_MTIME != st.st_mtime:
      try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        data = parsed if isinstance(parsed, dict) else None
      except Exception:
        data = None
      if use_cache:
        _SHM_CACHE = data
        _SHM_MTIME = st.st_mtime
    else:
      data = _SHM_CACHE

  if not data or not data.get("active"):
    return None
  updated = float(data.get("updated_mono", 0.0))
  if updated <= 0.0 or (now - updated) > max_age_s:
    return None
  return data


def write_strict_zone_snooze(zone_name: str, duration_s: float = STRICT_ZONE_SNOOZE_DURATION_S,
                             path: Path = STRICT_ZONE_SNOOZE_SHM_PATH) -> dict[str, Any]:
  global _SNOOZE_CACHE, _SNOOZE_MTIME, _SNOOZE_LAST_CHECK
  now = time.monotonic()
  payload = {
    "name": str(zone_name).strip()[:48],
    "created_mono": now,
    "expires_mono": now + max(10.0, float(duration_s)),
  }
  try:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)
    if path == STRICT_ZONE_SNOOZE_SHM_PATH:
      _SNOOZE_CACHE = payload
      _SNOOZE_MTIME = path.stat().st_mtime
      _SNOOZE_LAST_CHECK = now
  except OSError:
    pass
  return payload


def clear_strict_zone_snooze(path: Path = STRICT_ZONE_SNOOZE_SHM_PATH) -> None:
  global _SNOOZE_CACHE, _SNOOZE_MTIME
  try:
    path.unlink(missing_ok=True)
  except OSError:
    pass
  if path == STRICT_ZONE_SNOOZE_SHM_PATH:
    _SNOOZE_CACHE = None
    _SNOOZE_MTIME = None


def read_strict_zone_snooze(path: Path = STRICT_ZONE_SNOOZE_SHM_PATH, force: bool = False) -> dict[str, Any] | None:
  global _SNOOZE_CACHE, _SNOOZE_MTIME, _SNOOZE_LAST_CHECK
  now = time.monotonic()
  use_cache = (path == STRICT_ZONE_SNOOZE_SHM_PATH)
  if use_cache and not force and (now - _SNOOZE_LAST_CHECK) < _SHM_CHECK_INTERVAL_S:
    data = _SNOOZE_CACHE
  else:
    if use_cache:
      _SNOOZE_LAST_CHECK = now
    try:
      st = path.stat()
    except OSError:
      if use_cache:
        _SNOOZE_CACHE = None
        _SNOOZE_MTIME = None
      return None
    if not use_cache or force or _SNOOZE_MTIME != st.st_mtime:
      try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        data = parsed if isinstance(parsed, dict) else None
      except Exception:
        data = None
      if use_cache:
        _SNOOZE_CACHE = data
        _SNOOZE_MTIME = st.st_mtime
    else:
      data = _SNOOZE_CACHE
  if not data:
    return None
  if float(data.get("expires_mono", 0.0)) <= now:
    clear_strict_zone_snooze(path)
    return None
  return data


def match_strict_speed_zone(lat: float, lon: float, speed_limit_ms: float,
                            zones: list[StrictSpeedZone],
                            active_zone_name: str | None = None) -> tuple[StrictSpeedZone | None, float]:
  """Return (strictest matching zone, effective_cap_mph) or (None, 0.0)."""
  if not zones or (abs(lat) < 1e-4 and abs(lon) < 1e-4):
    return None, 0.0

  limit_mph = speed_limit_ms * CV.MS_TO_MPH if speed_limit_ms > 0.0 else 0.0
  best_zone: StrictSpeedZone | None = None
  best_cap_mph = float("inf")

  for z in zones:
    if not z.enabled:
      continue
    eff_radius = z.radius_m + (STRICT_ZONE_EXIT_HYSTERESIS_M if z.name == active_zone_name else 0.0)
    if _haversine_m(lat, lon, z.lat, z.lon) > eff_radius:
      continue
    if z.trigger_limit_mph > 0.0:
      if limit_mph <= 0.0 or limit_mph > (z.trigger_limit_mph + 0.5):
        continue
    cap_mph = z.effective_cap_mph(limit_mph)
    if cap_mph > 0.0 and cap_mph < best_cap_mph:
      best_zone = z
      best_cap_mph = cap_mph

  if best_zone is None:
    return None, 0.0
  return best_zone, best_cap_mph


class StrictSpeedZoneController:
  """Temporary geofenced cruise speed cap with smooth decel and release back to original cruise."""

  def __init__(self, dt: float = 0.05,
               config_path: Path = STRICT_ZONES_CONFIG_PATH,
               shm_path: Path = STRICT_ZONE_SHM_PATH,
               snooze_path: Path = STRICT_ZONE_SNOOZE_SHM_PATH):
    self.dt = dt
    self.config_path = config_path
    self.shm_path = shm_path
    self.snooze_path = snooze_path
    self.zone_active = False
    self.limiting = False
    self.snoozed = False
    self.active_zone: StrictSpeedZone | None = None
    self.active_cap_mph = 0.0
    self.v_target = 0.0
    self.a_target = 0.0
    self._last_v_target: float | None = None
    self._dropout_s = 0.0
    self._via_lookahead = False
    self._last_shm_sig: tuple[bool, bool, bool, str, float] | None = None
    self._last_shm_t = 0.0

  def reset(self) -> None:
    self.zone_active = False
    self.limiting = False
    self.snoozed = False
    self.active_zone = None
    self.active_cap_mph = 0.0
    self.v_target = 0.0
    self.a_target = 0.0
    self._last_v_target = None
    self._dropout_s = 0.0
    self._via_lookahead = False
    self._publish_shm(force_clear=True)

  def _publish_shm(self, force_clear: bool = False) -> None:
    now = time.monotonic()
    if force_clear or not self.zone_active or self.active_zone is None:
      if self._last_shm_sig is not None or force_clear:
        clear_strict_zone_state(self.shm_path)
        self._last_shm_sig = None
        self._last_shm_t = now
      return

    sig = (self.zone_active, self.limiting, self.snoozed, self.active_zone.name, round(self.active_cap_mph, 1))
    if sig != self._last_shm_sig or (now - self._last_shm_t) >= STRICT_ZONE_SHM_REFRESH_S:
      write_strict_zone_state({
        "active": True,
        "limiting": bool(self.limiting),
        "snoozed": bool(self.snoozed),
        "name": self.active_zone.name,
        "max_cruise_mph": round(self.active_cap_mph, 1),
        "max_cruise_ms": float(self.active_cap_mph * CV.MPH_TO_MS),
        "trigger_limit_mph": round(self.active_zone.trigger_limit_mph, 1),
        "updated_mono": now,
      }, path=self.shm_path)
      self._last_shm_sig = sig
      self._last_shm_t = now

  def update(self, enabled: bool, long_enabled: bool, long_override: bool,
             v_ego: float, v_current_target: float,
             lat: float, lon: float, speed_limit_ms: float,
             zones: list[StrictSpeedZone] | None = None,
             bearing_deg: float | None = None,
             ahead_speed_limit_ms: float = 0.0,
             ahead_dist_m: float = 0.0) -> tuple[bool, float, float]:
    """Update zone detection & speed cap. Returns (limiting, v_target, a_target)."""
    if not enabled:
      if self.zone_active or self.limiting or self._last_shm_sig is not None:
        self.reset()
      return False, v_current_target, 0.0

    zone_list = zones if zones is not None else load_strict_speed_zones(self.config_path)
    prev_name = self.active_zone.name if self.active_zone is not None else None
    matched_zone, matched_cap_mph = match_strict_speed_zone(lat, lon, speed_limit_ms, zone_list, active_zone_name=prev_name)
    matched_via_lookahead = False

    # Also check upcoming speed-limit transition projected forward along current heading so
    # strict zones begin decelerating smoothly ahead of the sign instead of after crossing it.
    if (bearing_deg is not None and not (abs(lat) < 1e-4 and abs(lon) < 1e-4)
        and ahead_speed_limit_ms > 0.0 and 0.0 <= ahead_dist_m <= STRICT_ZONE_MAX_LOOKAHEAD_M):
      proj_lat, proj_lon = _project_lat_lon(lat, lon, bearing_deg, ahead_dist_m + STRICT_ZONE_LOOKAHEAD_PROJ_PAD_M)
      ahd_zone, ahd_cap_mph = match_strict_speed_zone(
        proj_lat, proj_lon, ahead_speed_limit_ms, zone_list, active_zone_name=prev_name
      )
      if ahd_zone is not None and ahd_cap_mph > 0.0:
        if long_enabled:
          eff_target = min(v_current_target, matched_cap_mph * CV.MPH_TO_MS) if matched_zone is not None and matched_cap_mph > 0.0 else v_current_target
          v_ref = max(v_ego, min(eff_target, v_ego + 7.0))
        else:
          v_ref = v_ego
        trig_dist = _lookahead_trigger_dist_m(v_ref, ahd_cap_mph)
        if ahd_zone.name == prev_name:
          trig_dist += STRICT_ZONE_LOOKAHEAD_HYSTERESIS_M
        if ahead_dist_m <= trig_dist:
          if matched_zone is None or ahd_cap_mph < matched_cap_mph:
            matched_zone, matched_cap_mph = ahd_zone, ahd_cap_mph
            matched_via_lookahead = True

    if matched_zone is not None:
      self.zone_active = True
      self.active_zone = matched_zone
      self.active_cap_mph = matched_cap_mph
      self._dropout_s = 0.0
      self._via_lookahead = matched_via_lookahead
    elif self.zone_active and self.active_zone is not None:
      # Hold across brief speed-limit dropouts (limit==0) while inside radius, or a brief
      # lookahead-to-entry gap if mapd clears speedLimitAhead right before flipping speedLimit.
      in_radius = (
        not (abs(lat) < 1e-4 and abs(lon) < 1e-4)
        and _haversine_m(lat, lon, self.active_zone.lat, self.active_zone.lon) <= (self.active_zone.radius_m + STRICT_ZONE_EXIT_HYSTERESIS_M)
      )
      hold_in_radius = in_radius and speed_limit_ms <= 0.0 and self._dropout_s < STRICT_ZONE_LIMIT_DROPOUT_HOLD_S
      hold_lookahead_handoff = self._via_lookahead and ahead_speed_limit_ms <= 0.0 and self._dropout_s < STRICT_ZONE_LOOKAHEAD_HANDOFF_HOLD_S
      if hold_in_radius or hold_lookahead_handoff:
        self._dropout_s += self.dt
      else:
        self.zone_active = False
        self.active_zone = None
        self.active_cap_mph = 0.0
        self._dropout_s = 0.0
        self._via_lookahead = False

    # Check 1-tap driver snooze for the currently matched zone (auto-clears after leaving the zone)
    snooze = read_strict_zone_snooze(path=self.snooze_path)
    if snooze is not None:
      sn_name = str(snooze.get("name", ""))
      if self.zone_active and self.active_zone is not None and (not sn_name or sn_name == self.active_zone.name):
        self.snoozed = True
      else:
        self.snoozed = False
        if sn_name and (time.monotonic() - float(snooze.get("created_mono", 0.0))) >= 2.0:
          clear_strict_zone_snooze(self.snooze_path)
    else:
      self.snoozed = False

    # If longitudinal control is not active or driver is overriding with gas, keep zone_active (red border)
    # but do not fight the driver or cap v_target.
    if not long_enabled or long_override:
      self.limiting = False
      self.v_target = v_current_target
      self.a_target = 0.0
      self._last_v_target = None
      self._publish_shm()
      return False, v_current_target, 0.0

    if self.zone_active and not self.snoozed and self.active_cap_mph > 0.0:
      v_cap = self.active_cap_mph * CV.MPH_TO_MS
      if v_cap < v_current_target - 0.05:
        prev = self._last_v_target if self._last_v_target is not None else min(v_ego, v_current_target)
        smooth_v = max(v_cap, prev - STRICT_ZONE_DECEL_MPS2 * self.dt)
        smooth_v = min(smooth_v, prev + STRICT_ZONE_RELEASE_ACCEL_MPS2 * self.dt, v_current_target)
        self._last_v_target = smooth_v
        self.limiting = True
        self.v_target = smooth_v
        self.a_target = -STRICT_ZONE_DECEL_MPS2 if smooth_v < v_ego - 0.3 else 0.0
        self._publish_shm()
        return True, self.v_target, self.a_target
      # User cruise is already <= zone cap
      self.limiting = False
      self.v_target = v_current_target
      self.a_target = 0.0
      self._last_v_target = None
      self._publish_shm()
      return False, v_current_target, 0.0

    # Zone exited: smoothly ramp back up from capped speed to original cruise speed
    if self._last_v_target is not None and self._last_v_target < v_current_target - 0.2:
      smooth_v = min(v_current_target, self._last_v_target + STRICT_ZONE_RELEASE_ACCEL_MPS2 * self.dt)
      if smooth_v >= v_current_target - 0.05:
        self._last_v_target = None
        self.limiting = False
        self.v_target = v_current_target
        self.a_target = 0.0
        self._publish_shm()
        return False, v_current_target, 0.0
      self._last_v_target = smooth_v
      self.limiting = True
      self.v_target = smooth_v
      self.a_target = 0.0
      self._publish_shm()
      return True, self.v_target, self.a_target

    self._last_v_target = None
    self.limiting = False
    self.v_target = v_current_target
    self.a_target = 0.0
    self._publish_shm()
    return False, v_current_target, 0.0
