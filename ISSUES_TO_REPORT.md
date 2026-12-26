# 待提交的上游问题记录

这里记下行车中遇到、值得向上游（sunnypilot / openpilot）报告的问题。提交前先用完整日志和视频核对细节。

> **状态：草稿，还没有提交到任何上游仓库。** 证据（低清视频 `qcamera.ts`、日志摘录）存放在本机 `issue_evidence/`（不进 git），提交前由车主决定是否附上。

## 1. DEC 有前车时强制 ACC，忽略模型规划的红灯停车（sunnypilot）

- **时间 / 路线**：2026-12-26，路线 `00000015--09a51ee267`，大约第 24–27 段（待用视频确认具体时间）。
- **车 / 版本**：2023 Hyundai Santa Fe PHEV（CAN，有雷达），comma four；sunnypilot v2026.002.005 基础上的 `santafe-tweaks`；
  模型 OP Model 10 V3；实验模式开启，Dynamic Experimental Control（DEC）开启，Standard 跟车。
- **现象**：前方灯刚变红，车以约 45 mph 直接通过，没有减速。驾驶员认为当时刚变红，这次通过可以接受。
- **qlog 看到的情况**（第 26–27 段，约 2 分钟）：DEC 状态一直是 `acc`，纵向来源是 `cruise` / `lead0`，前方一直有雷达前车（37–103 m）。
- **原因（代码）**：`sunnypilot/selfdrive/controls/lib/dec/dec.py` 的 `_radar_mode()` 中，
  "If lead detected and not in standstill: always use ACC"，这条判断排在 slow-down（停车）判断之前。
  ACC 模式下 `is_e2e()` 返回 False，纵向规划完全不用模型的 `desiredAcceleration`。
  所以只要雷达跟踪到前车，模型为红灯或停车标志规划的停车就被丢掉。
  前车在黄灯时通过路口、或者雷达把相邻车道的车当成前车时，本车会跟着它通过红灯。
- **建议**：有前车时，若模型规划停车（轨迹终点很短、`action.shouldStop`，或者 DEC 自己的 slow-down 紧急度高），
  仍然用 blended 模式；或者在 ACC 模式下也对模型的减速取 `min()`，只增加刹车。
- **待补**：用完整日志确认通过路口那一刻的 DEC 状态、前车距离和速度、模型规划的停车距离，附上前摄视频片段。

## 2. 手动开启后提示 cruise fault、要求重启（待查）

- **时间 / 路线**：2026-12-26，路线 `00000015--09a51ee267` 较早的段，驾驶员手动开启巡航时出现。
- **现象**：屏幕提示巡航故障（cruise failed），要求重启车辆。
- **待查**：在完整日志中定位提示出现的时间、对应的 `onroadEvents`、当时的 CAN 状态（SCC 报文、`accFaulted`），
  判断是车辆 SCC 本身报故障，还是 openpilot 这边的问题。
