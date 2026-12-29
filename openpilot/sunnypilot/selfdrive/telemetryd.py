#!/usr/bin/env python3
"""Lightweight onroad telemetry WebSocket/HTTP/UDP server for Android Auto companion app.

Streams live 10 Hz JSON frames combining:
  - 2020 Subaru Ascent passive Bus 0 CAN telemetry (Oil/Coolant/CVT temps, Engine/Trans RPM,
    TC slip, Gear, effective CVT ratio, road grade, pedal/brake)
  - Bus 2 EyeSight vs. Bus 0/128 Comma 4 commanded throttle & brake pressure
  - Scarab/model curvature vs. Blendful correction & trust
  - Speed, cruise, speed limit (Map vs. Camera), active speed limiter, lead gap, torque cal,
    and Comma 4 device health

Zero third-party dependencies (stdlib RFC 6455 WebSocket + HTTP + UDP discovery beacon).
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import socket
import struct
import subprocess
import threading
import time
from typing import Any, Callable

from opendbc.car.structs import car
import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from openpilot.common.constants import CV
from openpilot.common.gps import get_gps_location_service
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.livedelay.helpers import get_lat_delay
from openpilot.sunnypilot.selfdrive.controls.lib.nav_assist import (
  compute_nav_fork_desire,
  compute_nav_slowdown_cap,
  read_phone_nav_maneuver,
  write_phone_nav_maneuver,
)
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_detector import (
  MISSING_OSM_LOG_PATH,
  read_camera_speed_limit,
)
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.strict_zones import (
  STRICT_ZONES_CONFIG_PATH,
  _haversine_m,
  load_strict_speed_zones,
  read_strict_zone_state,
  write_strict_zone_snooze,
)
from openpilot.sunnypilot.system.user_defaults import (
  CAMERA_SPEED_LIMIT_DETECTOR_KEY,
  ONROAD_TELEMETRY_HOTSPOT_KEY,
  PHONE_NAV_ASSIST_KEY,
  STRICT_SPEED_ZONES_KEY,
  SUBARU_EYESIGHT_BRAKE_GUARD_KEY,
  SUBARU_LIVE_LONG_SWITCH_KEY,
  get_subpilot_pref,
  set_subpilot_pref,
)

WS_PORT = 8765
UDP_DISCOVERY_PORT = 8766
AP_SUBNET_BROADCAST = "192.168.43.255"
HOTSPOT_CONN_NAME = "Hotspot"
WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

BROADCAST_HZ = 10.0
CAN_POLL_PERIOD_S = 0.02  # 50 Hz drain so 10 Hz CAN frames (0x345/0x34A) are never missed
UDP_BEACON_PERIOD_S = 2.0

# 2020 Subaru Ascent (Global Gen 1) gear map on 0x048 byte[3]
GEAR_MAP = {
  2: "N",
  3: "R",
  4: "P",
  121: "D",
  137: "M1",
  145: "M2",
  153: "M3",
  161: "M4",
  169: "M5",
  177: "M6",
  185: "M7",
  193: "M8",
}

WATCH_CAN_BUS0 = frozenset({0x040, 0x048, 0x049, 0x138, 0x13B, 0x345, 0x34A})
WATCH_CAN_BUS2 = frozenset({0x220, 0x221})
WATCH_CAN_BUS128 = frozenset({0x220, 0x221})

# Tire circumference ~2.38 m (245/50R20 Ascent), final drive 4.444 -> wheel_rpm = v_ego / 2.38 * 60
ASCENT_WHEEL_CIRC_M = 2.38
ASCENT_FINAL_DRIVE = 4.444
G_SENSOR_LONG_OFFSET = 0.13  # m/s^2 calibrated offset from carcontroller.py


def _set_low_priority() -> None:
  try:
    os.nice(15)
  except OSError:
    pass
  try:
    if hasattr(os, "sched_setaffinity"):
      os.sched_setaffinity(0, {0, 1})
  except OSError:
    pass


def decode_subaru_can_frame(src: int, addr: int, dat: bytes, state: dict[str, Any]) -> None:
  """Decode watched Subaru Ascent CAN frames in-place into state dict."""
  if len(dat) < 8:
    return
  if src == 0:
    if addr == 0x040:  # Throttle / Engine RPM
      state["engine_rpm"] = int(dat[2] | ((dat[3] & 0x1F) << 8))
      state["throttle_pedal_pct"] = round(dat[4] * 100.0 / 255.0, 1)
    elif addr == 0x048:  # Transmission
      state["gear"] = GEAR_MAP.get(dat[3], f"D({dat[3]})")
      state["trans_rpm"] = int(dat[5] | ((dat[6] & 0x7F) << 8))
    elif addr == 0x049:  # CVT
      state["cvt_gear_raw"] = int(dat[3])
    elif addr == 0x138:  # Brake_Pressure_L_R
      state["brake_hyd_bar"] = round(0.5 * (dat[6] + dat[7]), 1)
    elif addr == 0x13B:  # G_Sensor
      raw_long = dat[7] - 256 if dat[7] >= 128 else dat[7]
      state["g_long_ms2"] = raw_long * -0.1
    elif addr == 0x345:  # Engine Oil & Coolant Temp (10 Hz, raw - 40 C)
      oil_c = dat[3] - 40.0
      coolant_c = dat[4] - 40.0
      if -35.0 <= oil_c <= 180.0:
        state["oil_temp_c"] = round(oil_c, 1)
        state["oil_temp_f"] = round(oil_c * 9.0 / 5.0 + 32.0, 1)
      if -35.0 <= coolant_c <= 150.0:
        state["coolant_temp_c"] = round(coolant_c, 1)
        state["coolant_temp_f"] = round(coolant_c * 9.0 / 5.0 + 32.0, 1)
    elif addr == 0x34A:  # CVT Fluid Temp (10 Hz, raw - 50 C) + drive lockup flag
      cvt_c = dat[4] - 50.0
      if -35.0 <= cvt_c <= 180.0:
        state["cvt_temp_c"] = round(cvt_c, 1)
        state["cvt_temp_f"] = round(cvt_c * 9.0 / 5.0 + 32.0, 1)
      state["cvt_drive_lock"] = bool(dat[3] & 0x40)
  elif src == 2:
    if addr == 0x221:  # EyeSight ES_Distance (stock EyeSight throttle command)
      state["es_throttle"] = int(dat[2] | ((dat[3] & 0x1F) << 8))
      state["es_cruise_fault"] = bool(dat[1] & 0x80)
    elif addr == 0x220:  # EyeSight ES_Brake (stock EyeSight brake pressure & AEB)
      state["es_brake"] = int(dat[2] | (dat[3] << 8))
      state["es_aeb_status"] = int(dat[4] & 0x0F)
  elif src == 128:
    if addr == 0x221:  # Comma 4 TX ES_Distance
      state["op_throttle"] = int(dat[2] | ((dat[3] & 0x1F) << 8))
      state["_op_tx_mono"] = time.monotonic()
    elif addr == 0x220:  # Comma 4 TX ES_Brake
      state["op_brake"] = int(dat[2] | (dat[3] << 8))
      state["_op_tx_mono"] = time.monotonic()


def compute_lane_metrics(dmd, md_sp) -> tuple[float, float, bool]:
  """Return (lane_width_m, car_offset_m, valid). car_offset_m is right-positive (+ right, - left)."""
  if dmd is not None:
    lm = dmd.laneLineMeta
    if lm.leftProb >= 0.35 and lm.rightProb >= 0.35:
      width = float(lm.rightY) - float(lm.leftY)
      if 1.8 <= width <= 6.0:
        offset = -0.5 * (float(lm.leftY) + float(lm.rightY))
        return round(width, 2), round(offset, 2), True
  if md_sp is not None:
    bf_w = float(getattr(md_sp, "blendfulLaneWidth", 0.0))
    if 1.8 <= bf_w <= 6.0:
      return round(bf_w, 2), 0.0, False
  return 0.0, 0.0, False


def resolve_speed_limiter(long_mode: str, long_active: bool, es_guard_active: bool,
                          lp_src: str, lp_sp_src: str) -> str:
  if es_guard_active:
    return "ES Guard"
  if long_mode == "ACC":
    return "Stock ACC"
  if not long_active:
    return "Manual"
  if lp_sp_src == "sccVision":
    return "SCC-Vision"
  if lp_sp_src == "sccMap":
    return "SCC-Map"
  if lp_sp_src == "speedLimitAssist":
    return "Speed Limit"
  if lp_src in ("lead0", "lead1", "lead2"):
    return "Lead Car"
  if lp_src == "e2e":
    return "E2E Model"
  return "Cruise"


def _set_onroad_hotspot(active: bool, ssid: str | None = None) -> bool:
  """Bring up/down NetworkManager's built-in 'Hotspot' AP (192.168.43.1, no internet forwarding)."""
  if not shutil.which("nmcli"):
    return False
  action = "up" if active else "down"
  try:
    if active and ssid:
      subprocess.run(
        ["sudo", "-n", "nmcli", "connection", "modify", HOTSPOT_CONN_NAME, "802-11-wireless.ssid", ssid],
        capture_output=True, text=True, timeout=5, check=False,
      )
    res = subprocess.run(
      ["sudo", "-n", "nmcli", "connection", action, HOTSPOT_CONN_NAME],
      capture_output=True, text=True, timeout=12, check=False,
    )
    ok = res.returncode == 0
    if ok and active:
      # Keep ip_forward=0 so phones immediately recognize no-internet AP and keep 5G/LTE for internet
      subprocess.run(["sudo", "-n", "sysctl", "-w", "net.ipv4.ip_forward=0"],
                     capture_output=True, timeout=3, check=False)
    cloudlog.info(f"telemetryd: hotspot {action} rc={res.returncode}")
    return ok
  except Exception as e:
    cloudlog.warning(f"telemetryd: hotspot {action} error: {e}")
    return False


