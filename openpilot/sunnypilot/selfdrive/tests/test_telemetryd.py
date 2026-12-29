import base64
import hashlib
import json
import socket
import struct
import sys
import types
import unittest
from pathlib import Path
from urllib.request import urlopen


def _load_telemetryd():
  """Import telemetryd with lightweight stubs when openpilot native deps are absent (e.g. Windows)."""
  try:
    import openpilot.sunnypilot.selfdrive.telemetryd as mod
    return mod
  except ImportError:
    pass

  repo_root = Path(__file__).resolve().parents[4]
  if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

  for name in [
    "opendbc",
    "opendbc.car",
    "opendbc.car.structs",
    "openpilot",
    "openpilot.cereal",
    "openpilot.cereal.messaging",
    "openpilot.common",
    "openpilot.common.constants",
    "openpilot.common.gps",
    "openpilot.common.params",
    "openpilot.common.swaglog",
    "openpilot.sunnypilot",
    "openpilot.sunnypilot.livedelay",
    "openpilot.sunnypilot.livedelay.helpers",
    "openpilot.sunnypilot.selfdrive",
    "openpilot.sunnypilot.selfdrive.controls",
    "openpilot.sunnypilot.selfdrive.controls.lib",
    "openpilot.sunnypilot.selfdrive.controls.lib.speed_limit",
    "openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_detector",
    "openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.strict_zones",
    "openpilot.sunnypilot.system",
    "openpilot.sunnypilot.system.user_defaults",
  ]:
    if name not in sys.modules:
      m = types.ModuleType(name)
      if name == "openpilot.sunnypilot.selfdrive":
        m.__path__ = [str(repo_root / "openpilot" / "sunnypilot" / "selfdrive")]
      elif name == "openpilot.sunnypilot.selfdrive.controls.lib":
        m.__path__ = [str(repo_root / "openpilot" / "sunnypilot" / "selfdrive" / "controls" / "lib")]
      sys.modules[name] = m

  sys.modules["opendbc.car.structs"].car = types.SimpleNamespace(CarParams=object)
  sys.modules["openpilot.cereal"].log = types.SimpleNamespace(Event=object)
  sys.modules["openpilot.common.constants"].CV = types.SimpleNamespace(MS_TO_MPH=2.23693629, KPH_TO_MPH=0.62137119)
  sys.modules["openpilot.common.gps"].get_gps_location_service = lambda p: "gpsLocationExternal"
  sys.modules["openpilot.common.params"].Params = object
  sys.modules["openpilot.common.swaglog"].cloudlog = types.SimpleNamespace(info=lambda *a, **k: None)
  sys.modules["openpilot.sunnypilot.livedelay.helpers"].get_lat_delay = lambda p, d: d
  sd = sys.modules["openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_detector"]
  sd.MISSING_OSM_LOG_PATH = Path("/tmp/nonexistent_osm_missing.jsonl")
  sd.read_camera_speed_limit = lambda: None
  sz = sys.modules["openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.strict_zones"]
  sz.STRICT_ZONES_CONFIG_PATH = Path("/tmp/nonexistent_strict_zones.json")
  sz._haversine_m = lambda a, b, c, d: 0.0
  sz.load_strict_speed_zones = lambda *a, **k: []
  sz.read_strict_zone_state = lambda: None
  sz.write_strict_zone_snooze = lambda *a, **k: {}
  ud = sys.modules["openpilot.sunnypilot.system.user_defaults"]
  ud.CAMERA_SPEED_LIMIT_DETECTOR_KEY = "CameraSpeedLimitDetector"
  ud.ONROAD_TELEMETRY_HOTSPOT_KEY = "OnroadTelemetryHotspot"
  ud.PHONE_NAV_ASSIST_KEY = "PhoneNavAssist"
  ud.STRICT_SPEED_ZONES_KEY = "StrictSpeedZones"
  ud.SUBARU_EYESIGHT_BRAKE_GUARD_KEY = "SubaruEyesightBrakeGuard"
  ud.SUBARU_LIVE_LONG_SWITCH_KEY = "SubaruLiveLongSwitch"
  ud.get_subpilot_pref = lambda k, default=False, params=None, **kw: default
  ud.set_subpilot_pref = lambda k, v, params=None, **kw: None

  import importlib
  return importlib.import_module("openpilot.sunnypilot.selfdrive.telemetryd")


