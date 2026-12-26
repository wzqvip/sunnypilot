import math
import os
import random

import numpy as np

from openpilot.sunnypilot.system.sentry.helpers import JoltDetector, MotionDetector, RECORDING_MARKER, angle_deg, \
                                                       delete_oldest_event, prune_to_quota

G = (0.0, 1000.0, 50.0)  # device mounted on the windshield, gravity mostly on y (mg)


def noisy(base, sigma=3.0):
  return tuple(b + random.gauss(0, sigma) for b in base)


def feed(det, samples):
  return [det.update(s) for s in samples]


class TestJolt:
  def setup_method(self):
    random.seed(0)

  def test_quiet_car_never_triggers(self):
    det = JoltDetector(30)
    out = feed(det, [noisy(G) for _ in range(26 * 600)])  # 10 minutes at 26 Hz
    assert all(k is None for k, _ in out)

  def test_self_test_step_triggers(self):
    det = JoltDetector(150)
    feed(det, [noisy(G) for _ in range(100)])
    step = (G[0] + 350, G[1] + 425, G[2] + 345)
    kinds = [k for k, _ in feed(det, [noisy(step) for _ in range(8)])]
    assert kinds[0] == "jolt"

  def test_threshold_respected(self):
    det = JoltDetector(150)
    feed(det, [noisy(G) for _ in range(100)])
    kinds = [k for k, _ in feed(det, [noisy((G[0] + 80, G[1], G[2])) for _ in range(3)])]
    assert "jolt" not in kinds

  def test_no_trigger_during_warmup(self):
    det = JoltDetector(30)
    out = feed(det, [G] + [(500, 500, 500)] * 10)
    assert all(k is None for k, _ in out)

  def test_slow_tilt(self):
    det = JoltDetector(150, tilt_deg=4.0)
    feed(det, [noisy(G) for _ in range(100)])
    kinds = []
    for i in range(26 * 60):  # 8 degrees over one minute, far too slow to be a jolt
      a = math.radians(8.0 * i / (26 * 60))
      s = (1000 * math.sin(a), 1000 * math.cos(a), 50.0)
      kinds.append(det.update(noisy(s))[0])
    assert "jolt" not in kinds
    assert kinds.count("tilt") in (1, 2)

  def test_angle(self):
    assert abs(angle_deg((0, 1, 0), (1, 0, 0)) - 90) < 1e-6
    assert angle_deg((0, 0, 0), (1, 0, 0)) == 0.0


class TestMotion:
  def test_static_and_moving(self):
    rng = np.random.default_rng(0)
    base = rng.integers(40, 200, size=(76, 121), dtype=np.uint8)
    det = MotionDetector()
    for _ in range(5):
      noise = rng.integers(-5, 6, size=base.shape)
      assert det.update(np.clip(base + noise, 0, 255).astype(np.uint8))[0] is False
    moved = base.copy()
    moved[20:60, 30:80] = 255  # a person leaning into the frame
    assert det.update(moved)[0] is False  # needs two frames
    assert det.update(moved)[0] is True

  def test_single_flash_ignored(self):
    base = np.full((76, 121), 100, dtype=np.uint8)
    det = MotionDetector()
    det.update(base)
    det.update(np.full_like(base, 200))
    assert det.update(base)[0] is False


class TestClipFolder:
  def _event(self, root, name, size, recording=False):
    d = os.path.join(root, name)
    os.makedirs(d)
    with open(os.path.join(d, "fcamera.hevc"), "wb") as f:
      f.write(b"\0" * size)
    if recording:
      open(os.path.join(d, RECORDING_MARKER), "w").close()

  def test_prune_oldest_first_skips_recording(self, tmp_path):
    root = str(tmp_path)
    self._event(root, "2026-12-26--01-00-00_jolt", 400)
    self._event(root, "2026-12-26--02-00-00_jolt", 400)
    self._event(root, "2026-12-26--03-00-00_jolt", 400, recording=True)
    open(os.path.join(root, "status.json"), "w").close()
    assert prune_to_quota(root, max_bytes=500) == ["2026-12-26--01-00-00_jolt", "2026-12-26--02-00-00_jolt"]
    assert sorted(os.listdir(root)) == ["2026-12-26--03-00-00_jolt", "status.json"]
    assert delete_oldest_event(root) is None

  def test_missing_root(self, tmp_path):
    assert prune_to_quota(str(tmp_path / "nope")) == []
    assert delete_oldest_event(str(tmp_path / "nope")) is None


