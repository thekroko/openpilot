from opendbc.car import structs
from opendbc.car.subaru.values import CanBus

VisualAlert = structs.CarControl.HUDControl.VisualAlert


def create_steering_control(packer, apply_torque, steer_req):
  values = {
    "LKAS_Output": apply_torque,
    "LKAS_Request": steer_req,
    "SET_1": 1
  }
  return packer.make_can_msg("ES_LKAS", 0, values)


def create_steering_control_angle(packer, apply_torque, steer_req):
  values = {
    "LKAS_Output": apply_torque,
    "LKAS_Request": steer_req,
    "SET_3": 3
  }
  return packer.make_can_msg("ES_LKAS_ANGLE", 0, values)


def create_steering_status(packer):
  return packer.make_can_msg("ES_LKAS_State", 0, {})


def create_es_distance(packer, frame, es_distance_msg, bus, pcm_cancel_cmd, long_enabled = False, brake_cmd = False, cruise_throttle = 0,
                       lead_visible = None):
  values = {s: es_distance_msg[s] for s in [
    "CHECKSUM",
    "Signal1",
    "Cruise_Fault",
    "Cruise_Throttle",
    "Signal2",
    "Car_Follow",
    "Low_Speed_Follow",
    "Cruise_Soft_Disable",
    "Signal7",
    "Cruise_Brake_Active",
    "Distance_Swap",
    "Cruise_EPB",
    "Signal4",
    "Close_Distance",
    "Signal5",
    "Cruise_Cancel",
    "Cruise_Set",
    "Cruise_Resume",
    "Signal6",
  ]}

  values["COUNTER"] = frame % 0x10

  if long_enabled:
    values["Cruise_Throttle"] = cruise_throttle
    # Upper 3 bits of the 16-bit throttle word (always 1 in stock); pin to 1 so an ignored EyeSight
    # camera wrapping past 8191 cannot carry into 2 and command a full-throttle surge.
    values["Signal2"] = 1

    # Do not disable openpilot on Eyesight Soft Disable, if openpilot is controlling long
    values["Cruise_Soft_Disable"] = 0
    values["Cruise_Fault"] = 0
    values["Cruise_EPB"] = 0

    values["Cruise_Brake_Active"] = brake_cmd
    if lead_visible is not None:
      values["Car_Follow"] = int(bool(lead_visible))

  if pcm_cancel_cmd:
    values["Cruise_Cancel"] = 1
    values["Cruise_Throttle"] = 1818 # inactive throttle
    values["Signal2"] = 1
    values["Cruise_Brake_Active"] = 0
    values["Cruise_Set"] = 0
    values["Cruise_Resume"] = 0
    values["Cruise_EPB"] = 0

  return packer.make_can_msg("ES_Distance", bus, values)


