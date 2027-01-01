"""Shared driver event-marking helpers for steering-wheel combo, onroad double-tap, and AA triggers."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import threading
import time
from typing import Any

from opendbc.car.structs import car
from openpilot.common.constants import CV
from openpilot.common.swaglog import cloudlog

ButtonType = car.CarState.ButtonEvent.Type

EVENT_MARKS_PATH = Path("/data/event_marks.jsonl") if os.name != "nt" else Path.home() / ".comma" / "event_marks.jsonl"
EVENT_MARK_SHM_PATH = Path("/dev/shm/subpilot_event_mark.json") if os.name != "nt" else Path.home() / ".comma" / "subpilot_event_mark.json"

DEFAULT_MARK_BACKDATE_S = 1.5
WHEEL_MARK_BACKDATE_S = 2.0
SCREEN_MARK_BACKDATE_S = 1.5

# Use tuples (not sets): capnp _DynamicEnum compares == to int enum constants but hashes differently
_UP_BUTTONS = (ButtonType.accelCruise, ButtonType.resumeCruise)
_DOWN_BUTTONS = (ButtonType.decelCruise, ButtonType.setCruise)
_COMBO_SEQUENCE = ("up", "down", "up", "down")

# Center zone of onroad content_rect for double-tap (well clear of left sidebar, speed limit, ALPHA/ACC pill, right bookmark swipe)
CENTER_TAP_X_MIN_FRAC = 0.25
CENTER_TAP_X_MAX_FRAC = 0.75
CENTER_TAP_Y_MIN_FRAC = 0.20
CENTER_TAP_Y_MAX_FRAC = 0.80


class CruiseComboDetector:
  """Detects rapid 'cruise up, cruise down, cruise up, cruise down' button presses."""

  def __init__(
    self,
    max_step_gap_s: float = 1.2,
    max_total_s: float = 3.0,
    cooldown_s: float = 3.0,
  ) -> None:
    self.max_step_gap_s = max_step_gap_s
    self.max_total_s = max_total_s
    self.cooldown_s = cooldown_s
    self._idx: int = 0
    self._start_t: float = 0.0
    self._last_t: float = 0.0
    self._last_trigger_t: float = float("-inf")

  def reset(self) -> None:
    self._idx = 0
    self._start_t = 0.0
    self._last_t = 0.0

  def _step(self, kind: str | None, now_mono: float) -> bool:
    if (now_mono - self._last_trigger_t) < self.cooldown_s:
      self.reset()
      return False

    if kind is None:
      self.reset()
      return False

    if self._idx > 0 and ((now_mono - self._last_t) > self.max_step_gap_s or (now_mono - self._start_t) > self.max_total_s):
      self.reset()

    if kind == _COMBO_SEQUENCE[self._idx]:
      if self._idx == 0:
        self._start_t = now_mono
      self._last_t = now_mono
      self._idx += 1
      if self._idx == len(_COMBO_SEQUENCE):
        self.reset()
        self._last_trigger_t = now_mono
        return True
      return False

    # Allow an unexpected 'up' (e.g. up, up, down, up, down) to start a fresh sequence
    if kind == _COMBO_SEQUENCE[0]:
      self._idx = 1
      self._start_t = now_mono
      self._last_t = now_mono
    else:
      self.reset()
    return False

  def update(self, button_events, now_mono: float) -> bool:
    """Process CarState.buttonEvents at 100 Hz; returns True on combo completion."""
    if not button_events:
      if self._idx > 0 and ((now_mono - self._last_t) > self.max_step_gap_s or (now_mono - self._start_t) > self.max_total_s):
        self.reset()
      return False

    triggered = False
    for be in button_events:
      if not getattr(be, "pressed", False):
        continue
      btype = getattr(be, "type", None)
      if btype in _UP_BUTTONS:
        kind = "up"
      elif btype in _DOWN_BUTTONS:
        kind = "down"
      else:
        kind = None
      if self._step(kind, now_mono):
        triggered = True
    return triggered


def is_in_center_tap_zone(
  x: float,
  y: float,
  rect_x: float,
  rect_y: float,
  rect_w: float,
  rect_h: float,
) -> bool:
  if rect_w <= 0.0 or rect_h <= 0.0:
    return False
  return (
    (rect_x + rect_w * CENTER_TAP_X_MIN_FRAC) <= x <= (rect_x + rect_w * CENTER_TAP_X_MAX_FRAC)
    and (rect_y + rect_h * CENTER_TAP_Y_MIN_FRAC) <= y <= (rect_y + rect_h * CENTER_TAP_Y_MAX_FRAC)
  )


class CenterDoubleTapDetector:
  """Detects double-taps in the center of the onroad view while deferring single-tap fallback."""

  def __init__(
    self,
    double_tap_window_s: float = 0.40,
    max_dist_px: float = 80.0,
    cooldown_s: float = 1.5,
  ) -> None:
    self.double_tap_window_s = double_tap_window_s
    self.max_dist_px = max_dist_px
    self.cooldown_s = cooldown_s
    self._pending_t: float | None = None
    self._pending_pos: tuple[float, float] | None = None
    self._last_trigger_t: float = float("-inf")

  def cancel_pending(self) -> None:
    self._pending_t = None
    self._pending_pos = None

  def on_tap(
    self,
    x: float,
    y: float,
    rect_x: float,
    rect_y: float,
    rect_w: float,
    rect_h: float,
    now_t: float,
    onroad: bool,
  ) -> str:
    """Handle a touch release.

    Returns:
      - 'double_tap': double-tap in center zone triggered (do not run single-tap callback)
      - 'pending': first tap in center zone buffered (wait for window or second tap)
      - 'single_tap': outside center zone or offroad (run single-tap callback immediately)
    """
    if not onroad or not is_in_center_tap_zone(x, y, rect_x, rect_y, rect_w, rect_h):
      self.cancel_pending()
      return "single_tap"

    if self._pending_t is not None and self._pending_pos is not None:
      dt = now_t - self._pending_t
      dist = math.hypot(x - self._pending_pos[0], y - self._pending_pos[1])
      if 0.0 <= dt <= self.double_tap_window_s and dist <= self.max_dist_px:
        self.cancel_pending()
        if (now_t - self._last_trigger_t) >= self.cooldown_s:
          self._last_trigger_t = now_t
          return "double_tap"
        return "consumed"

    self._pending_t = now_t
    self._pending_pos = (x, y)
    return "pending"

  def poll_expired_single_tap(self, now_t: float, active: bool = True) -> bool:
    """Return True once a buffered center tap exceeds the double-tap window."""
    if not active:
      self.cancel_pending()
      return False
    if self._pending_t is not None and (now_t - self._pending_t) > self.double_tap_window_s:
      self.cancel_pending()
      return True
    return False


def _snapshot_from_sm(sm, cs=None) -> dict[str, Any]:
  """Build a lightweight mark snapshot from a cereal SubMaster (selfdrived or ui_state)."""
  if sm is None and cs is None:
    return {}

  def _get(service: str):
    if sm is None:
      return None
    try:
      if sm.seen.get(service, False):
        return sm[service]
    except Exception:
      pass
    return None

  cs_msg = cs if cs is not None else _get("carState")
  cc = _get("carControl")
  ctrl = _get("controlsState")
  lp_sp = _get("longitudinalPlanSP")
  lmd = _get("liveMapDataSP")
  md_sp = _get("modelDataV2SP")
  gps = _get("gpsLocationExternal") or _get("gpsLocation")

  v_mph = round(float(cs_msg.vEgo) * CV.MS_TO_MPH, 1) if cs_msg is not None else 0.0
  v_cruise = (
    round(float(cs_msg.vCruiseCluster) * CV.KPH_TO_MPH, 0)
    if (cs_msg is not None and 0 < float(cs_msg.vCruiseCluster) < 250)
    else 0.0
  )
  v_target = (
    round(float(lp_sp.vTarget) * CV.MS_TO_MPH, 1)
    if (lp_sp is not None and float(lp_sp.vTarget) < 90.0)
    else v_cruise
  )
  road = str(lmd.roadName).strip() if lmd is not None else ""
  lat, lon = 0.0, 0.0
  if gps is not None and (getattr(gps, "hasFix", False) or abs(float(gps.latitude)) > 1e-4):
    lat = round(float(gps.latitude), 6)
    lon = round(float(gps.longitude), 6)

  sl_mph = 0
  sl_src = "none"
  if lp_sp is not None and lp_sp.speedLimit.resolver.speedLimitValid and lp_sp.speedLimit.resolver.speedLimit > 0:
    sl_mph = round(float(lp_sp.speedLimit.resolver.speedLimit) * CV.MS_TO_MPH)
    sl_src = str(lp_sp.speedLimit.resolver.source)
  elif lmd is not None and lmd.speedLimitValid and lmd.speedLimit > 0:
    sl_mph = round(float(lmd.speedLimit) * CV.MS_TO_MPH)
    sl_src = "map"

  act_lat = 0.0
  if ctrl is not None:
    try:
      if ctrl.lateralControlState.which() == "torqueState":
        act_lat = round(float(ctrl.lateralControlState.torqueState.actualLateralAccel), 3)
    except Exception:
      pass

  bf_trust = round(float(md_sp.blendfulTrust) * 100.0, 0) if md_sp is not None else 0.0
  long_active = bool(cc.longActive) if cc is not None else False
  limiter = str(lp_sp.longitudinalPlanSource) if (lp_sp is not None and long_active) else "Idle"

  snap: dict[str, Any] = {
    "car": {"v_mph": v_mph},
    "comma": {
      "road": road,
      "v_cruise": v_cruise,
      "v_target": v_target,
      "long_mode": "",
      "limiter": limiter,
      "speed_limit": sl_mph,
      "sl_src": sl_src,
      "op_thr": 1818,
      "op_brk": 0,
      "es_brk": 0,
      "act_lat": act_lat,
      "bf_trust": bf_trust,
      "nav_maneuver": "none",
      "nav_dist_m": 0.0,
    },
  }
  if abs(lat) > 1e-4 or abs(lon) > 1e-4:
    snap["lat"] = lat
    snap["lon"] = lon
  return snap


def build_event_mark_record(
  source: str,
  note: str = "driver_mark",
  backdate_s: float = DEFAULT_MARK_BACKDATE_S,
  params=None,
  snapshot: dict[str, Any] | None = None,
  sm=None,
  cs=None,
  now_wall: float | None = None,
) -> dict[str, Any]:
  """Build a backdated event mark dict matching Subpilot's JSONL log schema."""
  wall = float(time.time() if now_wall is None else now_wall)
  bd = max(0.0, float(backdate_s))
  marked_wall = wall - bd
  marked_utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(marked_wall))

  route = ""
  if params is not None:
    try:
      route = str(params.get("CurrentRoute") or "")
    except Exception:
      route = ""

  snap = dict(snapshot) if isinstance(snapshot, dict) else _snapshot_from_sm(sm, cs=cs)
  car_s = snap.get("car", {}) if isinstance(snap.get("car"), dict) else {}
  com_s = snap.get("comma", {}) if isinstance(snap.get("comma"), dict) else {}
  return {
    "timestamp_utc": marked_utc,
    "wall": round(marked_wall, 2),
    "triggered_wall": round(wall, 2),
    "backdate_s": round(bd, 2),
    "route": route,
    "source": str(source)[:16],
    "note": str(note)[:80],
    "road": com_s.get("road", ""),
    "lat": snap.get("lat", 0.0),
    "lon": snap.get("lon", 0.0),
    "v_mph": car_s.get("v_mph", 0.0),
    "v_cruise": com_s.get("v_cruise", 0.0),
    "v_target": com_s.get("v_target", 0.0),
    "long_mode": com_s.get("long_mode", ""),
    "speed_limiter": com_s.get("limiter", ""),
    "speed_limit": com_s.get("speed_limit", 0),
    "sl_src": com_s.get("sl_src", "none"),
    "op_thr": com_s.get("op_thr", 1818),
    "op_brk": com_s.get("op_brk", 0),
    "es_brk": com_s.get("es_brk", 0),
    "act_lat": com_s.get("act_lat", 0.0),
    "bf_trust": com_s.get("bf_trust", 0.0),
    "nav_maneuver": com_s.get("nav_maneuver", "none"),
    "nav_dist_m": com_s.get("nav_dist_m", 0.0),
  }


