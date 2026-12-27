#!/usr/bin/env python3
"""
fork (SentryMode): parking monitor.

Runs only offroad and only with SentryMode on (see system/manager/process_config.py). After the car has
been off for SentryArmDelayMin minutes it arms: the accelerometer runs alone at 26 Hz from the IMU FIFO
(no sensord, no cameras). On a jolt or tilt, or optionally on cabin camera motion, it asks the manager
to start camerad + encoderd (SentryEncodeUntil), writes the encoded road / wide / driver streams to
/data/media/0/sentry/<time>_<kind>/ for SentryClipSeconds, then lets the cameras stop again.

Battery: disarms below SentryMinVoltageMv (low passed, also checked during a clip, which is then cut
short), after SentryMaxArmedHours, or after MAX_CLIPS clips in one parking session. The stock low
voltage / MaxTimeOffroad shutdown in hardwared is unchanged and still applies.

Power and voltage monitoring (sentry folder):
  status.json     live: state, battery voltage (instant / low passed / lowest), device draw from the
                  car battery (panda 12 V voltage x current), SoM draw, energy used this parking session
  power_log.csv   one line a minute for the whole parking session (rotated to power_log.1.csv at 512 kB)
  <event>/event.json  the same numbers for each clip

Pre-roll (SentryPreRoll): while armed, the manager keeps a second camerad / encoderd pair running with the
road camera disabled (camerad_sentry / encoderd_sentry), and sentryd keeps the last SentryPreRollSeconds of
the wide and cabin streams in memory. A trigger saves that pre-roll plus the clip, so the moment of the
bump is in it. Nothing is written to disk until then. Pre-roll pauses (IMU only, cameras off) while the
device is hot. The driving camerad / encoderd only start once the pre-roll pair has exited (see
process_config.py), so the ignition switch always gets the normal three camera setup.

The camera requests are deadlines in CLOCK_MONOTONIC seconds that sentryd keeps pushing forward, so
the cameras stop on their own if sentryd dies.
"""
import json
import os
import time
from datetime import datetime

import numpy as np

import cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.system.hardware import HARDWARE
from openpilot.sunnypilot.system.sentry.helpers import JoltDetector, MotionDetector, PowerMonitor, PreRollBuffer, RECORDING_MARKER, \
                                                       list_events, sentry_root, prune_to_quota

ENCODE_SERVICES = {
  "roadEncodeData": "fcamera.hevc",
  "wideRoadEncodeData": "ecamera.hevc",
  "driverEncodeData": "dcamera.hevc",
}
IMU_PERIOD_S = 0.25
PARAMS_PERIOD_S = 5.0
MOTION_PERIOD_S = 0.5
COOLDOWN_S = 5.0
MAX_CLIPS = 30
CAMERA_LEASE_S = 15  # camerad only (cabin motion), refreshed every 5 s
ENCODE_LEASE_S = 8  # camerad + encoderd while recording, refreshed every 2 s
ENCODE_LEASE_REFRESH_S = 2.0
VOLTAGE_TAU_S = 30.0
SOM_POWER_PERIOD_S = 1.0
POWER_LOG_PERIOD_S = 60.0
POWER_EVENT_PERIOD_S = 600.0
STATUS_PERIOD_S = 30.0
POWER_LOG_MAX_BYTES = 512 * 1024
PREROLL_LEASE_S = 30  # camerad_sentry + encoderd_sentry; ignition stops them regardless of the lease
PREROLL_LEASE_REFRESH_S = 10.0  # each renewal is a params file write, for hours
PREROLL_PERIOD_S = 0.1
THERMAL_PERIOD_S = 10.0
PREROLL_HOT_C = 70.0  # pause pre-roll (cameras off) at this SoC temperature
PREROLL_COOL_C = 60.0  # and resume below this
POWER_LOG_FIELDS = ["time", "state", "v_inst", "v_lpf", "v_min", "car_w_avg", "car_mah", "som_w_avg",
                    "session_mah", "session_wh", "clips"]


def read_settings(params: Params) -> dict:
  def get_int(key, default, lo, hi):
    try:
      v = params.get(key)
      v = int(v) if v is not None else default
    except Exception:
      v = default
    return max(lo, min(hi, v))

  return {
    "arm_delay_s": 60 * get_int("SentryArmDelayMin", 5, 1, 120),
    "jolt_mg": get_int("SentryJoltMg", 150, 30, 2000),
    "clip_s": get_int("SentryClipSeconds", 45, 10, 120),
    "min_mv": get_int("SentryMinVoltageMv", 12200, 11800, 13500),
    "max_armed_s": 3600 * get_int("SentryMaxArmedHours", 8, 1, 48),
    "cabin_motion": params.get_bool("SentryCabinMotion"),
    "preroll": params.get_bool("SentryPreRoll"),
    "preroll_s": get_int("SentryPreRollSeconds", 15, 5, 30),
  }


