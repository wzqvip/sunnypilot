import math
import numpy as np
import time
import wave


from cereal import car, messaging, custom
from openpilot.common.basedir import BASEDIR
from openpilot.common.constants import CV
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.realtime import Ratekeeper
from openpilot.common.utils import retry
from openpilot.common.swaglog import cloudlog

from openpilot.system import micd
from openpilot.system.hardware import HARDWARE

from openpilot.sunnypilot.selfdrive.ui.quiet_mode import QuietMode
from openpilot.sunnypilot.selfdrive.ui.voice_prompts import VoicePrompts, VoiceInputs, MPH_CLIPS, KPH_CLIPS

GAS_EVENT = 'gasPressedOverride'
BRAKE_EVENTS = {'pedalPressed', 'preEnableStandstill'}

SAMPLE_RATE = 48000
SAMPLE_BUFFER = 4096 # (approx 100ms)
MAX_VOLUME = 1.0
MIN_VOLUME = 0.1
ALERT_RAMP_TIME = 4 # seconds to ramp to max volume for warningImmediate
SELFDRIVE_STATE_TIMEOUT = 5 # 5 seconds
FILTER_DT = 1. / (micd.SAMPLE_RATE / micd.FFT_SAMPLES)

# fork (SpeedAdaptiveVolume): minimum volume level (same 0.1-1 scale as below) by speed, m/s
SPEED_VOLUME_BP = [5., 15., 30.]
SPEED_VOLUME_V = [MIN_VOLUME, 0.45, 0.7]

AMBIENT_DB = 24 # DB where MIN_VOLUME is applied
DB_SCALE = 30 # AMBIENT_DB + DB_SCALE is where MAX_VOLUME is applied

VOLUME_BASE = 20
if HARDWARE.get_device_type() == "tizi":
  AMBIENT_DB = 30
  VOLUME_BASE = 10

AudibleAlert = car.CarControl.HUDControl.AudibleAlert
AudibleAlertSP = custom.SelfdriveStateSP.AudibleAlert


sound_list_sp: dict[int, tuple[str, int | None, float]] = {
  # AudibleAlertSP, file name, play count (none for infinite)
  AudibleAlertSP.promptSingleLow: ("prompt_single_low.wav", 1, MAX_VOLUME),
  AudibleAlertSP.promptSingleHigh: ("prompt_single_high.wav", 1, MAX_VOLUME),
}

sound_list: dict[int, tuple[str, int | None, float]] = {
  # AudibleAlert, file name, play count (none for infinite)
  AudibleAlert.engage: ("engage.wav", 1, MAX_VOLUME),
  AudibleAlert.disengage: ("disengage.wav", 1, MAX_VOLUME),
  AudibleAlert.refuse: ("refuse.wav", 1, MAX_VOLUME),

  AudibleAlert.prompt: ("prompt.wav", 1, MAX_VOLUME),
  AudibleAlert.promptRepeat: ("prompt.wav", None, MAX_VOLUME),
  AudibleAlert.promptDistracted: ("prompt_distracted.wav", None, MAX_VOLUME),

  AudibleAlert.warningSoft: ("warning_soft.wav", None, MAX_VOLUME),
  AudibleAlert.warningImmediate: ("warning_immediate.wav", None, MAX_VOLUME),

  **sound_list_sp,
}
if HARDWARE.get_device_type() == "tizi":
  sound_list.update({
    AudibleAlert.engage: ("engage_tizi.wav", 1, MAX_VOLUME),
    AudibleAlert.disengage: ("disengage_tizi.wav", 1, MAX_VOLUME),
  })

# sunnypilot fork: Chinese voice prompts (see assets/sounds/voice_zh/README.md), used when the VoicePrompts param is on.
# Keys live far outside the AudibleAlert / AudibleAlertSP enum ranges so they can never collide.
VOICE_ENGAGE = 1001
VOICE_DISENGAGE = 1002
VOICE_BLINDSPOT = 1003
VOICE_LANE_CHANGE = 1004
VOICE_GREEN_LIGHT = 1005
VOICE_LEAD_DEPART = 1006
voice_sound_list: dict[int, tuple[str, int | None, float]] = {
  VOICE_ENGAGE: ("voice_zh/engage.wav", 1, MAX_VOLUME),            # 辅助驾驶已开启
  VOICE_DISENGAGE: ("voice_zh/disengage.wav", 1, MAX_VOLUME),      # 辅助驾驶已退出
  VOICE_BLINDSPOT: ("voice_zh/blindspot.wav", 1, MAX_VOLUME),      # 注意盲区
  VOICE_LANE_CHANGE: ("voice_zh/lane_change.wav", 1, MAX_VOLUME),  # 开始变道
  VOICE_GREEN_LIGHT: ("voice_zh/green_light.wav", 1, MAX_VOLUME),  # 绿灯了
  VOICE_LEAD_DEPART: ("voice_zh/lead_depart.wav", 1, MAX_VOLUME),  # 前车已起步
}
# situational prompts chosen by VoicePrompts (stop ahead, curve, speed limit), keyed by clip file name
situational_clips = ["brake_now.wav", "stop_ahead.wav", "curve_ahead.wav", "speed_limit_changed.wav"] + \
                    [f"limit_mph_{v}.wav" for v in MPH_CLIPS] + [f"limit_kph_{v}.wav" for v in KPH_CLIPS]