def _wlan_gateway_ips() -> list[str]:
  """Return default gateway IPv4 addresses on wlan* interfaces (e.g. Android phone hotspot)."""
  gateways: list[str] = []
  try:
    with open("/proc/net/route", encoding="ascii") as f:
      next(f, None)
      for line in f:
        cols = line.strip().split()
        if len(cols) >= 4 and cols[0].startswith("wlan") and cols[1] == "00000000":
          gw_hex = int(cols[2], 16)
          if gw_hex != 0:
            ip = socket.inet_ntoa(struct.pack("<I", gw_hex))
            if ip not in gateways:
              gateways.append(ip)
  except OSError:
    pass
  return gateways


def _ws_encode_frame(opcode: int, payload: bytes) -> bytes:
  n = len(payload)
  head = 0x80 | (opcode & 0x0F)
  if n < 126:
    return bytes([head, n]) + payload
  if n < 65536:
    return struct.pack("!BBH", head, 126, n) + payload
  return struct.pack("!BBQ", head, 127, n) + payload


def _ws_encode_text(payload: bytes) -> bytes:
  return _ws_encode_frame(0x1, payload)


def _ws_decode_frame(buf: bytearray) -> tuple[int, bytes] | None:
  """Decode a single RFC 6455 frame from buf in-place; returns (opcode, payload) or None if incomplete."""
  if len(buf) < 2:
    return None
  opcode = buf[0] & 0x0F
  masked = bool(buf[1] & 0x80)
  plen = buf[1] & 0x7F
  idx = 2
  if plen == 126:
    if len(buf) < 4:
      return None
    plen = struct.unpack("!H", buf[2:4])[0]
    idx = 4
  elif plen == 127:
    if len(buf) < 10:
      return None
    plen = struct.unpack("!Q", buf[2:10])[0]
    idx = 10
  if plen > 65536:
    buf.clear()
    return None
  need = idx + (4 if masked else 0) + plen
  if len(buf) < need:
    return None
  if masked:
    mask = bytes(buf[idx:idx + 4])
    raw = buf[idx + 4:need]
    payload = bytes(raw[i] ^ mask[i & 3] for i in range(plen))
  else:
    payload = bytes(buf[idx:need])
  del buf[:need]
  return opcode, payload


_LAST_LOGGED_NAV: tuple[bool, str, str] | None = None
EVENT_MARKS_PATH = Path("/data/event_marks.jsonl") if os.name != "nt" else Path.home() / ".comma" / "event_marks.jsonl"

