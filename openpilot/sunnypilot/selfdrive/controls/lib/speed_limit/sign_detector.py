"""Pure-Python (NumPy + Pillow) US MUTCD Speed Limit Sign Detector & Missing-OSM Logger.

Designed to run at ~4 Hz on a low-priority CPU core on the Comma 4 without cv2, GPU,
or compiled C++ extensions (preserves prebuilt fast-boot):
  Stage 1: Neutral-white vertical rectangle proposal on right-hand narrow-camera ROI
           (works directly on NV12 Y/UV planes or RGB/BGR frames) + PCA deskew
  Stage 2: MUTCD R2-1 verification (reject yellow/red signs, white-plate ratio,
           multi-character SPEED/LIMIT header transitions + shifted NCC)
           + split left/right digit matcher with {0, 5} right-digit verification
  Stage 3: Multi-frame spatial/temporal track voting
"""
from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

NORM_W, NORM_H = 64, 80
DIGIT_W, DIGIT_H = 24, 32

CAM_SPEED_LIMIT_SHM_PATH = Path("/dev/shm/subpilot_cam_speed_limit.json") if os.name != "nt" else Path.home() / ".comma" / "subpilot_cam_speed_limit.json"
MISSING_OSM_LOG_PATH = Path("/data/osm_missing_speed_limits.jsonl") if os.name != "nt" else Path.home() / ".comma" / "osm_missing_speed_limits.jsonl"

CAM_SPEED_LIMIT_FRESH_S = 15.0
MISSING_OSM_DEDUP_RADIUS_M = 250.0

_CAM_CACHE: dict[str, Any] | None = None
_CAM_CACHE_MTIME: float | None = None
_CAM_CACHE_CHECK_T: float = 0.0
_CAM_CACHE_INTERVAL_S = 0.25


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
  r = 6371000.0
  p1, p2 = math.radians(lat1), math.radians(lat2)
  dp = math.radians(lat2 - lat1)
  dl = math.radians(lon2 - lon1)
  a = math.sin(dp * 0.5) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl * 0.5) ** 2
  return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def read_camera_speed_limit(max_age_s: float = CAM_SPEED_LIMIT_FRESH_S,
                            path: Path = CAM_SPEED_LIMIT_SHM_PATH,
                            force: bool = False) -> dict[str, Any] | None:
  """Read active camera-detected speed limit from /dev/shm (fast mtime-cached)."""
  global _CAM_CACHE, _CAM_CACHE_MTIME, _CAM_CACHE_CHECK_T
  now = time.monotonic()
  use_cache = (path == CAM_SPEED_LIMIT_SHM_PATH)
  if use_cache and not force and (now - _CAM_CACHE_CHECK_T) < _CAM_CACHE_INTERVAL_S:
    data = _CAM_CACHE
  else:
    if use_cache:
      _CAM_CACHE_CHECK_T = now
    try:
      st = path.stat()
    except OSError:
      if use_cache:
        _CAM_CACHE = None
        _CAM_CACHE_MTIME = None
      return None

    if not use_cache or force or _CAM_CACHE_MTIME != st.st_mtime:
      try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        data = parsed if isinstance(parsed, dict) else None
      except Exception:
        data = None
      if use_cache:
        _CAM_CACHE = data
        _CAM_CACHE_MTIME = st.st_mtime
    else:
      data = _CAM_CACHE

  if not data:
    return None
  updated = float(data.get("updated_mono", 0.0))
  if updated <= 0.0 or (now - updated) > max_age_s:
    return None
  if float(data.get("speed_limit_ms", 0.0)) <= 0.0:
    return None
  return data


def write_camera_speed_limit(payload: dict[str, Any], path: Path = CAM_SPEED_LIMIT_SHM_PATH) -> None:
  try:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)
  except OSError:
    pass


def clear_camera_speed_limit(path: Path = CAM_SPEED_LIMIT_SHM_PATH) -> None:
  global _CAM_CACHE, _CAM_CACHE_MTIME
  try:
    path.unlink(missing_ok=True)
  except OSError:
    pass
  if path == CAM_SPEED_LIMIT_SHM_PATH:
    _CAM_CACHE = None
    _CAM_CACHE_MTIME = None


