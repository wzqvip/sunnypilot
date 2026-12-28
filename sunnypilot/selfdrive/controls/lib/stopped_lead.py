"""
fork (StoppedLeadBrake): brake early and evenly for a stopped car ahead, and stop a few metres behind it.

On 2026-12-26 (route 00000019, seg 161) the radar saw a stopped car 106 m ahead at 30 mph, but the plan braked at
only -0.5 to -0.8 m/s^2 until about 55 m, then eased off in the last metres. That stop, and the other stops
behind a car on that drive, ended 2.7-3.3 m behind it, though the MPC aims for 6 m.

This works like EarlyStopBrake, with the stop point taken from the radar instead of the model:

    a = -FRONT_LOAD * v^2 / (2 * (dRel - STOP_GAP - v * LAG))

re-computed every frame. With FRONT_LOAD > 1, it brakes a little harder than the constant-decel minimum
at first and tapers toward the end.

It works in both ACC and Experimental mode, and it can only add braking: the planner takes min(stock target, this).
It acts only on a lead that both the radar and the vision model see in our path, confirmed over several frames,
so a stray radar return (sign, bridge, parked car on a curve) is not enough.

It starts only above START_V while closing in fast, so slow stop-and-go traffic is left to the stock planner
(a replay of 12-26 showed it braking hard behind cars crawling at 3 mph). Once started it stays on until the
stop is done, the lead moves off, or the lead is lost. A lead that is still rolling is allowed for: its stop point
is taken as dRel + vLead^2 / (2 * LEAD_DECEL).

A lead that brakes hard (radar aLeadK below BRAKING_A) is treated the same way, with its stop point taken from
its own deceleration, so braking starts as soon as the lead brakes rather than once the gap has shrunk
(seg 149 of 12-26: the lead braked from 52 to 23 mph, and the plan reached full braking 2.5 s later).
It releases once the lead stops braking (aLeadK above RELEASE_A) while still moving.
"""
from openpilot.common.swaglog import cloudlog

STOPPED_V = 1.5         # lead speed treated as stopped or nearly stopped (m/s)
RELEASE_V = 2.5         # once active, release if the lead speeds up past this (m/s)
START_V = 4.0           # only start above this ego speed (m/s, ~9 mph)
MIN_CLOSING = 3.0       # only start when closing in at least this fast (m/s)
LEAD_DECEL = 1.0        # assumed decel of a lead that is still rolling, for its stop point (m/s^2)
BRAKING_A = -1.5        # a lead braking harder than this counts, whatever its speed (m/s^2)
RELEASE_A = -0.5        # once active, a moving lead braking less than this releases it (m/s^2)
MIN_V_EGO = 0.5         # below this the stock stopping logic finishes the stop (m/s)
MAX_DIST = 120.         # ignore stopped leads further than this (m)
MIN_PROB = 0.5          # vision model must also see the lead
STOP_GAP = 6.0          # aim to stop this far behind the lead (radar distance, front bumper to its rear bumper) (m)
FRONT_LOAD = 1.15       # >1: brake harder early, taper at the end
A_MIN = -3.0            # strongest braking this helper asks for (the MPC can still ask for more)
CONFIRM_FRAMES = 5      # consecutive frames with a stopped lead before acting
LAG = 0.5               # s: distance covered before the brakes respond
JERK_ON = 0.1           # m/s^2 per 50 ms frame toward more braking (2 m/s^3)
JERK_OFF = 0.15         # m/s^2 per frame when releasing


class StoppedLeadBrake:
  def __init__(self):
    self.count = 0
    self.a_cmd = 0.
    self.latched = False
    self.active = False

  def reset(self) -> None:
    self.count = 0
    self.a_cmd = 0.
    self.latched = False
    self.active = False

  @staticmethod
  def lead_stop_distance(lead, latched: bool) -> float | None:
    """Distance to where a stopped, nearly stopped or hard-braking lead in our path will be at rest, or None."""
    if not (lead.status and lead.radar and lead.modelProb > MIN_PROB and 0. < lead.dRel < MAX_DIST):
      return None
    v_lead = max(lead.vLead, 0.)
    if v_lead <= (RELEASE_V if latched else STOPPED_V):
      decel = LEAD_DECEL
    elif lead.aLeadK < (RELEASE_A if latched else BRAKING_A):
      decel = max(-lead.aLeadK, LEAD_DECEL)
    else:
      return None
    return lead.dRel + v_lead ** 2 / (2. * decel)

  def update(self, enabled: bool, v_ego: float, lead) -> float | None:
    """Returns an accel target (m/s^2) to apply as min() with the stock one, or None."""
    target = 0.
    d = None
    if enabled and v_ego > MIN_V_EGO:
      if self.latched:
        d = self.lead_stop_distance(lead, True)
      elif v_ego > START_V and (v_ego - lead.vLead > MIN_CLOSING or lead.aLeadK < BRAKING_A):
        d = self.lead_stop_distance(lead, False)

    if d is None:
      self.count = 0
      self.latched = False
    else:
      self.count += 1
      if self.count >= CONFIRM_FRAMES:
        self.latched = True
        target = max(-FRONT_LOAD * v_ego ** 2 / (2. * max(d - STOP_GAP - v_ego * LAG, 0.5)), A_MIN)

    if not enabled:
      self.a_cmd = 0.
    elif target < self.a_cmd:
      self.a_cmd = max(target, self.a_cmd - JERK_ON)
    else:
      self.a_cmd = min(target, self.a_cmd + JERK_OFF)

    active = self.a_cmd < -0.05
    if active and not self.active:
      cloudlog.event("stopped_lead.start", v_ego=round(v_ego, 2), d_rel=round(lead.dRel, 1), target=round(target, 2))
    self.active = active
    return self.a_cmd if active else None
