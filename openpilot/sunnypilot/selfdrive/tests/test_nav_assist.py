import tempfile
import time
import unittest
from pathlib import Path

from openpilot.sunnypilot.selfdrive.controls.lib.nav_assist import (
  PhoneNavSpeedController,
  compute_nav_fork_desire,
  compute_nav_slowdown_cap,
  read_phone_nav_maneuver,
  write_phone_nav_maneuver,
)


class TestNavAssist(unittest.TestCase):
  def test_shm_roundtrip_and_staleness(self):
    with tempfile.TemporaryDirectory() as td:
      p = Path(td) / "nav.json"
      payload = write_phone_nav_maneuver(
        {"active": True, "maneuver": "turn_right", "dist_m": 120.4, "road": "Highway 1", "text": "Turn right"},
        path=p,
      )
      got = read_phone_nav_maneuver(now_wall=payload["wall"] + 1.0, path=p, force=True)
      self.assertIsNotNone(got)
      self.assertEqual(got["maneuver"], "turn_right")
      self.assertEqual(got["dist_m"], 120.4)

      # Stale after 6 s
      self.assertIsNone(read_phone_nav_maneuver(now_wall=payload["wall"] + 7.5, path=p, force=True))

      # Inactive clears immediately
      payload2 = write_phone_nav_maneuver({"active": False, "maneuver": "none", "dist_m": 0}, path=p)
      self.assertIsNone(read_phone_nav_maneuver(now_wall=payload2["wall"] + 0.1, path=p, force=True))

  def test_slowdown_cap_and_rate_limiting(self):
    # Turn right at 18 m buffer hits 7.5 m/s apex (~17 mph)
    v_cap, a_comf = compute_nav_slowdown_cap("turn_right", 18.0)
    self.assertAlmostEqual(v_cap, 7.5, places=2)
    self.assertLess(a_comf, 0.0)

    # Keep right on highway does NOT slow down
    v_keep, _ = compute_nav_slowdown_cap("keep_right", 80.0)
    self.assertIsNone(v_keep)

    # Rate-limited slowdown seeds from min(v_ego, v_current_target) and descends smoothly
    ctrl = PhoneNavSpeedController(dt=0.05)
    active, v1, _ = ctrl.update(True, True, False, 20.0, 22.0, {"maneuver": "turn_right", "dist_m": 30.0})
    self.assertTrue(active)
    self.assertLess(v1, 20.0)
    self.assertGreater(v1, 19.8)  # smooth 1.15 m/s^2 max descent per 50ms tick

    # Highway exit ramp at 0.2 mi (322 m) activates slowdown cap cleanly (~27.3 m/s < 31.3 m/s 70 mph)
    v_ramp, _ = compute_nav_slowdown_cap("ramp_right", 322.0)
    self.assertIsNotNone(v_ramp)
    self.assertLess(v_ramp, 28.0)
    self.assertIsNone(compute_nav_slowdown_cap("ramp_right", 600.0)[0])

    # Re-triggering while already slowed (25 mph ego, 70 mph cruise) must NEVER spike back up to cruise
    ctrl_ramp = PhoneNavSpeedController(dt=0.05)
    act_r, v_r, _ = ctrl_ramp.update(True, True, False, 11.4, 31.3, {"maneuver": "turn_right", "dist_m": 40.0})
    self.assertTrue(act_r)
    self.assertLessEqual(v_r, 11.4)

    # Transient dropout mid-exit holds cap for 2.0 s then ramps smoothly back up instead of snapping to cruise
    ctrl_drop = PhoneNavSpeedController(dt=0.5)
    ctrl_drop.update(True, True, False, 22.0, 31.3, {"maneuver": "ramp_right", "dist_m": 120.0})
    v_before_drop = ctrl_drop.v_target
    act_h, v_h, _ = ctrl_drop.update(True, True, False, 22.0, 31.3, None)
    self.assertTrue(act_h)
    self.assertAlmostEqual(v_h, v_before_drop, places=2)
    # After 2.0 s hold, ramps up gently rather than jumping instantly to 31.3
    for _ in range(5):
      act_h, v_h, _ = ctrl_drop.update(True, True, False, 22.0, 31.3, None)
    self.assertTrue(act_h)
    self.assertGreater(v_h, v_before_drop)
    self.assertLess(v_h, 31.3)

    # Slowdown-only invariant: if already slower than cap, does not activate
    ctrl.reset()
    active2, v2, _ = ctrl.update(True, True, False, 6.0, 6.0, {"maneuver": "turn_right", "dist_m": 100.0})
    self.assertFalse(active2)
    self.assertEqual(v2, 6.0)

    # Disabled or gas override releases immediately (even during release hold)
    active3, v3, _ = ctrl_drop.update(True, True, True, 22.0, 31.3, None)
    self.assertFalse(active3)
    self.assertEqual(v3, 31.3)

  def test_fork_bias_guards(self):
    # Highway keep_right >= 55 mph activates out to 500 m (0.3 mi = 483 m works!)
    self.assertEqual(compute_nav_fork_desire(31.3, "keep_right", 120.0, False, False), "keepRight")
    self.assertEqual(compute_nav_fork_desire(31.3, "ramp_right", 483.0, False, False), "keepRight")
    self.assertEqual(compute_nav_fork_desire(25.0, "ramp_left", 90.0, False, False), "keepLeft")
    # Never on city turns
    self.assertEqual(compute_nav_fork_desire(25.0, "turn_right", 90.0, False, False), "none")
    # Never below 25 mph
    self.assertEqual(compute_nav_fork_desire(8.0, "keep_right", 90.0, False, False), "none")
    # Never when driver blinker is on
    self.assertEqual(compute_nav_fork_desire(25.0, "keep_right", 90.0, True, False), "none")
    # Low-speed (35 mph) stays capped at 200 m; highway (70 mph) caps at 500 m; past (< 10 m) is none
    self.assertEqual(compute_nav_fork_desire(15.0, "keep_right", 250.0, False, False), "none")
    self.assertEqual(compute_nav_fork_desire(31.3, "keep_right", 550.0, False, False), "none")
    self.assertEqual(compute_nav_fork_desire(25.0, "keep_right", 5.0, False, False), "none")


if __name__ == "__main__":
  unittest.main()