class MissingOsmLogger:
  """Append deduplicated missing (or mismatched) OSM speed limits to a JSONL file."""

  def __init__(self, path: Path = MISSING_OSM_LOG_PATH, dedup_radius_m: float = MISSING_OSM_DEDUP_RADIUS_M):
    self.path = path
    self.dedup_radius_m = dedup_radius_m
    self._seen: list[tuple[float, float, int, bool]] = []
    self._loaded = False

  def _load_existing(self) -> None:
    if self._loaded:
      return
    self._loaded = True
    try:
      if not self.path.exists():
        return
      with self.path.open("r", encoding="utf-8") as f:
        for line in f:
          line = line.strip()
          if not line:
            continue
          try:
            rec = json.loads(line)
            self._seen.append((
              float(rec["lat"]),
              float(rec["lon"]),
              int(rec["speed_limit_mph"]),
              bool(rec.get("map_had_limit", False)),
            ))
          except Exception:
            continue
    except OSError:
      pass

  def record(self, *, lat: float, lon: float, bearing_deg: float, road_name: str,
             speed_limit_mph: int, confidence: float, frames: int,
             map_had_limit: bool, osm_speed_limit_mph: int | None = None,
             route: str = "") -> bool:
    if abs(lat) < 1e-4 and abs(lon) < 1e-4:
      return False
    self._load_existing()
    for slat, slon, sspd, smap in self._seen:
      if sspd == speed_limit_mph and smap == map_had_limit:
        if _haversine_m(lat, lon, slat, slon) < self.dedup_radius_m:
          return False

    rec: dict[str, Any] = {
      "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
      "lat": round(float(lat), 6),
      "lon": round(float(lon), 6),
      "bearing_deg": round(float(bearing_deg), 1),
      "road_name": road_name or "",
      "speed_limit_mph": int(speed_limit_mph),
      "confidence": round(float(confidence), 3),
      "frames": int(frames),
      "map_had_limit": bool(map_had_limit),
      "osm_url": f"https://www.openstreetmap.org/edit#map=18/{lat:.6f}/{lon:.6f}",
    }
    if map_had_limit and osm_speed_limit_mph is not None:
      rec["osm_speed_limit_mph"] = int(osm_speed_limit_mph)
      rec["mismatch"] = True
    if route:
      rec["route"] = route

    try:
      self.path.parent.mkdir(parents=True, exist_ok=True)
      with self.path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, separators=(",", ":")) + "\n")
      self._seen.append((lat, lon, int(speed_limit_mph), bool(map_had_limit)))
      return True
    except OSError:
      return False


def _find_font_paths() -> list[tuple[str, str | None]]:
  here = Path(__file__).resolve()
  assets_fonts = here.parents[5] / "selfdrive" / "assets" / "fonts"
  candidates: list[tuple[str, str | None]] = [
    (str(assets_fonts / "Inter-Bold.ttf"), None),
    (str(assets_fonts / "Inter-ExtraBold.ttf"), None),
    (str(assets_fonts / "Inter-SemiBold.ttf"), None),
    ("/data/openpilot/openpilot/selfdrive/assets/fonts/Inter-Bold.ttf", None),
    ("/data/openpilot/openpilot/selfdrive/assets/fonts/Inter-ExtraBold.ttf", None),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", None),
    (r"C:\Windows\Fonts\arialbd.ttf", None),
    (r"C:\Windows\Fonts\bahnschrift.ttf", "Bold"),
  ]
  seen: set[str] = set()
  out: list[tuple[str, str | None]] = []
  for p, var in candidates:
    key = f"{p}:{var}"
    if key not in seen and os.path.exists(p):
      seen.add(key)
      out.append((p, var))
      if len(out) >= 3:
        break
  return out


def _load_fonts(size: int) -> list[ImageFont.FreeTypeFont]:
  fonts: list[ImageFont.FreeTypeFont] = []
  for path, var in _find_font_paths():
    try:
      f = ImageFont.truetype(path, size)
      if var is not None:
        try:
          f.set_variation_by_name(var)
        except Exception:
          pass
      fonts.append(f)
    except Exception:
      pass
  return fonts or [ImageFont.load_default()]


def _fit_digit_patch(patch_u8: np.ndarray) -> np.ndarray:
  h, w = patch_u8.shape[:2]
  pad = 2
  avail_w, avail_h = DIGIT_W - 2 * pad, DIGIT_H - 2 * pad
  scale = min(avail_w / max(w, 1), avail_h / max(h, 1))
  nw = max(1, int(round(w * scale)))
  nh = max(1, int(round(h * scale)))
  resample = Image.Resampling.BILINEAR if scale < 1.0 else Image.Resampling.BICUBIC
  resized = np.asarray(Image.fromarray(patch_u8, mode="L").resize((nw, nh), resample), dtype=np.uint8)
  out = np.full((DIGIT_H, DIGIT_W), 255, dtype=np.uint8)
  ox = (DIGIT_W - nw) // 2
  oy = (DIGIT_H - nh) // 2
  out[oy:oy + nh, ox:ox + nw] = resized
  return out.astype(np.float32)


