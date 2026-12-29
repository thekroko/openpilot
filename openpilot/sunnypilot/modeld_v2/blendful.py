"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import re
import numpy as np

from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.realtime import DT_MDL
from openpilot.sunnypilot.modeld_v2.constants import ModelConstants

LANE_WIDTH_DEFAULT = 3.6  # m
LANE_WIDTH_CLIP = (2.8, 4.5)  # m
LOOKAHEAD_TIME = 1.5  # s
MIN_LOOKAHEAD = 10.0  # m
MIN_SPEED = 5.0  # m/s
LINE_STD = (0.2, 0.6)
POINT_STD = 0.1
YIELD = (0.2, 0.45)
X_IDXS = np.array(ModelConstants.X_IDXS)

# Single-lane two-way rural road detector (double-yellow center line + outer fog line)
TWO_WAY_MIN_SPEED = 6.70  # m/s (15 mph; handles slow traffic behind lead cars cleanly)
TWO_WAY_MIN_LINE_PROB = 0.65
TWO_WAY_MAX_OUTER_RIGHT_PROB = 0.35
TWO_WAY_LANE_WIDTH_RANGE = (2.3, 3.7)  # m
TWO_WAY_RIGHT_EDGE_GAP_RANGE = (0.10, 3.60)  # m (allows wide paved bike shoulders; white-line interstates rejected by double-yellow check)
TWO_WAY_LEFT_EDGE_GAP_RANGE = (1.8, 6.5)  # m (single oncoming lane + left shoulder)
TWO_WAY_ON_S = 2.5
TWO_WAY_HOLD_S = 6.0
DOUBLE_YELLOW_MIN_DU = 5.0
DOUBLE_YELLOW_MIN_DV = 1.5
DOUBLE_YELLOW_MIN_CHROMA = 10.0
DOUBLE_YELLOW_MIN_LUMA = 18.0
DOUBLE_YELLOW_MIN_CONT = 0.50
_INTERSTATE_RE = re.compile(
  r'(?i)(?:\bI[- ]?\d+\b|\binterstate\b|\bturnpike\b|\bthruway\b|\bexpressway\b|\bparkway\b|\bfreeway\b)'
)


def is_interstate_road(road_name: str) -> bool:
  return bool(road_name and _INTERSTATE_RE.search(road_name))


