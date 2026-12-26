"""
fork (SentryMode): parking monitor logic that does not depend on hardware or messaging, so it can be tested on a PC.

- JoltDetector: bumps / impacts and slow tilt (jacking, towing) from 26 Hz accelerometer samples in milli-g.
- MotionDetector: changed pixels between two downsampled cabin camera frames.
- clip folder helpers shared by sentryd and the deleter.
- PreRollBuffer: the last few seconds of one encoded stream, kept in memory, starting on a keyframe.
"""
import math
import os
import shutil
from collections import deque

from openpilot.system.hardware.hw import Paths

SENTRY_DIR_NAME = "sentry"
RECORDING_MARKER = ".recording"
SENTRY_MAX_BYTES = 10 * 1024 ** 3  # clip folder quota, oldest events are deleted first


def sentry_root() -> str:
  # sibling of realdata (/data/media/0/sentry on the device): never walked by the uploaders or athenad,
  # which only serve files under Paths.log_root() and reject '..' in requested paths
  return os.path.join(os.path.dirname(Paths.log_root().rstrip("/")), SENTRY_DIR_NAME)


class JoltDetector:
  """Feed accelerometer samples (x, y, z in milli-g). A jolt is a sample that deviates from the slowly
  tracking baseline by more than threshold_mg; a tilt is the baseline turning more than tilt_deg
  away from the reference gravity vector captured when armed."""

  def __init__(self, threshold_mg: float, tilt_deg: float = 4.0, alpha: float = 0.02, warmup_samples: int = 52):
    self.threshold_mg = threshold_mg
    self.tilt_deg = tilt_deg
    self.alpha = alpha
    self.warmup_samples = warmup_samples
    self.reset()

  def reset(self) -> None:
    self.base: list[float] | None = None
    self.ref: list[float] | None = None
    self.n = 0

  def update(self, sample) -> tuple[str | None, float]:
    """Returns (kind, value): ('jolt', deviation mg), ('tilt', degrees) or (None, deviation mg)."""
    self.n += 1
    if self.base is None:
      self.base = list(sample)
      return None, 0.0

    dev = math.sqrt(sum((s - b) ** 2 for s, b in zip(sample, self.base, strict=True)))
    # a jolt must not drag the baseline along, otherwise the tail of a long shake is missed
    k = self.alpha if dev < self.threshold_mg else self.alpha * 0.1
    self.base = [b + k * (s - b) for s, b in zip(sample, self.base, strict=True)]

    if self.n < self.warmup_samples:
      return None, dev
    if self.ref is None:
      self.ref = list(self.base)
      return None, dev

    if dev > self.threshold_mg:
      return "jolt", dev

    angle = angle_deg(self.base, self.ref)
    if angle > self.tilt_deg:
      self.ref = list(self.base)  # report once per tilt step
      return "tilt", angle
    return None, dev


def angle_deg(a, b) -> float:
  na = math.sqrt(sum(x * x for x in a))
  nb = math.sqrt(sum(x * x for x in b))
  if na < 1e-6 or nb < 1e-6:
    return 0.0
  c = sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb)
  return math.degrees(math.acos(max(-1.0, min(1.0, c))))


class MotionDetector:
  """Compares small grayscale frames (2D numpy uint8). Triggers when more than changed_fraction of
  the pixels differ by more than pixel_delta from the reference, on two consecutive frames (a
  single changed frame is usually an exposure step or headlights passing)."""

  def __init__(self, pixel_delta: int = 30, changed_fraction: float = 0.04, frames: int = 2):
    self.pixel_delta = pixel_delta
    self.changed_fraction = changed_fraction
    self.frames = frames
    self.ref = None
    self.hits = 0

  def update(self, small) -> tuple[bool, float]:
    import numpy as np
    small = small.astype(np.int16)
    if self.ref is None or self.ref.shape != small.shape:
      self.ref = small
      return False, 0.0
    frac = float(np.mean(np.abs(small - self.ref) > self.pixel_delta))
    # slow reference update absorbs gradual light changes (sunset, street lights)
    self.ref = (self.ref * 3 + small) // 4
    self.hits = self.hits + 1 if frac > self.changed_fraction else 0
    if self.hits >= self.frames:
      self.hits = 0
      self.ref = small
      return True, frac
    return False, frac


def list_events(root: str | None = None) -> list[str]:
  """Event folders, oldest first (names start with a sortable local timestamp)."""
  root = root or sentry_root()
  try:
    return sorted(d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d)))
  except FileNotFoundError:
    return []


def dir_size(path: str) -> int:
  total = 0
  for dp, _, files in os.walk(path):
    for f in files:
      try:
        total += os.path.getsize(os.path.join(dp, f))
      except OSError:
        pass
  return total


def deletable_events(root: str | None = None) -> list[str]:
  root = root or sentry_root()
  return [d for d in list_events(root) if not os.path.exists(os.path.join(root, d, RECORDING_MARKER))]


def delete_oldest_event(root: str | None = None) -> str | None:
  root = root or sentry_root()
  events = deletable_events(root)
  if not events:
    return None
  path = os.path.join(root, events[0])
  shutil.rmtree(path, ignore_errors=True)
  return path


def prune_to_quota(root: str | None = None, max_bytes: int = SENTRY_MAX_BYTES) -> list[str]:
  root = root or sentry_root()
  events = deletable_events(root)
  sizes = {d: dir_size(os.path.join(root, d)) for d in list_events(root)}  # the clip being recorded counts too
  total = sum(sizes.values())
  deleted = []
  for d in events:
    if total <= max_bytes:
      break
    shutil.rmtree(os.path.join(root, d), ignore_errors=True)
    total -= sizes[d]
    deleted.append(d)
  return deleted


