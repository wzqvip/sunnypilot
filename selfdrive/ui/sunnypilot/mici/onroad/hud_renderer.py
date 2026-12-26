"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import pyray as rl

from cereal import custom
from openpilot.common.constants import CV
from openpilot.selfdrive.ui.mici.onroad.hud_renderer import HudRenderer, KM_TO_MILE
from openpilot.selfdrive.ui.sunnypilot.onroad.blind_spot_indicators import BlindSpotIndicators
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.text_measure import measure_text_cached

SccVisionState = custom.LongitudinalPlanSP.SmartCruiseControl.VisionState
SccMapState = custom.LongitudinalPlanSP.SmartCruiseControl.MapState
CURVE_VISION_STATES = (SccVisionState.entering, SccVisionState.turning)
CURVE_MAP_STATES = (SccMapState.turning,)

# fork (HudShowSpeeds): speed panel at the top right of the camera view:
# current speed, set speed, and the curve target speed while smart cruise control slows for a curve
PANEL_MARGIN = 10
CURRENT_SPEED_SIZE = 84
VALUE_SIZE = 60
LEAD_SIZE = 44
LABEL_SIZE = 26
LABEL_COLOR = rl.Color(220, 220, 220, 255)
VALUE_HEIGHT = 0.78  # visible digit height relative to the font size (Inter)
VALUE_TOP_PAD = 0.12  # empty space above the digits inside the font's line box
COLUMN_GAP = 20
ROW_GAP = 14
M_TO_FT = 3.28084
# HudGapUnit values
GAP_AUTO, GAP_METERS, GAP_FEET, GAP_SECONDS = 0, 1, 2, 3
CRUISE_DASH = "\u2013"  # shown for a time gap while nearly stopped
LEAD_SLOWER = rl.Color(255, 110, 90, 255)  # lead noticeably slower than us
WHITE = rl.Color(255, 255, 255, 255)
SPEED_AT_SET = rl.Color(70, 230, 110, 255)
CURVE_COLOR = rl.Color(255, 214, 0, 255)
OUTLINE = rl.Color(0, 0, 0, 170)
OUTLINE_OFFSETS = ((-2, 0), (2, 0), (0, -2), (0, 2), (-2, -2), (2, 2), (-2, 2), (2, -2))
BACKDROP = rl.Color(0, 0, 0, 90)
PARAM_READ_FRAMES = 40

GEAR_TEXT = {'park': 'P', 'reverse': 'R', 'neutral': 'N', 'drive': 'D', 'low': 'L', 'sport': 'S', 'eco': 'E', 'manumatic': 'M', 'brake': 'B'}
GEAR_COLOR = {'P': WHITE, 'R': rl.Color(255, 80, 80, 255), 'N': rl.Color(255, 150, 60, 255)}
GEAR_DEFAULT_COLOR = rl.Color(110, 190, 255, 255)  # D / D1..D6


