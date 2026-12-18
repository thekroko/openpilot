"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

from enum import IntFlag


class SubaruSafetyFlagsSP:
  STOP_AND_GO = 1
  ICBM = 2
  HYBRID_LONG = 4
  LIVE_LONG_SWITCH = 8


class SubaruFlagsSP(IntFlag):
  STOP_AND_GO = 1
  STOP_AND_GO_MANUAL_PARKING_BRAKE = 2
  HYBRID_LONG = 4
  EYESIGHT_BRAKE_GUARD = 8
  LIVE_LONG_SWITCH = 16