def create_es_lkas_state(packer, frame, es_lkas_state_msg, enabled, visual_alert, left_line, right_line, left_lane_depart, right_lane_depart,
                         long_enabled = False, long_active = False, standstill = False,
                         lat_active = False, cruise_available = False, audible_alert = True):
  values = {s: es_lkas_state_msg[s] for s in [
    "CHECKSUM",
    "LKAS_Alert_Msg",
    "Signal1",
    "LKAS_ACTIVE",
    "LKAS_Dash_State",
    "Signal2",
    "Backward_Speed_Limit_Menu",
    "LKAS_Left_Line_Enable",
    "LKAS_Left_Line_Light_Blink",
    "LKAS_Right_Line_Enable",
    "LKAS_Right_Line_Light_Blink",
    "LKAS_Left_Line_Visible",
    "LKAS_Right_Line_Visible",
    "LKAS_Alert",
    "Signal3",
  ]}

  values["COUNTER"] = frame % 0x10

  # Filter the stock LKAS "Keep hands on wheel" alert
  if values["LKAS_Alert_Msg"] == 1:
    values["LKAS_Alert_Msg"] = 0

  # Filter the stock LKAS sending an audible alert when it turns off LKAS
  if values["LKAS_Alert"] == 27:
    values["LKAS_Alert"] = 0

  # Under openpilot longitudinal, EyeSight raises a spurious "ACC disengaged" beep whenever cruise drops
  if values["LKAS_Alert"] == 26 and long_enabled:
    values["LKAS_Alert"] = 0

  # Under openpilot longitudinal, suppress EyeSight's own stereo lead acquired/lost chime (e.g. snow spray dropouts)
  if values["LKAS_Alert"] == 25 and long_enabled:
    values["LKAS_Alert"] = 0

  # Under openpilot standstill hold, EyeSight's own ACC state machine beeps after ~2 s asking for the brake pedal
  if values["LKAS_Alert"] == 24 and long_enabled and long_active and standstill:
    values["LKAS_Alert"] = 0

  # Filter the stock LKAS sending an audible alert when "Keep hands on wheel" alert is active (2020+ models)
  if values["LKAS_Alert"] == 28 and values["LKAS_Alert_Msg"] == 7:
    values["LKAS_Alert"] = 0

  # Filter the stock LKAS sending an audible alert when "Keep hands on wheel OFF" alert is active (2020+ models)
  if values["LKAS_Alert"] == 30:
    values["LKAS_Alert"] = 0

  # Filter the stock LKAS sending "Keep hands on wheel OFF" alert (2020+ models)
  if values["LKAS_Alert_Msg"] == 7:
    values["LKAS_Alert_Msg"] = 0

  # Show Keep hands on wheel alert (yellow HUD LED) only on escalated audible steerRequired alerts,
  # not silent/flickering DM pre-warnings that already display on the comma screen.
  if visual_alert == VisualAlert.steerRequired and audible_alert:
    values["LKAS_Alert_Msg"] = 1

  # Ensure we don't overwrite potentially more important alerts from stock (e.g. FCW)
  if visual_alert == VisualAlert.ldw and values["LKAS_Alert"] == 0:
    if left_lane_depart:
      values["LKAS_Alert"] = 12  # Left lane departure dash alert
    elif right_lane_depart:
      values["LKAS_Alert"] = 11  # Right lane departure dash alert

  # Obstacle Detected, flashing red with repeated beeps on the cluster (wins over LDW)
  if long_enabled and visual_alert == VisualAlert.fcw:
    values["LKAS_Alert"] = 2

  if enabled or lat_active:
    values["LKAS_ACTIVE"] = 1  # Show LKAS lane lines
    # Cluster only draws colored lane lines when Enable is set (EyeSight holds these at 0 while openpilot steers)
    values["LKAS_Left_Line_Enable"] = 1
    values["LKAS_Right_Line_Enable"] = 1

  # 2 = green (actively steering), 1 = white (standby while cruise main available), 0 = off
  values["LKAS_Dash_State"] = 2 if lat_active else (1 if (cruise_available or enabled) else 0)
  # 0 = grey/off, 1 = white (engaged without active steer), 2 = green (actively steering)
  line_color = 2 if lat_active else (1 if enabled else 0)
  values["LKAS_Left_Line_Visible"] = line_color if left_line else 0
  values["LKAS_Right_Line_Visible"] = line_color if right_line else 0

  return packer.make_can_msg("ES_LKAS_State", CanBus.main, values)


def create_es_dashstatus(packer, frame, dashstatus_msg, enabled, long_enabled, long_active, lead_visible,
                         cruise_set_speed = 0, brake_lights = False, pcb_off = True,
                         brake_pressed = False, standstill = False):
  values = {s: dashstatus_msg[s] for s in [
    "CHECKSUM",
    "PCB_Off",
    "LDW_Off",
    "Signal1",
    "Cruise_State_Msg",
    "LKAS_State_Msg",
    "Signal2",
    "Cruise_Soft_Disable",
    "Cruise_Status_Msg",
    "Signal3",
    "Cruise_Distance",
    "Signal4",
    "Conventional_Cruise",
    "Signal5",
    "Cruise_Disengaged_Dash",
    "Cruise_Activated_Dash",
    "Signal6",
    "Cruise_Set_Speed",
    "Cruise_Fault",
    "Cruise_On",
    "Display_Own_Car",
    "Brake_Lights",
    "Car_Follow",
    "Signal7",
    "Far_Distance",
    "Cruise_State",
  ]}

  values["COUNTER"] = frame % 0x10

  if long_enabled:
    # Preserve genuine EyeSight temporary-blind stop (camera can't see) while clearing stale soft-disable/status icon
    temporary_stop = bool(values["PCB_Off"] and values["LDW_Off"] and values["Cruise_Soft_Disable"])
    # Bit 0 is HOLD (renders native Subaru HOLD badge on cluster when stopped; 3 would add READY)
    values["Cruise_State"] = 1 if (long_active and standstill) else 0
    # Green while openpilot owns gas/brake; white whenever Cruise Main is on in standby or gas override
    values["Cruise_Activated_Dash"] = int(long_active)
    values["Cruise_Disengaged_Dash"] = int(bool(values["Cruise_On"]) and not long_active)
    values["Car_Follow"] = int(bool(lead_visible) and bool(values["Cruise_On"]))

    values["PCB_Off"] = int(pcb_off or temporary_stop)
    if not (temporary_stop or values["Cruise_Fault"]):
      values["LDW_Off"] = 0
    if not temporary_stop:
      values["Cruise_Soft_Disable"] = 0
    values["Cruise_Status_Msg"] = 0
    values["Cruise_Fault"] = 0
    values["Brake_Lights"] = int(bool(values["Brake_Lights"]) or brake_pressed or brake_lights)
    if values["Cruise_Set_Speed"] == 0 and cruise_set_speed > 0:
      values["Cruise_Set_Speed"] = cruise_set_speed
  elif brake_lights or brake_pressed:
    values["Brake_Lights"] = 1

  # Filter stock LKAS disabled and Keep hands on steering wheel OFF alerts
  if values["LKAS_State_Msg"] in (2, 3):
    values["LKAS_State_Msg"] = 0

  return packer.make_can_msg("ES_DashStatus", CanBus.main, values)


