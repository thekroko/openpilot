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
import socket
import struct
import threading
import time
from typing import Any

import openpilot.cereal.messaging as messaging
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.livedelay.helpers import get_lat_delay
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_detector import read_camera_speed_limit
from openpilot.sunnypilot.system.user_defaults import (
  CAMERA_SPEED_LIMIT_DETECTOR_KEY,
  SUBARU_EYESIGHT_BRAKE_GUARD_KEY,
  SUBARU_LIVE_LONG_SWITCH_KEY,
  get_subpilot_pref,
)

WS_PORT = 8765
UDP_DISCOVERY_PORT = 8766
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


def _ws_extract_ping_payload(data: bytes) -> bytes:
  """Extract unmasked payload from a single short client WebSocket ping frame."""
  if len(data) < 2:
    return b""
  masked = bool(data[1] & 0x80)
  plen = data[1] & 0x7F
  if plen >= 126:
    return b""
  if masked:
    if len(data) < 6 + plen:
      return b""
    mask = data[2:6]
    return bytes(data[6 + i] ^ mask[i & 3] for i in range(plen))
  return data[2:2 + plen]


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

  def __init__(self, port: int = WS_PORT, enable_beacon: bool = True):
    self.port = port
    self._enable_beacon = enable_beacon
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
      targets = ["255.255.255.255", *_wlan_gateway_ips()]
      for ip in targets:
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
        # Keep socket open until peer disconnects
        while self._running:
          try:
            data = conn.recv(512)
            if not data:
              break
            opcode = data[0] & 0x0F
            if opcode == 0x8:
              break
            if opcode == 0x9:
              pong = _ws_encode_frame(0xA, _ws_extract_ping_payload(data))
              with wlock:
                conn.sendall(pong)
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
  sm = messaging.SubMaster([
    "can", "carState", "carControl", "carOutput", "controlsState",
    "longitudinalPlan", "longitudinalPlanSP", "modelDataV2SP", "radarState",
    "liveMapDataSP", "lateralTorqueParameters", "lateralDelay",
    "deviceState", "pandaStates", "selfdriveState", "selfdriveStateSP",
  ])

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

  hub = TelemetryHub(WS_PORT)
  hub.start()
  cloudlog.info(f"telemetryd listening on :{WS_PORT} (UDP beacon :{UDP_DISCOVERY_PORT})")

  last_pub = 0.0
  last_param_t = 0.0
  es_guard_pref = False
  live_switch_pref = False
  cam_sl_pref = False
  alpha_long_pref = False

  try:
    while True:
      t0 = time.monotonic()
      sm.update(0)

      if sm.updated["can"]:
        for c in sm["can"]:
          src = c.src
          addr = c.address
          if (src == 0 and addr in WATCH_CAN_BUS0) or (src == 2 and addr in WATCH_CAN_BUS2) or (src == 128 and addr in WATCH_CAN_BUS128):
            decode_subaru_can_frame(src, addr, c.dat, can_state)

      if (t0 - last_param_t) >= 2.0:
        last_param_t = t0
        es_guard_pref = bool(get_subpilot_pref(SUBARU_EYESIGHT_BRAKE_GUARD_KEY, False, params=params))
        live_switch_pref = bool(get_subpilot_pref(SUBARU_LIVE_LONG_SWITCH_KEY, False, params=params))
        cam_sl_pref = bool(get_subpilot_pref(CAMERA_SPEED_LIMIT_DETECTOR_KEY, False, params=params))
        alpha_long_pref = params.get_bool("AlphaLongitudinalEnabled")

      if (t0 - last_pub) >= (1.0 / BROADCAST_HZ):
        last_pub = t0

        cs = sm["carState"] if sm.seen["carState"] else None
        cc = sm["carControl"] if sm.seen["carControl"] else None
        co = sm["carOutput"] if sm.seen["carOutput"] else None
        ctrl = sm["controlsState"] if sm.seen["controlsState"] else None
        lp = sm["longitudinalPlan"] if sm.seen["longitudinalPlan"] else None
        lp_sp = sm["longitudinalPlanSP"] if sm.seen["longitudinalPlanSP"] else None
        md_sp = sm["modelDataV2SP"] if sm.seen["modelDataV2SP"] else None
        radar = sm["radarState"] if sm.seen["radarState"] else None
        lmd = sm["liveMapDataSP"] if sm.seen["liveMapDataSP"] else None
        ltp = sm["lateralTorqueParameters"] if sm.seen["lateralTorqueParameters"] else None
        ld = sm["lateralDelay"] if sm.seen["lateralDelay"] else None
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
        if map_has_limit and lmd is not None:
          sl_mph = round(float(lmd.speedLimit) * CV.MS_TO_MPH)
          sl_src = "map"
        elif lp_sp is not None and lp_sp.speedLimit.resolver.speedLimitValid and lp_sp.speedLimit.resolver.speedLimit > 0.0:
          sl_mph = round(float(lp_sp.speedLimit.resolver.speedLimit) * CV.MS_TO_MPH)
          sl_src = "camera" if cam_lim is not None else "map"
        elif cam_lim is not None:
          sl_mph = int(cam_lim.get("speed_limit_mph", 0))
          sl_src = "camera" if sl_mph > 0 else "none"

        # Speed limiter attribution
        long_active = bool(cc.longActive) if cc is not None else False
        lp_src = str(lp.longitudinalPlanSource) if lp is not None else "cruise"
        lp_sp_src = str(lp_sp.longitudinalPlanSource) if lp_sp is not None else "cruise"
        v_target_mph = round(float(lp_sp.vTarget) * CV.MS_TO_MPH, 1) if (lp_sp is not None and lp_sp.vTarget < 90.0) else round(v_cruise_mph, 1)
        speed_limiter = resolve_speed_limiter(long_mode, long_active, es_guard_active, lp_src, lp_sp_src)

        # Model vs Blendful lateral accel
        v2 = v_ego * v_ego
        mod_curv = float(md_sp.modelCurvature) if md_sp is not None else (float(ctrl.desiredCurvature) if ctrl is not None else 0.0)
        bf_curv = float(md_sp.blendfulCurvature) if md_sp is not None else 0.0
        bf_trust = float(md_sp.blendfulTrust) if md_sp is not None else 0.0
        bf_around = bool(md_sp.blendfulGoingAround) if md_sp is not None else False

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
            "steer_trq": round(steer_trq * 100.0, 1),
            "steer_sat": steer_sat,
            "lead": lead_present,
            "lead_m": lead_dist_m,
            "lead_s": lead_gap_s,
            "lead_mph": lead_v_mph,
          },
          "tune": {
            "cal_perc": int(ltp.calPerc) if ltp is not None else 0,
            "ltp_valid": bool(ltp.valid) if ltp is not None else False,
            "laf": round(float(ltp.latAccelFactorFiltered), 3) if ltp is not None else 0.0,
            "fric": round(float(ltp.frictionCoefficientFiltered), 3) if ltp is not None else 0.0,
            "off": round(float(ltp.latAccelOffsetFiltered), 3) if ltp is not None else 0.0,
            "lat_delay": eff_delay,
            "cpu_c": cpu_temp_c,
            "fan_pct": fan_pct,
            "batt_v": batt_v,
          },
        }
        hub.publish(snapshot)

      elapsed = time.monotonic() - t0
      if elapsed < CAN_POLL_PERIOD_S:
        time.sleep(CAN_POLL_PERIOD_S - elapsed)
  finally:
    hub.stop()


if __name__ == "__main__":
  main()