situational_keys: dict[str, int] = {name: 1100 + n for n, name in enumerate(situational_clips)}
voice_sound_list.update({key: (f"voice_zh/{name}", 1, MAX_VOLUME) for name, key in situational_keys.items()})
sound_list.update(voice_sound_list)

VOICE_BRAKE_NOW = situational_keys["brake_now.wav"]
CRITICAL_ALERTS = (AudibleAlert.warningSoft, AudibleAlert.warningImmediate, AudibleAlert.promptDistracted,
                   AudibleAlert.promptRepeat)

SccVisionState = custom.LongitudinalPlanSP.SmartCruiseControl.VisionState
SccMapState = custom.LongitudinalPlanSP.SmartCruiseControl.MapState


def curve_target_speed(scc) -> float:
  """Lowest curve target speed (m/s) smart cruise control is slowing to, 0 when it is not slowing for a curve."""
  targets = []
  if scc.vision.state in (SccVisionState.entering, SccVisionState.turning) and scc.vision.vTarget > 0:
    targets.append(scc.vision.vTarget)
  if scc.map.state == SccMapState.turning and scc.map.vTarget > 0:
    targets.append(scc.map.vTarget)
  return float(min(targets)) if targets else 0.


def voice_prompt_alert(alert_sound: int, alert_type: str, green_light: bool, lead_depart: bool) -> int:
  """Map an alert to a voice clip. Returns the original alert_sound when there is no voice for it."""
  event = alert_type.split("/", 1)[0]
  if alert_sound == AudibleAlert.engage:
    return VOICE_ENGAGE
  if alert_sound == AudibleAlert.disengage:
    return VOICE_DISENGAGE
  if event == "laneChangeBlocked":
    return VOICE_BLINDSPOT
  if event == "laneChange":
    return VOICE_LANE_CHANGE
  if event == "e2eChime":
    if green_light:
      return VOICE_GREEN_LIGHT
    if lead_depart:
      return VOICE_LEAD_DEPART
  return alert_sound

def check_selfdrive_timeout_alert(sm):
  ss_missing = time.monotonic() - sm.recv_time['selfdriveState']

  if ss_missing > SELFDRIVE_STATE_TIMEOUT:
    if (sm['selfdriveState'].enabled or sm['selfdriveStateSP'].mads.enabled) and (ss_missing - SELFDRIVE_STATE_TIMEOUT) < 10:
      return True

  return False


