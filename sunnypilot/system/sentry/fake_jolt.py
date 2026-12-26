#!/usr/bin/env python3
"""
fork (SentryMode) test tool: fake a jolt with the accelerometer's built-in self-test force (~400 mg
step for 0.3 s) while sentryd is armed. Only for a parked car; refuses to run onroad.

  python -m openpilot.sunnypilot.system.sentry.fake_jolt
"""
from openpilot.common.params import Params
from openpilot.sunnypilot.system.sentry.imu_fifo import ImuFifo


def main():
  assert not Params().get_bool("IsOnroad"), "refusing to touch the IMU onroad"
  imu = ImuFifo()
  imu.self_test_pulse()
  print("self-test pulse sent")
  imu.close()


if __name__ == "__main__":
  main()
