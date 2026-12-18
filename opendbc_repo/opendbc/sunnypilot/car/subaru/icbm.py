"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from enum import IntEnum

from opendbc.car import structs
from opendbc.car.can_definitions import CanData
from opendbc.car.subaru import subarucan
from opendbc.car.subaru.values import CanBus, SubaruFlags
from opendbc.sunnypilot.car.intelligent_cruise_button_management_interface_base import IntelligentCruiseButtonManagementInterfaceBase
from opendbc.sunnypilot.car.subaru.values_ext import SubaruFlagsSP

SendButtonState = structs.IntelligentCruiseButtonManagement.SendButtonState

# 20 Hz ES_Distance cadence (50 ms/tick)
SHORT_TAP_FRAMES = 2       # 100 ms hold -> ±5 mph snap on release (verified on 2020 Ascent: 50-100 ms)
COOLDOWN_FRAMES = 5        # 250 ms cooldown after release so ECM 0x241 settles & avoids stuck-switch faults
MAX_LONG_HOLD_FRAMES = 50  # 2.5 s max continuous hold (~3x 1-mph steps at ~750 ms each)


def snap_up_5(speed: int) -> int:
  return ((speed // 5) + 1) * 5


def snap_down_5(speed: int) -> int:
  return ((speed - 1) // 5) * 5


class PulseState(IntEnum):
  IDLE = 0
  SHORT_TAP = 1
  LONG_HOLD = 2
  COOLDOWN = 3


class IntelligentCruiseButtonManagementInterface(IntelligentCruiseButtonManagementInterfaceBase):
  def __init__(self, CP: structs.CarParams, CP_SP: structs.CarParamsSP):
    super().__init__(CP, CP_SP)
    self.pulse_state = PulseState.IDLE
    self.active_button = SendButtonState.none
    self.pulse_frames = 0
    self.cooldown_frames = 0

  @property
  def icbm_enabled(self) -> bool:
    # Evaluated dynamically because card.py calls setup_interfaces() (which sets
    # CP_SP.pcmCruiseSpeed = False / LIVE_LONG_SWITCH) *after* CarController.__init__ runs inside get_car().
    live_icbm = bool(self.CP.openpilotLongitudinalControl and (self.CP_SP.flags & SubaruFlagsSP.LIVE_LONG_SWITCH))
    return (
      ((not self.CP_SP.pcmCruiseSpeed and not self.CP.openpilotLongitudinalControl) or live_icbm)
      and not (self.CP.flags & (SubaruFlags.PREGLOBAL | SubaruFlags.GLOBAL_GEN2 | SubaruFlags.HYBRID))
    )

  def reset_icbm(self, cooldown: bool = False) -> None:
    self.active_button = SendButtonState.none
    self.pulse_frames = 0
    if cooldown:
      self.pulse_state = PulseState.COOLDOWN
      self.cooldown_frames = COOLDOWN_FRAMES
    else:
      self.pulse_state = PulseState.IDLE
      self.cooldown_frames = 0

  def _step_button_state(self, CS, CC_SP, pcm_cancel_cmd: bool) -> tuple[int | None, int | None]:
    es_dist = CS.es_distance_msg
    driver_pressed = bool(es_dist.get("Cruise_Set", 0) or es_dist.get("Cruise_Resume", 0) or es_dist.get("Cruise_Cancel", 0))

    if pcm_cancel_cmd or not CS.out.cruiseState.enabled:
      self.reset_icbm(cooldown=False)
      return None, None

    if driver_pressed:
      self.reset_icbm(cooldown=True)
      return None, None

    icbm = CC_SP.intelligentCruiseButtonManagement
    req = icbm.sendButton
    cur = int(CS.cruise_set_speed_cluster)
    target = round(icbm.vTarget)

    if self.pulse_state == PulseState.COOLDOWN:
      self.cooldown_frames -= 1
      if self.cooldown_frames <= 0:
        self.pulse_state = PulseState.IDLE
      return 0, 0

    if self.pulse_state == PulseState.SHORT_TAP:
      if self.pulse_frames >= SHORT_TAP_FRAMES:
        self.reset_icbm(cooldown=True)
        return 0, 0
      self.pulse_frames += 1
      return (0, 1) if self.active_button == SendButtonState.increase else (1, 0)

    if self.pulse_state == PulseState.LONG_HOLD:
      still_needed = (
        req == self.active_button
        and cur > 0
        and ((self.active_button == SendButtonState.increase and cur < target)
             or (self.active_button == SendButtonState.decrease and cur > target))
      )
      if not still_needed or self.pulse_frames >= MAX_LONG_HOLD_FRAMES:
        self.reset_icbm(cooldown=True)
        return 0, 0
      self.pulse_frames += 1
      return (0, 1) if self.active_button == SendButtonState.increase else (1, 0)

    # IDLE: choose short tap (±5 mph snap) when it won't overshoot target, else long hold (±1 mph)
    if cur > 0 and target > 0:
      if req == SendButtonState.increase and target > cur:
        self.active_button = SendButtonState.increase
        self.pulse_frames = 1
        self.pulse_state = PulseState.SHORT_TAP if snap_up_5(cur) <= target else PulseState.LONG_HOLD
        return 0, 1

      if req == SendButtonState.decrease and target < cur:
        self.active_button = SendButtonState.decrease
        self.pulse_frames = 1
        self.pulse_state = PulseState.SHORT_TAP if snap_down_5(cur) >= target else PulseState.LONG_HOLD
        return 1, 0

    return None, None

  def update_icbm(self, CS, CC_SP, packer, frame: int, pcm_cancel_cmd: bool) -> list[CanData]:
    if not self.icbm_enabled:
      return []

    if frame % 5 != 0 or not CS.es_distance_seen:
      return []

    self.CC_SP = CC_SP
    self.ICBM = CC_SP.intelligentCruiseButtonManagement
    self.frame = frame

    cruise_set, cruise_resume = self._step_button_state(CS, CC_SP, pcm_cancel_cmd)
    return [subarucan.create_es_distance(packer, frame // 5, CS.es_distance_msg, CanBus.main, pcm_cancel_cmd,
                                         cruise_set=cruise_set, cruise_resume=cruise_resume)]
