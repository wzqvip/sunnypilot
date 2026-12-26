"""
fork (SentryMode): low power accelerometer reader for the parked car.

The LSM6DS3(TR-C) runs the accelerometer alone at 26 Hz in low power mode and buffers samples in its
FIFO; sentryd drains it about once a second, so the SoC wakes once a second instead of 104 times
(sensord's interrupt loop). The gyro stays off.

Only sentryd uses this, only offroad, and only after checking that sensord is not running. It never
writes to the IMU while exiting: sensord resets the chip (SW_RESET) when it starts, and a late write
from here could undo sensord's init.
"""
import ctypes
import time

from openpilot.common.i2c import SMBus

I2C_BUS_IMU = 1
ADDR = 0x6A

REG_WHO_AM_I = 0x0F
REG_FIFO_CTRL3 = 0x08
REG_FIFO_CTRL5 = 0x0A
REG_CTRL1_XL = 0x10
REG_CTRL2_G = 0x11
REG_CTRL3_C = 0x12
REG_CTRL5_C = 0x14
REG_CTRL6_C = 0x15
REG_FIFO_STATUS1 = 0x3A
REG_FIFO_DATA_OUT_L = 0x3E

ODR_26HZ = 0b0010 << 4
FIFO_ODR_26HZ = 0b0010 << 3
FIFO_MODE_CONTINUOUS = 0b110
XL_LOW_POWER = 1 << 4
BDU_IF_INC = 0x44
MG_PER_LSB = 0.061  # +-2 g


class ImuFifo:
  def __init__(self, bus: int = I2C_BUS_IMU):
    self.bus = SMBus(bus)

  def close(self) -> None:
    self.bus.close()

  def _r(self, reg: int, n: int = 1) -> list[int]:
    return self.bus.read_i2c_block_data(ADDR, reg, n)

  def _w(self, reg: int, val: int) -> None:
    self.bus.write_byte_data(ADDR, reg, val)

  def start(self) -> None:
    assert self._r(REG_WHO_AM_I)[0] in (0x69, 0x6A)
    self._w(REG_CTRL3_C, 0x01)  # SW_RESET
    time.sleep(0.05)
    self._w(REG_CTRL3_C, BDU_IF_INC)
    self._w(REG_CTRL2_G, 0x00)  # gyro off
    self._w(REG_FIFO_CTRL3, 0x01)  # accel into FIFO, no decimation
    self._w(REG_FIFO_CTRL5, 0x00)  # bypass clears the FIFO
    self._w(REG_CTRL1_XL, ODR_26HZ)
    self._w(REG_CTRL6_C, XL_LOW_POWER)
    self._w(REG_FIFO_CTRL5, FIFO_ODR_26HZ | FIFO_MODE_CONTINUOUS)

  def power_down(self) -> None:
    self._w(REG_FIFO_CTRL5, 0x00)
    self._w(REG_CTRL1_XL, 0x00)

  def self_test_pulse(self, seconds: float = 0.3) -> None:
    """Apply the accelerometer's built-in positive self-test force (~350-450 mg step) as a fake jolt."""
    self._w(REG_CTRL5_C, 0x01)
    time.sleep(seconds)
    self._w(REG_CTRL5_C, 0x00)

  def read(self) -> list[tuple[float, float, float]]:
    st = self._r(REG_FIFO_STATUS1, 4)
    words = st[0] | ((st[1] & 0x07) << 8)
    pattern = st[2] | ((st[3] & 0x03) << 8)
    # align to an X word
    while pattern % 3 != 0 and words > 0:
      self._r(REG_FIFO_DATA_OUT_L, 2)
      words -= 1
      pattern += 1
    words -= words % 3
    raw: list[int] = []
    while words > 0:
      k = min(words, 15)  # 30 bytes, under the 32 byte SMBus block limit
      raw += self._r(REG_FIFO_DATA_OUT_L, 2 * k)
      words -= k
    vals = [ctypes.c_int16((raw[i + 1] << 8) | raw[i]).value * MG_PER_LSB for i in range(0, len(raw), 2)]
    return [(vals[i], vals[i + 1], vals[i + 2]) for i in range(0, len(vals) - 2, 3)]