def _render_digit_canonical(ch: str, font: ImageFont.FreeTypeFont) -> np.ndarray:
  canvas = Image.new("L", (96, 96), 255)
  d = ImageDraw.Draw(canvas)
  d.text((20, 12), ch, fill=0, font=font)
  arr = np.asarray(canvas, dtype=np.uint8)
  ys, xs = np.where(arr < 128)
  if len(xs) == 0:
    return np.full((DIGIT_H, DIGIT_W), 255.0, dtype=np.float32)
  return _fit_digit_patch(arr[ys.min():ys.max() + 1, xs.min():xs.max() + 1])


def _prep_template(tpl: np.ndarray) -> tuple[np.ndarray, float]:
  zm = tpl.astype(np.float32) - float(np.mean(tpl))
  norm = float(np.sqrt(np.sum(zm * zm)))
  return zm, max(norm, 1e-6)


def _otsu_threshold(img_u8: np.ndarray) -> tuple[int, np.ndarray]:
  hist = np.bincount(img_u8.ravel(), minlength=256).astype(np.float64)
  total = hist.sum()
  if total <= 0:
    return 128, np.zeros_like(img_u8, dtype=bool)
  bins = np.arange(256, dtype=np.float64)
  w_bg = np.cumsum(hist)
  w_fg = total - w_bg
  sum_total = float(np.dot(hist, bins))
  sum_bg = np.cumsum(hist * bins)
  valid = (w_bg > 0) & (w_fg > 0)
  if not np.any(valid):
    return 128, np.zeros_like(img_u8, dtype=bool)
  m_bg = np.zeros(256, dtype=np.float64)
  m_fg = np.zeros(256, dtype=np.float64)
  m_bg[valid] = sum_bg[valid] / w_bg[valid]
  m_fg[valid] = (sum_total - sum_bg[valid]) / w_fg[valid]
  var_between = w_bg * w_fg * (m_bg - m_fg) ** 2
  thr = int(np.argmax(var_between))
  # INV: dark ink is True (<= thr)
  return thr, img_u8 <= thr


def _box_mean_2d(img: np.ndarray, radius: int) -> np.ndarray:
  """Fast exact 2D box filter using cumulative sums (pure NumPy)."""
  h, w = img.shape
  p = np.pad(img.astype(np.float32), radius, mode="edge")
  cs = np.pad(p, ((1, 0), (1, 0)), mode="constant", constant_values=0.0).cumsum(axis=0).cumsum(axis=1)
  k = 2 * radius + 1
  return (cs[k:k + h, k:k + w] - cs[:h, k:k + w] - cs[k:k + h, :w] + cs[:h, :w]) / float(k * k)


def _morph_close_3x3(mask: np.ndarray) -> np.ndarray:
  """Pure-NumPy 3x3 binary morphological close (dilate then erode)."""
  p = np.pad(mask, 1, mode="constant", constant_values=False)
  dil = (
    p[:-2, :-2] | p[:-2, 1:-1] | p[:-2, 2:] |
    p[1:-1, :-2] | p[1:-1, 1:-1] | p[1:-1, 2:] |
    p[2:, :-2] | p[2:, 1:-1] | p[2:, 2:]
  )
  p2 = np.pad(dil, 1, mode="constant", constant_values=False)
  return (
    p2[:-2, :-2] & p2[:-2, 1:-1] & p2[:-2, 2:] &
    p2[1:-1, :-2] & p2[1:-1, 1:-1] & p2[1:-1, 2:] &
    p2[2:, :-2] & p2[2:, 1:-1] & p2[2:, 2:]
  )


def _connected_components_rle(mask: np.ndarray, min_area: int = 1, max_area: int = 10_000_000
                              ) -> list[tuple[int, int, int, int, int]]:
  """Fast 8-connected components via run-length encoding + union-find.

  Returns list of (x0, y0, w, h, area) bounding boxes.
  """
  h, w = mask.shape
  padded = np.zeros((h, w + 2), dtype=np.int8)
  padded[:, 1:-1] = mask
  diff = np.diff(padded, axis=1)
  rs_y, rs_x = np.nonzero(diff == 1)
  if len(rs_y) == 0:
    return []
  _, re_x = np.nonzero(diff == -1)

  n_runs = len(rs_y)
  parent = list(range(n_runs))

  def find(i: int) -> int:
    while parent[i] != i:
      parent[i] = parent[parent[i]]
      i = parent[i]
    return i

  def union(a: int, b: int) -> None:
    ra, rb = find(a), find(b)
    if ra != rb:
      if ra < rb:
        parent[rb] = ra
      else:
        parent[ra] = rb

  # Group run indices by row
  row_starts = np.searchsorted(rs_y, np.arange(h), side="left")
  row_ends = np.searchsorted(rs_y, np.arange(h), side="right")

  rs_x_list = rs_x.tolist()
  re_x_list = re_x.tolist()
  rs_y_list = rs_y.tolist()

  for y in range(1, h):
    p0, p1 = int(row_starts[y - 1]), int(row_ends[y - 1])
    c0, c1 = int(row_starts[y]), int(row_ends[y])
    if p0 == p1 or c0 == c1:
      continue
    i, j = p0, c0
    while i < p1 and j < c1:
      # 8-connectivity: intervals [a0, a1) and [b0, b1) touch if a0 <= b1 and b0 <= a1
      if rs_x_list[i] <= re_x_list[j] and rs_x_list[j] <= re_x_list[i]:
        union(i, j)
      if re_x_list[i] < re_x_list[j]:
        i += 1
      else:
        j += 1

  # Aggregate bbox and area per root
  stats: dict[int, list[int]] = {}
  for idx in range(n_runs):
    r = find(idx)
    x0 = rs_x_list[idx]
    x1 = re_x_list[idx]
    y = rs_y_list[idx]
    run_len = x1 - x0
    st = stats.get(r)
    if st is None:
      stats[r] = [x0, y, x1, y + 1, run_len]
    else:
      if x0 < st[0]:
        st[0] = x0
      if y < st[1]:
        st[1] = y
      if x1 > st[2]:
        st[2] = x1
      if y + 1 > st[3]:
        st[3] = y + 1
      st[4] += run_len

  out: list[tuple[int, int, int, int, int]] = []
  for x0, y0, x1, y1, area in stats.values():
    if min_area <= area <= max_area:
      out.append((x0, y0, x1 - x0, y1 - y0, area))
  return out