def write_event_mark_record(
  rec: dict[str, Any],
  marks_path: Path = EVENT_MARKS_PATH,
  shm_path: Path = EVENT_MARK_SHM_PATH,
) -> None:
  """Append a mark record to JSONL and atomically update the SHM notification for HUD/chime."""
  try:
    marks_path.parent.mkdir(parents=True, exist_ok=True)
    with marks_path.open("a", encoding="utf-8") as fh:
      fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
  except OSError:
    pass

  if shm_path is not None:
    try:
      shm_path.parent.mkdir(parents=True, exist_ok=True)
      payload = {
        "wall": rec.get("triggered_wall", rec.get("wall", time.time())),
        "marked_wall": rec.get("wall", time.time()),
        "backdate_s": rec.get("backdate_s", 0.0),
        "source": rec.get("source", ""),
      }
      tmp = shm_path.parent / f".{shm_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
      tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
      os.replace(tmp, shm_path)
    except OSError:
      pass

  cloudlog.info(
    f"event_marker: EVENT MARKED src={rec['source']!r} backdate={rec['backdate_s']}s "
    f"route={rec['route']!r} road={rec['road']!r} v={rec['v_mph']}mph mode={rec['long_mode']} lim={rec['speed_limiter']}"
  )


def record_marked_event(
  source: str,
  note: str = "driver_mark",
  backdate_s: float = DEFAULT_MARK_BACKDATE_S,
  params=None,
  snapshot: dict[str, Any] | None = None,
  sm=None,
  cs=None,
  marks_path: Path = EVENT_MARKS_PATH,
  shm_path: Path = EVENT_MARK_SHM_PATH,
  now_wall: float | None = None,
) -> dict[str, Any]:
  """Synchronously build and persist a backdated event mark."""
  rec = build_event_mark_record(
    source=source,
    note=note,
    backdate_s=backdate_s,
    params=params,
    snapshot=snapshot,
    sm=sm,
    cs=cs,
    now_wall=now_wall,
  )
  write_event_mark_record(rec, marks_path=marks_path, shm_path=shm_path)
  return rec


