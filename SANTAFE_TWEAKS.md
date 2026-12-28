# santafe-tweaks：sunnypilot 个人修改版

基于 **sunnypilot v2026.002.005**（源码标签 `v2026.002.005`，对应正式版 `release-mici`），为
**2023 Hyundai Santa Fe PHEV + comma four** 做的一组小改动。

- 安装地址：`installer.comma.ai/wzqvip/santafe-tweaks`
- 带完整历史的开发分支：[wzqvip/sunnypilot `santafe-tweaks`](https://github.com/wzqvip/sunnypilot/tree/santafe-tweaks)
  （`wzqvip/openpilot` 的同名分支是同一份代码的安装快照，因为 comma 安装器只认名为 `openpilot` 的仓库）
- 车型代码改动：[wzqvip/opendbc `santafe-tweaks`](https://github.com/wzqvip/opendbc/tree/santafe-tweaks)（以子模块引入）

## 为什么要改

之前试过 CarrotPilot。它有几项好用的功能 sunnypilot 没有：更高的转向扭矩上限、设定速度跟随油门、
起步后自动回到合适的速度、语音提示。但 Carrot 的实验模式经常被模型压速度，导航也不好用，comma connect
默认禁用，而且是开发分支。

这个分支的目标是：**保留 sunnypilot 稳定、柔和的驾驶表现，只补上这几项功能，并且不碰 panda 安全固件。**

## 改了什么

除"巡航退出后的防撞语音"外，所有新功能**默认关闭**，不打开就和原版 sunnypilot 完全一样。

### 1. 可调转向扭矩上限 `HyundaiCustomSteerMax`

- **目的**：原版把这台车的 `STEER_MAX` 写死为 255，急弯时转不够。
- **做法**：新增设置项，范围 0–384，0 表示原厂值。数值通过 `CarParamsSP.steerMaxOverride` 传给 opendbc 的现代车控制器。
- **上限 384**：这正是原版 panda 安全固件（`safety/modes/hyundai.h` 里的 `HYUNDAI_STEERING_LIMITS`）对这类车已经允许的值，所以只是用足原有余量。
  超过 384 的数值会被截断。CAN-FD 和 `ALT_LIMITS` 车型不生效。
- **调整位置**：sunnylink → Vehicle → Hyundai。下一次开车生效。建议从 320 开始逐步增加。
- **文件**：`common/params_keys.h`、`cereal/custom.capnp`、`sunnypilot/selfdrive/car/interfaces.py`，以及
  opendbc 的 `car/structs.py`、`sunnypilot/car/interfaces.py`、`car/hyundai/carcontroller.py`

### 2. 设定速度跟随油门 `SetSpeedFollowGas`

- **目的**：踩油门超车或提速后，不用再按按钮调设定速度。
- **做法**：巡航**已开启**时，踩油门超过设定速度，松开后把当时车速（取整到 1 mph 或 1 km/h）作为新的设定速度。
  只改设定速度的数值，不会开启或恢复巡航。
- **调整位置**：sunnylink → Cruise。
- **文件**：`selfdrive/car/cruise.py`、`sunnypilot/selfdrive/car/cruise_ext.py`

### 3. RES 恢复到限速 `ResumeToSpeedLimit`

- **目的**：停车、踩刹车之后按 RES 恢复巡航，速度应该回到合理的值，而不是很低的旧设定速度。
- **做法**：按 RES 时，设定速度取下面两者中**较高**的那个。没有限速数据时，就用上一次的设定速度。
  - 上一次的设定速度；
  - 当前道路限速本身，**不加**限速偏移（`SpeedLimitOffsetType` / `SpeedLimitValueOffset` 只影响行驶中的限速辅助，不影响 RES）。
    2026-12-26 改：之前加了偏移，偏移设为 +20% 时，在 45 mph 的路上按 RES 会恢复到 54 mph，比刹车前的设定速度高很多。
- **不变的部分**：SET 键行为不变（巡航未开启时按 SET，设定为当前车速，最低 25 mph）。开启巡航仍然要司机亲手按键。
- **调整位置**：sunnylink → Cruise。
- **文件**：`selfdrive/car/cruise.py`、`sunnypilot/selfdrive/car/cruise_ext.py`

### 4. 中文语音提示 `VoicePrompts`

- **目的**：用简短的中文语音代替"叮"的提示音，听到就知道发生了什么。
- **调整位置**：sunnylink → Toggles。

| 语音 | 触发条件 |
|---|---|
| 辅助驾驶已开启 / 辅助驾驶已退出 | 开启或退出时，替换原来的 engage / disengage 提示音 |
| 开始变道 | 开始自动变道 |
| 注意盲区 | 打灯变道时盲区有车（`laneChangeBlocked`） |
| 绿灯了 / 前车已起步 | sunnypilot 原有的 Green Light Alert / Lead Depart Alert（需要另外打开这两个开关） |
| 前方停车 | 实验模式下，模型规划在前方停车，并且 60 米内没有前车（红灯、停车牌等；分不出是哪一种） |
| 弯道减速 | 智能巡航（视觉或地图）因为弯道开始减速 |
| 限速 65 等 | 限速变化。英制 10–85 mph、公制 20–130 km/h 有对应语音，其他数值说"限速变化" |

- 后三类是**情景语音**，只在没有其他提示音时播放。如果 3 秒内一直没机会播，就丢掉。
- 语音只影响声音，不影响任何控制。
- 语音由 Windows 自带的"慧慧"（Microsoft Huihui）合成，格式为 48 kHz 单声道。文件在 `selfdrive/assets/sounds/voice_zh/`，
  没有放进 LFS，直接存在仓库里。
- **文件**：`selfdrive/ui/soundd.py`、`sunnypilot/selfdrive/ui/voice_prompts.py`（情景判断逻辑，不依赖消息系统，可以单独测试）

- **弯道语音的触发条件** `CurveVoiceMargin`（默认 5，单位 mph 或 km/h，跟随显示单位）：
  只有弯道目标速度比当前车速和设定速度都低至少这么多时，才播报"弯道减速"。
  弯道速度高于设定速度时不播报。设定速度取自 `carControl.hudControl.setSpeed`。
  语音进程不能订阅 `carState`，见下文"测试情况"。

### 5. 巡航退出后的防撞语音 `DisengagedCollisionVoice`（默认开启）

- **目的**：踩刹车后纵向控制会退出，但方向（MADS）还在控制，人容易以为系统还在管速度。
  而且这台车（`MANDO_RADAR`）在开启 openpilot 纵向控制时，原车雷达被关闭，**原车 AEB 不起作用**。
- **做法**：同时满足下面四个条件时，语音说"请刹车"；危险持续时每 2.5 秒重复一次。
  - 纵向控制已关闭；
  - MADS 方向控制仍开启；
  - 车速大于 1 m/s，且没有踩油门或刹车；
  - 前车接近：碰撞时间小于 2.5 秒，或者距离小于 0.8 秒车程且前车没有驶离。
- **只有语音，没有警报音，也不会刹车或改变任何控制。** 这条语音优先级高于其他提示，只让位于真正的警告音。
- **调整位置**：sunnylink → Toggles。不需要打开 `VoicePrompts` 也会工作。
- **文件**：`sunnypilot/selfdrive/ui/voice_prompts.py`、`selfdrive/ui/soundd.py`

### 6. 最大加速度 `AccelLimitPercent`（默认 100）

- **目的**：原版巡航起步和加速偏猛，想要柔和一些。
- **做法**：把规划器的最大巡航加速度乘以这个百分比（50–100，100 = 原版）。
  原版上限是：静止时 1.6 m/s²，36 km/h 时 1.2，90 km/h 时 0.8，144 km/h 时 0.6。
  普通模式和实验模式都受这个上限约束。**只限制加速，不影响刹车。**
- **调整位置**：sunnylink → Cruise → Set Speed Behavior。开车时也能改，约 5 秒内生效。
- **文件**：`sunnypilot/selfdrive/controls/lib/longitudinal_planner.py`、`selfdrive/controls/lib/longitudinal_planner.py`

### 7. 弯道减速力度 `CurveSlowdownPercent`（默认 100）

- **目的**：原版视觉弯道减速（Smart Cruise Control Vision）过弯偏快。
- **做法**：舒适横向加速度 2.0 m/s² 除以这个比例，进入弯道的判定阈值也按同样比例降低，所以减速更多、也更早。
  范围 100–150。例如 120 时，弯道速度约低 9%。
- **文件**：`sunnypilot/selfdrive/controls/lib/smart_cruise_control/vision_controller.py`

### 8. 音量：语音响度 `VoiceGainPercent` 和随车速提高音量 `SpeedAdaptiveVolume`

- **语音响度**：中文语音片段的放大倍数，范围 50–200，默认 100，重启后生效。只作用于语音，不影响原版提示音。
- **随车速提高音量**：原版音量只跟车内噪音（麦克风）走。开启后，音量再加一个随车速升高的下限：
  18 km/h 以下不变，54 km/h 约到中等音量，108 km/h 以上约到七成音量。
- **文件**：`selfdrive/ui/soundd.py`

### 9. 速度面板 `HudShowSpeeds`（comma four）

- **目的**：comma four 的行车界面原本不显示当前车速，设定速度也只在改动后显示 2.5 秒。
- **做法**：在画面右上角常驻显示：
  - 当前车速（大字）：未到设定速度时白色，巡航中达到设定速度后变绿色；
  - 当前车速左边显示挡位（P 白色、R 红色、N 橙色、D 蓝色）；
  - 弯道减速时，在挡位左边用黄色大字显示弯道目标速度（和当前车速一样大），上方标 `CURVE`。
  - 雷达跟踪到前车时，第二行显示前车速度 `LEAD`（比本车慢时变红）和车距 `GAP`。
    车距单位用 `HudGapUnit` 选择：自动（英制显示英尺 `GAP FT`，公制显示米 `GAP M`）、米、英尺、秒（`GAP S`，车距除以本车车速，即时距；车速低于 1 m/s 时显示 –）。车速单位不受影响。
  - 不再单独显示设定速度：调整时原有的 `MAX` 框和车上仪表都会显示。
  - 文字带深色描边，面板有半透明深色底，天空发白时也看得清。
- **D 挡显示具体挡位（D1–D6）**：混动和电动车的 `ELECT_GEAR` 报文里有 `Elect_Gear_Step` 信号，CarrotPilot 也是读它。
  它在 opendbc 里作为 `CarStateSP.gearStep` 读出，只用于显示，不参与控制。
  这台车没有燃油车常用的 TCU12 挡位报文。
  opendbc 的这处改动放在 [wzqvip/opendbc](https://github.com/wzqvip/opendbc) 的 `santafe-tweaks-gear` 分支（基于 `23ca87b`）。
- **文件**：`selfdrive/ui/sunnypilot/mici/onroad/hud_renderer.py`

### 10. 识别不到人脸时的红色图标 `DmNoFaceIcon`（comma four）

- **目的**：阳光强时驾驶员摄像头经常认不出人脸，原版只把驾驶员图标变灰，不容易注意到。
- **做法**：识别不到人脸（驾驶员监控改为检测手握方向盘）时，在驾驶员图标上画一个红色禁止符号。
  只改显示方式，不影响驾驶员监控本身的判断和警告。
- **文件**：`selfdrive/ui/sunnypilot/mici/onroad/driver_state.py`、`selfdrive/ui/mici/onroad/augmented_road_view.py`

### 11. 低码率座舱视频 `RecordFrontLowBitrate`

- **目的**：座舱摄像头录像每分钟约 37 MB，占全部录像约三成。
- **做法**：座舱视频改为一半分辨率、1 Mbps 录制，约每分钟 7.5 MB。
  缩放由硬件编码器完成，不额外占用 CPU。只影响录像，驾驶员监控直接读摄像头，不受影响。
  重启后生效，需要同时开启 `RecordFront`。
- **文件**：`system/loggerd/loggerd.h`、`system/loggerd/encoder/encoder.cc`

### 12. 座舱视频不上传给 comma `BlockDriverCamUploadComma`

- **目的**：座舱视频照常录制，但不上传到 comma 的服务器；行车视频和日志照常上传到 comma。
- **背景**：comma 的后台上传只自动传小日志（qlog）和低清前摄（qcamera）。
  完整视频（包括座舱视频 dcamera）只在 comma 服务器通过 athenad 请求时才上传。
- **做法**：开启后，comma 的 athenad 进程拒绝上传 `dcamera` 文件：新请求直接拒绝，之前已排队的请求在上传前丢弃。
  sunnylink 的 sunnylinkd 虽然复用同一份上传代码，但不受影响。通过 SSH 拉取文件的方式（例如自建的 homeconnect）也不受影响。
- **文件**：`system/athena/athenad.py`

### 13. sunnylink 设置界面

以上设置项都加进了 `sunnypilot/sunnylink/settings_ui_src/pages/`（vehicle / cruise / toggles），
并用 `tools/compile_settings_ui.py` 重新生成了 `settings_ui.json`，没有改动原有项目。

### 14. 停车监控（哨兵模式）`SentryMode`（默认关闭）

> 实现细节、修改的文件、实测数据和待办见 [`SENTRY_MODE.md`](SENTRY_MODE.md)。

- **目的**：车熄火后设备仍然通电。利用这段时间，停车被碰撞时自动录下前方、广角和座舱视频。
- **做法**：
  - 熄火 `SentryArmDelayMin`（默认 5）分钟后进入监控。监控期间只运行加速度计：
    IMU 以 26 Hz 低功耗模式工作，数据存进芯片自带的 FIFO，`sentryd` 每 0.25 秒读一次。
    摄像头、`sensord`、陀螺仪都不开。
  - 加速度相对缓慢跟踪的基线跳变超过 `SentryJoltMg`（默认 150 mg）时，记为碰撞（jolt）；
    重力方向慢慢偏转超过 4° 时，记为倾斜（tilt，例如被千斤顶顶起或拖车）。
  - 触发后，`sentryd` 通过 manager 启动 camerad 和 encoderd，把编码后的视频直接写进
    `/data/media/0/sentry/<时间>_<类型>/`：`fcamera.hevc`、`ecamera.hevc`、`dcamera.hevc`，另有 `event.json`。
    每段录 `SentryClipSeconds`（默认 45）秒；录制中再次触发会延长，最长到两倍。录完关掉摄像头，冷却 5 秒后继续监控。
  - 可选 `SentryCabinMotion`：同时用座舱摄像头检测画面变化（降采样后的帧差）。这需要摄像头一直开着，功耗高很多（见下表），一般不建议开。
- **可选预录 `SentryPreRoll`（默认关闭）**：监控期间一直开着前广角和座舱两路摄像头，最近 `SentryPreRollSeconds`
  （默认 15）秒的编码视频只存在内存里，平时不写盘。触发时把这段预录连同之后的片段一起保存，
  所以能录到碰撞那一刻（`event.json` 里 `first_frame_s` 为负数，表示第一帧在触发之前）。
  - 由 manager 另起一对进程 `camerad_sentry`（`DISABLE_ROAD=1`，不开前摄像头）和 `encoderd_sentry`。
  - **点火 / 熄火切换**：这对进程只在熄火时运行，和行车用的 `camerad` / `encoderd` 互斥。
    点火时 manager 先停预录进程，行车进程在同一轮等它们退出（2 秒不退出则 SIGKILL）后立即启动，
    所以点火后一定是重新启动的完整三路 camerad。第一版实车点火晚了 5.6 秒，已修复，待实测。
    熄火后，行车 camerad 先退出，到监控开始（至少 1 分钟后）才会启动预录。
  - 租约 30 秒、每 10 秒续一次（每次续约写一次 params）；`sentryd` 意外退出时摄像头最多 30 秒后关闭。
  - SoC 温度达到 70 °C 时暂停预录（摄像头关闭，退回只用加速度计），降到 60 °C 以下再恢复。
  - 开启预录时，座舱画面检测直接用这路座舱画面，不再额外开摄像头。
  - 实测白天 2.26 W、夜间 3.36 W（座舱红外灯会亮），只用加速度计时是 1.2–1.3 W。10 小时白天约 1.9 Ah、夜间约 2.8 Ah；CPU 温度 50–62 °C（12 月）。
- **保护电瓶**：
  - 电瓶电压（约 30 秒平均）低于 `SentryMinVoltageMv`（默认 12200 mV，比原版 11.8 V 关机线更严格）时停止监控；录制中也会提前结束。
  - 监控超过 `SentryMaxArmedHours`（默认 8 小时），或一次停车已经录了 30 段，也停止监控。
  - 原版的低电压关机和 `MaxTimeOffroad` 关机都不变，照常生效。
- **功耗和电压监控**（都在 `/data/media/0/sentry/` 里）：
  - `status.json`：当前状态、电瓶电压（瞬时值、平均值、本次停车最低值）、设备从电瓶取的功率
    （panda 测得的 12 V 电压 × 电流）、SoM 功率、本次停车累计用电（mAh / Wh）。约 30 秒更新一次。
  - `power_log.csv`：每分钟一行，记录整个停车过程。超过 512 kB 时轮换为 `power_log.1.csv`。
  - 每段视频的 `event.json` 里也有这段录制的平均功率、用电量和最低电压。
- **不会上传给 comma**：`sentry` 文件夹和 `realdata` 同级，不在上传目录里。uploader、athenad 和 sunnylink 只能访问 `realdata`，
  而且会拒绝带 `..` 的路径。通过 SSH 拉取（homeconnect）不受影响，需要把 `/data/media/0/sentry/` 加进拉取列表。
- **保留时间更长**：deleter 先删 `realdata` 里的行车录像，只有 `realdata` 已经删空才删哨兵视频。
  哨兵文件夹总大小上限 10 GB，超过时从最旧的开始删。一段 45 秒的视频约 60 MB。
- **不影响开车**：只在熄火状态（offroad）运行，上车点火后 manager 立即停掉它。只订阅 `peripheralState`、`managerState`
  和三路视频编码数据，**不订阅 `carState`**，也不改动 panda 和 opendbc 的安全代码。
  只有在 manager 报告 `sensord` 没有运行时，才会写 IMU 寄存器；退出时不碰 IMU，`sensord` 启动时会先复位芯片。
- **摄像头租约**：摄像头的开启请求是一个截止时间（`SentryEncodeUntil` / `SentryCameraUntil`；预录用 `SentryPreRollUntil`，见上），`sentryd` 每 2 秒续一次（8 秒有效）。
  所以即使 `sentryd` 意外退出，摄像头也会自己关掉；`sentryd` 崩溃后会自动重启。
- **测试工具**：`python -m openpilot.sunnypilot.system.sentry.fake_jolt` 用加速度计自带的自检力（约 400 mg）模拟一次碰撞。只能在熄火时用。
- **调整位置**：sunnylink → Toggles → Sentry Mode。
- **文件**：`sunnypilot/system/sentry/`（`sentryd.py`、`imu_fifo.py`、`helpers.py`、`fake_jolt.py`、`tests/`）、
  `system/manager/process_config.py`、`system/loggerd/deleter.py`、`common/params_keys.h`

**实测（2026-12-26，comma four，停车熄火，屏幕关闭，Wi-Fi，电瓶 12.6 V）**

| 状态 | 设备从电瓶取电（中位数） | SoM 功率 |
|---|---|---|
| 熄火待机，哨兵关闭 | 1.29 W（约 100 mA） | 0.85 W |
| 哨兵监控中（只开加速度计） | 1.22 W，与关闭时没有可测出的差别 | 0.87 W（`sentryd` 约占 0.8% CPU） |
| 录制中（三路摄像头 + 编码） | 3.2–3.5 W（约 270 mA），一段 45 秒约 3.2 mAh | 2.2–2.5 W |
| 开启座舱画面检测时的监控 | 3.5 W | 2.4 W |

- **漏掉的时间**：从碰撞到检测到 ≤ 0.25 秒；从检测到 manager 启动摄像头 0.37 秒；从检测到第一帧画面 2.2–2.5 秒。
  所以碰撞后大约 **2.5–3 秒** 才开始有画面，碰撞那一瞬间本身录不到。
- **电瓶消耗**：监控时约 100 mA，10 小时（`MaxTimeOffroad` 600 分钟）约 1 Ah，大约是一块 45–70 Ah 电瓶的 2%。
  开启座舱画面检测则约 280 mA，10 小时约 2.8 Ah。
- 自检模拟碰撞触发了 3 次，3 次都录到了完整可播放的视频。（座舱画面检测在 12 月 27 日之前的版本里其实没有生效，见 `SENTRY_MODE.md`。）
  杀掉 `sentryd` 后摄像头自己关掉了（这是旧的长租约；现在的 8 秒租约会更快）。
- 没有在真实碰撞、开关车门、风雨等情况下测过灵敏度，`SentryJoltMg` 可能需要按实际情况调整。

### 15. 红灯/停车标志提前刹车 `EarlyStopBrake`（默认关闭）

- **目的**：实验模式下，模型看到红灯或停车标志后，往往先轻刹，快到停止线时才重刹。
  12 月 26 日的一次红灯（下坡约 2.7°）：从 34 mph 开始减速，前 2 秒只有约 −0.6 m/s²，
  最后升到 −2.1 m/s²，快过停止线时仍是 14 mph，驾驶员踩刹车接管。
- **做法**：
  - 模型自己的规划轨迹里出现停车点（规划速度降到 0.5 m/s 以下），并且模型本身也在减速时，
    连续 3 帧确认后，取到停车点的距离 d。
  - 按 `a = −1.15 × v² / (2 × (d − 3.5 m − 0.5 s × v))` 刹车，每帧重新计算。
    系数大于 1，所以前段比匀减速略重；之后每帧都发现自己"提前了"，减速度会逐渐变小，最后一段更柔和。
    3.5 m 是停在停止线前的余量（那次红灯的回放显示，模型的停车点就在停止线上）；0.5 s × v 是执行器延迟期间走过的距离。
  - 减速度上限 −2.5 m/s²，变化率约 2 m/s³。车速低于 1 m/s 后交回原有的停车逻辑。
  - 只会增加刹车：最终目标取原目标和它的较小值，模型或 MPC 要求更重时仍按原来的执行。
  - 开始介入时写一条 `early_stop.start` 日志（车速、停车点距离、目标减速度），方便之后核对。
- **回放验证**（12 月 26 日那次红灯，完整日志）：模型在 72.7 m、32.5 mph 时规划出停车点，这个点在路面坐标里一直稳定。
  按这个停车点做闭环模拟（含 0.5 s 延迟和下坡少 0.3 m/s²）：最大约 −2.2 m/s²，之后降到 −1.4、−0.5，约停在停车点前 4 m。
  整段行程只有这一次会介入，没有误触发。
- **限制**：模型很晚才看到红灯时，它也来不及；它不会让模型更早看到红灯。
- **文件**：`sunnypilot/selfdrive/controls/lib/early_stop.py`、`selfdrive/controls/lib/longitudinal_planner.py`、
  `sunnypilot/selfdrive/controls/lib/longitudinal_planner.py`

### 16. 刹车力度不足补偿 `BrakeShortfallComp`（默认关闭）

- **目的**：这台车的纵向请求直接交给车上的 SCC，没有反馈（现代车型没有设 `longitudinalTuning` 的 PID 参数，
  执行器命令就等于规划的 `aTarget`）。12 月 26 日跟着前车停下的几次里，规划要求约 −2.6 m/s²，车实际只做到 −2.0 到 −2.2，
  后半段离前车越来越近，驾驶员踩刹车接管。
- **实测**（同一天第 17–18 段的重刹）：车在请求后约 0.2 s 开始响应，响应时间常数约 0.1 s，实际减速度约为请求的 87%。
- **做法**：
  - 用 0.25 s 前的规划目标，经过 0.2 s 的正常响应滞后，算出"正常的车应该达到的减速度"，和实际的 `aEgo` 比较。
  - 请求比 −1 m/s² 更重、车速高于 2 m/s 时，如果实际减速比应有的少（超过 0.15 m/s² 的死区），
    就把差值积分成额外的刹车请求（每秒 3 倍差值），最多加 0.6 m/s²。请求结束后约 0.3 s 内衰减掉。
  - 只会增加刹车，不会增加加速。车速低于 2 m/s 后交给原有的停车逻辑。
- **模拟**（按实测的车：0.2 s 延迟、0.1 s 滞后、87%）：目标 −2.6 时，实际从 −2.26 提高到约 −2.54，1–1.5 s 内到位；
  如果车能做到 100%，几乎不加（最多 0.02）。
- **文件**：`sunnypilot/selfdrive/controls/lib/brake_comp.py`、`selfdrive/controls/lib/longitudinal_planner.py`、
  `sunnypilot/selfdrive/controls/lib/longitudinal_planner.py`

### 17. 前方停止或急刹车辆提前刹车 `StoppedLeadBrake`（默认关闭）

- **目的**：
  - 12 月 26 日（行程 00000019 第 161 段），车速 30 mph 时雷达在 106 m 外就看到了前方停着的车，
    但规划一直只刹 −0.5 到 −0.8 m/s²，到约 55 m 才刹到 −1.3 到 −1.5，最后几米又松开，停在离前车 2.7 m 处。
    这次行程里停在前车后面的几次都停在 2.7–3.3 m，而 MPC 的目标是 6 m。
  - 第 149 段：48 m 跟车、约 50 mph，前车从 52 mph 急刹到 23 mph，规划 2.5 s 后才请求到最大刹车，驾驶员接管。
- **做法**：和第 15 项一样，只是停车点用雷达测到的前车算，而不是模型的轨迹：
  - 前车必须同时被雷达和视觉模型看到（`radar` 为真、`modelProb` > 0.5），距离 120 m 以内，连续 5 帧满足才开始。
  - 两种情况会开始：
    - 前车停着或几乎停着（低于 1.5 m/s），而且自车比前车快 3 m/s 以上；
    - 前车在急刹（雷达估计的减速度 `aLeadK` 低于 −1.5 m/s²），不管它多快。
  - 前车的停车点 = `dRel + vLead² / (2 · 减速度)`（停着的前车按 1 m/s² 算，急刹的前车按它自己的减速度算）。
  - 目标减速度 `a = −1.15 · v² / (2 · (停车点 − 6 m − 0.5 s · v))`，每帧重算，最多 −3.0 m/s²；
    开始时刹得稍重，后面逐渐变轻，停在前车后约 6 m（雷达距离，车头到前车车尾）。
  - 车速低于 4 m/s（约 9 mph）不会开始，慢速走走停停交给原规划（第一版回放时它在 3 mph 跟车时刹到 −2.5，所以加了这个条件）。
    开始后一直保持到停稳、前车开走（超过 2.5 m/s 且不再刹车）或前车丢失。
  - ACC 和实验模式下都生效（DEC 有前车时会切到 ACC，第 15 项在 ACC 下不起作用）。
  - 只会增加刹车：规划取原目标和它的较小值。车速低于 0.5 m/s 后交给原有的停车逻辑。
- **模拟**（车按实测：0.25 s 延迟、0.1 s 滞后、87%；只算这个功能，不算原规划）：
  - 停着的前车：30 mph 在 94 m 处看到，最大 −1.28，停在 6.5 m；18 mph 在 40 m 处，最大 −1.37，停在 6.5 m。
  - 前车急刹：52 mph、48 m 跟车、前车 −3.0 刹停，前车开始刹车 0.2 s 后就开始刹，最近 5.7 m。
  - 如果 −3.0 不够（例如 50 mph 在 120 m 才看到停着的车，或前车 −4 急刹），剩下的由原规划补上（最多 −3.5），和现在一样。
- **回放**（12-26 第 120–199 段的大部分，开环：用记录的数据算它会请求多少，车不会因此改变）：
  - 第 161 段：87 m 处开始（原规划约 55 m 才刹到 −1.3），有 175 帧比原规划多刹 0.3 以上。
  - 第 149 段：前车一刹车就开始，但原规划在这次也很快升到了 −3.5，所以这次它没有多刹；那次主要是车没做到 −3.5。
  - 第 182 段（55 mph 跟车到停车）：有 86 帧比原规划多刹。
  - 第一版在 3–7 mph 走走停停时会刹到 −2.5，这一版不会；高速跟车时没有误触发（只在前车停车或急刹时启动）。
- **刹车上限**：−3.5 是安全代码的上限，这个功能和第 16 项都不会超过。第 149 段车请求 −3.5 时只做到 −2.5 到 −2.8，
  所以前车急刹时主要靠更早开始刹。
- **文件**：`sunnypilot/selfdrive/controls/lib/stopped_lead.py`、`selfdrive/controls/lib/longitudinal_planner.py`、
  `sunnypilot/selfdrive/controls/lib/longitudinal_planner.py`

## 刻意没有做的

下面这些需要修改 **panda 安全固件**，所以不做：

- 扭矩超过 384（CarrotPilot 能到 409，是因为它改了安全固件）；
- 踩油门或松刹车后自动开启或恢复巡航（原版规则是纵向控制只能由司机按 SET 或 RES 开启）；
- soft hold（松刹车后自动用 SCC 保持停车）。

panda 安全固件和 `opendbc/safety/` 保持原版不变。

## 测试情况

- **本地逻辑测试全部通过**：巡航设定速度 8 项、扭矩上限取值 7 项、语音映射 9 项、情景语音 18 项、防撞语音 13 项。
- **数据格式**：新增字段能用 pycapnp 正常加载。
- **设备编译**：已在 comma four 上编译通过。
- **已修复的问题（2026-12-25）**：第一版语音进程订阅了 `carState`，让这条消息的订阅者超过 msgq 的上限（15 个）。
  超过后所有订阅者会被踢掉重连，校准和定位收不到数据，屏幕弹 commIssue、无法开启。
  现在语音进程改从 `livePose` 取车速，从 `onroadEvents` 取油门和刹车状态，不再订阅 `carState`。
  **以后加功能时不要再给 `carState` 加订阅者。**

## 跟进 sunnypilot 新版本

1. 在 [wzqvip/sunnypilot](https://github.com/wzqvip/sunnypilot) 把 `santafe-tweaks` rebase 到新的版本标签上；
   opendbc 子模块同样 rebase 到新版本对应的提交。
2. 如果改过 `settings_ui_src`，重新运行 `tools/compile_settings_ui.py`。
3. 推送开发分支，再把同一份代码以快照形式推到 `wzqvip/openpilot` 的 `santafe-tweaks` 分支，供安装使用。