def _ncc_shift(patch: np.ndarray, tpl_zm: np.ndarray, tpl_norm: float, max_shift: int = 3) -> float:
  """Vectorized shifted normalized cross-correlation (exact match to TM_CCOEFF_NORMED)."""
  th, tw = tpl_zm.shape
  padded = np.pad(patch.astype(np.float32), max_shift, mode="constant", constant_values=255.0)
  s = 2 * max_shift + 1
  best = -1.0
  for dy in range(s):
    for dx in range(s):
      sub = padded[dy:dy + th, dx:dx + tw]
      sm = sub - float(np.mean(sub))
      denom = float(np.sqrt(np.sum(sm * sm))) * tpl_norm
      if denom > 1e-6:
        val = float(np.sum(sm * tpl_zm)) / denom
        if val > best:
          best = val
  return best


def _extract_two_digits(norm: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
  bot = norm[38:74, 5:59].astype(np.uint8)
  _, bw = _otsu_threshold(bot)
  ink_ratio = float(np.mean(bw))
  if not (0.08 <= ink_ratio <= 0.44):
    return None

  bh, bw_w = bw.shape
  raw_comps = _connected_components_rle(bw, min_area=25, max_area=bh * bw_w)
  comps: list[tuple[int, int, int, int, int]] = []
  for cx, cy, cw, ch, area in raw_comps:
    if ch < int(bh * 0.38) or cw < 4 or cw > int(bw_w * 0.65):
      continue
    fill = area / float(cw * ch)
    if fill > 0.78 and cw > 14:
      continue
    comps.append((cx, cy, cw, ch, area))

  if len(comps) >= 2:
    top2 = sorted(comps, key=lambda c: -c[4])[:2]
    top2.sort(key=lambda c: c[0])
    c1, c2 = top2
    if c2[0] + c2[2] * 0.5 <= c1[0] + c1[2] * 0.5 + 4:
      return None
    if min(c1[3], c2[3]) / max(c1[3], c2[3]) < 0.65:
      return None
    p1 = _fit_digit_patch(bot[c1[1]:c1[1] + c1[3], c1[0]:c1[0] + c1[2]])
    p2 = _fit_digit_patch(bot[c2[1]:c2[1] + c2[3], c2[0]:c2[0] + c2[2]])
    return p1, p2

  if len(comps) == 1:
    cx, cy, cw, ch, _ = comps[0]
    if cw < int(bw_w * 0.42):
      return None
    sub = bw[cy:cy + ch, cx:cx + cw]
    col_ink = np.sum(sub, axis=0)
    mid_lo, mid_hi = int(cw * 0.35), int(cw * 0.65)
    if mid_hi <= mid_lo:
      return None
    split_x = mid_lo + int(np.argmin(col_ink[mid_lo:mid_hi]))
    if col_ink[split_x] > ch * 0.35:
      return None
    left_raw = bot[cy:cy + ch, cx:cx + split_x]
    right_raw = bot[cy:cy + ch, cx + split_x:cx + cw]
    if left_raw.shape[1] < 4 or right_raw.shape[1] < 4:
      return None
    return _fit_digit_patch(left_raw), _fit_digit_patch(right_raw)

  return None


@dataclass
class SignDetection:
  t_mono: float
  bbox: tuple[int, int, int, int]
  speed_mph: int
  hdr_score: float
  left_score: float
  right_score: float
  margin: float
  total_score: float


@dataclass
class SignTrack:
  track_id: int
  detections: list[SignDetection] = field(default_factory=list)
  confirmed_speed: int | None = None

  @property
  def last(self) -> SignDetection:
    return self.detections[-1]

  def best_vote(self) -> tuple[int, float, int, int]:
    votes: dict[int, float] = {}
    for d in self.detections:
      wt = max(d.bbox[2], 1) * max(d.total_score, 0.01)
      votes[d.speed_mph] = votes.get(d.speed_mph, 0.0) + wt
    best_spd = max(votes, key=lambda k: votes[k])
    best_det = max(self.detections, key=lambda d: d.bbox[2] * d.total_score)
    return best_spd, best_det.total_score, len(self.detections), max(d.bbox[2] for d in self.detections)


class SignTracker:
  """Multi-frame temporal track voting to reject single-frame noise."""

  def __init__(self, max_gap_s: float = 0.90):
    self.max_gap_s = max_gap_s
    self.tracks: list[SignTrack] = []
    self._next_id = 1

  def update(self, detections: list[SignDetection], now_mono: float) -> list[tuple[int, float, int, int]]:
    """Feed detections for a frame; returns list of newly confirmed (speed_mph, conf, frames, max_w)."""
    # Prune stale tracks
    self.tracks = [tr for tr in self.tracks if (now_mono - tr.last.t_mono) <= self.max_gap_s * 2.5]

    confirmed: list[tuple[int, float, int, int]] = []
    for d in detections:
      cx = d.bbox[0] + d.bbox[2] * 0.5
      cy = d.bbox[1] + d.bbox[3] * 0.5
      matched: SignTrack | None = None
      for tr in reversed(self.tracks):
        if (d.t_mono - tr.last.t_mono) > self.max_gap_s:
          continue
        lcx = tr.last.bbox[0] + tr.last.bbox[2] * 0.5
        lcy = tr.last.bbox[1] + tr.last.bbox[3] * 0.5
        if math.hypot(cx - lcx, cy - lcy) < max(200.0, d.bbox[2] * 3.5):
          matched = tr
          break
      if matched is None:
        matched = SignTrack(track_id=self._next_id, detections=[d])
        self._next_id += 1
        self.tracks.append(matched)
      else:
        matched.detections.append(d)

      spd, conf, n_frames, max_w = matched.best_vote()
      best_hdr = max(x.hdr_score for x in matched.detections)
      best_dig = max(0.5 * (x.left_score + x.right_score) for x in matched.detections)
      is_confirmed = (
        n_frames >= 2
        or (max_w >= 44 and best_hdr >= 0.45 and best_dig >= 0.72)
      )
      if is_confirmed and matched.confirmed_speed != spd:
        matched.confirmed_speed = spd
        confirmed.append((spd, conf, n_frames, max_w))

    return confirmed


class SpeedSignDetector:
  """Pure NumPy + Pillow US MUTCD R2-1 Speed Limit sign detector."""

  def __init__(self):
    self.hdr_templates: list[tuple[np.ndarray, float]] = []
    for f_hdr in _load_fonts(13):
      for y1, y2 in ((14, 29), (16, 31)):
        img = Image.new("L", (NORM_W, NORM_H), 255)
        d = ImageDraw.Draw(img)
        for text, cy in (("SPEED", y1), ("LIMIT", y2)):
          bbox = d.textbbox((0, 0), text, font=f_hdr)
          tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
          d.text(((NORM_W - tw) / 2 - bbox[0], cy - th / 2 - bbox[1]), text, fill=0, font=f_hdr)
        patch = np.asarray(img, dtype=np.float32)[5:38, 6:58]
        self.hdr_templates.append(_prep_template(patch))

    self.digit_templates: dict[int, list[tuple[np.ndarray, float]]] = {}
    fonts = _load_fonts(56)
    for dig in range(10):
      tpls: list[tuple[np.ndarray, float]] = []
      for f in fonts:
        t = _render_digit_canonical(str(dig), f)
        tpls.append(_prep_template(t))
        blur_t = np.asarray(Image.fromarray(t.astype(np.uint8), mode="L").filter(ImageFilter.GaussianBlur(radius=0.8)), dtype=np.float32)
        tpls.append(_prep_template(blur_t))
      self.digit_templates[dig] = tpls

  def _score_digit(self, patch: np.ndarray, allowed: list[int]) -> tuple[int, float, float]:
    scores = []
    for d in allowed:
      s = max(_ncc_shift(patch, tz, tn, max_shift=2) for tz, tn in self.digit_templates[d])
      scores.append((s, d))
    scores.sort(reverse=True)
    return scores[0][1], scores[0][0], scores[1][0] if len(scores) > 1 else 0.0

  def _deskew_gray(self, y_full: np.ndarray, bx: int, by: int, bw: int, bh: int,
                   local_mask_small: np.ndarray, step: int, rx0: int, ry0: int) -> np.ndarray:
    """Estimate small signpost tilt via PCA on proposal mask pixels and deskew with Pillow."""
    sx0 = max(0, (bx - rx0) // step)
    sy0 = max(0, (by - ry0) // step)
    sx1 = min(local_mask_small.shape[1], (bx + bw - rx0 + step - 1) // step)
    sy1 = min(local_mask_small.shape[0], (by + bh - ry0 + step - 1) // step)
    sub = local_mask_small[sy0:sy1, sx0:sx1]
    ys, xs = np.nonzero(sub)
    angle_deg = 0.0
    if len(xs) >= 12:
      pts = np.column_stack((xs.astype(np.float64), ys.astype(np.float64)))
      pts -= pts.mean(axis=0)
      cov = (pts.T @ pts) / max(len(pts), 1)
      eigvals, eigvecs = np.linalg.eigh(cov)
      # Principal axis (largest eigenvalue) should be vertical (0, 1) for upright sign
      major = eigvecs[:, 1]
      if major[1] < 0:
        major = -major
      angle_deg = math.degrees(math.atan2(major[0], major[1]))

    crop = y_full[by:by + bh, bx:bx + bw]
    if abs(angle_deg) <= 2.5 or abs(angle_deg) > 18.0:
      return crop

    H, W = y_full.shape
    pad = int(max(bw, bh) * 0.35)
    px0, py0 = max(0, bx - pad), max(0, by - pad)
    px1, py1 = min(W, bx + bw + pad), min(H, by + bh + pad)
    patch = y_full[py0:py1, px0:px1]
    cx, cy = (bx + bw * 0.5) - px0, (by + bh * 0.5) - py0
    rot_img = Image.fromarray(patch, mode="L").rotate(
      -angle_deg, resample=Image.Resampling.BICUBIC, center=(cx, cy)
    )
    rot = np.asarray(rot_img, dtype=np.uint8)
    ix0 = max(0, int(round(cx - bw * 0.5)))
    iy0 = max(0, int(round(cy - bh * 0.5)))
    ix1 = min(rot.shape[1], int(round(cx + bw * 0.5)))
    iy1 = min(rot.shape[0], int(round(cy + bh * 0.5)))
    if ix1 - ix0 < 12 or iy1 - iy0 < 16:
      return crop
    return rot[iy0:iy1, ix0:ix1]

  def detect_nv12(self, y_plane: np.ndarray, uv_plane: np.ndarray, t_mono: float) -> list[SignDetection]:
    """Run sign detection directly on VisionIPC NV12 Y (H, W) and interleaved UV (H//2, W)."""
    H, W = y_plane.shape
    rx0, rx1 = (int(W * 0.42) & ~1), (int(W * 0.99) & ~1)
    ry0, ry1 = (int(H * 0.08) & ~1), (int(H * 0.72) & ~1)

    # Scale step so working ROI is ~380x240 regardless of 1344x760 vs 1928x1208
    step = 2 if W <= 1500 else 3
    y_roi_s = y_plane[ry0:ry1:step, rx0:rx1:step]
    # Sample matching UV (UV is half-res: row y//2, U at even col (x & ~1), V at odd col)
    uv_ys = np.arange(ry0, ry1, step) // 2
    uv_xs = (np.arange(rx0, rx1, step) // 2) * 2
    u_roi_s = uv_plane[uv_ys[:, None], uv_xs[None, :]].astype(np.int16) - 128
    v_roi_s = uv_plane[uv_ys[:, None], uv_xs[None, :] + 1].astype(np.int16) - 128
    chroma_s = np.abs(u_roi_s) + np.abs(v_roi_s)

    return self._detect_from_yuv_roi(y_plane, y_roi_s, u_roi_s, v_roi_s, chroma_s, rx0, ry0, step, W, H, t_mono,
                                     uv_plane=uv_plane)

  def detect_rgb(self, frame_rgb: np.ndarray, t_mono: float) -> list[SignDetection]:
    """Run sign detection on an RGB uint8 frame (H, W, 3) — handy for offline video benchmarks."""
    r = frame_rgb[:, :, 0].astype(np.float32)
    g = frame_rgb[:, :, 1].astype(np.float32)
    b = frame_rgb[:, :, 2].astype(np.float32)
    y_plane = np.clip(0.299 * r + 0.587 * g + 0.114 * b, 0, 255).astype(np.uint8)
    H, W = y_plane.shape
    rx0, rx1 = int(W * 0.42), int(W * 0.99)
    ry0, ry1 = int(H * 0.08), int(H * 0.72)
    step = 2 if W <= 1500 else 3

    y_roi_s = y_plane[ry0:ry1:step, rx0:rx1:step]
    r_s = frame_rgb[ry0:ry1:step, rx0:rx1:step, 0].astype(np.int16)
    g_s = frame_rgb[ry0:ry1:step, rx0:rx1:step, 1].astype(np.int16)
    b_s = frame_rgb[ry0:ry1:step, rx0:rx1:step, 2].astype(np.int16)
    u_roi_s = ((-38 * r_s - 74 * g_s + 112 * b_s + 128) >> 8)
    v_roi_s = ((112 * r_s - 94 * g_s - 18 * b_s + 128) >> 8)
    chroma_s = np.abs(u_roi_s) + np.abs(v_roi_s)

    return self._detect_from_yuv_roi(y_plane, y_roi_s, u_roi_s, v_roi_s, chroma_s, rx0, ry0, step, W, H, t_mono,
                                     frame_rgb=frame_rgb)

  def _detect_from_yuv_roi(self, y_full: np.ndarray, y_roi_s: np.ndarray,
                           u_roi_s: np.ndarray, v_roi_s: np.ndarray, chroma_s: np.ndarray,
                           rx0: int, ry0: int, step: int, W: int, H: int, t_mono: float,
                           uv_plane: np.ndarray | None = None,
                           frame_rgb: np.ndarray | None = None) -> list[SignDetection]:
    is_night = float(np.mean(y_roi_s)) < 55.0
    chroma_max = 44 if is_night else 34
    y_min_global = 130 if is_night else 150
    y_min_local = 75 if is_night else 90

    mask_global = (y_roi_s >= y_min_global) & (chroma_s <= chroma_max)
    blur_r = max(8, int(round(25 / step)))
    local_mean = _box_mean_2d(y_roi_s, blur_r)
    mask_local = ((y_roi_s.astype(np.float32) - local_mean) >= 22.0) & (y_roi_s >= y_min_local) & (chroma_s <= chroma_max)

    scale_ref = W / 1344.0
    min_w_full = max(14, int(round(15 * scale_ref)))
    min_h_full = max(18, int(round(20 * scale_ref)))
    max_w_full = int(round(180 * scale_ref))
    max_h_full = int(round(230 * scale_ref))
    min_area_s = max(16, int(round(220 * (scale_ref ** 2) / (step * step))))
    max_area_s = int(round(38000 * (scale_ref ** 2) / (step * step)))

    cands: list[tuple[tuple[int, int, int, int], np.ndarray]] = []
    for raw_m in (mask_global, mask_local):
      m_clean = _morph_close_3x3(raw_m)
      comps = _connected_components_rle(m_clean, min_area=min_area_s, max_area=max_area_s)
      for sx, sy, sw, sh, area_s in comps:
        bw, bh = sw * step, sh * step
        if bw < min_w_full or bh < min_h_full or bw > max_w_full or bh > max_h_full:
          continue
        ar = bw / float(bh)
        if not (0.56 <= ar <= 0.96):
          continue
        if area_s / float(sw * sh) < 0.65:
          continue
        bx = rx0 + sx * step
        by = ry0 + sy * step
        bx = min(bx, W - bw)
        by = min(by, H - bh)
        cands.append(((bx, by, bw, bh), m_clean))

    if not cands:
      return []

    # Sort closest to ideal MUTCD 24x30 aspect ratio (0.78) and apply IoU NMS
    cands.sort(key=lambda item: abs(item[0][2] / float(item[0][3]) - 0.78))
    kept: list[tuple[tuple[int, int, int, int], np.ndarray]] = []
    for (bx, by, bw, bh), m_ref in cands:
      dup = False
      for (kx, ky, kw, kh), _ in kept:
        ix0, iy0 = max(bx, kx), max(by, ky)
        ix1, iy1 = min(bx + bw, kx + kw), min(by + bh, ky + kh)
        if ix1 > ix0 and iy1 > iy0:
          inter = (ix1 - ix0) * (iy1 - iy0)
          union = bw * bh + kw * kh - inter
          if inter / float(union) > 0.45:
            dup = True
            break
      if not dup:
        kept.append(((bx, by, bw, bh), m_ref))
        if len(kept) >= 16:
          break

    dets: list[SignDetection] = []
    for (bx, by, bw, bh), m_ref in kept:
      # Color purity check on inner box (reject yellow advisory & red signs before deskew/NCC)
      if not self._is_neutral_white_plate(bx, by, bw, bh, y_full, uv_plane=uv_plane, frame_rgb=frame_rgb):
        continue

      crop_y = self._deskew_gray(y_full, bx, by, bw, bh, m_ref, step, rx0, ry0)
      norm = np.asarray(Image.fromarray(crop_y, mode="L").resize((NORM_W, NORM_H), Image.Resampling.BICUBIC), dtype=np.float32)
      p5, p95 = np.percentile(norm, [5, 95])
      contrast = float(p95 - p5)
      if contrast < 42.0:
        continue
      norm = np.clip((norm - p5) / contrast * 255.0, 0.0, 255.0).astype(np.float32)

      # White plate check: interior must be predominantly white
      inner = norm[6:74, 6:58]
      if float(np.mean(inner > 175.0)) < 0.42:
        continue

      # Header multi-character transition check: "SPEED" / "LIMIT" produce >= 6 B/W transitions
      hdr_u8 = norm[5:38, 6:58].astype(np.uint8)
      _, hdr_bw = _otsu_threshold(hdr_u8)
      hdr_ink = float(np.mean(hdr_bw))
      if not (0.07 <= hdr_ink <= 0.48):
        continue
      row_trans = np.sum(np.abs(np.diff(hdr_bw.astype(np.int8), axis=1)), axis=1)
      if int(np.percentile(row_trans, 85)) < 6:
        continue

      # Header template NCC
      hdr_patch = norm[5:38, 6:58]
      hdr_score = max(_ncc_shift(hdr_patch, tz, tn, max_shift=4) for tz, tn in self.hdr_templates)
      if hdr_score < 0.28:
        continue

      # Split bottom into left & right digits
      pair = _extract_two_digits(norm)
      if pair is None:
        continue
      left_p, right_p = pair

      # Right digit must genuinely match 0 or 5 across all 0..9
      r_all_dig, r_all_s, _ = self._score_digit(right_p, list(range(10)))
      r_dig, r_score, r_sec = self._score_digit(right_p, [0, 5])
      if r_all_dig not in (0, 5) and (r_all_s - r_score) > 0.08:
        continue

      l_dig, l_score, l_sec = self._score_digit(left_p, [1, 2, 3, 4, 5, 6, 7])
      spd = l_dig * 10 + r_dig
      if spd < 15 or spd > 75:
        continue

      margin = min(l_score - l_sec, r_score - r_sec)
      total_score = 0.35 * hdr_score + 0.65 * (0.5 * (l_score + r_score))
      if l_score >= 0.48 and r_score >= 0.48 and total_score >= 0.48:
        dets.append(SignDetection(
          t_mono=t_mono,
          bbox=(bx, by, bw, bh),
          speed_mph=spd,
          hdr_score=hdr_score,
          left_score=l_score,
          right_score=r_score,
          margin=margin,
          total_score=total_score,
        ))

    return dets

  @staticmethod
  def _is_neutral_white_plate(bx: int, by: int, bw: int, bh: int, y_full: np.ndarray,
                              uv_plane: np.ndarray | None = None,
                              frame_rgb: np.ndarray | None = None) -> bool:
    iy0, iy1 = by + max(1, int(bh * 0.12)), by + max(2, int(bh * 0.88))
    ix0, ix1 = bx + max(1, int(bw * 0.12)), bx + max(2, int(bw * 0.88))
    if frame_rgb is not None:
      sub = frame_rgb[iy0:iy1, ix0:ix1].astype(np.float32)
      r, g, b = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
      v = np.maximum(np.maximum(r, g), b)
      bright = v >= np.percentile(v, 55)
      if int(np.sum(bright)) < 10:
        bright = np.ones_like(v, dtype=bool)
      mr, mg, mb = float(np.median(r[bright])), float(np.median(g[bright])), float(np.median(b[bright]))
    elif uv_plane is not None:
      sub_y = y_full[iy0:iy1:2, ix0:ix1:2].astype(np.float32)
      uv_ys = np.arange(iy0, iy1, 2) // 2
      uv_xs = (np.arange(ix0, ix1, 2) // 2) * 2
      sub_u = uv_plane[uv_ys[:, None], uv_xs[None, :]].astype(np.float32) - 128.0
      sub_v = uv_plane[uv_ys[:, None], uv_xs[None, :] + 1].astype(np.float32) - 128.0
      bright = sub_y >= np.percentile(sub_y, 55)
      if int(np.sum(bright)) < 6:
        bright = np.ones_like(sub_y, dtype=bool)
      my = float(np.median(sub_y[bright]))
      mu = float(np.median(sub_u[bright]))
      mv = float(np.median(sub_v[bright]))
      mr = max(0.0, my + 1.402 * mv)
      mg = max(0.0, my - 0.344136 * mu - 0.714136 * mv)
      mb = max(0.0, my + 1.772 * mu)
    else:
      return True

    yellow_idx = (0.5 * (mr + mg) - mb) / max(mr, mg, 1.0)
    red_idx = (mr - 0.5 * (mg + mb)) / max(mr, 1.0)
    return yellow_idx <= 0.24 and red_idx <= 0.22