td = _load_telemetryd()


class TestTelemetryd(unittest.TestCase):
  def test_decode_subaru_can_temps_and_drivetrain(self):
    st: dict = {}
    # 0x345: oil raw 133 -> 93 C (199.4 F), coolant raw 129 -> 89 C (192.2 F)
    td.decode_subaru_can_frame(0, 0x345, bytes([0, 0, 0, 133, 129, 0, 0, 0]), st)
    self.assertEqual(st["oil_temp_c"], 93.0)
    self.assertEqual(st["oil_temp_f"], 199.4)
    self.assertEqual(st["coolant_temp_c"], 89.0)
    self.assertEqual(st["coolant_temp_f"], 192.2)

    # 0x34A: cvt raw 94 -> 44 C (111.2 F), drive lockup flag bit 0x40 set
    td.decode_subaru_can_frame(0, 0x34A, bytes([0, 0, 0, 0x40, 94, 0, 0, 0]), st)
    self.assertEqual(st["cvt_temp_c"], 44.0)
    self.assertEqual(st["cvt_temp_f"], 111.2)
    self.assertTrue(st["cvt_drive_lock"])

    # 0x040: engine RPM = 2100 (0x0834), throttle pedal = 50% (~128)
    td.decode_subaru_can_frame(0, 0x040, bytes([0, 0, 0x34, 0x08, 128, 0, 0, 0]), st)
    self.assertEqual(st["engine_rpm"], 2100)
    self.assertAlmostEqual(st["throttle_pedal_pct"], 50.2, places=1)

    # 0x048: gear = D (121), trans RPM = 1950 (0x079E)
    td.decode_subaru_can_frame(0, 0x048, bytes([0, 0, 0, 121, 0, 0x9E, 0x07, 0]), st)
    self.assertEqual(st["gear"], "D")
    self.assertEqual(st["trans_rpm"], 1950)

    # Bus 2 EyeSight vs Bus 128 Comma 4 TX throttle & brake
    td.decode_subaru_can_frame(2, 0x221, bytes([0, 0x00, 0x88, 0x13, 0, 0, 0, 0]), st)  # 5000
    td.decode_subaru_can_frame(2, 0x220, bytes([0, 0, 0xB8, 0x0B, 0x03, 0, 0, 0]), st)  # 3000, AEB=3
    td.decode_subaru_can_frame(128, 0x221, bytes([0, 0, 0x1A, 0x07, 0, 0, 0, 0]), st)   # 1818
    td.decode_subaru_can_frame(128, 0x220, bytes([0, 0, 0xDC, 0x05, 0, 0, 0, 0]), st)   # 1500
    self.assertEqual(st["es_throttle"], 5000)
    self.assertEqual(st["es_brake"], 3000)
    self.assertEqual(st["es_aeb_status"], 3)
    self.assertEqual(st["op_throttle"], 1818)
    self.assertEqual(st["op_brake"], 1500)

  def test_resolve_speed_limiter(self):
    self.assertEqual(td.resolve_speed_limiter("ALPHA", True, True, "cruise", "cruise"), "ES Guard")
    self.assertEqual(td.resolve_speed_limiter("ACC", False, False, "cruise", "cruise"), "Stock ACC")
    self.assertEqual(td.resolve_speed_limiter("ALPHA", False, False, "cruise", "cruise"), "Manual")
    self.assertEqual(td.resolve_speed_limiter("ALPHA", True, False, "cruise", "sccVision"), "SCC-Vision")
    self.assertEqual(td.resolve_speed_limiter("ALPHA", True, False, "cruise", "sccMap"), "SCC-Map")
    self.assertEqual(td.resolve_speed_limiter("ALPHA", True, False, "cruise", "speedLimitAssist"), "Speed Limit")
    self.assertEqual(td.resolve_speed_limiter("ALPHA", True, False, "lead0", "cruise"), "Lead Car")
    self.assertEqual(td.resolve_speed_limiter("ALPHA", True, False, "e2e", "cruise"), "E2E Model")
    self.assertEqual(td.resolve_speed_limiter("ALPHA", True, False, "cruise", "cruise"), "Cruise")

  def test_compute_lane_metrics(self):
    # Car slightly left of center: leftY=-1.50, rightY=+1.74 -> width=3.24m, offset=-0.12m (left)
    dmd = types.SimpleNamespace(
      laneLineMeta=types.SimpleNamespace(leftY=-1.50, rightY=1.74, leftProb=0.95, rightProb=0.92)
    )
    w, off, valid = td.compute_lane_metrics(dmd, None)
    self.assertTrue(valid)
    self.assertAlmostEqual(w, 3.24, places=2)
    self.assertAlmostEqual(off, -0.12, places=2)

    # Car right of center: leftY=-1.90, rightY=+1.30 -> width=3.20m, offset=+0.30m (right)
    dmd_r = types.SimpleNamespace(
      laneLineMeta=types.SimpleNamespace(leftY=-1.90, rightY=1.30, leftProb=0.80, rightProb=0.80)
    )
    w_r, off_r, valid_r = td.compute_lane_metrics(dmd_r, None)
    self.assertTrue(valid_r)
    self.assertAlmostEqual(w_r, 3.20, places=2)
    self.assertAlmostEqual(off_r, 0.30, places=2)

    # Low-prob lines fall back to blendfulLaneWidth with valid=False
    dmd_low = types.SimpleNamespace(
      laneLineMeta=types.SimpleNamespace(leftY=-1.6, rightY=1.6, leftProb=0.1, rightProb=0.1)
    )
    md_sp = types.SimpleNamespace(blendfulLaneWidth=3.35)
    w_fb, off_fb, valid_fb = td.compute_lane_metrics(dmd_low, md_sp)
    self.assertFalse(valid_fb)
    self.assertAlmostEqual(w_fb, 3.35, places=2)
    self.assertEqual(off_fb, 0.0)

  def test_snooze_and_safe_toggle_commands(self):
    written_prefs = {}
    written_params = {}
    snoozed_calls = []

    class _FakeParams:
      def put_bool(self, k, v):
        written_params[k] = v

    orig_set = td.set_subpilot_pref
    orig_snz = td.write_strict_zone_snooze
    try:
      td.set_subpilot_pref = lambda k, v, params=None: written_prefs.__setitem__(k, v)
      td.write_strict_zone_snooze = lambda name, duration_s=300.0: snoozed_calls.append((name, duration_s))

      res_s = td.handle_client_command(
        json.dumps({"type": "snooze_strict_zone", "duration_s": "bad_value"}),
        snapshot_ref={"zones": {"active_name": "Zone A"}},
      )
      self.assertEqual(res_s, "snooze_strict_zone")
      self.assertEqual(snoozed_calls[0], ("Zone A", 300.0))

      fp = _FakeParams()
      self.assertEqual(td.handle_client_command(json.dumps({"type": "set_toggle", "key": "strict_zones", "value": False}), params=fp), "set_toggle:strict_zones")
      self.assertEqual(td.handle_client_command(json.dumps({"type": "set_toggle", "key": "scc_map", "value": True}), params=fp), "set_toggle:scc_map")
      self.assertIsNone(td.handle_client_command(json.dumps({"type": "set_toggle", "key": "unsafe_key", "value": True}), params=fp))
      self.assertEqual(written_prefs.get(td.STRICT_SPEED_ZONES_KEY), False)
      self.assertEqual(written_params.get("SmartCruiseControlMap"), True)
    finally:
      td.set_subpilot_pref = orig_set
      td.write_strict_zone_snooze = orig_snz

  def test_hub_http_snapshot_and_websocket(self):
    received: list[str] = []
    hub = td.TelemetryHub(port=0, enable_beacon=False, on_message=received.append)
    hub.start()
    try:
      payload = {"t": 12.3, "car": {"v_mph": 68.5, "oil_f": 199.4}, "comma": {"limiter": "Cruise"}}
      hub.publish(payload)

      # 1. HTTP /snapshot
      with urlopen(f"http://127.0.0.1:{hub.port}/snapshot", timeout=2.0) as resp:
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(resp.read().decode("utf-8")), payload)

      # 2. RFC 6455 WebSocket handshake + initial frame + live push + masked ping/pong
      key = base64.b64encode(b"0123456789abcdef").decode("ascii")
      expected_accept = base64.b64encode(hashlib.sha1((key + td.WS_MAGIC).encode("ascii")).digest()).decode("ascii")
      s = socket.create_connection(("127.0.0.1", hub.port), timeout=2.0)
      try:
        req = (
          f"GET /ws HTTP/1.1\r\nHost: 127.0.0.1:{hub.port}\r\n"
          "Upgrade: websocket\r\nConnection: Upgrade\r\n"
          f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        s.sendall(req)
        buf = b""
        while b"\r\n\r\n" not in buf:
          buf += s.recv(4096)
        head, rest = buf.split(b"\r\n\r\n", 1)
        self.assertIn(b"101 Switching Protocols", head)
        self.assertIn(f"Sec-WebSocket-Accept: {expected_accept}".encode("ascii"), head)

        def read_ws_frame(pending: bytes):
          while len(pending) < 2:
            pending += s.recv(4096)
          opcode = pending[0] & 0x0F
          n = pending[1] & 0x7F
          idx = 2
          if n == 126:
            while len(pending) < 4:
              pending += s.recv(4096)
            n = struct.unpack("!H", pending[2:4])[0]
            idx = 4
          while len(pending) < idx + n:
            pending += s.recv(4096)
          return opcode, pending[idx:idx + n], pending[idx + n:]

        op1, data1, rest = read_ws_frame(rest)
        self.assertEqual(op1, 0x1)
        self.assertEqual(json.loads(data1.decode("utf-8")), payload)

        # Push update
        payload2 = {"t": 12.4, "car": {"v_mph": 69.0}}
        hub.publish(payload2)
        op2, data2, rest = read_ws_frame(rest)
        self.assertEqual(op2, 0x1)
        self.assertEqual(json.loads(data2.decode("utf-8")), payload2)

        # Send masked ping "hi" -> expect pong "hi"
        mask = bytes([0x12, 0x34, 0x56, 0x78])
        ping_body = bytes([ord("h") ^ mask[0], ord("i") ^ mask[1]])
        s.sendall(bytes([0x89, 0x82]) + mask + ping_body)
        op3, data3, rest = read_ws_frame(rest)
        self.assertEqual(op3, 0xA)
        self.assertEqual(data3, b"hi")

        # Send masked client JSON text frame (nav command) -> expect on_message callback
        cmd = b'{"type":"nav_destination","lat":10.12,"lon":20.34}'
        masked_cmd = bytes(cmd[i] ^ mask[i & 3] for i in range(len(cmd)))
        s.sendall(bytes([0x81, 0x80 | len(cmd)]) + mask + masked_cmd)
        # Send second ping as sync barrier
        s.sendall(bytes([0x89, 0x82]) + mask + ping_body)
        op4, _, rest = read_ws_frame(rest)
        self.assertEqual(op4, 0xA)
        self.assertEqual(received, [cmd.decode("utf-8")])
      finally:
        s.close()
    finally:
      hub.stop()


if __name__ == "__main__":
  unittest.main()
