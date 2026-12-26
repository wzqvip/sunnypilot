# 待提交的上游问题记录

这里记下行车中遇到、值得向上游（sunnypilot / openpilot）报告的问题。

> **状态：草稿，还没有提交到任何上游仓库。** 证据（低清视频 `qcamera.ts`、日志摘录）存放在本机 `issue_evidence/`（不进 git），提交前由车主决定是否附上。

## 1. 刚变红的灯，前车通过后，模型跟着前车直行通过（openpilot 模型）

**建议提交到**：openpilot（驾驶模型行为）。

- **时间 / 路线**：2026-12-26，路线 `00000015--09a51ee267`，第 26 段约 40–43 秒（路线时间约 1600 秒）。
- **车 / 版本**：2023 Hyundai Santa Fe PHEV（CAN，有雷达），comma four；sunnypilot v2026.002.005 基础上的 `santafe-tweaks`；
  模型 OP Model 10 V3（2026-04-19）；实验模式开启，Dynamic Experimental Control（DEC）开启，Standard 跟车。
- **现象**：前方路口的灯刚变红。前车以约 47 mph 先通过，本车以约 44.6 mph 跟着通过，全程没有减速。
  驾驶员认为当时刚变红，这次通过可以接受。
- **视频**：第 40 秒和第 42 秒的画面里，本方向信号灯都是红色（`zoom_seg26_signals_20_23_36_38_40_42.jpg`）。
- **日志（28–48 秒，每 0.5 秒一行，`log_seg26_28-48s.txt`）**：
  - 模型 `action.desiredAcceleration` 一直在 −0.2 到 +0.2 之间；40–43 秒是 +0.01 到 +0.08。
  - `action.shouldStop` 一直是 0；规划轨迹里没有停车点。轨迹末端（10 秒后）速度约 45–46 mph，距离约 200 m。
  - 前车一直被雷达跟踪：距离从 44 m 拉开到 75 m，速度 46–49 mph。
  - 纵向来源是 `cruise`，DEC 处于 `acc`。
- **结论**：模型本身没有对这个红灯做出反应，也没有规划停车。即使不用 DEC、只用纯实验模式，这一帧的模型输出也是继续行驶。
  看起来模型在前车通过时，倾向于跟着前车通过刚变红的灯。
- **证据文件**（`issue_evidence/red_light_seg26/`）：
  - `red_light_seg26_25-50s.mp4`：低清前摄，第 25–50 秒（红灯在片段第 15–18 秒）；
  - `seg26_qcamera.ts`：整段原始低清视频（60 秒）；
  - `zoom_seg26_signals_20_23_36_38_40_42.jpg`：第 20、23、36、38、40、42 秒画面上部放大，看信号灯颜色；
  - `contact_sheet_seg26_every4s.jpg`：整段每 4 秒一帧（图上标的秒数是实际秒数的 4 倍，标注有误）；
  - `log_seg26_28-48s.txt`：日志摘录。

## 2. DEC 有雷达前车时强制 ACC，模型规划的停车会被忽略（sunnypilot，代码层面）

**建议提交到**：sunnypilot。**注意**：上面第 1 条不是由它造成的（那次模型本身没打算停）。这一条是读代码发现的风险，
目前还没有一次实际事件能证明它导致了闯灯。提交前最好再找一个"模型规划了停车、但 DEC 在 ACC 中被忽略"的实例。

- **代码**：`sunnypilot/selfdrive/controls/lib/dec/dec.py` 的 `_radar_mode()`：
  "If lead detected and not in standstill: always use ACC"，这条排在 slow-down（停车）判断之前。
  ACC 模式下 `LongitudinalPlannerSP.is_e2e()` 返回 False，`selfdrive/controls/lib/longitudinal_planner.py`
  完全不用模型的 `action.desiredAcceleration` 和 `action.shouldStop`。
- **风险**：前车在黄灯时通过路口、或雷达把相邻车道的车当成前车时，模型为红灯或停车标志规划的停车会被丢掉，
  本车会按前车或巡航速度继续行驶。
- **同一天看到的相关情况**（第 23 段约 33–36 秒，不是闯灯）：模型要求 −2.16 m/s²（看到前面低速起步的车），
  DEC 在 `acc`，实际由 MPC 按前车处理（`lead0`），减速到约 −1.5 后，前车加速离开，本车也跟着加速。这次处理得没有问题。
- **建议**：有前车时，如果模型规划了停车（`action.shouldStop`、轨迹终点很短，或者 DEC 自己的 slow-down 紧急度高），
  仍然用 blended；或者在 ACC 模式下也对模型的减速取 `min()`，只增加刹车。