class TestPower:
  def test_integration_and_windows(self):
    from openpilot.sunnypilot.system.sentry.helpers import PowerMonitor
    pm = PowerMonitor(tau_s=30)
    pm.open("session")
    t = 0.0
    for _ in range(7200):  # one hour at 2 Hz, 12.6 V, 150 mA
      pm.update_car(t, 12600, 150)
      pm.update_som(t, 0.9)
      t += 0.5
    s = pm.stats("session")
    assert abs(s["car_mah"] - 150) < 0.1
    assert abs(s["car_wh"] - 1.89) < 0.01
    assert abs(s["car_w_avg"] - 1.89) < 0.001
    assert abs(s["som_w_avg"] - 0.9) < 0.001
    assert s["v_min"] == 12.6

    pm.open("clip")
    for _ in range(90):  # 45 s recording at 300 mA with a sag
      pm.update_car(t, 12300, 300)
      t += 0.5
    c = pm.stats("clip")
    assert c["v_min"] == 12.3
    assert abs(c["car_w_avg"] - 12.3 * 0.3) < 0.05
    assert pm.stats("session")["v_min"] == 12.3
    assert 12.3 < pm.v_lpf / 1000 < 12.6  # low pass lags the sag

  def test_gap_not_integrated(self):
    from openpilot.sunnypilot.system.sentry.helpers import PowerMonitor
    pm = PowerMonitor()
    pm.open("s")
    pm.update_car(0, 12000, 1000)
    pm.update_car(3600, 12000, 1000)  # an hour without messages counts as at most 5 s
    assert pm.stats("s")["car_mah"] < 1.5

  def test_ignores_missing_voltage(self):
    from openpilot.sunnypilot.system.sentry.helpers import PowerMonitor
    pm = PowerMonitor()
    pm.update_car(0, 0, 0)
    assert pm.v_lpf is None and pm.now()["v_inst"] is None

  def test_som_average_when_window_opens_before_first_sample(self):
    from openpilot.sunnypilot.system.sentry.helpers import PowerMonitor
    pm = PowerMonitor()
    pm.open("s")
    for i in range(20):
      pm.update_som(i, 1.0 if i < 10 else 3.0)
    assert abs(pm.stats("s")["som_w_avg"] - (10 * 1.0 + 9 * 3.0) / 19) < 1e-3  # each reading holds until the next


class TestPreRoll:
  @staticmethod
  def feed(buf, seconds, fps=20, gop=20):
    for i in range(int(seconds * fps)):
      buf.add(i / fps, b"H" if i % gop == 0 else b"", b"x" * 10)

  def test_waits_for_keyframe(self):
    from openpilot.sunnypilot.system.sentry.helpers import PreRollBuffer
    buf = PreRollBuffer(5)
    buf.add(0.0, b"", b"p")
    assert not buf.q
    buf.add(0.05, b"H", b"k")
    assert len(buf.q) == 1 and buf.q[0][1] == b"H"

  def test_keeps_window_from_keyframe(self):
    from openpilot.sunnypilot.system.sentry.helpers import PreRollBuffer
    buf = PreRollBuffer(5)
    self.feed(buf, 30)  # keyframe every 1 s
    items = buf.take()
    assert items[0][1] == b"H"
    span = items[-1][0] - items[0][0]
    assert 5.0 <= span < 6.0  # whole window covered, at most one extra GOP
    assert buf.nbytes == 0 and not buf.q

  def test_bytes_tracked(self):
    from openpilot.sunnypilot.system.sentry.helpers import PreRollBuffer
    buf = PreRollBuffer(3)
    self.feed(buf, 20)
    assert buf.nbytes == sum(len(h) + len(d) for _, h, d in buf.q)
