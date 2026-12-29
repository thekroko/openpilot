"""
Copyright (c) 2021-, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Tracks why sunnypilot is slowing down for non-lead reasons (curve ahead via SCC-V/SCC-M,
or a new lower speed limit via SLA), adapted from tjinp20/c4-screens.
"""
from enum import Enum

from openpilot.common.constants import CV


class Why(Enum):
  CURVE = "curve"
  LIMIT = "limit"


class Slowdown:
  """Why sunnypilot is slowing down for something other than a car ahead."""
  NOTICEABLE = 1.0 * CV.MPH_TO_MS  # less than 1 mph below current/set speed is not slowing down
  AFTER = 0.4  # seconds curve slowdown must persist before showing
  AT_LEAST = 3.0  # minimum display time so the note can be read cleanly
  LIMIT_AT_MOST = 12.0

  def __init__(self):
    self.why: Why | None = None
    self.age = 0.0
    self._shown_since = 0.0
    self._curve_since: float | None = None
    self._limit_since: float | None = None
    self._last_limit: float | None = None

  def clear(self) -> None:
    self.__init__()

  def update(self, now: float, for_curve: bool, target: float, speed: float, set_speed: float, held_limit: float | None) -> None:
    slower = target < min(speed, set_speed) - self.NOTICEABLE
    if not for_curve:
      self._curve_since = None
    elif self._curve_since is None and slower:
      self._curve_since = now
    curve = self._curve_since is not None and now - self._curve_since >= self.AFTER

    if held_limit is not None:
      if (self._last_limit is None or held_limit < self._last_limit - self.NOTICEABLE) and speed > held_limit + self.NOTICEABLE:
        self._limit_since = now
      elif self._last_limit is not None and held_limit > self._last_limit + self.NOTICEABLE:
        self._limit_since = None
      self._last_limit = held_limit
      if self._limit_since is not None and (speed <= held_limit + self.NOTICEABLE or now - self._limit_since > self.LIMIT_AT_MOST):
        self._limit_since = None
    else:
      self._limit_since = None
      self._last_limit = None

    wanted = Why.CURVE if curve else Why.LIMIT if self._limit_since is not None else None
    if wanted is not None and wanted != self.why:
      self.why, self._shown_since = wanted, now
    elif wanted is None and self.why is not None and now - self._shown_since >= self.AT_LEAST:
      self.why = None
    self.age = now - self._shown_since if self.why is not None else 0.0