class Soundd(QuietMode):
  def __init__(self):
    super().__init__()

    self.load_sounds()

    self.current_alert = AudibleAlert.none
    self.current_volume = MIN_VOLUME
    self.current_sound_frame = 0

    self.ramp_start_volume = MIN_VOLUME
    self.ramp_start_time = 0.

    self.selfdrive_timeout_alert = False
    self.voice_prompts = self.params.get_bool("VoicePrompts")
    self.last_e2e_alert = ""
    self.situational = VoicePrompts()
    self.pending_voice = 0
    self.pending_voice_frames = 0
    self.is_metric = self.params.get_bool("IsMetric")
    self.collision_voice = self.params.get_bool("DisengagedCollisionVoice")
    self.speed_adaptive_volume = self.params.get_bool("SpeedAdaptiveVolume")
    self.curve_margin = self.read_curve_margin()

    self.spl_filter_weighted = FirstOrderFilter(0, 2.5, FILTER_DT, initialized=False)

  def read_curve_margin(self) -> float:
    # CurveVoiceMargin is in display units (mph or km/h); returned in m/s
    try:
      margin = int(self.params.get("CurveVoiceMargin", return_default=True))
    except (TypeError, ValueError):
      margin = 5
    margin = min(max(margin, 0), 30)
    return margin * (CV.KPH_TO_MS if self.is_metric else CV.MPH_TO_MS)

  def read_voice_gain(self) -> float:
    try:
      percent = int(self.params.get("VoiceGainPercent", return_default=True))
    except (TypeError, ValueError):
      percent = 100
    return min(max(percent, 50), 200) / 100.

  def load_sounds(self):
    self.loaded_sounds: dict[int, np.ndarray] = {}
    self.voice_gain = self.read_voice_gain()

    # Load all sounds
    for sound in sound_list:
      filename, play_count, volume = sound_list[sound]

      with wave.open(BASEDIR + "/selfdrive/assets/sounds/" + filename, 'r') as wavefile:
        assert wavefile.getnchannels() == 1
        assert wavefile.getsampwidth() == 2
        assert wavefile.getframerate() == SAMPLE_RATE

        length = wavefile.getnframes()
        self.loaded_sounds[sound] = np.frombuffer(wavefile.readframes(length), dtype=np.int16).astype(np.float32) / (2**16/2)
      if sound in voice_sound_list and self.voice_gain != 1.:
        self.loaded_sounds[sound] = np.clip(self.loaded_sounds[sound] * self.voice_gain, -1., 1.)

  def get_sound_data(self, frames): # get "frames" worth of data from the current alert sound, looping when required

    ret = np.zeros(frames, dtype=np.float32)

    if self.should_play_sound(self.current_alert):
      num_loops = sound_list[self.current_alert][1]
      sound_data = self.loaded_sounds[self.current_alert]
      written_frames = 0

      current_sound_frame = self.current_sound_frame % len(sound_data)
      loops = self.current_sound_frame // len(sound_data)

      while written_frames < frames and (num_loops is None or loops < num_loops):
        available_frames = sound_data.shape[0] - current_sound_frame
        frames_to_write = min(available_frames, frames - written_frames)
        ret[written_frames:written_frames+frames_to_write] = sound_data[current_sound_frame:current_sound_frame+frames_to_write]
        written_frames += frames_to_write
        self.current_sound_frame += frames_to_write

    return ret * self.current_volume

  def callback(self, data_out: np.ndarray, frames: int, time, status) -> None:
    if status:
      cloudlog.warning(f"soundd stream over/underflow: {status}")
    data_out[:frames, 0] = self.get_sound_data(frames)

  def update_alert(self, new_alert):
    current_alert_played_once = self.current_alert == AudibleAlert.none or self.current_sound_frame > len(self.loaded_sounds[self.current_alert])
    if self.current_alert != new_alert and (new_alert != AudibleAlert.none or current_alert_played_once):
      if new_alert == AudibleAlert.warningImmediate:
        self.ramp_start_volume = self.current_volume
        self.ramp_start_time = time.monotonic()
      self.current_alert = new_alert
      self.current_sound_frame = 0

  def update_situational_voice(self, sm):
    # drop a situational prompt that could not play within ~3 s (another alert kept the speaker busy)
    if self.pending_voice:
      self.pending_voice_frames -= 1
      if self.pending_voice_frames <= 0:
        self.pending_voice = 0
    if not (self.voice_prompts or self.collision_voice) or not sm.updated['modelV2']:
      return
    ss = sm['selfdriveState']
    scc = sm['longitudinalPlanSP'].smartCruiseControl
    resolver = sm['longitudinalPlanSP'].speedLimit.resolver
    lead = sm['radarState'].leadOne
    model_v = sm['modelV2'].velocity.x
    # pedals from onroadEvents (card raises these from carState every frame), speed from livePose:
    # do not subscribe to carState here, it already has the most readers and msgq allows only 15
    # (one more evicts every reader and breaks calibrationd/locationd -> commIssue, cannot engage)
    events = {str(e.name) for e in sm['onroadEvents']}
    clip = self.situational.update(VoiceInputs(
      enabled=ss.enabled,
      experimental_mode=ss.experimentalMode,
      v_ego=float(sm['livePose'].velocityDevice.x),
      model_end_speed=float(model_v[-1]) if len(model_v) else 99.,
      lead_status=lead.status,
      lead_d_rel=lead.dRel,
      curve_slowdown=scc.vision.state == SccVisionState.entering or scc.map.state == SccMapState.turning,
      curve_speed=curve_target_speed(scc),
      set_speed=float(sm['carControl'].hudControl.setSpeed),
      curve_margin=self.curve_margin,
      speed_limit=resolver.speedLimit,
      speed_limit_valid=resolver.speedLimitValid,
      is_metric=self.is_metric,
      lateral_active=sm['selfdriveStateSP'].mads.enabled,
      gas_pressed=GAS_EVENT in events,
      brake_pressed=bool(BRAKE_EVENTS & events),
      lead_v_rel=lead.vRel,
      collision_voice=self.collision_voice,
      voice_prompts=self.voice_prompts,
    ))
    if clip:
      self.pending_voice = situational_keys.get(clip, 0)
      self.pending_voice_frames = 60  # soundd loop is 20 Hz

  def get_audible_alert(self, sm):
    # green light / lead depart flags are only true for one planner frame, while the e2eChime alert lasts 3 s: latch the kind
    if sm.updated['longitudinalPlanSP']:
      e2e_alerts = sm['longitudinalPlanSP'].e2eAlerts
      if e2e_alerts.greenLightAlert:
        self.last_e2e_alert = "green"
      elif e2e_alerts.leadDepartAlert:
        self.last_e2e_alert = "lead"

    if sm.updated['selfdriveState']:
      new_alert = sm['selfdriveState'].alertSound.raw
      if self.voice_prompts:
        new_alert = voice_prompt_alert(new_alert, sm['selfdriveState'].alertType,
                                       self.last_e2e_alert == "green", self.last_e2e_alert == "lead")
      if self.pending_voice:
        if self.pending_voice == VOICE_BRAKE_NOW:
          # collision voice outranks everything except real warnings
          if new_alert not in CRITICAL_ALERTS:
            new_alert = self.pending_voice
        elif new_alert == AudibleAlert.none:
          # other situational prompts only play when no other alert wants a sound
          new_alert = self.pending_voice
        if self.current_alert == self.pending_voice:
          self.pending_voice = 0
      self.update_alert(new_alert)
    elif check_selfdrive_timeout_alert(sm):
      self.update_alert(AudibleAlert.warningImmediate)
      self.selfdrive_timeout_alert = True
    elif self.selfdrive_timeout_alert:
      self.update_alert(AudibleAlert.none)
      self.selfdrive_timeout_alert = False

  def calculate_volume(self, weighted_db, v_ego=0.):
    volume = ((weighted_db - AMBIENT_DB) / DB_SCALE) * (MAX_VOLUME - MIN_VOLUME) + MIN_VOLUME
    if self.speed_adaptive_volume:
      volume = max(volume, float(np.interp(v_ego, SPEED_VOLUME_BP, SPEED_VOLUME_V)))
    return math.pow(VOLUME_BASE, (np.clip(volume, MIN_VOLUME, MAX_VOLUME) - 1))

  @retry(attempts=10, delay=3)
  def get_stream(self, sd):
    # reload sounddevice to reinitialize portaudio
    sd._terminate()
    sd._initialize()
    return sd.OutputStream(channels=1, samplerate=SAMPLE_RATE, callback=self.callback, blocksize=SAMPLE_BUFFER)

  def soundd_thread(self):
    # sounddevice must be imported after forking processes
    import sounddevice as sd

    sm = messaging.SubMaster(['selfdriveState', 'selfdriveStateSP', 'soundPressure', 'longitudinalPlanSP',
                              'modelV2', 'livePose', 'onroadEvents', 'radarState', 'carControl'])

    with self.get_stream(sd) as stream:
      rk = Ratekeeper(20)

      cloudlog.info(f"soundd stream started: {stream.samplerate=} {stream.channels=} {stream.dtype=} {stream.device=}, {stream.blocksize=}")
      while True:
        sm.update(0)

        self.load_param()
        if self._frame % 50 == 0:
          self.voice_prompts = self.params.get_bool("VoicePrompts")
          self.is_metric = self.params.get_bool("IsMetric")
          self.collision_voice = self.params.get_bool("DisengagedCollisionVoice")
          self.speed_adaptive_volume = self.params.get_bool("SpeedAdaptiveVolume")
          self.curve_margin = self.read_curve_margin()

        self.update_situational_voice(sm)

        # Always update volume, even when alert is playing
        if sm.updated['soundPressure']:
          self.spl_filter_weighted.update(sm["soundPressure"].soundPressureWeightedDb)
          self.current_volume = self.calculate_volume(float(self.spl_filter_weighted.x), float(sm['livePose'].velocityDevice.x))

        self.get_audible_alert(sm)

        # Ramp up immediate warning sound over 4s
        if self.current_alert == AudibleAlert.warningImmediate:
          elapsed = time.monotonic() - self.ramp_start_time
          ramp_vol = float(np.interp(elapsed, [0, ALERT_RAMP_TIME], [self.ramp_start_volume, MAX_VOLUME]))
          self.current_volume = max(self.current_volume, ramp_vol)

        rk.keep_time()

        assert stream.active


def main():
  s = Soundd()
  s.soundd_thread()


if __name__ == "__main__":
  main()
