#ifndef SAFETY_MODES_SUBARU_H
#define SAFETY_MODES_SUBARU_H

#include "opendbc/safety/declarations.h"
#include "opendbc/safety/modes/subaru_common.h"

#define SUBARU_STEERING_LIMITS_GENERATOR(steer_max, rate_up, rate_down)               \
  {                                                                                   \
    .max_torque = (steer_max),                                                        \
    .max_rt_delta = 940,                                                              \
    .max_rate_up = (rate_up),                                                         \
    .max_rate_down = (rate_down),                                                     \
    .driver_torque_multiplier = 50,                                                   \
    .driver_torque_allowance = 60,                                                    \
    .type = TorqueDriverLimited,                                                      \
    /* the EPS will temporary fault if the steering rate is too high, so we cut the   \
       the steering torque every 7 frames for 1 frame if the steering rate is high */ \
    .min_valid_request_frames = 7,                                                    \
    .max_invalid_request_frames = 1,                                                  \
    .min_valid_request_rt_interval = 144000,  /* 10% tolerance */                     \
    .has_steer_req_tolerance = true,                                                  \
  }

#define MSG_SUBARU_Brake_Pressure_L_R    0x138U
#define MSG_SUBARU_Brake_Status          0x13cU
#define MSG_SUBARU_CruiseControl         0x240U
#define MSG_SUBARU_Throttle              0x40U
#define MSG_SUBARU_Steering_Torque       0x119U
#define MSG_SUBARU_Wheel_Speeds          0x13aU
#define MSG_SUBARU_Brake_Pedal           0x139U

#define MSG_SUBARU_ES_LKAS               0x122U
#define MSG_SUBARU_ES_Brake              0x220U
#define MSG_SUBARU_ES_Distance           0x221U
#define MSG_SUBARU_ES_Status             0x222U
#define MSG_SUBARU_ES_DashStatus         0x321U
#define MSG_SUBARU_ES_LKAS_State         0x322U
#define MSG_SUBARU_ES_Infotainment       0x323U

#define SUBARU_MAIN_BUS 0U
#define SUBARU_ALT_BUS  1U
#define SUBARU_CAM_BUS  2U

// Maximum age (us) of buffered Bus 2 / Bus 0 frames allowed for verbatim passthrough or button mirroring
#define SUBARU_RX_RING_MAX_AGE_US 250000U

#define SUBARU_BASE_TX_MSGS(alt_bus, lkas_msg) \
  {(lkas_msg),                   SUBARU_MAIN_BUS, 8, .check_relay = true},  \
  {MSG_SUBARU_ES_DashStatus,     SUBARU_MAIN_BUS, 8, .check_relay = true},  \
  {MSG_SUBARU_ES_LKAS_State,     SUBARU_MAIN_BUS, 8, .check_relay = true},  \
  {MSG_SUBARU_ES_Infotainment,   SUBARU_MAIN_BUS, 8, .check_relay = true},  \

#define SUBARU_COMMON_TX_MSGS(alt_bus) \
  {MSG_SUBARU_ES_Distance, (alt_bus), 8, .check_relay = false}, \

#define SUBARU_ICBM_TX_MSGS \
  {MSG_SUBARU_ES_Distance, SUBARU_MAIN_BUS, 8, .check_relay = true}, \

#define SUBARU_LONG_TX_MSGS \
  {MSG_SUBARU_ES_Brake,          SUBARU_MAIN_BUS, 8, .check_relay = true, .disable_static_blocking = true}, \
  {MSG_SUBARU_ES_Distance,       SUBARU_MAIN_BUS, 8, .check_relay = true, .disable_static_blocking = true}, \
  {MSG_SUBARU_ES_Status,         SUBARU_MAIN_BUS, 8, .check_relay = true, .disable_static_blocking = true}, \
  {MSG_SUBARU_Brake_Pressure_L_R, SUBARU_CAM_BUS, 8, .check_relay = true, .disable_static_blocking = true}, \
  {MSG_SUBARU_Brake_Status,      SUBARU_CAM_BUS,  8, .check_relay = true, .disable_static_blocking = true}, \
  {MSG_SUBARU_Throttle,          SUBARU_CAM_BUS,  8, .check_relay = true, .disable_static_blocking = true}, \

#define SUBARU_STOP_AND_GO_TX_MSGS \
  {MSG_SUBARU_Throttle,          SUBARU_CAM_BUS,  8, .check_relay = true}, \
  {MSG_SUBARU_Brake_Pedal,       SUBARU_CAM_BUS,  8, .check_relay = true}, \