_MISSING_SIGNS_CACHE_MTIME: float | None = None
_MISSING_SIGNS_CACHE_TOTAL: int = 0
_MISSING_SIGNS_CACHE_RECENT: list[dict[str, Any]] = []


def load_recent_missing_signs(path: Path = MISSING_OSM_LOG_PATH, max_items: int = 8) -> tuple[int, list[dict[str, Any]]]:
  """Read recent detected missing/mismatched OSM speed signs (fast mtime-cached)."""
  global _MISSING_SIGNS_CACHE_MTIME, _MISSING_SIGNS_CACHE_TOTAL, _MISSING_SIGNS_CACHE_RECENT
  use_cache = (path == MISSING_OSM_LOG_PATH)
  try:
    st = path.stat()
  except OSError:
    if use_cache:
      _MISSING_SIGNS_CACHE_MTIME = None
      _MISSING_SIGNS_CACHE_TOTAL = 0
      _MISSING_SIGNS_CACHE_RECENT = []
    return 0, []

  if use_cache and _MISSING_SIGNS_CACHE_MTIME == st.st_mtime:
    return _MISSING_SIGNS_CACHE_TOTAL, _MISSING_SIGNS_CACHE_RECENT[:max_items]

  records: list[dict[str, Any]] = []
  try:
    with path.open("r", encoding="utf-8") as fh:
      for line in fh:
        line = line.strip()
        if not line:
          continue
        try:
          rec = json.loads(line)
        except Exception:
          continue
        if not isinstance(rec, dict):
          continue
        ts_raw = str(rec.get("timestamp_utc", ""))
        ts_short = f"{ts_raw[5:7]}/{ts_raw[8:10]} {ts_raw[11:16]}" if len(ts_raw) >= 16 else ts_raw[:16]
        records.append({
          "road": str(rec.get("road_name", "") or "Unnamed")[:32],
          "mph": int(rec.get("speed_limit_mph", 0)),
          "osm_mph": int(rec.get("osm_speed_limit_mph", 0)) if rec.get("map_had_limit") else 0,
          "conf": round(float(rec.get("confidence", 0.0)), 2),
          "frames": int(rec.get("frames", 0)),
          "ts": ts_short,
        })
  except OSError:
    return 0, []

  total = len(records)
  recent = list(reversed(records[-max_items:]))
  if use_cache:
    _MISSING_SIGNS_CACHE_MTIME = st.st_mtime
    _MISSING_SIGNS_CACHE_TOTAL = total
    _MISSING_SIGNS_CACHE_RECENT = recent
  return total, recent


def build_zones_telemetry(lat: float, lon: float, strict_enabled: bool,
                          strict_state: dict[str, Any] | None,
                          zones_path: Path = STRICT_ZONES_CONFIG_PATH,
                          missing_path: Path = MISSING_OSM_LOG_PATH) -> dict[str, Any]:
  """Build compact JSON block of strict speed zones (distance-sorted) and recent missing OSM signs."""
  zones = load_strict_speed_zones(zones_path)
  has_gps = not (abs(lat) < 1e-4 and abs(lon) < 1e-4)
  active_name = str(strict_state.get("name", "")) if (strict_state and strict_state.get("active")) else ""
  active_limiting = bool(strict_state.get("limiting", False)) if strict_state else False
  active_snoozed = bool(strict_state.get("snoozed", False)) if strict_state else False

  items: list[tuple[float, dict[str, Any]]] = []
  for z in zones:
    dist_m = _haversine_m(lat, lon, z.lat, z.lon) if has_gps else -1.0
    dist_mi = round(dist_m / 1609.344, 1) if dist_m >= 0.0 else -1.0
    is_active = bool(active_name and z.name == active_name)
    if z.max_cruise_mph > 0.0 and z.max_over_limit_mph is None:
      cap_text = f"{int(round(z.max_cruise_mph))} mph"
    elif z.max_over_limit_mph is not None and z.max_cruise_mph <= 0.0:
      off = int(round(z.max_over_limit_mph))
      cap_text = "limit" if off == 0 else f"limit{off:+d}"
    else:
      cap_text = f"≤{int(round(z.max_cruise_mph))} mph"
    items.append((
      -1.0 if is_active else (dist_m if dist_m >= 0.0 else 1e9),
      {
        "name": z.name,
        "dist_mi": dist_mi,
        "radius_m": int(round(z.radius_m)),
        "trig_mph": int(round(z.trigger_limit_mph)),
        "cap_text": cap_text,
        "active": is_active,
        "limiting": is_active and active_limiting,
      },
    ))
  items.sort(key=lambda pair: pair[0])
  missing_total, missing_recent = load_recent_missing_signs(missing_path, max_items=8)
  return {
    "enabled": bool(strict_enabled),
    "active_name": active_name,
    "snoozed": active_snoozed,
    "items": [it for _, it in items[:8]],
    "missing_total": missing_total,
    "missing_signs": missing_recent,
  }


_TOGGLE_REFRESH_FLAG = threading.Event()


