"""Persistent Alpha Longitudinal odometer stored in /data/params/subpilot_stats.json.

Integrates distance in RAM during onroad driving and flushes atomically via a
background writer thread (plus synchronous flush on shutdown) so real-time
100 Hz control loops never block on flash I/O.
"""
from __future__ import annotations

import atexit
import json
import math
import os
from pathlib import Path
import threading
import time

from openpilot.common.swaglog import cloudlog

METERS_PER_MILE = 1609.344
ALPHA_LONG_METERS_KEY = "alpha_long_meters"

_FLUSH_MIN_DISTANCE_M = 8046.72   # flush every 5.0 mi while continuously engaged (~12 writes/hr highway)
_FLUSH_PERIOD_S = 300.0           # or every 5 min with >= 1.0 mi accumulated
_FLUSH_DISENGAGE_MIN_M = 1609.344 # flush on disengage only if >= 1.0 mi accumulated (shutdown always flushes)
_MAX_DT_S = 0.5                   # clamp dt across stalls / startup gaps
_READ_CACHE_INTERVAL_S = 1.0

_READ_CACHE_METERS: float = 0.0
_READ_CACHE_MTIME: float | None = None
_READ_CACHE_PATH: Path | None = None
_READ_CACHE_CHECK_T: float = 0.0


def subpilot_stats_path(params=None) -> Path:
  if params is not None:
    try:
      return Path(params.get_param_path()).parent / "subpilot_stats.json"
    except Exception:
      pass
  default_dir = Path("/data/params")
  if default_dir.is_dir():
    return default_dir / "subpilot_stats.json"
  return Path.home() / ".comma" / "params" / "subpilot_stats.json"


def _read_stats_file(path: Path) -> dict:
  try:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
      return data
  except FileNotFoundError:
    return {}
  except Exception as e:
    cloudlog.warning(f"alpha_long_odometer: failed reading {path}: {e}")
  return {}


def _write_stats_file(path: Path, data: dict) -> bool:
  try:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
      json.dump(data, f, indent=2, sort_keys=True)
      f.flush()
      os.fsync(f.fileno())
    os.replace(tmp, path)
    return True
  except Exception as e:
    cloudlog.warning(f"alpha_long_odometer: failed writing {path}: {e}")
    return False


def read_alpha_long_meters(params=None, path: Path | None = None, force: bool = False) -> float:
  global _READ_CACHE_METERS, _READ_CACHE_MTIME, _READ_CACHE_PATH, _READ_CACHE_CHECK_T
  target = path if path is not None else subpilot_stats_path(params)
  now = time.monotonic()
  if (not force and _READ_CACHE_PATH == target
      and (now - _READ_CACHE_CHECK_T) < _READ_CACHE_INTERVAL_S):
    return _READ_CACHE_METERS

  _READ_CACHE_PATH = target
  _READ_CACHE_CHECK_T = now
  try:
    st = target.stat()
  except FileNotFoundError:
    _READ_CACHE_MTIME = None
    _READ_CACHE_METERS = 0.0
    return 0.0
  except OSError:
    return _READ_CACHE_METERS

  if force or _READ_CACHE_MTIME != st.st_mtime:
    data = _read_stats_file(target)
    try:
      val = float(data.get(ALPHA_LONG_METERS_KEY, 0.0))
      if math.isfinite(val) and val >= 0.0:
        _READ_CACHE_METERS = val
        _READ_CACHE_MTIME = st.st_mtime
    except (TypeError, ValueError):
      pass
  return _READ_CACHE_METERS


def read_alpha_long_miles(params=None, path: Path | None = None, force: bool = False) -> float:
  return read_alpha_long_meters(params=params, path=path, force=force) / METERS_PER_MILE


def format_alpha_long_miles(miles: float) -> str:
  safe_mi = max(0.0, float(miles)) if math.isfinite(miles) else 0.0
  if safe_mi >= 1000.0:
    return f"{safe_mi:,.0f} mi"
  return f"{safe_mi:.1f} mi"


class AlphaLongOdometer:
  """Non-blocking Alpha Long distance integrator for 100 Hz control loops."""

  def __init__(self, params=None, path: Path | None = None, start_worker: bool = True):
    self._path = path if path is not None else subpilot_stats_path(params)
    self._lock = threading.Lock()
    self._io_lock = threading.Lock()
    self._flush_event = threading.Event()
    self._stop_event = threading.Event()

    self._pending_m: float = 0.0
    self._last_t: float | None = None
    self._last_flush_t: float = 0.0
    self._was_active: bool = False

    self._worker: threading.Thread | None = None
    if start_worker:
      self._worker = threading.Thread(target=self._writer_loop, name="alpha_long_odometer", daemon=True)
      self._worker.start()
      atexit.register(self.flush)

  def update(self, now_mono: float, v_ego_ms: float, alpha_long_active: bool) -> None:
    if self._last_t is None:
      self._last_t = now_mono
      self._last_flush_t = now_mono
      self._was_active = bool(alpha_long_active)
      return

    dt = now_mono - self._last_t
    self._last_t = now_mono
    if dt < 0.0 or dt > _MAX_DT_S:
      dt = 0.0

    added = 0.0
    if alpha_long_active and math.isfinite(v_ego_ms) and v_ego_ms > 0.1 and dt > 0.0:
      added = float(v_ego_ms) * dt

    should_flush = False
    with self._lock:
      if added > 0.0:
        self._pending_m += added
      pending = self._pending_m
      if pending >= _FLUSH_MIN_DISTANCE_M:
        should_flush = True
      elif pending >= _FLUSH_DISENGAGE_MIN_M and (
        (self._was_active and not alpha_long_active)
        or (now_mono - self._last_flush_t) >= _FLUSH_PERIOD_S
      ):
        should_flush = True

    self._was_active = bool(alpha_long_active)
    if should_flush:
      self._last_flush_t = now_mono
      self._flush_event.set()

  def _commit_pending(self) -> float:
    with self._io_lock:
      with self._lock:
        delta = self._pending_m
        if delta <= 0.0:
          return read_alpha_long_meters(path=self._path)
        self._pending_m = 0.0

      data = _read_stats_file(self._path)
      try:
        prev = float(data.get(ALPHA_LONG_METERS_KEY, 0.0))
        if not math.isfinite(prev) or prev < 0.0:
          prev = 0.0
      except (TypeError, ValueError):
        prev = 0.0

      new_total = prev + delta
      data[ALPHA_LONG_METERS_KEY] = round(new_total, 2)
      if not _write_stats_file(self._path, data):
        with self._lock:
          self._pending_m += delta
        return prev
      return new_total

  def _writer_loop(self) -> None:
    while not self._stop_event.is_set():
      if self._flush_event.wait(timeout=5.0):
        self._flush_event.clear()
        self._commit_pending()

  def flush(self) -> float:
    return self._commit_pending()

  def close(self) -> float:
    self._stop_event.set()
    self._flush_event.set()
    return self._commit_pending()
