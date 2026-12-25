"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import math

import pyray as rl

from openpilot.selfdrive.ui.mici.onroad.driver_state import DriverStateRenderer
from openpilot.selfdrive.ui.ui_state import ui_state

# fork (DmNoFaceIcon): when the driver camera cannot find the face (monitoring falls back to wheel touch),
# draw a red "no" sign over the driver icon instead of only fading it to grey
NO_FACE_RED = rl.Color(235, 40, 40, 255)
PARAM_READ_FRAMES = 40


class DriverStateRendererSP(DriverStateRenderer):
  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self._no_face_icon = False
    self._param_frame = 0

  def _update_state(self):
    super()._update_state()
    if self._param_frame % PARAM_READ_FRAMES == 0:
      self._no_face_icon = ui_state.params.get_bool("DmNoFaceIcon")
    self._param_frame += 1

  def _render(self, rect):
    super()._render(rect)
    if not (self._no_face_icon and self.should_draw and not self._force_active):
      return
    if self._is_active and self._face_detected:
      return

    # red circle with a diagonal bar, drawn at full opacity so it stands out
    cx = self._rect.x + self._rect.width / 2
    cy = self._rect.y + self._rect.height / 2
    radius = self._rect.width / 2 - 3
    thickness = max(4., self._rect.width / 12)
    rl.draw_ring(rl.Vector2(cx, cy), radius - thickness, radius, 0, 360, 48, NO_FACE_RED)
    d = (radius - thickness / 2) * math.cos(math.radians(45))
    rl.draw_line_ex(rl.Vector2(cx - d, cy - d), rl.Vector2(cx + d, cy + d), thickness, NO_FACE_RED)