def handle_client_command(raw_text: str, params=None, snapshot_ref: dict[str, Any] | Callable[[], dict[str, Any]] | None = None,
                          marks_path: Path = EVENT_MARKS_PATH) -> str | None:
  """Process incoming JSON commands (nav_maneuver, nav_destination, mark_event, snooze_strict_zone, set_toggle) from subpilot AA."""
  global _LAST_LOGGED_NAV
  try:
    msg = json.loads(raw_text)
  except json.JSONDecodeError:
    return None
  if not isinstance(msg, dict):
    return None
  msg_type = str(msg.get("type", "")).strip()
  if msg_type == "mark_event":
    now_utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    route = ""
    if params is not None:
      try:
        route = str(params.get("CurrentRoute") or "")
      except Exception:
        route = ""
    raw_snap = snapshot_ref() if callable(snapshot_ref) else snapshot_ref
    snap = dict(raw_snap) if isinstance(raw_snap, dict) else {}
    car_s = snap.get("car", {}) if isinstance(snap.get("car"), dict) else {}
    com_s = snap.get("comma", {}) if isinstance(snap.get("comma"), dict) else {}
    rec = {
      "timestamp_utc": now_utc,
      "wall": round(time.time(), 2),
      "route": route,
      "source": str(msg.get("source", "aa"))[:16],
      "note": str(msg.get("note", "driver_mark"))[:80],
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
    try:
      marks_path.parent.mkdir(parents=True, exist_ok=True)
      with marks_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
    except OSError:
      pass
    cloudlog.info(
      f"telemetryd: EVENT MARKED route={route!r} road={rec['road']!r} v={rec['v_mph']}mph mode={rec['long_mode']} lim={rec['speed_limiter']}"
    )
    return "mark_event"
  if msg_type == "nav_maneuver":
    p = write_phone_nav_maneuver(msg)
    sig = (bool(p["active"]), str(p["maneuver"]), str(p["text"]))
    if sig != _LAST_LOGGED_NAV:
      _LAST_LOGGED_NAV = sig
      cloudlog.info(
        f"telemetryd: nav active={p['active']} man={p['maneuver']} dist={p['dist_m']}m road={p['road']!r} text={p['text']!r}"
      )
    return "nav_maneuver"
  if msg_type == "nav_destination":
    if params is None:
      return "nav_destination"
    if msg.get("clear"):
      try:
        params.remove("NavDestination")
      except Exception:
        pass
      return "nav_destination_clear"
    try:
      lat = float(msg["lat"])
      lon = float(msg["lon"])
      if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0 and not (lat == 0.0 and lon == 0.0):
        dest: dict[str, Any] = {"latitude": lat, "longitude": lon}
        place_name = str(msg.get("place_name", "")).strip()[:80]
        place_details = str(msg.get("place_details", "")).strip()[:120]
        if place_name:
          dest["place_name"] = place_name
        if place_details:
          dest["place_details"] = place_details
        params.put("NavDestination", dest, block=True)
        cloudlog.info(f"telemetryd: set NavDestination {lat:.5f}, {lon:.5f} ({place_name})")
        return "nav_destination"
    except (KeyError, TypeError, ValueError):
      pass
  if msg_type == "snooze_strict_zone":
    zone_name = str(msg.get("name", "")).strip()[:48]
    if not zone_name:
      raw_snap = snapshot_ref() if callable(snapshot_ref) else snapshot_ref
      if isinstance(raw_snap, dict):
        zone_name = str(raw_snap.get("zones", {}).get("active_name", "")).strip()[:48]
    try:
      duration_s = float(msg.get("duration_s", 300.0) or 300.0)
    except (TypeError, ValueError):
      duration_s = 300.0
    write_strict_zone_snooze(zone_name, duration_s=max(30.0, min(duration_s, 900.0)))
    cloudlog.info(f"telemetryd: snoozed strict zone {zone_name!r} for {duration_s:.0f}s")
    return "snooze_strict_zone"
  if msg_type == "set_toggle":
    key = str(msg.get("key", "")).strip()
    val = bool(msg.get("value", False))
    if key == "strict_zones":
      set_subpilot_pref(STRICT_SPEED_ZONES_KEY, val, params=params)
    elif key == "cam_signs":
      set_subpilot_pref(CAMERA_SPEED_LIMIT_DETECTOR_KEY, val, params=params)
    elif key == "scc_map" and params is not None:
      params.put_bool("SmartCruiseControlMap", val)
    elif key == "scc_vision" and params is not None:
      params.put_bool("SmartCruiseControlVision", val)
    else:
      return None
    _TOGGLE_REFRESH_FLAG.set()
    cloudlog.info(f"telemetryd: set_toggle {key}={val}")
    return f"set_toggle:{key}"
  return None


_MINI_WEB_HTML = b"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>subpilot Telemetry</title><style>body{background:#0d1016;color:#eef2f7;font-family:system-ui,sans-serif;margin:14px}
pre{background:#161b24;padding:12px;border-radius:10px;overflow:auto;font-size:13px;line-height:1.45}</style></head>
<body><h3>subpilot Live Telemetry (10 Hz WebSocket)</h3><div id="st">Connecting...</div><pre id="out">{}</pre>
<script>const ws=new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host+'/ws');
ws.onopen=()=>document.getElementById('st').textContent='Connected';
ws.onclose=()=>document.getElementById('st').textContent='Disconnected';
ws.onmessage=e=>{try{document.getElementById('out').textContent=JSON.stringify(JSON.parse(e.data),null,2)}catch{}};</script></body></html>"""


class TelemetryHub:
  """Pure-stdlib multi-client WebSocket + HTTP JSON server."""

  def __init__(self, port: int = WS_PORT, enable_beacon: bool = True,
               on_message: Callable[[str], None] | None = None):
    self.port = port
    self._enable_beacon = enable_beacon
    self._on_message = on_message
    self._lock = threading.Lock()
    self._clients: dict[socket.socket, threading.Lock] = {}
    self._latest_json: bytes = b"{}"
    self._running = True
    self._srv: socket.socket | None = None

  def start(self) -> None:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", self.port))
    self.port = srv.getsockname()[1]
    srv.listen(16)
    srv.settimeout(1.0)
    self._srv = srv
    threading.Thread(target=self._accept_loop, daemon=True, name="telemetry_accept").start()
    if self._enable_beacon:
      threading.Thread(target=self._beacon_loop, daemon=True, name="telemetry_beacon").start()

  def stop(self) -> None:
    self._running = False
    if self._srv is not None:
      try:
        self._srv.close()
      except OSError:
        pass
    with self._lock:
      for c in list(self._clients.keys()):
        try:
          c.close()
        except OSError:
          pass
      self._clients.clear()

  def publish(self, snapshot: dict[str, Any]) -> None:
    raw = json.dumps(snapshot, separators=(",", ":")).encode("utf-8")
    frame = _ws_encode_text(raw)
    dead: list[socket.socket] = []
    with self._lock:
      self._latest_json = raw
      clients = list(self._clients.items())
    for c, wlock in clients:
      try:
        with wlock:
          c.sendall(frame)
      except OSError:
        dead.append(c)
    if dead:
      with self._lock:
        for c in dead:
          self._clients.pop(c, None)
          try:
            c.close()
          except OSError:
            pass

  def _beacon_loop(self) -> None:
    hostname = socket.gethostname()
    msg = json.dumps({"subpilot_telemetry": 1, "port": self.port, "host": hostname}).encode("utf-8")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
      sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    except OSError:
      pass
    while self._running:
      targets = ["255.255.255.255", AP_SUBNET_BROADCAST, *_wlan_gateway_ips()]
      for ip in dict.fromkeys(targets):
        try:
          sock.sendto(msg, (ip, UDP_DISCOVERY_PORT))
        except OSError:
          pass
      time.sleep(UDP_BEACON_PERIOD_S)
    try:
      sock.close()
    except OSError:
      pass

  def _accept_loop(self) -> None:
    assert self._srv is not None
    while self._running:
      try:
        conn, _ = self._srv.accept()
      except TimeoutError:
        continue
      except OSError:
        break
      threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

  def _handle_client(self, conn: socket.socket) -> None:
    try:
      conn.settimeout(3.0)
      req = b""
      while b"\r\n\r\n" not in req and len(req) < 8192:
        chunk = conn.recv(2048)
        if not chunk:
          conn.close()
          return
        req += chunk
      lines = req.decode("utf-8", errors="ignore").split("\r\n")
      if not lines:
        conn.close()
        return
      parts = lines[0].split()
      path = parts[1] if len(parts) >= 2 else "/"
      headers: dict[str, str] = {}
      for ln in lines[1:]:
        if ":" in ln:
          k, v = ln.split(":", 1)
          headers[k.strip().lower()] = v.strip()

      if headers.get("upgrade", "").lower() == "websocket" and "sec-websocket-key" in headers:
        key = headers["sec-websocket-key"]
        accept = base64.b64encode(hashlib.sha1((key + WS_MAGIC).encode("ascii")).digest()).decode("ascii")
        resp = (
          "HTTP/1.1 101 Switching Protocols\r\n"
          "Upgrade: websocket\r\n"
          "Connection: Upgrade\r\n"
          f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        ).encode("ascii")
        conn.sendall(resp)
        conn.settimeout(1.0)
        wlock = threading.Lock()
        with self._lock:
          self._clients[conn] = wlock
          init_raw = self._latest_json
        try:
          with wlock:
            conn.sendall(_ws_encode_text(init_raw))
        except OSError:
          pass
        # Keep socket open until peer disconnects; decode text commands & ping/close frames
        rx_buf = bytearray()
        while self._running:
          try:
            chunk = conn.recv(4096)
            if not chunk:
              break
            rx_buf.extend(chunk)
            if len(rx_buf) > 131072:
              rx_buf.clear()
              continue
            closed = False
            while True:
              decoded = _ws_decode_frame(rx_buf)
              if decoded is None:
                break
              opcode, payload = decoded
              if opcode == 0x8:
                closed = True
                break
              if opcode == 0x9:
                pong = _ws_encode_frame(0xA, payload[:125])
                with wlock:
                  conn.sendall(pong)
              elif opcode == 0x1 and self._on_message is not None:
                try:
                  self._on_message(payload.decode("utf-8", errors="ignore"))
                except Exception:
                  pass
            if closed:
              break
          except TimeoutError:
            continue
          except OSError:
            break
      elif path.startswith("/snapshot"):
        with self._lock:
          body = self._latest_json
        resp = (
          "HTTP/1.1 200 OK\r\n"
          "Content-Type: application/json\r\n"
          "Access-Control-Allow-Origin: *\r\n"
          f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        ).encode("ascii") + body
        conn.sendall(resp)
      else:
        body = _MINI_WEB_HTML
        resp = (
          "HTTP/1.1 200 OK\r\n"
          "Content-Type: text/html; charset=utf-8\r\n"
          f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        ).encode("ascii") + body
        conn.sendall(resp)
    except OSError:
      pass
    finally:
      with self._lock:
        self._clients.pop(conn, None)
      try:
        conn.close()
      except OSError:
        pass


def main() -> None:
  _set_low_priority()
  params = Params()
  gps_service = get_gps_location_service(params)
  sm = messaging.SubMaster([
    "can", "carState", "carControl", "carOutput", "controlsState",
    "longitudinalPlan", "longitudinalPlanSP", "drivingModelData", "modelDataV2SP", "radarState",
    "liveMapDataSP", "lateralTorqueParameters", "lateralDelay", "extrinsicsCalibration",
    "deviceState", "pandaStates", "selfdriveState", "selfdriveStateSP", gps_service,
  ])

  # Load baseline/stock torque tuning and cached camera calibration once
  stock_laf = 2.65
  stock_fric = 0.12
  stock_delay_base = 0.30
  try:
    cp_bytes = params.get("CarParams") or params.get("CarParamsPersistent")
    if cp_bytes:
      cp_msg = messaging.log_from_bytes(cp_bytes, car.CarParams)
      if cp_msg.lateralTuning.which() == "torque":
        stock_laf = round(float(cp_msg.lateralTuning.torque.latAccelFactor), 3)
        stock_fric = round(float(cp_msg.lateralTuning.torque.friction), 3)
      if cp_msg.steerActuatorDelay > 0.0:
        stock_delay_base = round(float(cp_msg.steerActuatorDelay), 3)
  except Exception:
    pass

  cached_cal = None
  try:
    cal_bytes = params.get("CalibrationParams")
    if cal_bytes:
      cached_cal = messaging.log_from_bytes(cal_bytes, log.Event).extrinsicsCalibration
  except Exception:
    pass

  can_state: dict[str, Any] = {
    "engine_rpm": 0,
    "trans_rpm": 0,
    "throttle_pedal_pct": 0.0,
    "gear": "P",
    "cvt_gear_raw": 0,
    "brake_hyd_bar": 0.0,
    "g_long_ms2": 0.0,
    "oil_temp_c": None,
    "oil_temp_f": None,
    "coolant_temp_c": None,
    "coolant_temp_f": None,
    "cvt_temp_c": None,
    "cvt_temp_f": None,
    "cvt_drive_lock": False,
    "es_throttle": 1818,
    "op_throttle": 1818,
    "es_brake": 0,
    "op_brake": 0,
    "es_aeb_status": 0,
    "es_cruise_fault": False,
    "_op_tx_mono": 0.0,
  }

  snapshot_lock = threading.Lock()
  latest_snapshot: dict[str, Any] = {}
  def _get_latest_snapshot() -> dict[str, Any]:
    with snapshot_lock:
      return latest_snapshot

  hub = TelemetryHub(WS_PORT, on_message=lambda text: handle_client_command(text, params=params, snapshot_ref=_get_latest_snapshot))
  hub.start()
  cloudlog.info(f"telemetryd listening on :{WS_PORT} (UDP beacon :{UDP_DISCOVERY_PORT})")

  stop_event = threading.Event()
  def _on_signal(_signum, _frame):
    stop_event.set()
  try:
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
  except ValueError:
    pass

  dongle_id = params.get("DongleId")
  hotspot_ssid = f"Comma-{dongle_id[:4]}" if dongle_id else "Comma"

  hotspot_managed = False
  hotspot_pref = bool(get_subpilot_pref(ONROAD_TELEMETRY_HOTSPOT_KEY, True, params=params, force=True))
  if hotspot_pref:
    hotspot_managed = True
    threading.Thread(target=_set_onroad_hotspot, args=(True, hotspot_ssid), daemon=True, name="telemetry_hotspot_up").start()

  last_pub = 0.0
  last_param_t = 0.0
  last_zones_t = 0.0
  zones_payload: dict[str, Any] = {
    "enabled": True,
    "active_name": "",
    "items": [],
    "missing_total": 0,
    "missing_signs": [],
  }
  es_guard_pref = False
  live_switch_pref = False
  cam_sl_pref = False
  strict_zones_pref = True
  scc_map_pref = False
  scc_vis_pref = False
  phone_nav_pref = True
  nav_dest_set = False
  alpha_long_pref = False

  try:
    while not stop_event.is_set():
      t0 = time.monotonic()
      sm.update(0)

      if sm.updated["can"]:
        for c in sm["can"]:
          src = c.src
          addr = c.address
          if (src == 0 and addr in WATCH_CAN_BUS0) or (src == 2 and addr in WATCH_CAN_BUS2) or (src == 128 and addr in WATCH_CAN_BUS128):
            decode_subaru_can_frame(src, addr, c.dat, can_state)

      if (t0 - last_param_t) >= 2.0 or _TOGGLE_REFRESH_FLAG.is_set():
        _TOGGLE_REFRESH_FLAG.clear()
        last_param_t = t0
        es_guard_pref = bool(get_subpilot_pref(SUBARU_EYESIGHT_BRAKE_GUARD_KEY, False, params=params))
        live_switch_pref = bool(get_subpilot_pref(SUBARU_LIVE_LONG_SWITCH_KEY, False, params=params))
        cam_sl_pref = bool(get_subpilot_pref(CAMERA_SPEED_LIMIT_DETECTOR_KEY, False, params=params, force=True))
        strict_zones_pref = bool(get_subpilot_pref(STRICT_SPEED_ZONES_KEY, True, params=params, force=True))
        scc_map_pref = params.get_bool("SmartCruiseControlMap")
        scc_vis_pref = params.get_bool("SmartCruiseControlVision")
        phone_nav_pref = bool(get_subpilot_pref(PHONE_NAV_ASSIST_KEY, True, params=params))
        new_hs_pref = bool(get_subpilot_pref(ONROAD_TELEMETRY_HOTSPOT_KEY, True, params=params))
        if new_hs_pref != hotspot_pref:
          hotspot_pref = new_hs_pref
          hotspot_managed = new_hs_pref
          threading.Thread(target=_set_onroad_hotspot, args=(new_hs_pref, hotspot_ssid), daemon=True).start()
        nav_dest_set = params.get("NavDestination") is not None
        alpha_long_pref = params.get_bool("AlphaLongitudinalEnabled")

      if (t0 - last_pub) >= (1.0 / BROADCAST_HZ):
        last_pub = t0

        cs = sm["carState"] if sm.seen["carState"] else None
        cc = sm["carControl"] if sm.seen["carControl"] else None
        co = sm["carOutput"] if sm.seen["carOutput"] else None
        ctrl = sm["controlsState"] if sm.seen["controlsState"] else None
        lp = sm["longitudinalPlan"] if sm.seen["longitudinalPlan"] else None
        lp_sp = sm["longitudinalPlanSP"] if sm.seen["longitudinalPlanSP"] else None
        dmd = sm["drivingModelData"] if sm.seen["drivingModelData"] else None
        md_sp = sm["modelDataV2SP"] if sm.seen["modelDataV2SP"] else None
        radar = sm["radarState"] if sm.seen["radarState"] else None
        lmd = sm["liveMapDataSP"] if sm.seen["liveMapDataSP"] else None
        ltp = sm["lateralTorqueParameters"] if sm.seen["lateralTorqueParameters"] else None
        ld = sm["lateralDelay"] if sm.seen["lateralDelay"] else None
        ec = sm["extrinsicsCalibration"] if sm.seen["extrinsicsCalibration"] else cached_cal
        ds = sm["deviceState"] if sm.seen["deviceState"] else None
        ps = sm["pandaStates"] if sm.seen["pandaStates"] else None
        ss = sm["selfdriveState"] if sm.seen["selfdriveState"] else None
        ss_sp = sm["selfdriveStateSP"] if sm.seen["selfdriveStateSP"] else None

        v_ego = float(cs.vEgo) if cs is not None else 0.0
        v_ego_mph = v_ego * CV.MS_TO_MPH
        a_ego = float(cs.aEgo) if cs is not None else 0.0
        v_cruise_mph = (float(cs.vCruiseCluster) * CV.KPH_TO_MPH) if (cs is not None and 0 < cs.vCruiseCluster < 250) else 0.0

        # Effective CVT ratio & torque converter slip
        eng_rpm = int(can_state["engine_rpm"])
        tr_rpm = int(can_state["trans_rpm"])
        tc_slip = eng_rpm - tr_rpm if eng_rpm > 0 and tr_rpm > 0 else 0
        cvt_ratio = 0.0
        if v_ego > 2.0 and eng_rpm > 500:
          wheel_rpm = (v_ego / ASCENT_WHEEL_CIRC_M) * 60.0
          if wheel_rpm > 1.0:
            cvt_ratio = round(eng_rpm / (wheel_rpm * ASCENT_FINAL_DRIVE), 2)

        grade_pct = round(100.0 * (float(can_state["g_long_ms2"]) - a_ego + G_SENSOR_LONG_OFFSET) / 9.81, 1)

        # Longitudinal mode & EyeSight Brake Guard
        out_code = int(round(co.actuatorsOutput.speed)) if co is not None else 0
        es_guard_active = bool(es_guard_pref and out_code == 1)
        if not alpha_long_pref or (live_switch_pref and out_code >= 10):
          long_mode = "ACC"
        else:
          long_mode = "ALPHA"

        # If Panda didn't TX 0x220/0x221 recently (Stock ACC passthrough), mirror EyeSight values
        op_tx_fresh = (t0 - float(can_state["_op_tx_mono"])) < 0.5
        es_thr = int(can_state["es_throttle"])
        op_thr = int(can_state["op_throttle"]) if op_tx_fresh else es_thr
        es_brk = int(can_state["es_brake"])
        op_brk = int(can_state["op_brake"]) if op_tx_fresh else es_brk

        # Speed limit & source
        map_has_limit = bool(lmd is not None and lmd.speedLimitValid and lmd.speedLimit > 0.0)
        cam_lim = read_camera_speed_limit() if cam_sl_pref else None
        sl_mph = 0
        sl_src = "none"
        if lp_sp is not None and lp_sp.speedLimit.resolver.speedLimitValid and lp_sp.speedLimit.resolver.speedLimit > 0.0:
          sl_mph = round(float(lp_sp.speedLimit.resolver.speedLimit) * CV.MS_TO_MPH)
          res_src = str(lp_sp.speedLimit.resolver.source)
          sl_src = "camera" if (cam_lim is not None and (not map_has_limit or res_src == "car")) else "map"
        elif map_has_limit and lmd is not None:
          sl_mph = round(float(lmd.speedLimit) * CV.MS_TO_MPH)
          sl_src = "map"
        elif cam_lim is not None:
          sl_mph = int(cam_lim.get("speed_limit_mph", 0))
          sl_src = "camera" if sl_mph > 0 else "none"

        # Speed limiter attribution
        long_active = bool(cc.longActive) if cc is not None else False
        lp_src = str(lp.longitudinalPlanSource) if lp is not None else "cruise"
        lp_sp_src = str(lp_sp.longitudinalPlanSource) if lp_sp is not None else "cruise"
        v_target_mph = round(float(lp_sp.vTarget) * CV.MS_TO_MPH, 1) if (lp_sp is not None and lp_sp.vTarget < 90.0) else round(v_cruise_mph, 1)
        speed_limiter = resolve_speed_limiter(long_mode, long_active, es_guard_active, lp_src, lp_sp_src)
        strict_zone = read_strict_zone_state() if strict_zones_pref else None
        if strict_zone is not None and strict_zone.get("limiting") and not strict_zone.get("snoozed") and long_active and long_mode == "ALPHA":
          speed_limiter = f"Strict {int(round(float(strict_zone.get('max_cruise_mph', 0))))}"
        gps_lat, gps_lon = 0.0, 0.0
        if sm.seen.get(gps_service, False):
          gps_msg = sm[gps_service]
          if getattr(gps_msg, "hasFix", False) or abs(float(gps_msg.latitude)) > 1e-4:
            gps_lat = float(gps_msg.latitude)
            gps_lon = float(gps_msg.longitude)
        active_zone_name = str(strict_zone.get("name", "")) if (strict_zone and strict_zone.get("active")) else ""
        active_snoozed = bool(strict_zone.get("snoozed", False)) if strict_zone else False
        if (
          (t0 - last_zones_t) >= 2.0
          or active_zone_name != zones_payload.get("active_name", "")
          or active_snoozed != zones_payload.get("snoozed", False)
          or strict_zones_pref != zones_payload.get("enabled", True)
        ):
          last_zones_t = t0
          zones_payload = build_zones_telemetry(gps_lat, gps_lon, strict_zones_pref, strict_zone)

        # Model vs Blendful lateral accel
        v2 = v_ego * v_ego
        mod_curv = float(md_sp.modelCurvature) if md_sp is not None else (float(ctrl.desiredCurvature) if ctrl is not None else 0.0)
        bf_curv = float(md_sp.blendfulCurvature) if md_sp is not None else 0.0
        bf_trust = float(md_sp.blendfulTrust) if md_sp is not None else 0.0
        bf_around = bool(md_sp.blendfulGoingAround) if md_sp is not None else False
        lane_w, lane_pos, lane_valid = compute_lane_metrics(dmd, md_sp)

        act_lat = 0.0
        des_lat = 0.0
        steer_trq = 0.0
        steer_sat = False
        if ctrl is not None and ctrl.lateralControlState.which() == "torqueState":
          ts = ctrl.lateralControlState.torqueState
          act_lat = float(ts.actualLateralAccel)
          des_lat = float(ts.desiredLateralAccel)
          steer_trq = float(ts.output)
          steer_sat = bool(ts.saturated)

        # Lead car
        lead_present = False
        lead_dist_m = 0.0
        lead_gap_s = 0.0
        lead_v_mph = 0.0
        if radar is not None and radar.leadOne.present:
          l1 = radar.leadOne
          lead_present = True
          lead_dist_m = round(float(l1.dRel), 1)
          lead_gap_s = round(float(l1.dRel) / max(v_ego, 1.0), 2) if v_ego > 2.0 else 0.0
          lead_v_mph = round(float(l1.vLead) * CV.MS_TO_MPH, 1)

        # Device health
        cpu_temp_c = round(max(ds.cpuTempC), 1) if (ds is not None and len(ds.cpuTempC) > 0) else 0.0
        fan_pct = int(ds.fanSpeedPercentDesired) if ds is not None else 0
        batt_v = round(float(ps[0].voltage) * 1e-3, 2) if (ps is not None and len(ps) > 0) else 0.0

        stock_delay = float(ld.lateralDelay) if ld is not None else 0.35
        eff_delay = round(float(get_lat_delay(params, stock_delay)), 3)

        cam_status = "unknown"
        cam_perc = 0
        cam_yaw = 0.0
        cam_pitch = 0.0
        cam_roll = 0.0
        if ec is not None and len(ec.rpyCalib) == 3:
          r_deg, p_deg, y_deg = (math.degrees(float(v)) for v in ec.rpyCalib)
          st_name = str(ec.calStatus)
          cam_status = "calibrating" if st_name == "recalibrating" else st_name
          cam_perc = int(ec.calPerc)
          cam_roll = round(r_deg, 2)
          cam_pitch = round(p_deg, 2)
          cam_yaw = round(y_deg, 2)

        # Phone Nav Assist live status
        nav_data = read_phone_nav_maneuver() if phone_nav_pref else None
        nav_man = str(nav_data.get("maneuver", "none")) if nav_data else "none"
        nav_dist = float(nav_data.get("dist_m", 0.0)) if nav_data else 0.0
        nav_road = str(nav_data.get("road", "")) if nav_data else ""
        nav_cap, _ = compute_nav_slowdown_cap(nav_man, nav_dist) if nav_data else (None, 0.0)
        nav_slowing = bool(nav_cap is not None and long_active and nav_cap < max(v_ego, 1.0) + 2.0)
        nav_fork = compute_nav_fork_desire(
          v_ego, nav_man, nav_dist,
          bool(cs.leftBlinker) if cs is not None else False,
          bool(cs.rightBlinker) if cs is not None else False,
        ) if nav_data else "none"
        if nav_slowing and speed_limiter == "SCC-Map":
          speed_limiter = "Nav Turn"

        snapshot = {
          "t": round(t0, 2),
          "car": {
            "v_mph": round(v_ego_mph, 1),
            "a_ego": round(a_ego, 2),
            "rpm": eng_rpm,
            "trans_rpm": tr_rpm,
            "tc_slip": tc_slip,
            "gear": can_state["gear"],
            "cvt_ratio": cvt_ratio,
            "cvt_lock": bool(can_state["cvt_drive_lock"]),
            "oil_f": can_state["oil_temp_f"],
            "coolant_f": can_state["coolant_temp_f"],
            "cvt_f": can_state["cvt_temp_f"],
            "grade_pct": grade_pct,
            "pedal_pct": can_state["throttle_pedal_pct"],
            "brake_bar": can_state["brake_hyd_bar"],
            "steer_deg": round(float(cs.steeringAngleDeg), 1) if cs is not None else 0.0,
          },
          "comma": {
            "enabled": bool(ss.enabled) if ss is not None else False,
            "mads_active": bool(ss_sp.mads.active) if ss_sp is not None else False,
            "lat_active": bool(cc.latActive) if cc is not None else False,
            "long_active": long_active,
            "long_mode": long_mode,
            "v_cruise": round(v_cruise_mph, 0),
            "v_target": v_target_mph,
            "speed_limit": sl_mph,
            "sl_src": sl_src,
            "limiter": speed_limiter,
            "road": str(lmd.roadName).strip() if lmd is not None else "",
            "es_thr": es_thr,
            "op_thr": op_thr,
            "es_brk": es_brk,
            "op_brk": op_brk,
            "es_guard": es_guard_active,
            "es_aeb": int(can_state["es_aeb_status"]),
            "a_target": round(float(lp.aTarget), 2) if lp is not None else 0.0,
            "mod_lat": round(mod_curv * v2, 3),
            "bf_lat": round(bf_curv * v2, 3),
            "comb_lat": round((mod_curv + bf_curv) * v2, 3),
            "des_lat": round(des_lat, 3),
            "act_lat": round(act_lat, 3),
            "bf_trust": round(bf_trust * 100.0, 0),
            "bf_around": bf_around,
            "lane_w": lane_w,
            "lane_pos": lane_pos,
            "lane_valid": lane_valid,
            "steer_trq": round(steer_trq * 100.0, 1),
            "steer_sat": steer_sat,
            "lead": lead_present,
            "lead_m": lead_dist_m,
            "lead_s": lead_gap_s,
            "lead_mph": lead_v_mph,
            "nav_enabled": phone_nav_pref,
            "nav_maneuver": nav_man,
            "nav_dist_m": round(nav_dist, 0),
            "nav_road": nav_road,
            "nav_cap_mph": round(nav_cap * CV.MS_TO_MPH, 1) if nav_cap is not None else 0.0,
            "nav_fork": nav_fork,
            "nav_slowing": nav_slowing,
            "nav_dest": nav_dest_set,
          },
          "tune": {
            "cal_perc": int(ltp.calPerc) if ltp is not None else 0,
            "ltp_valid": bool(ltp.valid) if ltp is not None else False,
            "laf": round(float(ltp.latAccelFactorFiltered), 3) if ltp is not None else 0.0,
            "fric": round(float(ltp.frictionCoefficientFiltered), 3) if ltp is not None else 0.0,
            "off": round(float(ltp.latAccelOffsetFiltered), 3) if ltp is not None else 0.0,
            "stock_laf": stock_laf,
            "stock_fric": stock_fric,
            "stock_delay": stock_delay_base,
            "lat_delay": eff_delay,
            "cam_status": cam_status,
            "cam_perc": cam_perc,
            "cam_yaw": cam_yaw,
            "cam_pitch": cam_pitch,
            "cam_roll": cam_roll,
            "cpu_c": cpu_temp_c,
            "fan_pct": fan_pct,
            "batt_v": batt_v,
          },
          "zones": zones_payload,
          "toggles": {
            "strict_zones": strict_zones_pref,
            "scc_map": scc_map_pref,
            "scc_vision": scc_vis_pref,
            "cam_signs": cam_sl_pref,
          },
        }
        snap_for_marks = dict(snapshot)
        if abs(gps_lat) > 1e-4 or abs(gps_lon) > 1e-4:
          snap_for_marks["lat"] = round(gps_lat, 6)
          snap_for_marks["lon"] = round(gps_lon, 6)
        with snapshot_lock:
          latest_snapshot = snap_for_marks
        hub.publish(snapshot)

      elapsed = time.monotonic() - t0
      if elapsed < CAN_POLL_PERIOD_S:
        time.sleep(CAN_POLL_PERIOD_S - elapsed)
  finally:
    hub.stop()
    if hotspot_managed:
      _set_onroad_hotspot(False)


if __name__ == "__main__":
  main()
