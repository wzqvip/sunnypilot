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
WHITE = rl.Color(255, 255, 255, 235)
GREY = rl.Color(255, 255, 255, 170)
ORANGE = rl.Color(255, 159, 28, 255)
PARAM_READ_FRAMES = 40

GEAR_TEXT = {'park': 'P', 'reverse': 'R', 'neutral': 'N', 'drive': 'D', 'low': 'L', 'sport': 'S', 'eco': 'E', 'manumatic': 'M', 'brake': 'B'}
GEAR_COLOR = {'P': WHITE, 'R': rl.Color(255, 70, 70, 255), 'N': rl.Color(255, 210, 60, 255)}
GEAR_DEFAULT_COLOR = rl.Color(70, 220, 110, 255)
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

  def _draw_speed_panel(self, rect: rl.Rectangle) -> None:
    right = rect.x + rect.width - PANEL_MARGIN
    y = rect.y + PANEL_MARGIN - 8

    def draw_right(text: str, font: rl.Font, size: int, color: rl.Color, y_pos: float) -> float:
      text_size = measure_text_cached(font, text, size)
      rl.draw_text_ex(font, text, rl.Vector2(right - text_size.x, y_pos), size, 0, color)
      return text_size.y

    # current speed, with the gear to its left
    top = y
    speed_text = str(round(self.speed))
    speed_w = measure_text_cached(self._font_bold, speed_text, CURRENT_SPEED_SIZE).x
    left = right - speed_w
    if self._gear:
      gear_w = measure_text_cached(self._font_bold, self._gear, GEAR_SIZE).x
      left -= 12 + gear_w
      rl.draw_text_ex(self._font_bold, self._gear, rl.Vector2(left, y + (CURRENT_SPEED_SIZE - GEAR_SIZE) / 2),
                      GEAR_SIZE, 0, GEAR_COLOR.get(self._gear, GEAR_DEFAULT_COLOR))
    y += draw_right(speed_text, self._font_bold, CURRENT_SPEED_SIZE, WHITE, y) - 14

    # set speed (set_speed is in km/h)
    if self.is_cruise_set:
      set_speed = self.set_speed if ui_state.is_metric else self.set_speed * KM_TO_MILE
      set_text = f"SET {round(set_speed)}"
    else:
      set_text = f"SET {CRUISE_DISABLED_CHAR}"
    y += draw_right(set_text, self._font_semi_bold, SMALL_SIZE, GREY, y)

    # curve target speed: big orange number (same size as the current speed) left of the speed, "CURVE" label above it
    if self._curve_speed > 0:
      curve_text = str(round(self._curve_speed))
      curve_right = left - CURVE_GAP
      num_w = measure_text_cached(self._font_bold, curve_text, CURRENT_SPEED_SIZE).x
      label_size = measure_text_cached(self._font_semi_bold, "CURVE", SMALL_SIZE)
      block_w = max(num_w, label_size.x)
      cx = curve_right - block_w / 2
      rl.draw_text_ex(self._font_semi_bold, "CURVE", rl.Vector2(cx - label_size.x / 2, top), SMALL_SIZE, 0, ORANGE)
      rl.draw_text_ex(self._font_bold, curve_text, rl.Vector2(cx - num_w / 2, top + label_size.y - 14), CURRENT_SPEED_SIZE, 0, ORANGE)

  def _has_blind_spot_detected(self) -> bool:

    return self.blind_spot_indicators.detected