class PowerMonitor:
  """Car battery voltage and what the device draws from it.

  update_car() takes the panda's 12 V measurement (peripheralState voltage mV, current mA): that is the
  whole device's draw from the car battery. update_som() takes the SoM's own draw in W. Energy is
  integrated from the start, and named windows (session, armed, clip, the minute log line) report
  averages, energy and the lowest voltage seen since they were opened."""

  MAX_DT_S = 5.0  # a gap in messages must not be integrated as if the last reading held for minutes

  def __init__(self, tau_s: float = 30.0):
    self.tau_s = tau_s
    self.v_inst: float | None = None
    self.v_lpf: float | None = None
    self.i_inst: float | None = None
    self.som_w: float | None = None
    self.last_car_t: float | None = None
    self.last_som_t: float | None = None
    self.seconds = 0.0
    self.car_wh = 0.0
    self.car_mah = 0.0
    self.som_wh = 0.0
    self.som_seconds = 0.0
    self.windows: dict[str, dict] = {}

  @property
  def car_w(self) -> float | None:
    if self.v_inst is None or self.i_inst is None:
      return None
    return self.v_inst * self.i_inst / 1e6

  def update_car(self, t: float, voltage_mv: float, current_ma: float) -> None:
    if voltage_mv <= 0:
      return
    if self.last_car_t is not None and self.v_inst is not None:
      dt = min(max(t - self.last_car_t, 0.0), self.MAX_DT_S)
      self.seconds += dt
      self.car_wh += self.v_inst * self.i_inst / 1e6 * dt / 3600
      self.car_mah += self.i_inst * dt / 3600
      k = dt / (self.tau_s + dt)
      self.v_lpf = self.v_lpf + k * (voltage_mv - self.v_lpf)
    else:
      self.v_lpf = float(voltage_mv)
    self.last_car_t = t
    self.v_inst = float(voltage_mv)
    self.i_inst = float(current_ma)
    for w in self.windows.values():
      w["v_min"] = voltage_mv if w["v_min"] is None else min(w["v_min"], voltage_mv)

  def update_som(self, t: float, watts: float) -> None:
    if self.last_som_t is not None and self.som_w is not None:
      dt = min(max(t - self.last_som_t, 0.0), self.MAX_DT_S)
      self.som_wh += self.som_w * dt / 3600
      self.som_seconds += dt
    self.last_som_t = t
    self.som_w = watts

  def open(self, name: str) -> None:
    self.windows[name] = {"seconds": self.seconds, "car_wh": self.car_wh, "car_mah": self.car_mah,
                          "som_wh": self.som_wh, "som_seconds": self.som_seconds, "v_min": self.v_inst}

  def stats(self, name: str) -> dict:
    w = self.windows[name]
    secs = self.seconds - w["seconds"]
    car_wh = self.car_wh - w["car_wh"]
    som_wh = self.som_wh - w["som_wh"]
    som_secs = self.som_seconds - w["som_seconds"]

    def r(x, n):
      return None if x is None else round(x, n)

    return {
      "seconds": round(secs, 1),
      "car_w_avg": r(car_wh * 3600 / secs if secs > 0 else self.car_w, 3),
      "car_mah": round(self.car_mah - w["car_mah"], 2),
      "car_wh": round(car_wh, 4),
      "som_w_avg": r(som_wh * 3600 / som_secs if som_secs > 0 else self.som_w, 3),
      "v_min": r(w["v_min"] / 1000 if w["v_min"] is not None else None, 3),
    }

  def now(self) -> dict:
    def v(x):
      return None if x is None else round(x / 1000, 3)
    return {"v_inst": v(self.v_inst), "v_lpf": v(self.v_lpf),
            "car_w": None if self.car_w is None else round(self.car_w, 3),
            "som_w": None if self.som_w is None else round(self.som_w, 3)}


class PreRollBuffer:
  """Encoded packets of one camera stream for the last `seconds`, always starting on a keyframe.

  Keeps the newest keyframe that is at least `seconds` old, so a clip saved from it covers the whole window.
  Packets are (t, header, data); a packet with a non-empty header starts a keyframe (GOP).
  """
  def __init__(self, seconds: float):
    self.seconds = seconds
    self.q: deque = deque()
    self.key_t: deque = deque()
    self.nbytes = 0

  def add(self, t: float, header: bytes, data: bytes) -> None:
    if not self.q and not header:
      return  # wait for a keyframe
    if header:
      self.key_t.append(t)
    self.q.append((t, header, data))
    self.nbytes += len(header) + len(data)
    self.trim(t)

  def trim(self, now: float) -> None:
    cutoff = now - self.seconds
    while len(self.key_t) >= 2 and self.key_t[1] <= cutoff:
      self.key_t.popleft()
      while self.q and self.q[0][0] < self.key_t[0]:
        _, h, d = self.q.popleft()
        self.nbytes -= len(h) + len(d)
      # packets of the new first keyframe share its time; make sure the queue starts on its header
      while self.q and not self.q[0][1]:
        _, h, d = self.q.popleft()
        self.nbytes -= len(h) + len(d)

  def span_s(self) -> float:
    return self.q[-1][0] - self.q[0][0] if self.q else 0.0

  def take(self) -> list:
    items = list(self.q)
    self.clear()
    return items

  def clear(self) -> None:
    self.q.clear()
    self.key_t.clear()
    self.nbytes = 0
