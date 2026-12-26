"""
fork (SentryMode): parking monitor logic that does not depend on hardware or messaging, so it can be tested on a PC.

- JoltDetector: bumps / impacts and slow tilt (jacking, towing) from 26 Hz accelerometer samples in milli-g.
- MotionDetector: changed pixels between two downsampled cabin camera frames.
- clip folder helpers shared by sentryd and the deleter.
"""
import math
import os
import shutil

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