class HudRendererSP(HudRenderer):
  def __init__(self):
    super().__init__()
    self.blind_spot_indicators = BlindSpotIndicators()
    self._show_speeds = False
    self._param_frame = 0
    self._curve_speed = 0.  # display units, 0 = no curve slowdown
    self._gear = ''
    self._lead_dist = 0.  # m, 0 = no lead
    self._lead_speed = 0.  # display units
    self._lead_slower = False
    self._gap_unit = GAP_AUTO
    self._lead_gap_s = 0.  # s, distance / own speed

  def _update_state(self) -> None:
    super()._update_state()
    self.blind_spot_indicators.update()

    if self._param_frame % PARAM_READ_FRAMES == 0:
      self._show_speeds = ui_state.params.get_bool("HudShowSpeeds")
      try:
        self._gap_unit = int(ui_state.params.get("HudGapUnit", return_default=True))
      except (TypeError, ValueError):
        self._gap_unit = GAP_AUTO
    self._param_frame += 1

    self._curve_speed = 0.
    self._gear = GEAR_TEXT.get(str(ui_state.sm['carState'].gearShifter), '')
    if self._gear == 'D':
      step = ui_state.sm['carStateSP'].gearStep
      if 0 < step < 10:
        self._gear = f'D{step}'
    self._lead_dist = 0.
    if self._show_speeds:
      lead = ui_state.sm['radarState'].leadOne
      if lead.status and lead.dRel > 0:
        conversion = CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH
        v_ego = ui_state.sm['carState'].vEgo
        self._lead_dist = lead.dRel
        self._lead_speed = max(0., lead.vLead) * conversion
        self._lead_slower = lead.vLead < v_ego - 1.5
        self._lead_gap_s = lead.dRel / v_ego if v_ego > 1. else 0.
      scc = ui_state.sm['longitudinalPlanSP'].smartCruiseControl
      targets = []
      if scc.vision.state in CURVE_VISION_STATES and scc.vision.vTarget > 0:
        targets.append(scc.vision.vTarget)
      if scc.map.state in CURVE_MAP_STATES and scc.map.vTarget > 0:
        targets.append(scc.map.vTarget)
      if targets:
        conversion = CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH
        self._curve_speed = min(targets) * conversion

  def _render(self, rect: rl.Rectangle) -> None:
    super()._render(rect)
    self.blind_spot_indicators.render(rect)
    if self._show_speeds and self._can_draw_top_icons:
      self._draw_speed_panel(rect)

  def _draw_text(self, font: rl.Font, text: str, pos: rl.Vector2, size: int, color: rl.Color) -> None:
    # dark outline so light text stays readable against a bright sky
    for dx, dy in OUTLINE_OFFSETS:
      rl.draw_text_ex(font, text, rl.Vector2(pos.x + dx, pos.y + dy), size, 0, OUTLINE)
    rl.draw_text_ex(font, text, pos, size, 0, color)

  def _measure_column(self, label: str, value: str, value_size: int) -> tuple[float, float, float]:
    label_size = measure_text_cached(self._font_semi_bold, label, LABEL_SIZE)
    value_dim = measure_text_cached(self._font_bold, value, value_size)
    return max(label_size.x, value_dim.x), label_size.x, value_dim.x

  def _draw_columns(self, columns: list, right: float, top: float) -> float:
    """Draw columns right to left: small label on top, value below, both centered. Returns the bottom y."""
    layout = []
    x = right
    bottom = top
    for label, value, value_size, color in columns:
      width, label_w, value_w = self._measure_column(label, value, value_size)
      cx = x - width / 2
      layout.append((cx, label, label_w, value, value_w, value_size, color))
      bottom = max(bottom, top + LABEL_SIZE + value_size * VALUE_HEIGHT)
      x -= width + COLUMN_GAP
    left = x + COLUMN_GAP

    pad = 10
    rl.draw_rectangle_rounded(rl.Rectangle(left - pad, top - 4, right - left + 2 * pad, bottom - top + pad), 0.25, 8, BACKDROP)
    for cx, label, label_w, value, value_w, value_size, color in layout:
      self._draw_text(self._font_semi_bold, label, rl.Vector2(cx - label_w / 2, top), LABEL_SIZE, LABEL_COLOR)
      # values share a baseline so mixed sizes line up along the bottom
      value_y = bottom - value_size * VALUE_HEIGHT - value_size * VALUE_TOP_PAD
      self._draw_text(self._font_bold, value, rl.Vector2(cx - value_w / 2, value_y), value_size, color)
    return bottom

  def _draw_speed_panel(self, rect: rl.Rectangle) -> None:
    right = rect.x + rect.width - PANEL_MARGIN
    top = rect.y + PANEL_MARGIN

    # set speed in display units (set_speed is in km/h). Not drawn as a column: the stock MAX box and the cluster show it.
    set_speed = 0.
    if self.is_cruise_set:
      set_speed = self.set_speed if ui_state.is_metric else self.set_speed * KM_TO_MILE

    # current speed: white below the set speed, green once at the set speed while engaged
    at_set_speed = self._engaged and self.is_cruise_set and round(self.speed) >= round(set_speed)
    unit = "KM/H" if ui_state.is_metric else "MPH"

    columns = [(unit, str(round(self.speed)), CURRENT_SPEED_SIZE, SPEED_AT_SET if at_set_speed else WHITE)]
    if self._gear:
      columns.append(("GEAR", self._gear, VALUE_SIZE, GEAR_COLOR.get(self._gear, GEAR_DEFAULT_COLOR)))
    if self._curve_speed > 0:
      columns.append(("CURVE", str(round(self._curve_speed)), CURRENT_SPEED_SIZE, CURVE_COLOR))
    bottom = self._draw_columns(columns, right, top)

    # lead car: distance and its speed, second row, only while a lead is tracked
    if self._lead_dist > 0:
      unit = self._gap_unit
      if unit == GAP_AUTO:
        unit = GAP_METERS if ui_state.is_metric else GAP_FEET
      if unit == GAP_SECONDS:
        dist_label, dist_text = "GAP S", f"{self._lead_gap_s:.1f}" if self._lead_gap_s > 0 else CRUISE_DASH
      elif unit == GAP_FEET:
        dist_label, dist_text = "GAP FT", str(round(self._lead_dist * M_TO_FT))
      else:
        dist_label, dist_text = "GAP M", str(round(self._lead_dist))
      lead_color = LEAD_SLOWER if self._lead_slower else WHITE
      self._draw_columns([("LEAD", str(round(self._lead_speed)), LEAD_SIZE, lead_color),
                          (dist_label, dist_text, LEAD_SIZE, WHITE)], right, bottom + ROW_GAP)

  def _has_blind_spot_detected(self) -> bool:

    return self.blind_spot_indicators.detected
