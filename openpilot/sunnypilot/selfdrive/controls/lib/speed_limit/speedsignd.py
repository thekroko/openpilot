#!/usr/bin/env python3
"""Low-priority onroad daemon that detects US MUTCD Speed Limit signs from the narrow forward camera.

Runs at ~4 Hz on CPU efficiency cores (zero GPU usage, never competes with modeld):
  - Disabled (sleeps at 1 Hz, ~0% CPU) unless CameraSpeedLimitDetector pref is enabled.
  - Publishes active confirmed sign limit to /dev/shm/subpilot_cam_speed_limit.json for
    SpeedLimitResolver and HudRendererSP (yellow border indicator when camera fills in for map).
  - Auto-clears on roadName change, significant turn (>=55 deg heading change), or >8 km / 10 min.
  - Logs speed limits missing from (or disagreeing with) OSM map data to
    /data/osm_missing_speed_limits.jsonl with direct OpenStreetMap edit links.
"""
from __future__ import annotations

import math
import os
import time
from collections import deque

import numpy as np

import openpilot.cereal.messaging as messaging
from msgq.visionipc import VisionIpcClient
from openpilot.cereal.visionipc import VisionStreamType
from openpilot.common.constants import CV
from openpilot.common.gps import get_gps_location_service
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_detector import (
  MissingOsmLogger,
  SignTracker,
  SpeedSignDetector,
  clear_camera_speed_limit,
  write_camera_speed_limit,
)
from openpilot.sunnypilot.system.user_defaults import CAMERA_SPEED_LIMIT_DETECTOR_KEY, get_subpilot_pref
from openpilot.system.camerad.cameras.nv12_info import get_nv12_info

TARGET_PERIOD_S = 0.25  # 4 Hz
MIN_DETECT_SPEED_MS = 3.0  # ~6.7 mph; skip parked/stopped frames
MAX_LIMIT_DISTANCE_M = 8000.0  # ~5 miles
MAX_LIMIT_AGE_S = 600.0  # 10 minutes
TURN_CLEAR_DEG = 55.0  # clear active camera limit on significant turn onto another street
TURN_WINDOW_S = 6.0
MAP_CHANGE_GRACE_S = 5.0  # allow sign-to-OSM boundary offset before clearing on map speed change
MAP_CHANGE_DIFF_MPH = 4.5


def should_clear_camera_limit_on_map_change(active_limit: dict, map_limit_ms: float, now: float) -> bool:
  """Clear a camera-detected speed limit when the car crosses an OSM speed-limit boundary.

  Prevents a stale village sign (e.g. 25 mph) from overriding a new higher OSM limit (e.g. 40/50 mph)
  on the same roadName if the exit sign was occluded, while preserving overrides on roads with a
  constant outdated OSM limit.
  """
  if map_limit_ms <= 0.0:
    return False
  age_s = now - float(active_limit.get("detected_mono", now))
  if age_s <= MAP_CHANGE_GRACE_S:
    # Adopt OSM boundary crossings occurring right after passing the physical sign
    active_limit["map_at_detect_ms"] = float(map_limit_ms)
    return False
  map_at_detect = float(active_limit.get("map_at_detect_ms", 0.0))
  cam_ms = float(active_limit.get("speed_limit_ms", 0.0))
  if map_at_detect > 0.0:
    return abs(map_limit_ms - map_at_detect) * CV.MS_TO_MPH >= MAP_CHANGE_DIFF_MPH
  return cam_ms > 0.0 and abs(map_limit_ms - cam_ms) * CV.MS_TO_MPH >= MAP_CHANGE_DIFF_MPH


def _angle_diff_deg(a: float, b: float) -> float:
  d = (a - b + 180.0) % 360.0 - 180.0
  return abs(d)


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


