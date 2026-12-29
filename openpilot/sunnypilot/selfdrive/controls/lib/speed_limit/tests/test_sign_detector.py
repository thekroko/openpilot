import json
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_detector import (
  MissingOsmLogger,
  SignDetection,
  SignTracker,
  SpeedSignDetector,
  _load_fonts,
  clear_camera_speed_limit,
  read_camera_speed_limit,
  write_camera_speed_limit,
)


def _render_synthetic_scene(speed_text: str, bg_rgb=(245, 245, 245), scene_rgb=(90, 110, 95)) -> np.ndarray:
  W, H = 1344, 760
  img = Image.new("RGB", (W, H), scene_rgb)
  d = ImageDraw.Draw(img)
  # Place a crisp 96x120 MUTCD sign in the right-hand roadside ROI
  sx, sy, sw, sh = 940, 210, 96, 120
  d.rectangle([sx, sy, sx + sw, sy + sh], fill=bg_rgb, outline=(20, 20, 20), width=3)
  f_hdr = _load_fonts(18)[0]
  f_num = _load_fonts(48)[0]
  for text, cy in (("SPEED", sy + 20), ("LIMIT", sy + 42)):
    bb = d.textbbox((0, 0), text, font=f_hdr)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    d.text((sx + (sw - tw) / 2 - bb[0], cy - th / 2 - bb[1]), text, fill=(10, 10, 10), font=f_hdr)
  bb = d.textbbox((0, 0), speed_text, font=f_num)
  tw, th = bb[2] - bb[0], bb[3] - bb[1]
  d.text((sx + (sw - tw) / 2 - bb[0], sy + 84 - th / 2 - bb[1]), speed_text, fill=(10, 10, 10), font=f_num)
  return np.asarray(img, dtype=np.uint8)


class TestSpeedSignDetector(unittest.TestCase):
  def test_detects_mutcd_and_rejects_yellow_advisory(self):
    det = SpeedSignDetector()
    white_scene = _render_synthetic_scene("35", bg_rgb=(245, 245, 245))
    hits = det.detect_rgb(white_scene, t_mono=10.0)
    self.assertTrue(any(h.speed_mph == 35 for h in hits), f"Expected 35 mph detection, got {hits}")

    yellow_scene = _render_synthetic_scene("25", bg_rgb=(245, 210, 25))
    yellow_hits = det.detect_rgb(yellow_scene, t_mono=11.0)
    self.assertEqual(yellow_hits, [], f"Yellow advisory sign should be rejected, got {yellow_hits}")

  def test_tracker_multiframe_confirmation(self):
    tr = SignTracker()
    d1 = SignDetection(1.0, (900, 200, 32, 42), 45, 0.35, 0.72, 0.74, 0.25, 0.60)
    d2 = SignDetection(1.25, (930, 190, 40, 52), 45, 0.40, 0.78, 0.79, 0.30, 0.66)
    self.assertEqual(tr.update([d1], 1.0), [])
    conf = tr.update([d2], 1.25)
    self.assertEqual(len(conf), 1)
    self.assertEqual(conf[0][0], 45)
    self.assertEqual(conf[0][2], 2)

  def test_shm_roundtrip_and_missing_osm_dedup(self):
    with tempfile.TemporaryDirectory() as td:
      shm = Path(td) / "cam.json"
      now = time.monotonic()
      write_camera_speed_limit({"speed_limit_ms": 11.176, "speed_limit_mph": 25, "updated_mono": now}, path=shm)
      got = read_camera_speed_limit(max_age_s=10.0, path=shm, force=True)
      self.assertIsNotNone(got)
      self.assertEqual(got["speed_limit_mph"], 25)
      clear_camera_speed_limit(path=shm)
      self.assertIsNone(read_camera_speed_limit(max_age_s=10.0, path=shm, force=True))

      log_path = Path(td) / "missing.jsonl"
      logger = MissingOsmLogger(path=log_path, dedup_radius_m=250.0)
      self.assertTrue(logger.record(
        lat=41.2245, lon=-73.3712, bearing_deg=180.0, road_name="Valley Forge Road",
        speed_limit_mph=25, confidence=0.75, frames=3, map_had_limit=False, route="r1",
      ))
      # Nearby duplicate (~50m away) should be suppressed
      self.assertFalse(logger.record(
        lat=41.2249, lon=-73.3712, bearing_deg=180.0, road_name="Valley Forge Road",
        speed_limit_mph=25, confidence=0.80, frames=3, map_had_limit=False, route="r1",
      ))
      # Farther location (~1km away) should log
      self.assertTrue(logger.record(
        lat=41.2345, lon=-73.3712, bearing_deg=180.0, road_name="Valley Forge Road",
        speed_limit_mph=25, confidence=0.80, frames=3, map_had_limit=False, route="r1",
      ))
      lines = [json.loads(l) for l in log_path.read_text(encoding="utf-8").splitlines() if l.strip()]
      self.assertEqual(len(lines), 2)
      self.assertIn("openstreetmap.org/edit#map=18/41.224500/-73.371200", lines[0]["osm_url"])


if __name__ == "__main__":
  unittest.main()