def read_soc_temp() -> float | None:
  try:
    cfg = HARDWARE.get_thermal_config()
    temps = [z.read() for z in (cfg.cpu or [])] + ([cfg.memory.read()] if cfg.memory else [])
    temps = [t for t in temps if t is not None and t > 0]
    return max(temps) if temps else None
  except Exception:
    return None


class Sentryd:
  def __init__(self):
    self.params = Params()
    self.root = sentry_root()
    os.makedirs(self.root, exist_ok=True)
    # a marker left behind means a previous sentryd died mid clip; the clip is still playable up to that point
    for d in list_events(self.root):
      try:
        os.remove(os.path.join(self.root, d, RECORDING_MARKER))
      except FileNotFoundError:
        pass
    self.sm = messaging.SubMaster(["peripheralState", "managerState"])
    self.socks = {svc: messaging.sub_sock(svc, conflate=False) for svc in ENCODE_SERVICES}

    self.cfg = read_settings(self.params)
    self.start_t = time.monotonic()
    self.state = "waiting"
    self.reason = ""
    self.armed_t = 0.0
    self.cooldown_until = 0.0
    self.clips = 0
    self.pm = PowerMonitor(VOLTAGE_TAU_S)
    self.pm.open("session")
    self.pm.open("log")
    self.pm.open("event")
    self.last_som_t = 0.0
    self.last_log_t = self.start_t
    self.last_power_event_t = self.start_t
    self.last_status_t = 0.0

    self.imu = None
    self.jolt = JoltDetector(self.cfg["jolt_mg"])
    self.motion = MotionDetector()
    self.vipc = None
    self.last_imu_t = 0.0
    self.last_params_t = 0.0
    self.last_motion_t = 0.0
    self.camera_lease_t = 0.0
    self.encode_lease_t = 0.0
    self.preroll_lease_t = 0.0
    self.preroll_bufs = {svc: PreRollBuffer(self.cfg["preroll_s"]) for svc in ENCODE_SERVICES}
    self.hot = False
    self.soc_temp = None
    self.last_thermal_t = 0.0

    self.rec: dict | None = None
    self.write_status()

  @property
  def voltage_mv(self) -> float | None:
    return self.pm.v_lpf

  # ---- helpers ----
  def onroad(self) -> bool:
    return self.params.get_bool("IsOnroad")

  def imu_safe(self) -> bool:
    """Only touch the IMU when the manager has told us sensord is not running and we're offroad."""
    if self.onroad() or not self.sm.seen["managerState"]:
      return False
    return not any(p.name == "sensord" and p.running for p in self.sm["managerState"].processes)

  def write_status(self) -> None:
    self.last_status_t = time.monotonic()
    st = {"state": self.state, "reason": self.reason, "clips": self.clips,
          "time": datetime.now().isoformat(timespec="seconds"),
          "min_voltage": self.cfg["min_mv"] / 1000,
          "now": self.pm.now(), "session": self.pm.stats("session"),
          "preroll": self.preroll_active(), "hot": self.hot, "soc_temp_c": self.soc_temp,
          "preroll_s": {svc: round(b.span_s(), 1) for svc, b in self.preroll_bufs.items() if b.q}}
    if "armed" in self.pm.windows:
      st["armed"] = self.pm.stats("armed")
    try:
      with open(os.path.join(self.root, "status.json"), "w") as f:
        json.dump(st, f)
    except OSError:
      pass

  def set_state(self, state: str, reason: str = "") -> None:
    if state != self.state or reason != self.reason:
      cloudlog.event("sentryd.state", state=state, reason=reason, clips=self.clips, voltage_mv=self.voltage_mv)
      self.state, self.reason = state, reason
      self.write_status()

  def log_power(self) -> None:
    st = self.pm.stats("log")
    ses = self.pm.stats("session")
    now = self.pm.now()
    row = {"time": datetime.now().isoformat(timespec="seconds"), "state": self.state, "v_inst": now["v_inst"],
           "v_lpf": now["v_lpf"], "v_min": st["v_min"], "car_w_avg": st["car_w_avg"], "car_mah": st["car_mah"],
           "som_w_avg": st["som_w_avg"], "session_mah": ses["car_mah"], "session_wh": ses["car_wh"], "clips": self.clips}
    path = os.path.join(self.root, "power_log.csv")
    try:
      if os.path.exists(path) and os.path.getsize(path) > POWER_LOG_MAX_BYTES:
        os.replace(path, os.path.join(self.root, "power_log.1.csv"))
      new = not os.path.exists(path)
      with open(path, "a") as f:
        if new:
          f.write(",".join(POWER_LOG_FIELDS) + "\n")
        f.write(",".join("" if row[k] is None else str(row[k]) for k in POWER_LOG_FIELDS) + "\n")
    except OSError:
      cloudlog.exception("sentryd: power log write failed")
    self.pm.open("log")

  def put_lease(self, key: str, seconds: float) -> None:
    self.params.put(key, int(time.monotonic() + seconds) if seconds > 0 else 0)

  # ---- arming ----
  def arm(self) -> None:
    from openpilot.sunnypilot.system.sentry.imu_fifo import ImuFifo
    if not self.imu_safe():
      return
    try:
      self.imu = ImuFifo()
      self.imu.start()
    except Exception:
      cloudlog.exception("sentryd: imu start failed")
      self.imu = None
      self.set_state("disarmed", "imu_error")
      return
    self.jolt = JoltDetector(self.cfg["jolt_mg"])
    self.armed_t = time.monotonic()
    self.pm.open("armed")
    self.set_state("armed")

  def disarm(self, reason: str) -> None:
    self.stop_cameras()
    if self.imu is not None:
      try:
        if self.imu_safe():
          self.imu.power_down()
        self.imu.close()
      except Exception:
        cloudlog.exception("sentryd: imu power down failed")
      self.imu = None
    self.set_state("disarmed", reason)

  def stop_cameras(self) -> None:
    self.put_lease("SentryEncodeUntil", 0)
    self.put_lease("SentryCameraUntil", 0)
    self.put_lease("SentryPreRollUntil", 0)
    self.preroll_lease_t = 0.0
    self.vipc = None
    for b in self.preroll_bufs.values():
      b.clear()

  # ---- pre-roll ----
  def preroll_active(self) -> bool:
    return self.cfg["preroll"] and not self.hot and self.state in ("armed", "recording")

  def keep_preroll(self, now: float) -> None:
    """Renew the pre-roll camera lease and move encoded packets into the in-memory buffers."""
    if now - self.preroll_lease_t > PREROLL_LEASE_REFRESH_S:
      self.put_lease("SentryPreRollUntil", PREROLL_LEASE_S)
      self.preroll_lease_t = now
    if self.rec is not None:
      return  # pump_recording reads the sockets while a clip is open
    for svc, sock in self.socks.items():
      buf = self.preroll_bufs[svc]
      for msg in messaging.drain_sock(sock):
        e = getattr(msg, svc)
        buf.add(msg.logMonoTime / 1e9, bytes(e.header), bytes(e.data))

  def check_thermal(self, now: float) -> None:
    if now - self.last_thermal_t < THERMAL_PERIOD_S:
      return
    self.last_thermal_t = now
    self.soc_temp = read_soc_temp()
    if self.soc_temp is None:
      return
    if not self.hot and self.soc_temp >= PREROLL_HOT_C:
      self.hot = True
      cloudlog.event("sentryd.preroll_paused", temp_c=self.soc_temp)
      if self.rec is None:
        self.stop_cameras()
      self.write_status()
    elif self.hot and self.soc_temp <= PREROLL_COOL_C:
      self.hot = False
      cloudlog.event("sentryd.preroll_resumed", temp_c=self.soc_temp)
      self.write_status()

  # ---- triggers ----
  def poll_imu(self, now: float) -> tuple[str, float] | None:
    if self.imu is None or now - self.last_imu_t < IMU_PERIOD_S:
      return None
    self.last_imu_t = now
    if self.onroad():
      return None
    try:
      samples = self.imu.read()
    except Exception:
      cloudlog.exception("sentryd: imu read failed")
      return None
    hit = None
    for s in samples:
      kind, val = self.jolt.update(s)
      if kind is not None and (hit is None or val > hit[1]):
        hit = (kind, val)
    return hit

  def poll_motion(self, now: float) -> tuple[str, float] | None:
    if not self.cfg["cabin_motion"]:
      return None
    # in pre-roll camerad_sentry already runs the cabin camera
    if not self.preroll_active() and now - self.camera_lease_t > CAMERA_LEASE_S / 3:
      self.put_lease("SentryCameraUntil", CAMERA_LEASE_S)
      self.camera_lease_t = now
    if now - self.last_motion_t < MOTION_PERIOD_S:
      return None
    self.last_motion_t = now
    try:
      from msgq.visionipc import VisionIpcClient, VisionStreamType
      if self.vipc is None:
        self.vipc = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_DRIVER, True)
      if not self.vipc.is_connected() and not self.vipc.connect(False):
        return None
      buf = self.vipc.recv(100)
      if buf is None:
        return None
      # buf.data is a memoryview over the shared frame; the Y plane comes first
      y = np.frombuffer(buf.data, dtype=np.uint8, count=buf.height * buf.stride).reshape(buf.height, buf.stride)[:, :buf.width]
      moved, frac = self.motion.update(y[::16, ::16])
      return ("motion", frac) if moved else None
    except Exception:
      cloudlog.exception("sentryd: cabin camera read failed")
      self.vipc = None
      return None

  # ---- recording ----
  def start_recording(self, kind: str, value: float, now: float) -> None:
    name = f"{datetime.now():%Y-%m-%d--%H-%M-%S}_{kind}"
    path = os.path.join(self.root, name)
    os.makedirs(path, exist_ok=True)
    open(os.path.join(path, RECORDING_MARKER), "w").close()
    preroll = self.preroll_active()
    if preroll:
      self.keep_preroll(now)  # pull in the newest packets first
    else:
      for sock in self.socks.values():
        messaging.drain_sock_raw(sock)
    clip_s = self.cfg["clip_s"]
    self.rec = {"path": path, "kind": kind, "value": round(value, 3), "t0": now, "end": now + clip_s,
                "hard_end": now + 2 * clip_s, "files": {}, "first_frame_s": {}, "frames": {}, "triggers": 1,
                "wall": datetime.now().isoformat(timespec="seconds"), "voltage_at_trigger": self.pm.now()["v_inst"],
                "preroll": preroll}
    self.pm.open("clip")
    if preroll:
      t_boot = time.clock_gettime(time.CLOCK_BOOTTIME)  # same clock as logMonoTime
      for svc, buf in self.preroll_bufs.items():
        items = buf.take()
        if not items:
          continue
        f = self.rec["files"][svc] = open(os.path.join(path, ENCODE_SERVICES[svc]), "wb")
        self.rec["first_frame_s"][svc] = round(items[0][0] - t_boot, 2)  # negative: before the trigger
        for _, h, d in items:
          if h:
            f.write(h)
          f.write(d)
        self.rec["frames"][svc] = len(items)
    else:
      self.put_lease("SentryEncodeUntil", ENCODE_LEASE_S)
      self.encode_lease_t = now
    self.clips += 1
    cloudlog.event("sentryd.trigger", kind=kind, value=value, path=path)
    self.set_state("recording", kind)

  def extend_recording(self, kind: str, now: float) -> None:
    rec = self.rec
    rec["triggers"] += 1
    rec["end"] = min(rec["hard_end"], max(rec["end"], now + self.cfg["clip_s"] / 2))

  def pump_recording(self, now: float) -> None:
    rec = self.rec
    for svc, sock in self.socks.items():
      for msg in messaging.drain_sock(sock):
        e = getattr(msg, svc)
        f = rec["files"].get(svc)
        if f is None:
          if len(e.header) == 0:
            continue  # start on a keyframe
          f = rec["files"][svc] = open(os.path.join(rec["path"], ENCODE_SERVICES[svc]), "wb")
          rec["first_frame_s"][svc] = round(now - rec["t0"], 2)
        if len(e.header):
          f.write(e.header)
        f.write(e.data)
        rec["frames"][svc] = rec["frames"].get(svc, 0) + 1
    # short lease, renewed every few seconds (each renewal is a params file write)
    if rec["preroll"]:
      self.keep_preroll(now)
    elif now - self.encode_lease_t > ENCODE_LEASE_REFRESH_S:
      self.put_lease("SentryEncodeUntil", ENCODE_LEASE_S)
      self.encode_lease_t = now

  def finish_recording(self, now: float) -> None:
    rec, self.rec = self.rec, None
    for f in rec["files"].values():
      f.close()
    meta = {k: rec[k] for k in ("kind", "value", "wall", "triggers", "first_frame_s", "frames", "voltage_at_trigger",
                                "preroll")}
    meta["power"] = self.pm.stats("clip")
    meta["cut_short"] = rec.get("cut_short", "")
    meta["duration_s"] = round(now - rec["t0"], 1)
    meta["jolt_threshold_mg"] = self.cfg["jolt_mg"]
    try:
      with open(os.path.join(rec["path"], "event.json"), "w") as f:
        json.dump(meta, f, indent=1)
      os.remove(os.path.join(rec["path"], RECORDING_MARKER))
    except OSError:
      cloudlog.exception("sentryd: event metadata write failed")
    cloudlog.event("sentryd.clip", **meta)
    if not rec["preroll"]:
      self.put_lease("SentryEncodeUntil", 0)
    elif not self.preroll_active():
      self.put_lease("SentryPreRollUntil", 0)  # paused (hot) or turned off during the clip
      self.preroll_lease_t = 0.0
    prune_to_quota(self.root)
    self.cooldown_until = now + COOLDOWN_S

  # ---- main ----
  def step(self) -> None:
    now = time.monotonic()
    self.sm.update(0)

    if self.sm.updated["peripheralState"]:
      ps = self.sm["peripheralState"]
      self.pm.update_car(now, ps.voltage, ps.current)
    if now - self.last_som_t >= SOM_POWER_PERIOD_S:
      self.last_som_t = now
      try:
        self.pm.update_som(now, HARDWARE.get_som_power_draw())
      except Exception:
        pass
    if now - self.last_log_t >= POWER_LOG_PERIOD_S:
      self.last_log_t = now
      self.log_power()
    if now - self.last_power_event_t >= POWER_EVENT_PERIOD_S:
      self.last_power_event_t = now
      cloudlog.event("sentryd.power", state=self.state, clips=self.clips, **self.pm.now(), **self.pm.stats("event"))
      self.pm.open("event")
    if now - self.last_status_t >= STATUS_PERIOD_S:
      self.write_status()

    if now - self.last_params_t > PARAMS_PERIOD_S:
      self.last_params_t = now
      was_preroll = self.preroll_active()
      self.cfg = read_settings(self.params)
      self.jolt.threshold_mg = self.cfg["jolt_mg"]
      for b in self.preroll_bufs.values():
        b.seconds = self.cfg["preroll_s"]
      if (not self.cfg["cabin_motion"] or self.preroll_active()) and self.state == "armed" and self.camera_lease_t:
        self.put_lease("SentryCameraUntil", 0)
        self.camera_lease_t = 0.0
        self.vipc = None
      if was_preroll and not self.preroll_active() and self.rec is None:
        self.stop_cameras()

    if self.state == "disarmed":
      return

    if self.state == "waiting":
      if self.voltage_mv is not None and self.voltage_mv < self.cfg["min_mv"]:
        self.disarm("low_voltage")
      elif self.voltage_mv is not None and now - self.start_t > self.cfg["arm_delay_s"]:
        self.arm()
      return

    # armed or recording
    if self.cfg["preroll"]:
      self.check_thermal(now)
    if self.preroll_active():
      self.keep_preroll(now)
    hit = self.poll_imu(now)
    motion = self.poll_motion(now)
    hit = hit or motion

    if self.rec is not None:
      if hit:
        self.extend_recording(hit[0], now)
      self.pump_recording(now)
      low = self.voltage_mv is not None and self.voltage_mv < self.cfg["min_mv"]
      if low:
        self.rec["cut_short"] = "low_voltage"
      if low or now >= self.rec["end"]:
        self.finish_recording(now)
        self.set_state("armed")
      return

    if self.voltage_mv is not None and self.voltage_mv < self.cfg["min_mv"]:
      self.disarm("low_voltage")
    elif now - self.armed_t > self.cfg["max_armed_s"]:
      self.disarm("max_armed_time")
    elif self.clips >= MAX_CLIPS:
      self.disarm("max_clips")
    elif hit and now >= self.cooldown_until:
      self.start_recording(hit[0], hit[1], now)

  def run(self) -> None:
    try:
      while True:
        self.step()
        if self.rec is not None:
          time.sleep(0.05)
        elif self.preroll_active():
          time.sleep(PREROLL_PERIOD_S)
        else:
          time.sleep(IMU_PERIOD_S)
    finally:
      # no IMU writes here: sensord may already be initializing it
      if self.rec is not None:
        self.finish_recording(time.monotonic())
      self.stop_cameras()


def main():
  Sentryd().run()


if __name__ == "__main__":
  main()
