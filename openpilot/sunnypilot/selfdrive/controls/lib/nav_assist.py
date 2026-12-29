"""Phone navigation assist helpers (Google Maps via subpilot AA -> telemetryd).

Provides two conservative, toggle-gated driving assists from live phone turn-by-turn state:
  1. Gentle kinematic pre-turn slowdown for Alpha Longitudinal (strictly slowdown-only,
     comfort decel capped at -1.15 m/s^2, never stops in traffic, auto-expires if stale).
  2. Highway fork / off-ramp lateral bias (keepLeft / keepRight desire pulse only >= 25 mph
     when no blinker or lane change is active).
"""
from __future__ import annotations

import json
import math
import os
import tempfile
import time
from pathlib import Path
from typing import Any

NAV_MANEUVER_STALE_S = 6.0
NAV_SLOWDOWN_MAX_DIST_M = 350.0
NAV_RAMP_SLOWDOWN_MAX_DIST_M = 550.0
NAV_FORK_MIN_SPEED_MS = 11.18  # 25 mph
NAV_FORK_MIN_DIST_M = 10.0
NAV_FORK_MAX_DIST_M = 200.0
NAV_FORK_HIGHWAY_MAX_DIST_M = 500.0  # ~0.31 mi so 0.3 mi & 0.2 mi highway exits bias early
NAV_RELEASE_HOLD_S = 2.0  # hold previous speed cap briefly on transient Maps step dropouts

# Maneuver -> (apex_speed_ms, comfort_decel_ms2, apex_buffer_m)
MANEUVER_SLOWDOWN_PROFILES: dict[str, tuple[float, float, float]] = {
  "turn_left": (7.5, 1.05, 18.0),    # ~17 mph
  "turn_right": (7.5, 1.05, 18.0),   # ~17 mph
  "uturn": (6.5, 1.10, 18.0),        # ~14.5 mph
  "roundabout": (8.5, 1.00, 18.0),   # ~19 mph
  "ramp_left": (13.5, 0.95, 25.0),   # ~30 mph
  "ramp_right": (13.5, 0.95, 25.0),  # ~30 mph
  "arrive": (9.0, 0.90, 15.0),       # ~20 mph
}

FORK_LEFT_MANEUVERS = frozenset({"keep_left", "ramp_left"})
FORK_RIGHT_MANEUVERS = frozenset({"keep_right", "ramp_right"})

VALID_MANEUVERS = frozenset({
  "none", "straight", "turn_left", "turn_right", "keep_left", "keep_right",
  "ramp_left", "ramp_right", "roundabout", "uturn", "arrive",
})

_NAV_CACHE: dict[str, Any] | None = None
_NAV_CACHE_MTIME: float | None = None
_NAV_CACHE_CHECK_MONO: float = 0.0
_NAV_CACHE_CHECK_INTERVAL_S = 0.1


def nav_maneuver_shm_path() -> Path:
  shm_dir = Path("/dev/shm")
  if shm_dir.is_dir():
    return shm_dir / "subpilot_nav_maneuver.json"
  return Path(tempfile.gettempdir()) / "subpilot_nav_maneuver.json"


def write_phone_nav_maneuver(data: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
  """Atomically persist the latest sanitized phone nav maneuver to /dev/shm."""
  global _NAV_CACHE, _NAV_CACHE_MTIME, _NAV_CACHE_CHECK_MONO
  target = path or nav_maneuver_shm_path()
  maneuver = str(data.get("maneuver", "none")).strip().lower()
  if maneuver not in VALID_MANEUVERS:
    maneuver = "none"
  active = bool(data.get("active", False)) and maneuver != "none"
  try:
    dist_m = max(0.0, float(data.get("dist_m", 0.0)))
  except (TypeError, ValueError):
    dist_m = 0.0
  road = str(data.get("road", "")).strip()[:48]
  text = str(data.get("text", "")).strip()[:80]
  payload = {
    "active": active,
    "maneuver": maneuver,
    "dist_m": round(dist_m, 1),
    "road": road,
    "text": text,
    "mono": time.monotonic(),
    "wall": time.time(),
  }
  try:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, target)
    if path is None:
      _NAV_CACHE = payload
      _NAV_CACHE_MTIME = target.stat().st_mtime
      _NAV_CACHE_CHECK_MONO = time.monotonic()
  except OSError:
    pass
  return payload


def read_phone_nav_maneuver(now_wall: float | None = None, path: Path | None = None, force: bool = False) -> dict[str, Any] | None:
  """Read active, non-stale phone nav maneuver from /dev/shm."""
  global _NAV_CACHE, _NAV_CACHE_MTIME, _NAV_CACHE_CHECK_MONO
  target = path or nav_maneuver_shm_path()
  use_cache = path is None
  now_mono = time.monotonic()

  if use_cache and not force and (now_mono - _NAV_CACHE_CHECK_MONO) < _NAV_CACHE_CHECK_INTERVAL_S:
    data = _NAV_CACHE
  else:
    data = None
    try:
      st = target.stat()
      if use_cache and not force and _NAV_CACHE_MTIME == st.st_mtime and _NAV_CACHE is not None:
        data = _NAV_CACHE
      else:
        parsed = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(parsed, dict):
          data = parsed
        if use_cache:
          _NAV_CACHE = data
          _NAV_CACHE_MTIME = st.st_mtime
    except (FileNotFoundError, OSError, json.JSONDecodeError):
      if use_cache:
        _NAV_CACHE = None
        _NAV_CACHE_MTIME = None
    if use_cache:
      _NAV_CACHE_CHECK_MONO = now_mono

  if not data or not data.get("active"):
    return None
  wall = now_wall if now_wall is not None else time.time()
  age = wall - float(data.get("wall", 0.0))
  if age < -5.0 or age > NAV_MANEUVER_STALE_S:
    return None
  return data