def create_es_brake(packer, frame, es_brake_msg, long_enabled, long_active, brake_value, allow_stock_aeb = False, brake_lights = None):
  values = {s: es_brake_msg[s] for s in [
    "CHECKSUM",
    "Signal1",
    "Brake_Pressure",
    "AEB_Status",
    "Cruise_Brake_Lights",
    "Cruise_Brake_Fault",
    "Cruise_Brake_Active",
    "Cruise_Activated",
    "Signal3",
  ]}

  values["COUNTER"] = frame % 0x10

  if long_enabled and (not allow_stock_aeb or int(es_brake_msg.get("AEB_Status", 0)) == 0):
    values["Cruise_Brake_Fault"] = 0
    values["AEB_Status"] = 0
    values["Cruise_Activated"] = long_active

    values["Brake_Pressure"] = brake_value

    values["Cruise_Brake_Active"] = brake_value > 0
    values["Cruise_Brake_Lights"] = (brake_value >= 70) if brake_lights is None else bool(brake_lights)

  return packer.make_can_msg("ES_Brake", CanBus.main, values)


def create_brake_status(packer, frame, brake_status_msg, es_brake, vdc_brake_active=None):
  values = {s: brake_status_msg[s] for s in [
    "CHECKSUM",
    "Signal1",
    "ES_Brake",
    "Signal2",
    "Brake",
    "Signal3",
  ]}

  values["COUNTER"] = frame % 0x10
  values["ES_Brake"] = int(bool(es_brake))
  if vdc_brake_active is not None:
    # Byte 1 bits 6..7 (0xC0) correspond to bits 2..3 (0x0C) of Signal1 (start bit 12)
    values["Signal1"] = (int(values["Signal1"]) & ~0x0C) | (0x0C if vdc_brake_active else 0x00)

  return packer.make_can_msg("Brake_Status", CanBus.camera, values)


def create_brake_pressure_echo(packer, frame, brake_pressure_msg, brake_1=None, brake_2=None):
  values = {s: brake_pressure_msg[s] for s in [
    "CHECKSUM",
    "Signal1",
    "Steering_Angle",
    "Signal2",
    "Brake_1",
    "Brake_2",
  ]}

  values["COUNTER"] = frame % 0x10
  if brake_1 is not None:
    values["Brake_1"] = int(brake_1)
  if brake_2 is not None:
    values["Brake_2"] = int(brake_2)

  return packer.make_can_msg("Brake_Pressure_L_R", CanBus.camera, values)


def create_throttle_echo(packer, frame, throttle_msg, throttle_cruise, gas_tap_pedal = 0):
  values = {s: throttle_msg[s] for s in [
    "CHECKSUM",
    "Signal1",
    "Engine_RPM",
    "Neutral",
    "Throttle_Pedal",
    "Throttle_Cruise",
    "Throttle_Combo",
    "Signal3",
    "Off_Accel",
  ]}

  values["COUNTER"] = frame % 0x10
  values["Throttle_Cruise"] = int(throttle_cruise)
  if values["Throttle_Pedal"] == 0:
    values["Throttle_Combo"] = int(throttle_cruise)
  if gas_tap_pedal and values["Throttle_Pedal"] == 0:
    values["Throttle_Pedal"] = int(gas_tap_pedal)
    values["Throttle_Combo"] = int(gas_tap_pedal)

  return packer.make_can_msg("Throttle", CanBus.camera, values)


