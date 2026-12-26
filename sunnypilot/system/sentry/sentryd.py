#!/usr/bin/env python3
"""
fork (SentryMode): parking monitor.

Runs only offroad and only with SentryMode on (see system/manager/process_config.py). After the car has
been off for SentryArmDelayMin minutes it arms: the accelerometer runs alone at 26 Hz from the IMU FIFO
(no sensord, no cameras). On a jolt or tilt, or optionally on cabin camera motion, it asks the manager
to start camerad + encoderd (SentryEncodeUntil), writes the encoded road / wide / driver streams to
/data/media/0/sentry/<time>_<kind>/ for SentryClipSeconds, then lets the cameras stop again.

Battery: disarms below SentryMinVoltageMv (low passed), after SentryMaxArmedHours, or after
MAX_CLIPS clips in one parking session. The stock low voltage / MaxTimeOffroad shutdown in
hardwared is unchanged and still applies.

The camera requests are deadlines in CLOCK_MONOTONIC seconds that sentryd keeps pushing forward, so
the cameras stop on their own if sentryd dies.
"""
import json
import os
import time
from datetime import datetime

import cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.system.sentry.helpers import JoltDetector, MotionDetector, RECORDING_MARKER, sentry_root, prune_to_quota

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
CAMERA_LEASE_S = 15
VOLTAGE_TAU_S = 30.0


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
  }


class Sentryd:
  def __init__(self):
    self.params = Params()
    self.root = sentry_root()
    os.makedirs(self.root, exist_ok=True)
    self.sm = messaging.SubMaster(["peripheralState", "managerState"])
    self.socks = {svc: messaging.sub_sock(svc, conflate=False) for svc in ENCODE_SERVICES}

    self.cfg = read_settings(self.params)
    self.start_t = time.monotonic()
    self.state = "waiting"
    self.reason = ""
    self.armed_t = 0.0
    self.cooldown_until = 0.0
    self.clips = 0
    self.voltage_mv: float | None = None

    self.imu = None
    self.jolt = JoltDetector(self.cfg["jolt_mg"])
    self.motion = MotionDetector()
    self.vipc = None
    self.last_imu_t = 0.0
    self.last_params_t = 0.0
    self.last_motion_t = 0.0
    self.camera_lease_t = 0.0

    self.rec: dict | None = None
    self.write_status()

  # ---- helpers ----
  def onroad(self) -> bool:
    return self.params.get_bool("IsOnroad")

  def imu_safe(self) -> bool:
    """Only touch the IMU when the manager has told us sensord is not running and we're offroad."""
    if self.onroad() or not self.sm.seen["managerState"]:
      return False
    return not any(p.name == "sensord" and p.running for p in self.sm["managerState"].processes)

  def write_status(self) -> None:
    st = {"state": self.state, "reason": self.reason, "clips": self.clips,
          "voltage": round(self.voltage_mv / 1000, 2) if self.voltage_mv else None,
          "time": datetime.now().isoformat(timespec="seconds")}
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
    self.vipc = None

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
    if now - self.camera_lease_t > CAMERA_LEASE_S / 3:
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
      y = buf.data[:buf.height * buf.stride].reshape(buf.height, buf.stride)[:, :buf.width]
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
    for sock in self.socks.values():
      messaging.drain_sock_raw(sock)
    clip_s = self.cfg["clip_s"]
    self.rec = {"path": path, "kind": kind, "value": round(value, 3), "t0": now, "end": now + clip_s,
                "hard_end": now + 2 * clip_s, "files": {}, "first_frame_s": {}, "frames": {}, "triggers": 1,
                "wall": datetime.now().isoformat(timespec="seconds"), "voltage_mv": self.voltage_mv}
    self.put_lease("SentryEncodeUntil", clip_s + CAMERA_LEASE_S)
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
    self.put_lease("SentryEncodeUntil", max(1.0, rec["end"] - now) + CAMERA_LEASE_S)

  def finish_recording(self, now: float) -> None:
    rec, self.rec = self.rec, None
    for f in rec["files"].values():
      f.close()
    meta = {k: rec[k] for k in ("kind", "value", "wall", "triggers", "first_frame_s", "frames", "voltage_mv")}
    meta["duration_s"] = round(now - rec["t0"], 1)
    meta["jolt_threshold_mg"] = self.cfg["jolt_mg"]
    try:
      with open(os.path.join(rec["path"], "event.json"), "w") as f:
        json.dump(meta, f, indent=1)
      os.remove(os.path.join(rec["path"], RECORDING_MARKER))
    except OSError:
      cloudlog.exception("sentryd: event metadata write failed")
    cloudlog.event("sentryd.clip", **meta)
    self.put_lease("SentryEncodeUntil", 0)
    prune_to_quota(self.root)
    self.cooldown_until = now + COOLDOWN_S

  # ---- main ----
  def step(self) -> None:
    now = time.monotonic()
    self.sm.update(0)

    if self.sm.updated["peripheralState"] and self.sm["peripheralState"].voltage > 0:
      v = self.sm["peripheralState"].voltage
      k = 0.5 / (VOLTAGE_TAU_S + 0.5)
      self.voltage_mv = v if self.voltage_mv is None else self.voltage_mv + k * (v - self.voltage_mv)

    if now - self.last_params_t > PARAMS_PERIOD_S:
      self.last_params_t = now
      self.cfg = read_settings(self.params)
      self.jolt.threshold_mg = self.cfg["jolt_mg"]
      if not self.cfg["cabin_motion"] and self.state == "armed":
        self.put_lease("SentryCameraUntil", 0)
        self.vipc = None
      if self.state in ("armed", "recording"):
        self.write_status()

    if self.state == "disarmed":
      return

    if self.state == "waiting":
      if self.voltage_mv is not None and self.voltage_mv < self.cfg["min_mv"]:
        self.disarm("low_voltage")
      elif self.voltage_mv is not None and now - self.start_t > self.cfg["arm_delay_s"]:
        self.arm()
      return

    # armed or recording
    hit = self.poll_imu(now)
    motion = self.poll_motion(now)
    hit = hit or motion

    if self.rec is not None:
      if hit:
        self.extend_recording(hit[0], now)
      self.pump_recording(now)
      if now >= self.rec["end"]:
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
        time.sleep(0.05 if self.rec is not None else IMU_PERIOD_S)
    finally:
      # no IMU writes here: sensord may already be initializing it
      if self.rec is not None:
        self.finish_recording(time.monotonic())
      self.stop_cameras()


def main():
  Sentryd().run()


if __name__ == "__main__":
  main()
