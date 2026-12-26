"""
fork (BrakeShortfallComp): when the car brakes less than the planner asked for, ask for a little more.

On this car (Hyundai CAN, openpilot longitudinal) the accel request goes to the car's SCC with no feedback:
longitudinalTuning has no PID gains, so the actuator command equals the plan's aTarget. In hard stops behind a
stopping lead (2026-12-26) the plan asked for about -2.6 m/s^2 while the car delivered -2.0 to -2.2, and nothing
corrected it.

This compares the accel the car actually achieved (aEgo) with what a normally responding car would achieve:
the planned target from one actuator delay earlier, passed through the car's usual response lag.
While the car falls short during a real braking request, it integrates the shortfall into an extra braking
request. That extra request is limited to MAX_EXTRA, and it leaks away as soon as the braking request ends.

It only ever adds braking, never acceleration. It is not active below MIN_V, so the stock stopping logic finishes the stop.
"""
from collections import deque

import numpy as np

from openpilot.common.realtime import DT_MDL

DELAY_S = 0.25       # measured 12-26: the brakes respond about 0.2 s after the request
BRAKING = -1.0       # only for braking requests stronger than this (m/s^2)
MIN_V = 2.0          # m/s
KI = 3.0             # 1/s: extra braking per second per m/s^2 of shortfall
RESPONSE_TAU = 0.2   # s: the car's normal lag after the delay (measured about 0.1 s)
DEADBAND = 0.15      # m/s^2: shortfall smaller than this is ignored (aEgo noise)
MAX_EXTRA = 0.6      # m/s^2
LEAK = 0.85          # per frame when not braking hard (about 0.3 s to fade)


class BrakeShortfallComp:
  def __init__(self, dt: float = DT_MDL):
    self.dt = dt
    self.history = deque(maxlen=max(1, round(DELAY_S / dt)) + 1)
    self.extra = 0.
    self.expected = 0.

  def reset(self) -> None:
    self.history.clear()
    self.extra = 0.
    self.expected = 0.

  def update(self, enabled: bool, a_target: float, a_ego: float, v_ego: float) -> float:
    """a_target: the planner's target before this compensation. Returns the (<= 0) amount to add to it."""
    self.history.append(a_target)
    a_then = self.history[0]
    self.expected += (a_then - self.expected) * min(1., self.dt / RESPONSE_TAU)
    braking = enabled and v_ego > MIN_V and a_target < BRAKING and a_then < BRAKING
    if braking:
      shortfall = a_ego - self.expected   # > 0: the car slowed less than a normal response would
      shortfall = shortfall - DEADBAND if shortfall > DEADBAND else min(shortfall, 0.)
      self.extra = float(np.clip(self.extra + KI * shortfall * self.dt, 0., MAX_EXTRA))
    else:
      self.extra *= LEAK
      if not enabled:
        self.extra = 0.
    return -self.extra