def main() -> None:
  _set_low_priority()
  params = Params()
  gps_service = get_gps_location_service(params)
  sm = messaging.SubMaster(["carState", "liveMapDataSP", gps_service])

  detector: SpeedSignDetector | None = None
  tracker = SignTracker()
  osm_logger = MissingOsmLogger()
  vipc: VisionIpcClient | None = None
  nv12_stride = 0
  nv12_uv_offset = 0
  cam_w = 0
  cam_h = 0

  active_limit: dict | None = None
  last_road_name = ""
  last_t = time.monotonic()
  bearing_hist: deque[tuple[float, float]] = deque(maxlen=40)
  route_name = ""

  clear_camera_speed_limit()
  cloudlog.info("speedsignd started")

  try:
    while True:
      now = time.monotonic()
      dt = max(0.0, min(now - last_t, 2.0))
      last_t = now

      enabled = bool(get_subpilot_pref(CAMERA_SPEED_LIMIT_DETECTOR_KEY, False, params=params))
      if not enabled:
        if active_limit is not None:
          active_limit = None
          clear_camera_speed_limit()
        if vipc is not None:
          vipc = None
        tracker = SignTracker()
        time.sleep(1.0)
        continue

      if detector is None:
        detector = SpeedSignDetector()
        route_name = str(params.get("CurrentRoute") or "")
        cloudlog.info("speedsignd initialized sign detector templates")

      sm.update(0)
      v_ego = float(sm["carState"].vEgo) if sm.seen["carState"] else 0.0
      map_data = sm["liveMapDataSP"] if sm.seen["liveMapDataSP"] else None
      road_name = str(map_data.roadName).strip() if map_data is not None else ""
      map_limit_ms = float(map_data.speedLimit) if (map_data is not None and map_data.speedLimitValid and map_data.speedLimit > 0.0) else 0.0

      gps = sm[gps_service] if sm.seen[gps_service] else None
      lat = float(gps.latitude) if gps is not None else 0.0
      lon = float(gps.longitude) if gps is not None else 0.0
      bearing = float(gps.bearingDeg) if gps is not None else 0.0
      gps_valid = gps is not None and (abs(lat) > 1e-4 or abs(lon) > 1e-4)

      if gps_valid and v_ego >= MIN_DETECT_SPEED_MS:
        bearing_hist.append((now, bearing))
        while bearing_hist and (now - bearing_hist[0][0]) > TURN_WINDOW_S:
          bearing_hist.popleft()

      # Expire active camera limit on road change, sharp turn, distance, or age
      if active_limit is not None:
        active_limit["distance_m"] = float(active_limit.get("distance_m", 0.0)) + max(0.0, v_ego) * dt
        expired_reason = None
        if road_name and active_limit["road_name"] and road_name != active_limit["road_name"]:
          expired_reason = f"road changed ({active_limit['road_name']} -> {road_name})"
        elif should_clear_camera_limit_on_map_change(active_limit, map_limit_ms, now):
          expired_reason = (
            f"map speed limit changed ({float(active_limit.get('map_at_detect_ms', 0.0)) * CV.MS_TO_MPH:.0f} -> "
            f"{map_limit_ms * CV.MS_TO_MPH:.0f} mph)"
          )
        elif bearing_hist and (now - active_limit["detected_mono"]) > 2.5 and _angle_diff_deg(bearing_hist[-1][1], bearing_hist[0][1]) >= TURN_CLEAR_DEG:
          expired_reason = "turn detected"
        elif active_limit["distance_m"] > MAX_LIMIT_DISTANCE_M:
          expired_reason = "distance limit"
        elif (now - active_limit["detected_mono"]) > MAX_LIMIT_AGE_S:
          expired_reason = "max age"

        if expired_reason is not None:
          cloudlog.info(f"speedsignd clearing {active_limit['speed_limit_mph']} mph: {expired_reason}")
          active_limit = None
          clear_camera_speed_limit()
        else:
          # Adopt road name if it appeared shortly after detection on an unnamed stretch
          if road_name and not active_limit["road_name"]:
            active_limit["road_name"] = road_name
          if (now - active_limit["updated_mono"]) >= 1.0:
            active_limit["updated_mono"] = now
            write_camera_speed_limit(active_limit)

      if road_name:
        last_road_name = road_name

      # Connect to narrow road camera stream lazily
      if vipc is None:
        streams = VisionIpcClient.available_streams("camerad", block=False)
        if not streams:
          time.sleep(0.5)
          continue
        stream_type = (
          VisionStreamType.VISION_STREAM_NARROW_ROAD
          if VisionStreamType.VISION_STREAM_NARROW_ROAD in streams
          else VisionStreamType.VISION_STREAM_WIDE_ROAD
        )
        client = VisionIpcClient("camerad", stream_type, True)
        if not client.connect(False):
          time.sleep(0.5)
          continue
        cam_w = int(client.width or 0)
        cam_h = int(client.height or 0)
        if cam_w <= 0 or cam_h <= 0:
          time.sleep(0.5)
          continue
        info_stride, info_y_height, _, _ = get_nv12_info(cam_w, cam_h)
        nv12_stride = int(client.stride or info_stride)
        nv12_uv_offset = int(client.uv_offset or (nv12_stride * info_y_height))
        vipc = client
        cloudlog.info(f"speedsignd connected to stream {stream_type} ({cam_w}x{cam_h}, stride={nv12_stride}, uv_off={nv12_uv_offset})")

      t_loop = time.monotonic()
      buf = vipc.recv(timeout_ms=100)
      if buf is not None and v_ego >= MIN_DETECT_SPEED_MS:
        raw = np.frombuffer(buf.data, dtype=np.uint8)
        stride = int(buf.stride or nv12_stride)
        uv_off = int(buf.uv_offset or nv12_uv_offset)
        uv_end = uv_off + stride * (cam_h // 2)
        if raw.size >= uv_end and uv_off >= stride * cam_h:
          y_plane = raw[:stride * cam_h].reshape((cam_h, stride))[:, :cam_w]
          uv_plane = raw[uv_off:uv_end].reshape((cam_h // 2, stride))[:, :cam_w]
          dets = detector.detect_nv12(y_plane, uv_plane, t_loop)
          confirmed = tracker.update(dets, t_loop)
          for spd_mph, conf, n_frames, _ in confirmed:
            spd_ms = spd_mph * CV.MPH_TO_MS
            eff_road = road_name or last_road_name
            active_limit = {
              "speed_limit_mph": int(spd_mph),
              "speed_limit_ms": float(spd_ms),
              "confidence": round(float(conf), 3),
              "frames": int(n_frames),
              "road_name": eff_road,
              "lat": round(lat, 6),
              "lon": round(lon, 6),
              "bearing_deg": round(bearing, 1),
              "detected_mono": t_loop,
              "updated_mono": t_loop,
              "map_at_detect_ms": float(map_limit_ms),
              "distance_m": 0.0,
            }
            write_camera_speed_limit(active_limit)
            cloudlog.info(f"speedsignd confirmed {spd_mph} mph (conf={conf:.2f}, frames={n_frames}, road={eff_road!r}, map={map_limit_ms * CV.MS_TO_MPH:.0f} mph)")

            if gps_valid:
              if map_limit_ms <= 0.0:
                osm_logger.record(
                  lat=lat, lon=lon, bearing_deg=bearing, road_name=eff_road,
                  speed_limit_mph=spd_mph, confidence=conf, frames=n_frames,
                  map_had_limit=False, route=route_name,
                )
              else:
                osm_mph = round(map_limit_ms * CV.MS_TO_MPH)
                if abs(osm_mph - spd_mph) >= 5 and n_frames >= 2 and conf >= 0.62:
                  osm_logger.record(
                    lat=lat, lon=lon, bearing_deg=bearing, road_name=eff_road,
                    speed_limit_mph=spd_mph, confidence=conf, frames=n_frames,
                    map_had_limit=True, osm_speed_limit_mph=osm_mph, route=route_name,
                  )

      elapsed = time.monotonic() - t_loop
      if elapsed < TARGET_PERIOD_S:
        time.sleep(TARGET_PERIOD_S - elapsed)
  finally:
    clear_camera_speed_limit()


if __name__ == "__main__":
  main()