def record_marked_event_async(
  source: str,
  note: str = "driver_mark",
  backdate_s: float = DEFAULT_MARK_BACKDATE_S,
  params=None,
  snapshot: dict[str, Any] | None = None,
  sm=None,
  cs=None,
  marks_path: Path = EVENT_MARKS_PATH,
  shm_path: Path = EVENT_MARK_SHM_PATH,
) -> dict[str, Any]:
  """Capture snapshot immediately on caller thread, then persist off-thread (safe for RT loops)."""
  rec = build_event_mark_record(
    source=source,
    note=note,
    backdate_s=backdate_s,
    params=params,
    snapshot=snapshot,
    sm=sm,
    cs=cs,
  )
  threading.Thread(
    target=write_event_mark_record,
    args=(rec, marks_path, shm_path),
    daemon=True,
    name="event_mark_writer",
  ).start()
  return rec


class EventMarkObserver:
  """Low-overhead SHM observer (stat mtime+inode check) for UI toast and audio chime feedback."""

  def __init__(self, shm_path: Path = EVENT_MARK_SHM_PATH, max_age_s: float = 3.0) -> None:
    self.shm_path = shm_path
    self.max_age_s = max_age_s
    self._last_sig: tuple[int, int] | None = self._read_sig()

  def _read_sig(self) -> tuple[int, int] | None:
    try:
      st = self.shm_path.stat()
      return (st.st_mtime_ns, st.st_ino)
    except OSError:
      return None

  def poll(self, now_wall: float | None = None) -> dict[str, Any] | None:
    """Return payload dict once whenever a fresh event mark is written."""
    sig = self._read_sig()
    if sig is None or sig == self._last_sig:
      return None
    self._last_sig = sig
    try:
      data = json.loads(self.shm_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
      return None
    if not isinstance(data, dict):
      return None
    wall = float(time.time() if now_wall is None else now_wall)
    mark_wall = float(data.get("wall", 0.0))
    if abs(wall - mark_wall) > self.max_age_s:
      return None
    return data