#define SUBARU_COMMON_RX_CHECKS(alt_bus)                                                                                                         \
  {.msg = {{MSG_SUBARU_Throttle,        SUBARU_MAIN_BUS, 8, 100U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}}, \
  {.msg = {{MSG_SUBARU_Steering_Torque, SUBARU_MAIN_BUS, 8, 50U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  \
  {.msg = {{MSG_SUBARU_Wheel_Speeds,    (alt_bus),       8, 50U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  \
  {.msg = {{MSG_SUBARU_Brake_Status,    (alt_bus),       8, 50U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  \
  {.msg = {{MSG_SUBARU_CruiseControl,   (alt_bus),       8, 20U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  \
  {.msg = {{MSG_SUBARU_ES_LKAS_State,   SUBARU_CAM_BUS,  8, 10U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  \

#define SUBARU_ICBM_RX_CHECKS \
  {.msg = {{MSG_SUBARU_ES_Distance,     SUBARU_CAM_BUS,  8, 20U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  \

#define SUBARU_LONG_RX_CHECKS \
  {.msg = {{MSG_SUBARU_Brake_Pressure_L_R, SUBARU_MAIN_BUS, 8, 50U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  \
  {.msg = {{MSG_SUBARU_ES_Brake,        SUBARU_CAM_BUS,  8, 20U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  \
  {.msg = {{MSG_SUBARU_ES_Distance,     SUBARU_CAM_BUS,  8, 20U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  \

#define SUBARU_HYBRID_RX_CHECKS \
  {.msg = {{MSG_SUBARU_Brake_Pressure_L_R, SUBARU_MAIN_BUS, 8, 50U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  \
  {.msg = {{MSG_SUBARU_ES_Brake,        SUBARU_CAM_BUS,  8, 20U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  \
  {.msg = {{MSG_SUBARU_ES_Distance,     SUBARU_CAM_BUS,  8, 20U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  \
  {.msg = {{MSG_SUBARU_ES_Status,       SUBARU_CAM_BUS,  8, 20U, .max_counter = 15U, .ignore_quality_flag = true}, { 0 }, { 0 }}},  \

static uint32_t subaru_get_checksum(const CANPacket_t *msg) {
  return (uint8_t)msg->data[0];
}

static uint8_t subaru_get_counter(const CANPacket_t *msg) {
  return (uint8_t)(msg->data[1] & 0xFU);
}

static uint32_t subaru_compute_checksum(const CANPacket_t *msg) {
  uint32_t len = GET_LEN(msg);
  uint8_t checksum = (uint8_t)(msg->addr) + (uint8_t)((unsigned int)(msg->addr) >> 8U);
  for (uint32_t i = 1U; i < len; i++) {
    checksum += (uint8_t)msg->data[i];
  }
  return checksum;
}

static void subaru_rx_hook(const CANPacket_t *msg) {
  const unsigned int alt_main_bus = safety_setup.subaru_gen2 ? SUBARU_ALT_BUS : SUBARU_MAIN_BUS;

  if (msg_matches(msg, MSG_SUBARU_Steering_Torque, SUBARU_MAIN_BUS)) {
    int torque_driver_new = -1 * to_signed((GET_BYTES_LE(msg, 0, 4) >> 16) & 0x7FFU, 11);
    update_sample(&safety.torque_driver, torque_driver_new);
  }

  if (msg_matches(msg, MSG_SUBARU_ES_LKAS_State, SUBARU_CAM_BUS)) {
    int lkas_hud = (msg->data[2] & 0x0CU) >> 2U;
    safety.mads_button_press = (lkas_hud >= 1) ? MADS_BUTTON_PRESSED : MADS_BUTTON_NOT_PRESSED;

    // LKAS_Alert bits 32-36: 1 & 2 are FCW beeps, 5 is pre-collision activated;
    // LKAS_Alert_Msg bits 12-14: 6 is pre-collision braking.
    uint8_t lkas_alert = msg->data[4] & 0x1FU;
    uint8_t lkas_alert_msg = (msg->data[1] >> 4U) & 0x7U;
    safety.subaru_collision_warning = (lkas_alert == 1U) || (lkas_alert == 2U) || (lkas_alert == 5U) || (lkas_alert_msg == 6U);
  }

  if ((safety_setup.subaru_icbm || safety_setup.subaru_longitudinal || safety_setup.subaru_hybrid_long) &&
      msg_matches(msg, MSG_SUBARU_ES_Distance, SUBARU_CAM_BUS)) {
    safety.subaru_es_distance_idx = (safety.subaru_es_distance_idx + 1U) & 1U;
    safety.subaru_es_distance_ts[safety.subaru_es_distance_idx] = safety_ts;
    for (uint32_t i = 0U; i < 8U; i++) {
      safety.subaru_es_distance_data[safety.subaru_es_distance_idx][i] = msg->data[i];
    }
    if (safety.subaru_es_distance_count < 2U) {
      safety.subaru_es_distance_count++;
    }
  }

  if ((safety_setup.subaru_longitudinal || safety_setup.subaru_hybrid_long) && msg_matches(msg, MSG_SUBARU_ES_Brake, SUBARU_CAM_BUS)) {
    safety.subaru_es_brake_idx = (safety.subaru_es_brake_idx + 1U) & 1U;
    safety.subaru_es_brake_ts[safety.subaru_es_brake_idx] = safety_ts;
    for (uint32_t i = 0U; i < 8U; i++) {
      safety.subaru_es_brake_data[safety.subaru_es_brake_idx][i] = msg->data[i];
    }
    if (safety.subaru_es_brake_count < 2U) {
      safety.subaru_es_brake_count++;
    }

    // Latch stock AEB on AEB_Status, FCW/pre-collision alert, or camera braking while ACC is off (pre-charge).
    // Holds until the event clears and camera brake drops at or below openpilot's command to avoid chatter.
    if (!safety_setup.subaru_gen2) {
      bool cam_precharge = GET_BIT(msg, 38U) && !safety.cruise_engaged_prev;
      bool aeb_event = ((msg->data[4] & 0x0FU) != 0U) || safety.subaru_collision_warning || cam_precharge;
      int stock_brake = (int)GET_BYTES_LE(msg, 2, 2);
      if (safety.subaru_stock_aeb) {
        safety.subaru_stock_aeb = aeb_event || (stock_brake > safety.subaru_brake);
      } else {
        safety.subaru_stock_aeb = aeb_event && (stock_brake > 0) && (stock_brake >= safety.subaru_brake);
      }
    }
  }

  if (safety_setup.subaru_hybrid_long && msg_matches(msg, MSG_SUBARU_ES_Status, SUBARU_CAM_BUS)) {
    safety.subaru_es_status_idx = (safety.subaru_es_status_idx + 1U) & 1U;
    safety.subaru_es_status_ts[safety.subaru_es_status_idx] = safety_ts;
    for (uint32_t i = 0U; i < 8U; i++) {
      safety.subaru_es_status_data[safety.subaru_es_status_idx][i] = msg->data[i];
    }
    if (safety.subaru_es_status_count < 2U) {
      safety.subaru_es_status_count++;
    }
  }

  // enter controls on rising edge of ACC, exit controls on ACC off
  if (msg_matches(msg, MSG_SUBARU_CruiseControl, alt_main_bus)) {
    bool cruise_engaged = GET_BIT(msg, 41U);
    pcm_cruise_check(cruise_engaged);
    safety.acc_main_on = GET_BIT(msg, 40U);
  }

  // update vehicle moving with any non-zero wheel speed
  if (msg_matches(msg, MSG_SUBARU_Wheel_Speeds, alt_main_bus)) {
    uint32_t fr = (GET_BYTES_LE(msg, 1, 3) >> 4) & 0x1FFFU;
    uint32_t rr = (GET_BYTES_LE(msg, 3, 3) >> 1) & 0x1FFFU;
    uint32_t rl = (GET_BYTES_LE(msg, 4, 3) >> 6) & 0x1FFFU;
    uint32_t fl = (GET_BYTES_LE(msg, 6, 2) >> 3) & 0x1FFFU;

    safety.vehicle_moving = (fr | rr | rl | fl) != 0U;
    UPDATE_VEHICLE_SPEED(((float)(fr + rr + rl + fl) * 0.25f) * 0.057f * KPH_TO_MS);
  }

  if (msg_matches(msg, MSG_SUBARU_Brake_Pressure_L_R, alt_main_bus)) {
    if (safety_setup.subaru_longitudinal || safety_setup.subaru_hybrid_long) {
      safety.subaru_brake_pressure_idx = (safety.subaru_brake_pressure_idx + 1U) & 3U;
      safety.subaru_brake_pressure_ts[safety.subaru_brake_pressure_idx] = safety_ts;
      for (uint32_t i = 0U; i < 8U; i++) {
        safety.subaru_brake_pressure_data[safety.subaru_brake_pressure_idx][i] = msg->data[i];
      }
      if (safety.subaru_brake_pressure_count < 4U) {
        safety.subaru_brake_pressure_count++;
      }
    }
  }

  if (msg_matches(msg, MSG_SUBARU_Brake_Status, alt_main_bus)) {
    safety.brake_pressed = GET_BIT(msg, 62U);
    if (safety_setup.subaru_longitudinal || safety_setup.subaru_hybrid_long) {
      safety.subaru_brake_status_idx = (safety.subaru_brake_status_idx + 1U) & 3U;
      safety.subaru_brake_status_ts[safety.subaru_brake_status_idx] = safety_ts;
      for (uint32_t i = 0U; i < 8U; i++) {
        safety.subaru_brake_status_data[safety.subaru_brake_status_idx][i] = msg->data[i];
      }
      if (safety.subaru_brake_status_count < 4U) {
        safety.subaru_brake_status_count++;
      }
    }
  }

  if (msg_matches(msg, MSG_SUBARU_Throttle, SUBARU_MAIN_BUS)) {
    safety.gas_pressed = msg->data[4] != 0U;
    if (safety_setup.subaru_longitudinal || safety_setup.subaru_hybrid_long) {
      safety.subaru_throttle_idx = (safety.subaru_throttle_idx + 1U) & 3U;
      safety.subaru_throttle_ts[safety.subaru_throttle_idx] = safety_ts;
      // Store only DBC-defined signal bits verified in tx_hook (bits 29-30 of byte 3 are undefined in DBC)
      uint8_t *slot = safety.subaru_throttle_data[safety.subaru_throttle_idx];
      slot[0] = 0U;
      slot[1] = msg->data[1] & 0xF0U;
      slot[2] = msg->data[2];
      slot[3] = msg->data[3] & 0x9FU;
      slot[4] = msg->data[4];
      slot[5] = 0U;
      slot[6] = 0U;
      slot[7] = msg->data[7];
      if (safety.subaru_throttle_count < 4U) {
        safety.subaru_throttle_count++;
      }
    }
  }
}

static bool subaru_tx_hook(const CANPacket_t *msg) {
  const TorqueSteeringLimits SUBARU_STEERING_LIMITS      = SUBARU_STEERING_LIMITS_GENERATOR(2047, 50, 70);
  const TorqueSteeringLimits SUBARU_GEN2_STEERING_LIMITS = SUBARU_STEERING_LIMITS_GENERATOR(1500, 35, 50);

  // Speed-dependent max_gas for Subaru Global Gen 1 longitudinal:
  // 3600 up to 15 m/s (33.6 mph), ramping linearly to 5000 at >= 30 m/s (67.1 mph).
  const struct lookup_t SUBARU_MAX_GAS_LOOKUP = {
    {15.0f, 30.0f, 30.0f},
    {3600.0f, 5000.0f, 5000.0f}
  };
  const int subaru_max_gas = (int)safety_interpolate(SUBARU_MAX_GAS_LOOKUP, vehicle_speed_ms(safety.vehicle_speed.min));

  const LongitudinalLimits SUBARU_LONG_LIMITS = {
    .min_gas = 808,       // appears to be engine braking
    .max_gas = subaru_max_gas,
    .inactive_gas = 1818, // this is zero acceleration
    .max_brake = 800,     // approx -3.5 m/s^2 on 4500 lb Ascent

    .min_transmission_rpm = 0,
    .max_transmission_rpm = 3600,
    .inactive_transmission_rpm = 0,
  };

  bool tx = true;
  bool violation = false;

  // steer cmd checks
  if (msg->addr == MSG_SUBARU_ES_LKAS) {
    int desired_torque = -1 * to_signed((GET_BYTES_LE(msg, 0, 4) >> 16) & 0x1FFFU, 13);

    bool steer_req = GET_BIT(msg, 29U);

    const TorqueSteeringLimits limits = safety_setup.subaru_gen2 ? SUBARU_GEN2_STEERING_LIMITS : SUBARU_STEERING_LIMITS;
    violation = steer_torque_cmd_checks(desired_torque, steer_req, limits);
  }

  const bool subaru_long_or_hybrid = safety_setup.subaru_longitudinal || safety_setup.subaru_hybrid_long;

  // check es_distance cruise_throttle limits
  if (msg->addr == MSG_SUBARU_ES_Distance) {
    uint32_t throttle_word = GET_BYTES_LE(msg, 2, 2);
    uint32_t cruise_throttle = throttle_word & 0x1FFFU;
    // Upper 3 bits (Signal2) are the top of the 16-bit throttle word and always 1 in stock;
    // reject any other value under openpilot longitudinal so a carry into 2 cannot command full throttle.
    bool throttle_top_bits_valid = (throttle_word >> 13) == 1U;
    bool cruise_brake_active = GET_BIT(msg, 36U);
    bool cruise_epb = GET_BIT(msg, 38U);
    bool cruise_cancel = GET_BIT(msg, 56U);
    uint8_t tx_set_res = msg->data[7] & 0x06U;
    bool epb_violation = cruise_epb && safety.vehicle_moving;

    // Cancel message is always valid with inactive throttle (1818), Cruise_Cancel=1, and no brake/EPB/SET/RES request
    bool valid_cancel = (cruise_throttle == (uint32_t)SUBARU_LONG_LIMITS.inactive_gas) && cruise_cancel && !cruise_brake_active && !cruise_epb && (tx_set_res == 0U);

    bool valid_long = false;
    if (subaru_long_or_hybrid) {
      bool gas_violation = longitudinal_gas_checks((int)cruise_throttle, SUBARU_LONG_LIMITS) || !throttle_top_bits_valid;
      bool brake_active_violation = !get_longitudinal_allowed() && cruise_brake_active;
      // Never allow forged Cruise_Set/Cruise_Resume under valid_long; only allow mirroring a fresh Bus 2 driver press
      bool set_res_allowed = (tx_set_res == 0U);
      if (!set_res_allowed) {
        for (uint8_t slot = 0U; slot < safety.subaru_es_distance_count; slot++) {
          uint8_t idx = (safety.subaru_es_distance_idx + 2U - slot) & 1U;
          bool fresh = safety_get_ts_elapsed(safety_ts, safety.subaru_es_distance_ts[idx]) <= SUBARU_RX_RING_MAX_AGE_US;
          if (fresh && ((safety.subaru_es_distance_data[idx][7] & 0x06U) == tx_set_res)) {
            set_res_allowed = true;
          }
        }
      }
      valid_long = !gas_violation && !brake_active_violation && !epb_violation && set_res_allowed;
    }

    bool valid_icbm = false;
    if (safety_setup.subaru_icbm || safety_setup.subaru_hybrid_long) {
      bool unmodified_passthrough = false;
      bool valid_icbm_btn = false;
      uint8_t tx_btns = msg->data[7] & 0x07U;

      // Match against a fresh (<250 ms) Bus 2 ES_Distance frame in the 2-slot ring
      for (uint8_t slot = 0U; slot < safety.subaru_es_distance_count; slot++) {
        uint8_t idx = (safety.subaru_es_distance_idx + 2U - slot) & 1U;
        if (safety_get_ts_elapsed(safety_ts, safety.subaru_es_distance_ts[idx]) > SUBARU_RX_RING_MAX_AGE_US) {
          continue;
        }
        const uint8_t *rx_data = safety.subaru_es_distance_data[idx];
        bool passthrough_match =
          ((msg->data[1] & 0xF0U) == (rx_data[1] & 0xF0U)) &&
          (msg->data[2] == rx_data[2]) &&
          (msg->data[3] == rx_data[3]) &&
          (msg->data[4] == rx_data[4]) &&
          (msg->data[5] == rx_data[5]) &&
          (msg->data[6] == rx_data[6]) &&
          ((msg->data[7] & 0xF8U) == (rx_data[7] & 0xF8U));

        if (passthrough_match) {
          uint8_t rx_btns = rx_data[7] & 0x07U;
          if (tx_btns == rx_btns) {
            unmodified_passthrough = true;
          }
          if (safety.controls_allowed && ((tx_btns & 0x01U) == (rx_btns & 0x01U)) && ((tx_btns & 0x06U) != 0x06U)) {
            valid_icbm_btn = true;
          }
        }
      }
      valid_icbm = unmodified_passthrough || valid_icbm_btn;
    }

    violation = (subaru_long_or_hybrid && safety.subaru_stock_aeb) || !(valid_cancel || valid_long || valid_icbm);
  }

  // check es_brake limits when openpilot longitudinal or hybrid stop-sign mode is enabled
  if (subaru_long_or_hybrid && (msg->addr == MSG_SUBARU_ES_Brake)) {
    uint32_t brake_pressure = GET_BYTES_LE(msg, 2, 2);
    uint32_t aeb_status = msg->data[4] & 0x0FU;
    bool cruise_brake_active = GET_BIT(msg, 38U);

    // Allow fresh (<250 ms) verbatim Bus 2 EyeSight passthrough for stock EyeSight ACC braking under hybrid mode
    // (live AEB is handed directly to EyeSight via subaru_fwd_hook on all three ES longitudinal messages).
    bool stock_brake_passthrough = false;
    if (!safety.subaru_stock_aeb && safety_setup.subaru_hybrid_long) {
      for (uint8_t slot = 0U; slot < safety.subaru_es_brake_count; slot++) {
        uint8_t idx = (safety.subaru_es_brake_idx + 2U - slot) & 1U;
        if (safety_get_ts_elapsed(safety_ts, safety.subaru_es_brake_ts[idx]) > SUBARU_RX_RING_MAX_AGE_US) {
          continue;
        }
        const uint8_t *rx_data = safety.subaru_es_brake_data[idx];
        bool match =
          ((msg->data[1] & 0xF0U) == (rx_data[1] & 0xF0U)) &&
          (msg->data[2] == rx_data[2]) &&
          (msg->data[3] == rx_data[3]) &&
          (msg->data[4] == rx_data[4]) &&
          (msg->data[5] == rx_data[5]) &&
          (msg->data[6] == rx_data[6]) &&
          (msg->data[7] == rx_data[7]);
        if (match) {
          stock_brake_passthrough = true;
        }
      }
    }

    // Track openpilot's own desired brake pressure for AEB entry/release comparison (0 when disengaged,
    // in hybrid passthrough, or when echoing an AEB_Status!=0 frame)
    bool op_controlling_brake = get_longitudinal_allowed() && !stock_brake_passthrough && (aeb_status == 0U);
    safety.subaru_brake = op_controlling_brake ? (int)brake_pressure : 0;

    bool brake_violation = longitudinal_brake_checks((int)brake_pressure, SUBARU_LONG_LIMITS);
    bool aeb_violation = aeb_status != 0U;
    bool active_violation = !get_longitudinal_allowed() && cruise_brake_active;
    violation = safety.subaru_stock_aeb || (!stock_brake_passthrough && (brake_violation || aeb_violation || active_violation));
  }

  // check es_status rpm and hold limits when openpilot longitudinal or hybrid mode is enabled
  if (subaru_long_or_hybrid && (msg->addr == MSG_SUBARU_ES_Status)) {
    uint32_t cruise_rpm = GET_BYTES_LE(msg, 2, 2) & 0x1FFFU;
    bool cruise_hold = GET_BIT(msg, 31U);

    bool stock_status_passthrough = false;
    if (!safety.subaru_stock_aeb && safety_setup.subaru_hybrid_long) {
      for (uint8_t slot = 0U; slot < safety.subaru_es_status_count; slot++) {
        uint8_t idx = (safety.subaru_es_status_idx + 2U - slot) & 1U;
        if (safety_get_ts_elapsed(safety_ts, safety.subaru_es_status_ts[idx]) > SUBARU_RX_RING_MAX_AGE_US) {
          continue;
        }
        const uint8_t *rx_data = safety.subaru_es_status_data[idx];
        bool match =
          ((msg->data[1] & 0xF0U) == (rx_data[1] & 0xF0U)) &&
          (msg->data[2] == rx_data[2]) &&
          (msg->data[3] == rx_data[3]) &&
          (msg->data[4] == rx_data[4]) &&
          (msg->data[5] == rx_data[5]) &&
          (msg->data[6] == rx_data[6]) &&
          (msg->data[7] == rx_data[7]);
        if (match) {
          stock_status_passthrough = true;
        }
      }
    }

    bool rpm_valid = get_longitudinal_allowed() &&
                     !safety_max_limit_check((int)cruise_rpm, SUBARU_LONG_LIMITS.max_transmission_rpm, SUBARU_LONG_LIMITS.min_transmission_rpm);
    bool rpm_inactive = (int)cruise_rpm == SUBARU_LONG_LIMITS.inactive_transmission_rpm;
    bool hold_violation = !get_longitudinal_allowed() && cruise_hold;
    violation = safety.subaru_stock_aeb || (!stock_status_passthrough && (!(rpm_valid || rpm_inactive) || hold_violation));
  }

  // Mirror fresh (<250 ms) Bus 0 Brake_Pressure_L_R -> Bus 2 EyeSight with Steering_Angle and bytes 1..5
  // preserved verbatim, allowing Brake_1/Brake_2 (bytes 6..7) to match EyeSight's own brake command (<=80 bar)
  // or pass Bus 0 verbatim. Blocked during stock AEB so subaru_fwd_hook forwards genuine VDC feedback.
  if (subaru_long_or_hybrid && (msg->addr == MSG_SUBARU_Brake_Pressure_L_R)) {
    bool valid_brake_pressure = false;
    if (!safety.subaru_stock_aeb) {
      for (uint8_t slot = 0U; slot < safety.subaru_brake_pressure_count; slot++) {
        uint8_t idx = (safety.subaru_brake_pressure_idx + 4U - slot) & 3U;
        if (safety_get_ts_elapsed(safety_ts, safety.subaru_brake_pressure_ts[idx]) > SUBARU_RX_RING_MAX_AGE_US) {
          continue;
        }
        const uint8_t *rx_data = safety.subaru_brake_pressure_data[idx];
        bool bp_ok = ((msg->data[6] == rx_data[6]) && (msg->data[7] == rx_data[7])) ||
                     ((msg->data[6] <= 80U) && (msg->data[7] <= 80U));
        bool match =
          bp_ok &&
          ((msg->data[1] & 0xF0U) == (rx_data[1] & 0xF0U)) &&
          (msg->data[2] == rx_data[2]) &&
          (msg->data[3] == rx_data[3]) &&
          (msg->data[4] == rx_data[4]) &&
          (msg->data[5] == rx_data[5]);
        if (match) {
          valid_brake_pressure = true;
        }
      }
    }
    violation = !valid_brake_pressure;
  }

  // Mirror fresh (<250 ms) Bus 0 Brake_Status -> Bus 2 EyeSight with ES_Brake (bit 58 = byte 7 bit 2) and
  // VDC active hydraulic brake bits (byte 1 bits 6..7 = 0xC0 or 0x00) editable.
  // Blocked during stock AEB so subaru_fwd_hook forwards genuine Bus 0 VDC feedback directly to EyeSight.
  if (subaru_long_or_hybrid && (msg->addr == MSG_SUBARU_Brake_Status)) {
    bool valid_brake_status = false;
    if (!safety.subaru_stock_aeb) {
      for (uint8_t slot = 0U; slot < safety.subaru_brake_status_count; slot++) {
        uint8_t idx = (safety.subaru_brake_status_idx + 4U - slot) & 3U;
        if (safety_get_ts_elapsed(safety_ts, safety.subaru_brake_status_ts[idx]) > SUBARU_RX_RING_MAX_AGE_US) {
          continue;
        }
        const uint8_t *rx_data = safety.subaru_brake_status_data[idx];
        uint8_t tx_b1_hi = msg->data[1] & 0xC0U;
        bool b1_hi_ok = (tx_b1_hi == (rx_data[1] & 0xC0U)) || (tx_b1_hi == 0x00U) || (tx_b1_hi == 0xC0U);
        bool match =
          b1_hi_ok &&
          ((msg->data[1] & 0x30U) == (rx_data[1] & 0x30U)) &&
          (msg->data[2] == rx_data[2]) &&
          (msg->data[3] == rx_data[3]) &&
          (msg->data[4] == rx_data[4]) &&
          (msg->data[5] == rx_data[5]) &&
          (msg->data[6] == rx_data[6]) &&
          ((msg->data[7] & 0xFBU) == (rx_data[7] & 0xFBU));
        if (match) {
          valid_brake_status = true;
        }
      }
    }
    violation = !valid_brake_status;
  }

  // Mirror fresh (<250 ms) Bus 0 Throttle -> Bus 2 EyeSight so EyeSight sees Throttle_Cruise/Combo matching its
  // own ACC command. Engine_RPM, Neutral, Signal1/3, Off_Accel must match Bus 0; Throttle_Pedal must match Bus 0
  // except for the low-speed (<2 m/s) 5-count tap that releases EyeSight's standstill hold when openpilot launches.
  if (subaru_long_or_hybrid && (msg->addr == MSG_SUBARU_Throttle)) {
    bool valid_throttle_echo = false;
    if (!safety.subaru_stock_aeb) {
      bool hold_release_allowed = safety.controls_allowed && (vehicle_speed_ms(safety.vehicle_speed.max) < 2.0f);
      for (uint8_t slot = 0U; slot < safety.subaru_throttle_count; slot++) {
        uint8_t idx = (safety.subaru_throttle_idx + 4U - slot) & 3U;
        if (safety_get_ts_elapsed(safety_ts, safety.subaru_throttle_ts[idx]) > SUBARU_RX_RING_MAX_AGE_US) {
          continue;
        }
        const uint8_t *rx_data = safety.subaru_throttle_data[idx];
        bool pedal_ok = (msg->data[4] == rx_data[4]) ||
                        (hold_release_allowed && (rx_data[4] == 0U) && (msg->data[4] == 5U));
        bool match =
          pedal_ok &&
          ((msg->data[1] & 0xF0U) == rx_data[1]) &&
          (msg->data[2] == rx_data[2]) &&
          ((msg->data[3] & 0x9FU) == rx_data[3]) &&
          (msg->data[7] == rx_data[7]);
        if (match) {
          valid_throttle_echo = true;
        }
      }
    }
    violation = !valid_throttle_echo;
  }

  if (violation) {
    tx = false;
  }

  return tx;
}

static safety_config subaru_init(uint16_t param) {
  static const CanMsg SUBARU_TX_MSGS[] = {
    SUBARU_BASE_TX_MSGS(SUBARU_MAIN_BUS, MSG_SUBARU_ES_LKAS)
    SUBARU_COMMON_TX_MSGS(SUBARU_MAIN_BUS)
  };

  static const CanMsg SUBARU_GEN2_TX_MSGS[] = {
    SUBARU_BASE_TX_MSGS(SUBARU_ALT_BUS, MSG_SUBARU_ES_LKAS)
    SUBARU_COMMON_TX_MSGS(SUBARU_ALT_BUS)
  };

  static const CanMsg subaru_stop_and_go_tx_msgs[] = {
    SUBARU_BASE_TX_MSGS(SUBARU_MAIN_BUS, MSG_SUBARU_ES_LKAS)
    SUBARU_COMMON_TX_MSGS(SUBARU_MAIN_BUS)
    SUBARU_STOP_AND_GO_TX_MSGS
  };

  static const CanMsg subaru_icbm_tx_msgs[] = {
    SUBARU_BASE_TX_MSGS(SUBARU_MAIN_BUS, MSG_SUBARU_ES_LKAS)
    SUBARU_ICBM_TX_MSGS
  };

  static const CanMsg subaru_icbm_stop_and_go_tx_msgs[] = {
    SUBARU_BASE_TX_MSGS(SUBARU_MAIN_BUS, MSG_SUBARU_ES_LKAS)
    SUBARU_ICBM_TX_MSGS
    SUBARU_STOP_AND_GO_TX_MSGS
  };

  static const CanMsg subaru_long_tx_msgs[] = {
    SUBARU_BASE_TX_MSGS(SUBARU_MAIN_BUS, MSG_SUBARU_ES_LKAS)
    SUBARU_LONG_TX_MSGS
  };

  const uint16_t SUBARU_PARAM_GEN2 = 1;
  const uint16_t SUBARU_PARAM_LONG = 2;

  safety_setup.subaru_gen2 = GET_FLAG(param, SUBARU_PARAM_GEN2);
  safety_setup.subaru_longitudinal = GET_FLAG(param, SUBARU_PARAM_LONG) && !safety_setup.subaru_gen2;

  subaru_common_init();

  if (safety_setup.subaru_longitudinal) {
    // Openpilot longitudinal is mutually exclusive with standalone ICBM, Hybrid, and EyeSight Stop-and-Go,
    // unless LIVE_LONG_SWITCH (bit 3) explicitly enables live on-road EyeSight passthrough + ICBM buttons.
    const uint16_t SUBARU_PARAM_SP_LIVE_LONG = 8;
    safety_setup.subaru_icbm = false;
    safety_setup.subaru_hybrid_long = GET_FLAG(safety_setup.current_safety_param_sp, SUBARU_PARAM_SP_LIVE_LONG);
    safety_setup.subaru_stop_and_go = false;
  } else if (safety_setup.subaru_gen2) {
    safety_setup.subaru_icbm = false;
    safety_setup.subaru_hybrid_long = false;
  } else if (safety_setup.subaru_hybrid_long) {
    safety_setup.subaru_stop_and_go = false;
  }

  safety_config ret;
  if (safety_setup.subaru_gen2) {
    static const RxCheck subaru_gen2_rx_checks[] = {
      SUBARU_COMMON_RX_CHECKS(SUBARU_ALT_BUS)
    };
    ret = BUILD_SAFETY_CFG(subaru_gen2_rx_checks, SUBARU_GEN2_TX_MSGS);
  } else if (safety_setup.subaru_longitudinal) {
    if (safety_setup.subaru_hybrid_long) {
      static const RxCheck subaru_live_long_rx_checks[] = {
        SUBARU_COMMON_RX_CHECKS(SUBARU_MAIN_BUS)
        SUBARU_HYBRID_RX_CHECKS
      };
      ret = BUILD_SAFETY_CFG(subaru_live_long_rx_checks, subaru_long_tx_msgs);
    } else {
      static const RxCheck subaru_long_rx_checks[] = {
        SUBARU_COMMON_RX_CHECKS(SUBARU_MAIN_BUS)
        SUBARU_LONG_RX_CHECKS
      };
      ret = BUILD_SAFETY_CFG(subaru_long_rx_checks, subaru_long_tx_msgs);
    }
  } else if (safety_setup.subaru_hybrid_long) {
    static const RxCheck subaru_hybrid_rx_checks[] = {
      SUBARU_COMMON_RX_CHECKS(SUBARU_MAIN_BUS)
      SUBARU_HYBRID_RX_CHECKS
    };
    ret = BUILD_SAFETY_CFG(subaru_hybrid_rx_checks, subaru_long_tx_msgs);
  } else if (safety_setup.subaru_icbm) {
    static const RxCheck subaru_icbm_rx_checks[] = {
      SUBARU_COMMON_RX_CHECKS(SUBARU_MAIN_BUS)
      SUBARU_ICBM_RX_CHECKS
    };
    ret = safety_setup.subaru_stop_and_go ? BUILD_SAFETY_CFG(subaru_icbm_rx_checks, subaru_icbm_stop_and_go_tx_msgs) : \
                               BUILD_SAFETY_CFG(subaru_icbm_rx_checks, subaru_icbm_tx_msgs);
  } else {
    static const RxCheck subaru_rx_checks[] = {
      SUBARU_COMMON_RX_CHECKS(SUBARU_MAIN_BUS)
    };
    ret = safety_setup.subaru_stop_and_go ? BUILD_SAFETY_CFG(subaru_rx_checks, subaru_stop_and_go_tx_msgs) : \
                               BUILD_SAFETY_CFG(subaru_rx_checks, SUBARU_TX_MSGS);
  }
  return ret;
}

static bool subaru_fwd_hook(int bus_num, int addr) {
  bool block_msg = false;
  const bool subaru_long_or_hybrid = (safety_setup.subaru_longitudinal || safety_setup.subaru_hybrid_long) && !safety_setup.subaru_gen2;
  if (subaru_long_or_hybrid && !safety.subaru_stock_aeb) {
    const uint32_t uaddr = (uint32_t)addr;
    if ((unsigned int)bus_num == SUBARU_CAM_BUS) {
      block_msg = (uaddr == MSG_SUBARU_ES_Brake) || (uaddr == MSG_SUBARU_ES_Distance) || (uaddr == MSG_SUBARU_ES_Status);
    } else if ((unsigned int)bus_num == SUBARU_MAIN_BUS) {
      block_msg = (uaddr == MSG_SUBARU_Brake_Pressure_L_R) || (uaddr == MSG_SUBARU_Brake_Status) || (uaddr == MSG_SUBARU_Throttle);
    }
  }
  return block_msg;
}

static const safety_hooks subaru_hooks = {
  .init = subaru_init,
  .rx = subaru_rx_hook,
  .tx = subaru_tx_hook,
  .fwd = subaru_fwd_hook,
  .get_counter = subaru_get_counter,
  .get_checksum = subaru_get_checksum,
  .compute_checksum = subaru_compute_checksum,
};

#endif  // SAFETY_MODES_SUBARU_H