def create_es_status(packer, frame, es_status_msg, long_enabled, long_active, cruise_rpm, brake_lights = False, cruise_hold = False):
  values = {s: es_status_msg[s] for s in [
    "CHECKSUM",
    "Signal1",
    "Cruise_Fault",
    "Cruise_RPM",
    "Cruise_Activated",
    "Brake_Lights",
    "Cruise_Hold",
    "Signal3",
  ]}

  values["COUNTER"] = frame % 0x10

  if long_enabled:
    values["Cruise_RPM"] = cruise_rpm
    values["Cruise_Fault"] = 0

    values["Cruise_Activated"] = long_active
    values["Brake_Lights"] = int(brake_lights)
    values["Cruise_Hold"] = int(cruise_hold)

  return packer.make_can_msg("ES_Status", CanBus.main, values)


def create_es_infotainment(packer, frame, es_infotainment_msg, visual_alert):
  # Filter stock LKAS disabled and Keep hands on steering wheel OFF alerts
  values = {s: es_infotainment_msg[s] for s in [
    "CHECKSUM",
    "LKAS_State_Infotainment",
    "LKAS_Blue_Lines",
    "Signal1",
    "Signal2",
  ]}

  values["COUNTER"] = frame % 0x10

  if values["LKAS_State_Infotainment"] in (3, 4):
    values["LKAS_State_Infotainment"] = 0

  # Show Keep hands on wheel alert for openpilot steerRequired alert
  if visual_alert == VisualAlert.steerRequired:
    values["LKAS_State_Infotainment"] = 3

  # Show Obstacle Detected for fcw
  if visual_alert == VisualAlert.fcw:
    values["LKAS_State_Infotainment"] = 2

  return packer.make_can_msg("ES_Infotainment", CanBus.main, values)


def create_es_highbeamassist(packer):
  values = {
    "HBA_Available": False,
  }

  return packer.make_can_msg("ES_HighBeamAssist", CanBus.main, values)


def create_es_static_1(packer):
  values = {
    "SET_3": 3,
  }

  return packer.make_can_msg("ES_STATIC_1", CanBus.main, values)


def create_es_static_2(packer):
  values = {
    "SET_3": 3,
  }

  return packer.make_can_msg("ES_STATIC_2", CanBus.main, values)


# *** Subaru Pre-global ***

def subaru_preglobal_checksum(packer, values, addr, checksum_byte=7):
  dat = packer.make_can_msg(addr, 0, values)[1]
  return (sum(dat[:checksum_byte]) + sum(dat[checksum_byte+1:])) % 256


def create_preglobal_steering_control(packer, frame, apply_torque, steer_req):
  values = {
    "COUNTER": frame % 0x08,
    "LKAS_Command": apply_torque,
    "LKAS_Active": steer_req,
  }
  values["Checksum"] = subaru_preglobal_checksum(packer, values, "ES_LKAS")

  return packer.make_can_msg("ES_LKAS", CanBus.main, values)


def create_preglobal_es_distance(packer, cruise_button, es_distance_msg):
  values = {s: es_distance_msg[s] for s in [
    "Cruise_Throttle",
    "Signal1",
    "Car_Follow",
    "Signal2",
    "Cruise_Brake_Active",
    "Distance_Swap",
    "Standstill",
    "Signal3",
    "Close_Distance",
    "Signal4",
    "Standstill_2",
    "Cruise_Fault",
    "Signal5",
    "COUNTER",
    "Signal6",
    "Cruise_Button",
    "Signal7",
  ]}

  values["Cruise_Button"] = cruise_button
  values["Checksum"] = subaru_preglobal_checksum(packer, values, "ES_Distance")

  return packer.make_can_msg("ES_Distance", CanBus.main, values)


def subaru_checksum(address: int, sig, d: bytearray) -> int:
  s = 0
  addr = address
  while addr:
    s += addr & 0xFF
    addr >>= 8
  for i in range(1, len(d)):
    s += d[i]
  return s & 0xFF