def detect_double_yellow_center_line(y_plane: np.ndarray, uv_plane: np.ndarray,
                                     model_output: dict[str, np.ndarray],
                                     cam_from_calib: np.ndarray) -> bool:
  """Check NV12 Y/UV planes along modelV2's left ego line for a continuous (double) yellow center line.

  Compares U/V chroma along laneLines[1] (x = 6.5..27.5 m) against same-row ego-lane asphalt so it
  remains robust across dry daylight, wet rain glare, and nighttime headlights while rejecting white
  lane dividers (du ~ 0) and dashed passing zones (~25% longitudinal continuity).
  """
  lane_lines = model_output.get('lane_lines')
  if lane_lines is None or lane_lines.shape[1] < 3 or lane_lines.shape[2] < 10 or lane_lines.shape[3] < 2:
    return False
  h, w = y_plane.shape[:2]
  if h < 16 or w < 16 or uv_plane.shape[0] < (h // 2) or uv_plane.shape[1] < w:
    return False

  u_plane = uv_plane[:, 0::2]
  v_plane = uv_plane[:, 1::2]
  uh, uw = u_plane.shape[:2]

  y_left = lane_lines[0, 1, :, 0]
  z_left = lane_lines[0, 1, :, 1]
  y_right = lane_lines[0, 2, :, 0]
  n_x = min(12, len(X_IDXS), lane_lines.shape[2])

  hits = 0
  valid = 0
  near_hits = 0
  near_valid = 0
  for idx in range(6, n_x):
    x0 = float(X_IDXS[idx])
    if x0 < 6.5 or x0 > 23.0:
      continue
    yl = float(y_left[idx])
    zl = float(z_left[idx])
    yr = float(y_right[idx])
    if not (np.isfinite(yl) and np.isfinite(zl) and np.isfinite(yr)) or (yr - yl) < 2.0:
      continue

    pts = np.array([
      [x0, yl, zl],
      [x0, yl - 0.42, zl],
      [x0, yl + 0.42, zl],
      [x0, yl + 0.65, zl],
      [x0, yr - 0.65, zl],
    ], dtype=np.float32)
    proj = cam_from_calib @ pts.T
    if np.any(proj[2] <= 0.1):
      continue
    us = proj[0] / proj[2]
    vc = int(round(float(proj[1, 0] / proj[2, 0])))
    if not (2 <= vc < h - 2):
      continue

    u1, u2 = sorted((max(0, min(w - 1, int(us[1]))), max(0, min(w - 1, int(us[2])))))
    a1, a2 = sorted((max(0, min(w - 1, int(us[3]))), max(0, min(w - 1, int(us[4])))))
    if (u2 - u1) < 4 or (a2 - a1) < 6:
      continue

    cu1 = max(0, u1 // 2)
    cu2 = min(uw, max(cu1 + 1, u2 // 2))
    ca1 = max(0, a1 // 2)
    ca2 = min(uw, max(ca1 + 1, a2 // 2))
    cv = min(uh - 1, vc // 2)
    if cu2 <= cu1 or ca2 <= ca1:
      continue

    valid += 1
    if x0 <= 19.0:
      near_valid += 1

    ua = float(np.median(u_plane[cv, ca1:ca2]))
    va = float(np.median(v_plane[cv, ca1:ca2]))
    u_s = u_plane[cv, cu1:cu2].astype(np.float32)
    v_s = v_plane[cv, cu1:cu2].astype(np.float32)
    y_c = y_plane[vc - 1:vc + 2, cu1 * 2:cu2 * 2:2].mean(axis=0)
    n = min(len(u_s), len(v_s), len(y_c))
    if n <= 0:
      continue
    du = ua - u_s[:n]
    dv = v_s[:n] - va
    if bool(np.any((du >= DOUBLE_YELLOW_MIN_DU) & (dv >= DOUBLE_YELLOW_MIN_DV)
                   & ((du + dv) >= DOUBLE_YELLOW_MIN_CHROMA) & (y_c[:n] >= DOUBLE_YELLOW_MIN_LUMA))):
      hits += 1
      if x0 <= 19.0:
        near_hits += 1

  if valid < 3:
    return False
  cont = hits / valid
  near_cont = (near_hits / near_valid) if near_valid >= 2 else cont
  return bool(cont >= DOUBLE_YELLOW_MIN_CONT or (near_valid >= 3 and near_cont >= 0.60 and cont >= 0.40))


class TwoWayRoadDetector:
  """Detect single-lane two-way highways with a double-yellow center line and outer fog line.

  Combines modelV2 two-way geometry with NV12 yellow-line continuity so Blendful activates only
  on double-yellow two-way highways and stays off on interstates, multi-lane white-line roads,
  dashed passing zones, and unmarked streets.
  """

  def __init__(self, dt: float = DT_MDL):
    self.dt = dt
    self.active = False
    self._on_time = 0.0
    self._off_time = 0.0

  def reset(self) -> None:
    self.active = False
    self._on_time = 0.0
    self._off_time = 0.0

  def update(self, model_output: dict[str, np.ndarray], v_ego: float, road_name: str = "",
             double_yellow: bool = True) -> bool:
    if is_interstate_road(road_name):
      self.reset()
      return False

    matched = False
    if double_yellow and v_ego >= TWO_WAY_MIN_SPEED:
      lane_lines = model_output.get('lane_lines')
      lane_probs = model_output.get('lane_lines_prob')
      road_edges = model_output.get('road_edges')
      if lane_lines is not None and lane_probs is not None and road_edges is not None:
        lines = lane_lines[0, :, :, 0]
        probs = lane_probs[0, 1::2]
        edges = road_edges[0, :, :, 0]
        if lines.shape[0] >= 4 and probs.shape[0] >= 4 and edges.shape[0] >= 2 and lines.shape[1] > 0:
          idx = min(4, lines.shape[1] - 1)
          p_left = float(probs[1])
          p_right = float(probs[2])
          p_outer_right = float(probs[3])
          if p_left >= TWO_WAY_MIN_LINE_PROB and p_right >= TWO_WAY_MIN_LINE_PROB and p_outer_right < TWO_WAY_MAX_OUTER_RIGHT_PROB:
            y_l = float(lines[1, idx])
            y_r = float(lines[2, idx])
            re_l = float(edges[0, idx])
            re_r = float(edges[1, idx])
            lane_w = y_r - y_l
            r_gap = re_r - y_r
            l_gap = y_l - re_l
            matched = (
              TWO_WAY_LANE_WIDTH_RANGE[0] <= lane_w <= TWO_WAY_LANE_WIDTH_RANGE[1]
              and TWO_WAY_RIGHT_EDGE_GAP_RANGE[0] <= r_gap <= TWO_WAY_RIGHT_EDGE_GAP_RANGE[1]
              and TWO_WAY_LEFT_EDGE_GAP_RANGE[0] <= l_gap <= TWO_WAY_LEFT_EDGE_GAP_RANGE[1]
            )

    if matched:
      self._off_time = 0.0
      self._on_time = min(self._on_time + self.dt, TWO_WAY_ON_S)
      if self._on_time >= TWO_WAY_ON_S - 1e-6:
        self.active = True
    elif self.active:
      self._off_time += self.dt
      if self._off_time >= TWO_WAY_HOLD_S - 1e-6:
        self.reset()
    else:
      self._on_time = max(0.0, self._on_time - 2.0 * self.dt)

    return self.active


class Blendful:
  def __init__(self):
    self.lane_width = FirstOrderFilter(LANE_WIDTH_DEFAULT, 10.0, DT_MDL, initialized=False)
    self.line_gone = FirstOrderFilter(np.zeros(2), 2.0, DT_MDL)
    self.line_probs_slow = FirstOrderFilter(np.zeros(2), 3.0, DT_MDL)
    self.line_probs = FirstOrderFilter(np.zeros(2), 0.5, DT_MDL)
    self.usual_offset = FirstOrderFilter(0.0, 10.0, DT_MDL, initialized=False)
    self.going_around = False
    self.since_turning = 0.0
    self.trust = 0.0
    self.line_trust = 0.0
    self.dk = 0.0 # delta kappa; difference between lane center and model plan
    self.l_prob = 0.0
    self.r_prob = 0.0
    self.model_curvature = 0.0
    self.smooth = 0.0 # smooths the correction target below .53 lat accel
    self.curvature = 0.0

  def update(self, model_output: dict[str, np.ndarray], v_ego: float, active: bool, model_curvature: float, enabled: bool = True) -> float:
    self.l_prob = self.r_prob = 0.0
    self.model_curvature = model_curvature
    if not enabled:
      if self.curvature or self.trust:
        self.__init__()
      return 0.0
    fading = not active or v_ego < MIN_SPEED
    if fading:
      self.trust = self.line_trust = 0.0
      self.usual_offset.initialized = False
      self.lane_width.initialized = False
      self.going_around = False
    target = 0.0 if fading else self._target(model_output, v_ego, model_curvature)
    target = self.smooth = self.smooth + (target - self.smooth) * DT_MDL / (DT_MDL + np.interp(abs(model_curvature) * v_ego ** 2, [0.18, 0.53], [0.5, 0.0]))
    build = 0.5 / max(v_ego, 1.0) ** 2 * DT_MDL  # jerk over 1 second
    release = (0.5 if fading else 2.0) / max(v_ego, 1.0) ** 2 * DT_MDL  # lets go fast, but past zero it builds like any other pull
    k = self.curvature
    self.curvature = float(np.clip(target, max(k - release, -build) if k > 0 else k - build, min(k + release, build) if k < 0 else k + build))
    return self.curvature

  def _target(self, model_output: dict[str, np.ndarray], v_ego: float, model_curvature: float) -> float:
    lookahead = max(v_ego * LOOKAHEAD_TIME, MIN_LOOKAHEAD)
    lines = model_output['lane_lines'][0, :, :, 0]
    stds = model_output['lane_lines_stds'][0, :, :, 0]

    lone_weight = np.interp(abs(model_curvature) * v_ego ** 2, [0.18, 0.53], [0.5, 1.0])  # 0.5 on straights, 1.0 in curves
    probs = self.line_probs.update(model_output['lane_lines_prob'][0, 1::2][1:3])
    absent = (probs < 0.3) & (lone_weight > 0.5)
    gone = self.line_gone.update((model_output['lane_lines_prob'][0, 1::2][1:3] < 0.3).astype(float))
    missing = np.where(absent, 1.0, gone)
    dropping = bool(np.any((probs < 0.6 * self.line_probs_slow.update(model_output['lane_lines_prob'][0, 1::2][1:3])) & ~absent))
    l_prob = float(probs[0] * np.interp(np.interp(0.5 * lookahead, X_IDXS, stds[1]), LINE_STD, [1.0, 0.0]))
    r_prob = float(probs[1] * np.interp(np.interp(0.5 * lookahead, X_IDXS, stds[2]), LINE_STD, [1.0, 0.0]))
    self.l_prob, self.r_prob = l_prob, r_prob
    # one line steadily on its own still centers at lone_weight. a line that is disappearing gives control back to laneless
    if missing[1] > 0.8 and l_prob > 0.5:
      lane_trust = l_prob * lone_weight
    elif missing[0] > 0.8 and r_prob > 0.5:
      lane_trust = r_prob * lone_weight
    elif dropping:
      lane_trust = min(l_prob, r_prob)
    else:
      lane_trust = l_prob + r_prob - l_prob * r_prob
    if lone_weight > 0.5 and lane_trust < self.line_trust:
      lane_trust = self.line_trust + (lane_trust - self.line_trust) * DT_MDL / (lone_weight - 0.5 + DT_MDL)
    self.line_trust = lane_trust
    if lane_trust <= 0.0:
      self.trust = 0.0
      return 0.0
    if l_prob + r_prob <= 0.0:  # keep the last fit while trust lets go
      self.trust = min(self.trust, lane_trust)
      return float(self.trust * self.dk)

    win = (X_IDXS >= 0.5 * lookahead) & (X_IDXS <= 1.5 * lookahead)
    x = X_IDXS[win]
    half_width = self.lane_width.x / 2
    if l_prob * r_prob > 0.5:
      width = np.interp(lookahead, X_IDXS, lines[2]) - np.interp(lookahead, X_IDXS, lines[1])
      self.lane_width.update(float(np.clip(width, *LANE_WIDTH_CLIP)))
      half_width = np.clip(lines[2, win] - lines[1, win], *LANE_WIDTH_CLIP) / 2
    l_var = stds[1, win] ** 2 / max(l_prob, 1e-4)
    r_var = stds[2, win] ** 2 / max(r_prob, 1e-4)
    center = (r_var * (lines[1, win] + half_width) + l_var * (lines[2, win] - half_width)) / (l_var + r_var)
    weight = 1.0 / (l_var * r_var / (l_var + r_var) + POINT_STD ** 2)

    # Fit curvature to place the plant in center: e ~ dk x^2 / 2
    plan_x = np.interp(x, model_output['plan'][0, :, 0], model_output['plan'][0, :, 1])
    plan_share = np.interp(abs(model_curvature) * lookahead ** 2 / 2, [0.5, 2.0], [0.3, 0.5]) # up to 50% plan y vs curvature parabola in sharp curves
    error = np.clip(center - ((1 - plan_share) * model_curvature * x ** 2 / 2 + plan_share * plan_x), -1.0, 1.0)
    dk = 2.0 * np.sum(weight * error * x ** 2) / np.sum(weight * x ** 4)

    # A model planning to end up further from its usual spot in the lane than the plant is now is likely going around something
    hw_now = np.clip(lines[2, 0] - lines[1, 0], *LANE_WIDTH_CLIP) / 2 if l_prob * r_prob > 0.5 else self.lane_width.x / 2
    center_now = (l_prob * (lines[1, 0] + hw_now) + r_prob * (lines[2, 0] - hw_now)) / (l_prob + r_prob)
    plan_y = np.interp(lookahead, model_output['plan'][0, :, 0], model_output['plan'][0, :, 1])
    offset = plan_y - np.interp(lookahead, x, center)
    if min(gone) > 0.5:  # both lines gone: turns, intersections, relearn ideal model position
      self.usual_offset.initialized = False
    usual = self.usual_offset.x if self.usual_offset.initialized else offset
    swerve = abs(offset - usual) - 0.25 * abs(model_curvature) * lookahead ** 2 / 2
    away = swerve - abs(-center_now - usual)
    lane_curvature = 2.0 * np.polyfit(x, center, 2)[0]
    inside_curve = abs(lane_curvature) * lookahead ** 2 / 2 > 0.1 and (offset - usual) * lane_curvature > 0
    self.since_turning = 0.0 if abs(model_curvature) * lookahead ** 2 / 2 > 0.5 else self.since_turning + DT_MDL
    if inside_curve:
      self.going_around = False
    elif away > YIELD[0] and self.since_turning > 2.0:
      self.going_around = True
    elif swerve < YIELD[0] / 2:
      self.going_around = False
    self.usual_offset.update_alpha(20.0 if self.going_around else 10.0)
    self.usual_offset.update(offset)

    if inside_curve:
      lane_trust *= np.interp(abs(offset) - abs(center_now) - 0.25 * abs(model_curvature) * lookahead ** 2 / 2, (0.5, 1.0), [1.0, 0.0])
    else:
      lane_trust *= np.interp(swerve, (YIELD[0] / 2, YIELD[0]), [1.0, 0.0]) if self.going_around else np.interp(away, YIELD, [1.0, 0.0])

    if lane_trust < self.trust:
      dk = float(np.clip(dk, min(self.dk, 0.0), max(self.dk, 0.0)))
    self.trust = lane_trust if lane_trust < self.trust else self.trust + (lane_trust - self.trust) * DT_MDL / (1.5 + DT_MDL)
    self.dk = dk
    return float(self.trust * dk)