def nav_fork_max_dist_m(v_ego: float) -> float:
  """Speed-adaptive highway fork activation distance: 200 m <= 35 mph -> 500 m >= 55 mph."""
  v_lo = 15.65  # 35 mph
  v_hi = 24.59  # 55 mph
  if v_ego <= v_lo:
    return NAV_FORK_MAX_DIST_M
  if v_ego >= v_hi:
    return NAV_FORK_HIGHWAY_MAX_DIST_M
  frac = (v_ego - v_lo) / (v_hi - v_lo)
  return NAV_FORK_MAX_DIST_M + frac * (NAV_FORK_HIGHWAY_MAX_DIST_M - NAV_FORK_MAX_DIST_M)


def compute_nav_fork_desire(v_ego: float, maneuver: str, dist_m: float,
                            left_blinker: bool, right_blinker: bool) -> str:
  """Return 'keepLeft', 'keepRight', or 'none' for highway forks / off-ramps."""
  if left_blinker or right_blinker:
    return "none"
  if v_ego < NAV_FORK_MIN_SPEED_MS:
    return "none"
  max_dist = nav_fork_max_dist_m(v_ego)
  if not (NAV_FORK_MIN_DIST_M <= dist_m <= max_dist):
    return "none"
  if maneuver in FORK_LEFT_MANEUVERS:
    return "keepLeft"
  if maneuver in FORK_RIGHT_MANEUVERS:
    return "keepRight"
  return "none"


def compute_nav_slowdown_cap(maneuver: str, dist_m: float) -> tuple[float | None, float]:
  """Compute kinematic pre-turn speed cap (m/s) and comfort decel (m/s^2) for a maneuver."""
  profile = MANEUVER_SLOWDOWN_PROFILES.get(maneuver)
  if profile is None:
    return None, 0.0
  max_dist = NAV_RAMP_SLOWDOWN_MAX_DIST_M if maneuver in ("ramp_left", "ramp_right") else NAV_SLOWDOWN_MAX_DIST_M
  if dist_m <= 0.0 or dist_m > max_dist:
    return None, 0.0
  if maneuver == "arrive" and dist_m > 120.0:
    return None, 0.0
  v_apex, a_comfort, buffer_m = profile
  d_eff = max(0.0, dist_m - buffer_m)
  v_cap = math.sqrt(v_apex * v_apex + 2.0 * a_comfort * d_eff)
  return v_cap, -a_comfort


class PhoneNavSpeedController:
  """Smooth, rate-limited pre-turn speed cap controller for Alpha Longitudinal."""

  def __init__(self, dt: float = 0.05):
    self.dt = dt
    self.active = False
    self.v_target = 0.0
    self.a_target = 0.0
    self._last_v_target: float | None = None
    self._release_hold_s: float = 0.0

  def reset(self) -> None:
    self.active = False
    self.v_target = 0.0
    self.a_target = 0.0
    self._last_v_target = None
    self._release_hold_s = 0.0

  def update(self, enabled: bool, long_enabled: bool, long_override: bool,
             v_ego: float, v_current_target: float,
             nav_data: dict[str, Any] | None) -> tuple[bool, float, float]:
    if not enabled or not long_enabled or long_override:
      self.reset()
      return False, v_current_target, 0.0

    v_cap: float | None = None
    a_comfort = 0.0
    if nav_data is not None:
      maneuver = str(nav_data.get("maneuver", "none"))
      dist_m = float(nav_data.get("dist_m", 0.0))
      v_cap, a_comfort = compute_nav_slowdown_cap(maneuver, dist_m)

    if v_cap is None or v_cap >= v_current_target:
      # Hold briefly then ramp smoothly back up when Maps drops/transitions between steps mid-exit
      if self._last_v_target is not None and self._last_v_target < v_current_target - 0.3:
        self._release_hold_s += self.dt
        if self._release_hold_s <= NAV_RELEASE_HOLD_S:
          smooth_v = self._last_v_target
        else:
          smooth_v = min(v_current_target, self._last_v_target + 1.50 * self.dt)
        if smooth_v >= v_current_target - 0.05:
          self.reset()
          return False, v_current_target, 0.0
        self._last_v_target = smooth_v
        self.active = True
        self.v_target = smooth_v
        self.a_target = 0.0
        return True, self.v_target, self.a_target
      self.reset()
      return False, v_current_target, 0.0

    self._release_hold_s = 0.0
    # Seed from min(v_ego, v_current_target) so re-triggering while already slowed never spikes back to cruise
    prev = self._last_v_target if self._last_v_target is not None else min(v_ego, v_current_target)
    max_step_down = 1.15 * self.dt
    max_step_up = 1.50 * self.dt
    smooth_v = max(v_cap, prev - max_step_down)
    smooth_v = min(smooth_v, prev + max_step_up, v_current_target)

    self._last_v_target = smooth_v
    self.active = True
    self.v_target = smooth_v
    self.a_target = a_comfort if smooth_v < v_ego - 0.3 else 0.0
    return True, self.v_target, self.a_target
