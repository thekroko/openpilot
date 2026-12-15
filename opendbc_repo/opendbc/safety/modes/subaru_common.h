/**
 * Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.
 *
 * This file is part of sunnypilot and is licensed under the MIT License.
 * See the LICENSE.md file in the root directory for more details.
 */

#pragma once

void subaru_common_init(void) {
  const uint16_t SUBARU_PARAM_SP_STOP_AND_GO = 1;
  const uint16_t SUBARU_PARAM_SP_ICBM = 2;
  const uint16_t SUBARU_PARAM_SP_HYBRID_LONG = 4;

  safety_setup.subaru_stop_and_go = GET_FLAG(safety_setup.current_safety_param_sp, SUBARU_PARAM_SP_STOP_AND_GO);
  safety_setup.subaru_icbm = GET_FLAG(safety_setup.current_safety_param_sp, SUBARU_PARAM_SP_ICBM);
  safety_setup.subaru_hybrid_long = GET_FLAG(safety_setup.current_safety_param_sp, SUBARU_PARAM_SP_HYBRID_LONG);
}

/*
bool subaru_common_stop_and_go_throttle_check(const int throttle_pedal) {
  bool violation = throttle_pedal != 5U || !safety.controls_allowed || safety.vehicle_moving;
  return violation;
}

bool subaru_common_stop_and_go_brake_pedal_check(const int speed, const bool is_preglobal) {
  int val = is_preglobal ? 1U : 3U;
  bool violation = speed != val || !safety.controls_allowed || safety.vehicle_moving;
  return violation;
}
*/
