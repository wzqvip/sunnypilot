"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import pyray as rl

from cereal import custom
from openpilot.common.constants import CV
from openpilot.selfdrive.ui.mici.onroad.hud_renderer import HudRenderer, KM_TO_MILE, CRUISE_DISABLED_CHAR
from openpilot.selfdrive.ui.sunnypilot.onroad.blind_spot_indicators import BlindSpotIndicators
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.text_measure import measure_text_cached

SccVisionState = custom.LongitudinalPlanSP.SmartCruiseControl.VisionState
SccMapState = custom.LongitudinalPlanSP.SmartCruiseControl.MapState
CURVE_VISION_STATES = (SccVisionState.entering, SccVisionState.turning)
CURVE_MAP_STATES = (SccMapState.turning,)

# fork (HudShowSpeeds): speed panel at the top right of the camera view:
# current speed, set speed, and the curve target speed while smart cruise control slows for a curve
PANEL_MARGIN = 14
CURRENT_SPEED_SIZE = 84
SMALL_SIZE = 34
WHITE = rl.Color(255, 255, 255, 255)
SET_COLOR = rl.Color(235, 235, 235, 255)
SPEED_AT_SET = rl.Color(70, 230, 110, 255)
CURVE_COLOR = rl.Color(255, 214, 0, 255)
OUTLINE = rl.Color(0, 0, 0, 170)
OUTLINE_OFFSETS = ((-2, 0), (2, 0), (0, -2), (0, 2), (-2, -2), (2, 2), (-2, 2), (2, -2))
BACKDROP = rl.Color(0, 0, 0, 90)
PARAM_READ_FRAMES = 40

GEAR_TEXT = {'park': 'P', 'reverse': 'R', 'neutral': 'N', 'drive': 'D', 'low': 'L', 'sport': 'S', 'eco': 'E', 'manumatic': 'M', 'brake': 'B'}
GEAR_COLOR = {'P': WHITE, 'R': rl.Color(255, 80, 80, 255), 'N': rl.Color(255, 150, 60, 255)}
GEAR_DEFAULT_COLOR = rl.Color(110, 190, 255, 255)  # D / D1..D6
GEAR_SIZE = 56
CURVE_GAP = 28


class HudRendererSP(HudRenderer):
  def __init__(self):
    super().__init__()
    self.blind_spot_indicators = BlindSpotIndicators()
    self._show_speeds = False
    self._param_frame = 0
    self._curve_speed = 0.  # display units, 0 = no curve slowdown
    self._gear = ''

  def _update_state(self) -> None:
    super()._update_state()
    self.blind_spot_indicators.update()

    if self._param_frame % PARAM_READ_FRAMES == 0:
      self._show_speeds = ui_state.params.get_bool("HudShowSpeeds")
    self._param_frame += 1

    self._curve_speed = 0.
    self._gear = GEAR_TEXT.get(str(ui_state.sm['carState'].gearShifter), '')
    if self._gear == 'D':
      step = ui_state.sm['carStateSP'].gearStep
      if 0 < step < 10:
        self._gear = f'D{step}'
    if self._show_speeds:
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

  def _draw_speed_panel(self, rect: rl.Rectangle) -> None:
    right = rect.x + rect.width - PANEL_MARGIN
    top = rect.y + PANEL_MARGIN - 8

    # set speed in display units (set_speed is in km/h)
    set_speed = 0.
    if self.is_cruise_set:
      set_speed = self.set_speed if ui_state.is_metric else self.set_speed * KM_TO_MILE
      set_text = f"SET {round(set_speed)}"
    else:
      set_text = f"SET {CRUISE_DISABLED_CHAR}"

    # current speed: white below the set speed, green once at the set speed while engaged
    speed_text = str(round(self.speed))
    at_set_speed = self._engaged and self.is_cruise_set and round(self.speed) >= round(set_speed)
    speed_color = SPEED_AT_SET if at_set_speed else WHITE

    # measure everything first so the backdrop can cover the whole panel
    speed_size = measure_text_cached(self._font_bold, speed_text, CURRENT_SPEED_SIZE)
    set_size = measure_text_cached(self._font_semi_bold, set_text, SMALL_SIZE)
    gear_w = measure_text_cached(self._font_bold, self._gear, GEAR_SIZE).x if self._gear else 0.
    speed_left = right - speed_size.x
    gear_left = speed_left - (12 + gear_w if self._gear else 0.)
    panel_left = min(gear_left, right - set_size.x)
    panel_bottom = top + speed_size.y - 14 + set_size.y

    curve_text = str(round(self._curve_speed)) if self._curve_speed > 0 else ""
    if curve_text:
      num_size = measure_text_cached(self._font_bold, curve_text, CURRENT_SPEED_SIZE)
      label_size = measure_text_cached(self._font_semi_bold, "CURVE", SMALL_SIZE)
      block_w = max(num_size.x, label_size.x)
      curve_cx = gear_left - CURVE_GAP - block_w / 2
      panel_left = min(panel_left, curve_cx - block_w / 2)
      panel_bottom = max(panel_bottom, top + label_size.y - 14 + num_size.y)

    pad = 10
    backdrop = rl.Rectangle(panel_left - pad, top - 2, right - panel_left + 2 * pad, panel_bottom - top + pad)
    rl.draw_rectangle_rounded(backdrop, 0.25, 8, BACKDROP)

    if self._gear:
      self._draw_text(self._font_bold, self._gear, rl.Vector2(gear_left, top + (CURRENT_SPEED_SIZE - GEAR_SIZE) / 2), GEAR_SIZE,
                      GEAR_COLOR.get(self._gear, GEAR_DEFAULT_COLOR))
    self._draw_text(self._font_bold, speed_text, rl.Vector2(speed_left, top), CURRENT_SPEED_SIZE, speed_color)
    self._draw_text(self._font_semi_bold, set_text, rl.Vector2(right - set_size.x, top + speed_size.y - 14), SMALL_SIZE, SET_COLOR)

    # curve target speed: big yellow number (same size as the current speed), "CURVE" label above it
    if curve_text:
      self._draw_text(self._font_semi_bold, "CURVE", rl.Vector2(curve_cx - label_size.x / 2, top), SMALL_SIZE, CURVE_COLOR)
      self._draw_text(self._font_bold, curve_text, rl.Vector2(curve_cx - num_size.x / 2, top + label_size.y - 14),
                      CURRENT_SPEED_SIZE, CURVE_COLOR)

  def _has_blind_spot_detected(self) -> bool:

    return self.blind_spot_indicators.detected
