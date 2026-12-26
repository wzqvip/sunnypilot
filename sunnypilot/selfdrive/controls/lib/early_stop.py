"""
fork (EarlyStopBrake): start braking for a planned stop (red light, stop sign) as soon as the model plans it,
front-loaded so the end of the stop is gentle.

The e2e model tends to brake lightly first and then hard near the line. Once the model's own trajectory reaches
a stop, the distance to that point is known, so this commands

    a = -FRONT_LOAD * v^2 / (2 * d)

re-computed every frame. With FRONT_LOAD > 1, the car brakes a little harder than the constant-decel
minimum at first. Each frame it finds itself ahead of schedule, so the deceleration tapers toward the end:
v^2 ~ d^FRONT_LOAD, which gives a ~ d^(FRONT_LOAD-1).

It can only add braking: the planner takes min(stock target, this). It only acts while the model itself is braking.
"""
import numpy as np

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.modeld.constants import ModelConstants

STOP_V = 0.5            # model trajectory speed treated as stopped (m/s)
MIN_V_EGO = 1.0         # below this the stock stopping logic finishes the stop
MAX_STOP_DIST = 150.    # ignore stops further than this (m)
MARGIN = 3.5            # aim this far short of the model's stop point (m); on 12-26 that point was at the line
FRONT_LOAD = 1.15       # >1: brake harder early, taper at the end
A_MIN = -2.5            # strongest braking this helper asks for (the model/MPC can still ask for more)
MODEL_BRAKING = -0.2    # the model's own desired accel must be below this
CONFIRM_FRAMES = 3      # consecutive model frames with a planned stop before acting
LAG = 0.5               # s: distance covered before the brakes respond (Hyundai longitudinalActuatorDelay)
JERK_ON = 0.1           # m/s^2 per 50 ms frame toward more braking (2 m/s^3)
JERK_OFF = 0.15         # m/s^2 per frame when releasing


class EarlyStop:
  def __init__(self):
    self.count = 0
    self.a_cmd = 0.
    self.stop_dist = 0.
    self.active = False

  def reset(self) -> None:
    self.count = 0
    self.a_cmd = 0.
    self.active = False

  @staticmethod
  def planned_stop_distance(model_msg) -> float | None:
    vx, px = model_msg.velocity.x, model_msg.position.x
    if len(vx) != ModelConstants.IDX_N or len(px) != ModelConstants.IDX_N:
      return None
    below = np.flatnonzero(np.asarray(vx) < STOP_V)
    if not len(below):
      return None
    d = float(px[below[0]])
    return d if 0. < d < MAX_STOP_DIST else None

  def update(self, enabled: bool, v_ego: float, model_msg) -> float | None:
    """Returns an accel target (m/s^2) to apply as min() with the stock one, or None."""
    target = 0.
    d = None
    if enabled and v_ego > MIN_V_EGO and model_msg.action.desiredAcceleration < MODEL_BRAKING:
      d = self.planned_stop_distance(model_msg)

    if d is None:
      self.count = 0
    else:
      self.count += 1
      if self.count >= CONFIRM_FRAMES:
        target = max(-FRONT_LOAD * v_ego ** 2 / (2. * max(d - MARGIN - v_ego * LAG, 1.)), A_MIN)

    if not enabled:
      self.a_cmd = 0.
    elif target < self.a_cmd:
      self.a_cmd = max(target, self.a_cmd - JERK_ON)
    else:
      self.a_cmd = min(target, self.a_cmd + JERK_OFF)

    active = self.a_cmd < -0.05
    if active and not self.active:
      cloudlog.event("early_stop.start", v_ego=round(v_ego, 2), stop_dist=round(d or 0., 1), target=round(target, 2))
    self.active = active
    self.stop_dist = d or 0.
    return self.a_cmd if active else None
