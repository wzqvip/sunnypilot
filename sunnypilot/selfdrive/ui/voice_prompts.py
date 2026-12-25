"""
sunnypilot fork: situational Chinese voice prompts (stop ahead, curve slowdown, speed limit changes).

Pure logic, no messaging: soundd feeds it plain values each loop and plays the returned clip when no other
alert sound is active. Nothing here affects control; it only chooses which voice clip to play.
"""
from dataclasses import dataclass

from openpilot.common.constants import CV

LOOP_DT = 0.05  # soundd runs at 20 Hz

# stop ahead (red light / stop sign / anything the model plans to stop for, without a lead car)
STOP_MIN_SPEED = 5.0          # m/s, only announce while actually driving
STOP_END_SPEED = 1.0          # m/s, model plan end speed below this = plan ends in a stop
STOP_LEAD_DIST = 60.0         # m, a lead closer than this means we are stopping for a car, not a light/sign
STOP_DEBOUNCE = 0.5           # s the condition must hold
STOP_REARM = 3.0              # s the condition must be gone (or the car stopped) before announcing again

CURVE_REARM = 5.0             # s without curve slowdown before announcing again

# collision voice while longitudinal control is off but lane centering (MADS) is still on, e.g. right after braking.
# Voice only: it never brakes or changes control.
BRAKE_MIN_SPEED = 1.0         # m/s
BRAKE_TTC = 2.5               # s, time to collision with a closing lead
BRAKE_HEADWAY = 0.8           # s, or closer than this to a lead that is not pulling away
BRAKE_DEBOUNCE = 0.2          # s
BRAKE_REPEAT = 2.5            # s between repeats while the danger lasts

SPEED_LIMIT_SETTLE = 1.0      # s a new speed limit must be stable before it is announced
MPH_CLIPS = range(10, 90, 5)  # 10..85 mph
KPH_CLIPS = range(20, 140, 10)  # 20..130 km/h


@dataclass
class VoiceInputs:
  enabled: bool                 # selfdrive engaged
  experimental_mode: bool
  v_ego: float                  # m/s
  model_end_speed: float        # m/s, last point of the model's planned velocity
  lead_status: bool
  lead_d_rel: float             # m
  curve_slowdown: bool          # smart cruise control (vision or map) is slowing for a curve
  speed_limit: float            # m/s, 0 when unknown (without the user's offset)
  speed_limit_valid: bool
  is_metric: bool
  # collision voice
  lateral_active: bool = False  # MADS lane centering on while longitudinal is off
  gas_pressed: bool = False
  brake_pressed: bool = False
  lead_v_rel: float = 0.        # m/s, negative = closing
  collision_voice: bool = False
  voice_prompts: bool = True    # the other situational prompts
  # curve: only announce when the curve target speed is clearly below both the current and the set speed
  curve_speed: float = 0.        # m/s, smart cruise control curve target speed, 0 = unknown
  set_speed: float = 0.          # m/s, cruise set speed, 0 = unknown
  curve_margin: float = 0.       # m/s


def speed_limit_clip(speed_limit_ms: float, is_metric: bool) -> str:
  """File name (without folder) of the clip announcing this limit, or the generic one."""
  if is_metric:
    value = int(round(speed_limit_ms * CV.MS_TO_KPH))
    if value in KPH_CLIPS:
      return f"limit_kph_{value}.wav"
  else:
    value = int(round(speed_limit_ms * CV.MS_TO_MPH))
    if value in MPH_CLIPS:
      return f"limit_mph_{value}.wav"
  return "speed_limit_changed.wav"


class VoicePrompts:
  def __init__(self):
    self._stop_on_t = 0.
    self._stop_off_t = STOP_REARM
    self._stop_armed = True

    self._curve_prev = False
    self._curve_off_t = CURVE_REARM

    self._brake_on_t = 0.
    self._brake_since_voice = BRAKE_REPEAT

    self._limit_announced = 0     # rounded display value last announced
    self._limit_candidate = 0
    self._limit_candidate_t = 0.

  def _stop_ahead(self, i: VoiceInputs) -> bool:
    lead_close = i.lead_status and i.lead_d_rel < STOP_LEAD_DIST
    cond = (i.enabled and i.experimental_mode and i.v_ego > STOP_MIN_SPEED and
            i.model_end_speed < STOP_END_SPEED and not lead_close)
    if cond:
      self._stop_on_t += LOOP_DT
      self._stop_off_t = 0.
    else:
      self._stop_on_t = 0.
      self._stop_off_t += LOOP_DT
      if self._stop_off_t >= STOP_REARM or i.v_ego < STOP_END_SPEED:
        self._stop_armed = True

    if self._stop_armed and self._stop_on_t >= STOP_DEBOUNCE:
      self._stop_armed = False
      return True
    return False

  def _brake_needed(self, i: VoiceInputs) -> bool:
    danger = False
    if (i.collision_voice and not i.enabled and i.lateral_active and i.v_ego > BRAKE_MIN_SPEED and
        not i.gas_pressed and not i.brake_pressed and i.lead_status):
      closing_fast = i.lead_v_rel < -0.5 and i.lead_d_rel / -i.lead_v_rel < BRAKE_TTC
      too_close = i.lead_d_rel < i.v_ego * BRAKE_HEADWAY and i.lead_v_rel < 0.3
      danger = closing_fast or too_close

    self._brake_since_voice += LOOP_DT
    if not danger:
      self._brake_on_t = 0.
      return False
    self._brake_on_t += LOOP_DT
    if self._brake_on_t >= BRAKE_DEBOUNCE and self._brake_since_voice >= BRAKE_REPEAT:
      self._brake_since_voice = 0.
      return True
    return False

  @staticmethod
  def _curve_worth_announcing(i: VoiceInputs) -> bool:
    if not (i.enabled and i.curve_slowdown):
      return False
    if i.curve_speed <= 0.:
      return i.curve_margin <= 0.
    if i.curve_speed > i.v_ego - i.curve_margin:
      return False
    if i.set_speed > 0. and i.curve_speed > i.set_speed - i.curve_margin:
      return False
    return True

  def _curve(self, i: VoiceInputs) -> bool:
    active = self._curve_worth_announcing(i)
    rising = active and not self._curve_prev
    self._curve_prev = active
    if self._curve_prev:
      fire = rising and self._curve_off_t >= CURVE_REARM
      self._curve_off_t = 0.
      return fire
    self._curve_off_t += LOOP_DT
    return False

  def _speed_limit(self, i: VoiceInputs) -> str:
    if not (i.speed_limit_valid and i.speed_limit > 0):
      return ""
    conv = CV.MS_TO_KPH if i.is_metric else CV.MS_TO_MPH
    value = int(round(i.speed_limit * conv))
    if value != self._limit_candidate:
      self._limit_candidate = value
      self._limit_candidate_t = 0.
      return ""
    self._limit_candidate_t += LOOP_DT
    if self._limit_candidate_t >= SPEED_LIMIT_SETTLE and value != self._limit_announced:
      self._limit_announced = value
      return speed_limit_clip(i.speed_limit, i.is_metric)
    return ""

  def update(self, i: VoiceInputs) -> str:
    """Returns the clip file name to play now ("" for none). Highest priority first."""
    brake = self._brake_needed(i)
    stop = self._stop_ahead(i)
    curve = self._curve(i)
    limit = self._speed_limit(i)
    if brake:
      return "brake_now.wav"
    if not i.voice_prompts:
      return ""
    if stop:
      return "stop_ahead.wav"
    if curve:
      return "curve_ahead.wav"
    return limit
