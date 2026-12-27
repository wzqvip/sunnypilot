# 哨兵模式（停车监控）开发记录

更新：2026-12-26 · 分支 `santafe-tweaks` · 车辆 2023 Santa Fe PHEV · 设备 comma four (mici)

停车熄火后，用加速度计监测碰撞和倾斜（可选座舱画面变化），触发后录下视频，存到单独的文件夹，不上传给 comma。
默认关闭（`SentryMode`）。用户说明见 `SANTAFE_TWEAKS.md` 第 14 节，本文记录做了什么、怎么实现、改了哪些文件，以及还没做完的事。

## 当前状态

| 项目 | 现状 |
| --- | --- |
| 设备运行版本 | 快照 `917e68d`（代码 `050f288`，含常开预录和点火切换修复 `f3476c5`） |
| 只推到 `fork`，还没部署 | 座舱画面检测修复、`encoderd_sentry` 等待修复（见下文"第二次停车测试"） |
| 待实测 | 点火切换修复：装上了但还没开着预录点火测过 |
| 设备上的设置 | `SentryMode` = 0，`SentryPreRoll` = 0，`SentryArmDelayMin` = 5 |
| 测试片段 | 6 段，在 `/data/media/0/sentry/` |

## 提交记录

| Commit | 内容 |
| --- | --- |
| `2a393ca` | 哨兵模式本体：IMU FIFO 读加速度计、碰撞/倾斜检测、触发录像、片段文件夹、deleter 配额、sunnylink 开关 |
| `69c3d5f` | 功耗和电压监控（`status.json`、`power_log.csv`、每段 `event.json`）；摄像头租约改为 8 秒、每 2 秒续；崩溃自动重启 |
| `fd6838c` | 记录实测功耗和延迟；修复 SoM 平均功率在统计窗口早于第一个样本时的计算 |
| `b3997ea` | 可选常开预录 `SentryPreRoll`：前广角 + 座舱两路一直开，最近 15 秒存在内存，触发时连同预录一起保存 |
| `deadc38` | 本文 |
| `f3476c5` | 点火切换修复：预录进程排在行车进程前面，行车进程在同一轮等它退出；记录预录实测 |
| `cfd1b55` | 文档：点火修复已安装 |
| （本次） | 修复座舱画面检测（一直没生效）；`encoderd_sentry` 也等行车 camerad 退出；记录夜间实测 |

## 实现方式

### 状态机（`sentryd.py`）

`waiting` → `armed` → `recording` → `armed` …；遇到下面任一情况进入 `disarmed`：
低电压 `low_voltage`、监控超时 `max_armed_time`、一次停车已录 30 段 `max_clips`、IMU 启动失败 `imu_error`。

- **waiting**：熄火后等 `SentryArmDelayMin` 分钟，并且已经读到电瓶电压。
- **armed**：只开加速度计，每 0.25 秒读一次 IMU FIFO。
- **recording**：写视频文件，到 `SentryClipSeconds` 秒结束。期间再次触发会延长，最长两倍。结束后冷却 5 秒。

### 读 IMU（`imu_fifo.py`）

- LSM6DS3（I2C 总线 1，地址 0x6A）。只开加速度计，26 Hz 低功耗模式，陀螺仪关闭。数据进芯片的连续 FIFO，每次按 30 字节一块读出。
- 没用硬件唤醒中断：试过 `WAKE_UP_SRC`，自检产生约 400 mg 的跳变也没触发。改中断也省不了电，因为 SoC 停车时不能休眠，而轮询只占 0.8% CPU。
- 只有 `IsOnroad` 为假，且 `managerState` 显示 `sensord` 没在运行时，才写 IMU 寄存器。退出时不碰 IMU，因为 `sensord` 启动时会先复位芯片。

### 触发检测（`helpers.py`）

- `JoltDetector`：加速度和缓慢跟踪的 EMA 基线之差超过 `SentryJoltMg`，记为碰撞（jolt）。超过阈值期间基线跟踪放慢 10 倍。重力方向偏转超过 4°，记为倾斜（tilt）。
- `MotionDetector`（可选 `SentryCabinMotion`）：座舱画面每 16 像素取一个点做帧差，连续 2 帧变化超过 4% 才算触发。
  `buf.data` 是 `memoryview`，要用 `np.frombuffer` 转成数组；第一版直接 `.reshape`，每次都报错，所以这个功能在修复前从没生效过。

### 录像

- **冷启动（默认）**：触发后 `sentryd` 写租约 `SentryEncodeUntil`，manager 启动 camerad + encoderd。
  `sentryd` 订阅 `roadEncodeData`、`wideRoadEncodeData`、`driverEncodeData`，从第一个关键帧开始写裸 HEVC：
  `fcamera.hevc`、`ecamera.hevc`、`dcamera.hevc`。录制中的文件夹带 `.recording` 标记，deleter 不会删它。
- **常开预录（`SentryPreRoll`，默认关）**：
  - 监控期间写租约 `SentryPreRollUntil`（30 秒有效，每 10 秒续一次）。manager 据此启动 `camerad_sentry`（`env DISABLE_ROAD=1 ./camerad`，只开前广角和座舱）和 `encoderd_sentry`。
  - `PreRollBuffer` 每路保留最近 `SentryPreRollSeconds` 秒的编码包，总是从关键帧开始。
  - 触发时先把缓冲写进文件，再接着写实时数据。`event.json` 里的 `first_frame_s` 为负数，表示第一帧在触发之前。
  - SoC 温度 ≥ 70 °C 时暂停预录（关摄像头，退回冷启动方式），≤ 60 °C 恢复。
  - 预录时，座舱画面检测直接用这路座舱画面，不再申请 `SentryCameraUntil`。

### 摄像头租约和 manager 条件（`process_config.py`）

- **租约**：租约是 params 里的 CLOCK_MONOTONIC 截止时间，manager 每轮（约 0.5 秒）和 `time.monotonic()` 比较。
  `sentryd` 停止续约，或自己挂掉，摄像头都会自己停。这些租约参数在 manager 启动和点火时都会被清除。
- **行车用的进程**：
  - `camerad` = (driverview 或 sentry_camera) 且 `camerad_sentry` 已退出。
  - `encoderd` = (started 或 sentry_encoding) 且 `encoderd_sentry` 已退出。
- **预录进程**：
  - `camerad_sentry` = 未点火、哨兵开、预录租约有效、没开驾驶员画面，且 `camerad` 已退出。
  - `encoderd_sentry` = 未点火、预录租约有效，且 `encoderd` 已退出。
- **点火**：`procs` 列表里预录进程排在行车进程前面，所以 `ensure_running` 先停掉它们（SIGINT）。
  行车进程的条件 `_wait_gone` 接着等它们退出，2 秒还没退出就 SIGKILL，再等 2 秒，然后在同一轮启动。
  点火后一定是全新启动、三路齐全的 camerad，预计只晚约 0.5 秒（待实测）。
  - 第一版是"等下一轮再启动"：实车点火时晚了 5.6 秒，因为那一轮卡在 `backup_manager` 的停止上 5 秒（见"点火切换实测"）。
- **熄火**：行车 camerad 先退出。预录要到监控开始（至少 1 分钟后）才会申请。
- **短路求值**：点火时条件里的 `started` 先判断，不会读哨兵参数。
- **sentryd 进程**：`sentryd` 本身的条件是"未点火且 `SentryMode` 开"，`restart_if_crash=True`。

### 功耗和电压监控

- `PowerMonitor` 用 `peripheralState` 的电压 × 电流（整机从车电瓶取电）积分出 Wh 和 mAh，并按约 30 秒时间常数做电压低通。另外每秒读一次 `HARDWARE.get_som_power_draw()`。
- 统计分几个窗口：`session`、`armed`、`clip`、`log`、`event`。每个窗口给出平均功率、用电量和最低电压。
- 输出：`status.json` 每 30 秒和状态变化时写；`power_log.csv` 每分钟一行，超过 512 kB 时轮换；cloudlog `sentryd.power` 每 10 分钟一条。
- 低通电压低于 `SentryMinVoltageMv` 时停止监控，录制中的片段会提前结束。原版 11.8 V 关机和 `MaxTimeOffroad` 不变。

### 片段保存和清理

- **位置**：`/data/media/0/sentry/<时间>_<类型>/`，和 `realdata` 同级。uploader、athenad、sunnylink 只服务 `realdata` 下的文件，并且拒绝 `..`，所以不会上传。
- **清理**：总大小上限 10 GiB，超过时从最旧的删，跳过正在录的文件夹。空间不足时，deleter 先删 `realdata`，删空后才删哨兵片段。
- **残留标记**：`sentryd` 启动时清掉上次异常退出留下的 `.recording` 标记。

### 约束（一直遵守）

- 只在熄火时运行。
- 不订阅 `carState`（已到 15 个读者的上限），也不订阅 `deviceState` 和 `pandaStates`。
- 不改 panda/opendbc 的安全代码，不削弱驾驶员监控。
- 改仓库原有文件时保留 CRLF。
- 部署前必须确认车已停好熄火。

## 修改的文件

| 文件 | 新建/修改 | 作用 | 涉及 commit |
| --- | --- | --- | --- |
| `sunnypilot/system/sentry/sentryd.py` | 新建 | 主程序：状态机、触发、录像、预录、租约、功耗记录、温度保护 | 全部 |
| `sunnypilot/system/sentry/helpers.py` | 新建 | `JoltDetector`、`MotionDetector`、`PowerMonitor`、`PreRollBuffer`、片段文件夹和配额 | 全部 |
| `sunnypilot/system/sentry/imu_fifo.py` | 新建 | LSM6DS3 低功耗 FIFO 读取、自检脉冲 | `2a393ca` |
| `sunnypilot/system/sentry/fake_jolt.py` | 新建 | 用 IMU 自检模拟一次碰撞，只能熄火时用 | `2a393ca` |
| `sunnypilot/system/sentry/tests/test_sentry.py` | 新建 | 碰撞、画面、配额、功耗、预录缓冲的单元测试 | 全部 |
| `sunnypilot/system/sentry/__init__.py`、`tests/__init__.py` | 新建 | 空文件 | `2a393ca` |
| `system/manager/process_config.py` | 修改 | 注册 `sentryd`、`camerad_sentry`、`encoderd_sentry`；camerad/encoderd 的租约条件和互斥 | `2a393ca`、`69c3d5f`、`b3997ea` |
| `system/loggerd/deleter.py` | 修改 | 空间不足时删最旧的哨兵片段；10 GiB 配额 | `2a393ca` |
| `common/params_keys.h` | 修改 | 新增 12 个 `Sentry*` 参数（见下表） | `2a393ca`、`b3997ea` |
| `sunnypilot/sunnylink/settings_ui_src/pages/toggles.yaml` | 修改 | sunnylink 里的 "Sentry Mode (fork)" 一节 | `2a393ca`、`fd6838c`、`b3997ea` |
| `sunnypilot/sunnylink/settings_ui.json` | 修改（生成） | 由 `compile_settings_ui.py` 从上面的 yaml 生成 | 同上 |
| `SANTAFE_TWEAKS.md` | 修改 | 第 14 节：用户说明和实测数据 | `fd6838c`、`b3997ea` |
| `SENTRY_MODE.md` | 新建 | 本文 | — |

## 参数

| 参数 | 类型/默认 | 范围 | 说明 |
| --- | --- | --- | --- |
| `SentryMode` | bool，0 | — | 总开关 |
| `SentryCabinMotion` | bool，0 | — | 座舱画面变化也触发 |
| `SentryPreRoll` | bool，0 | — | 常开预录 |
| `SentryPreRollSeconds` | int，15 | 5–30 s | 预录长度 |
| `SentryArmDelayMin` | int，5 | 1–120 min | 熄火后多久开始监控 |
| `SentryJoltMg` | int，150 | 30–2000 mg | 碰撞阈值 |
| `SentryClipSeconds` | int，45 | 10–120 s | 每段长度 |
| `SentryMinVoltageMv` | int，12200 | 11800–13500 mV | 电压下限 |
| `SentryMaxArmedHours` | int，8 | 1–48 h | 最长监控时间 |
| `SentryEncodeUntil` | int，清除 | — | 租约：冷启动录像用的 camerad + encoderd |
| `SentryCameraUntil` | int，清除 | — | 租约：座舱画面检测用的 camerad |
| `SentryPreRollUntil` | int，清除 | — | 租约：预录用的 camerad_sentry + encoderd_sentry |

上表"清除"指 `CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION`。

## 实测（2026-12-26，停车熄火，屏幕关闭，Wi-Fi，电瓶 12.6 V）

| 状态 | 设备从电瓶取电 | SoM |
| --- | --- | --- |
| 熄火，哨兵关闭 | 1.29 W（约 100 mA） | 0.85 W |
| 监控中（只开加速度计） | 1.22 W | 0.87 W |
| 录制中（三路） | 3.2–3.5 W，45 秒一段约 3.2 mAh | 2.2–2.5 W |
| 开座舱画面检测时的监控（白天） | 3.5 W（当时检测代码报错，实际只开了摄像头） | 2.4 W |
| 常开预录（两路），监控中 | 2.26 W（5 分钟中位数） | 1.57 W |
| 常开预录，录制中 | 2.28 W（45 秒平均） | 1.59 W |
| 夜间：只用加速度计 | 1.32 W | 0.84 W |
| 夜间：常开预录 | 3.36 W（座舱红外灯 69–100%） | 2.23 W |
| 夜间：冷启动录制中（三路） | 3.76 W（45 秒平均） | 2.18 W |

- **冷启动延迟**：从检测到第一帧画面 2.2–2.5 秒，其中 manager 启动 camerad 用了 0.37 秒。
- **常开预录**（2026-12-26 17:21–17:30，版本 `4a23c39`）：
  - 测量在开机后 4–9 分钟，读数可能略高。
  - 两路缓冲各 15.4–15.9 秒。`sentryd` 内存约 115 MB。CPU 温度 60–62 °C（12 月，室外停车）。
  - 模拟碰撞片段 `first_frame_s` 为 −15.9 秒；共 1219 帧，即 61 秒 × 20 fps；前广角 1344×760、座舱 672×380，都能正常解码。
  - 第 300 帧（触发前）画面正常。没有前摄像头文件，符合预期。
  - 测量期间 17:25:34 有一次不是我触发的碰撞触发，原因不明，待查看这段视频。
  - 设备上 17 个单元测试通过，ruff 通过。
  - 预录比只用加速度计（1.22 W）多约 1 W：10 小时约多 0.8 Ah，合计约 1.9 Ah。

### 点火切换实测（2026-12-26 17:30:24，真实点火）

| 时间 | 事件 |
| --- | --- |
| 17:30:24.476 | 点火，manager 停止 `camerad_sentry`、`encoderd_sentry`、`sentryd` 等 |
| 17:30:25.035 | 预录两个进程退出（0.56 秒） |
| 17:30:25.037–30.038 | manager 卡在停止 `backup_manager` 上 5 秒（原有行为：第二次 `stop(block=False)` 会阻塞等待），最后 SIGKILL |
| 17:30:30.064 | 行车 `encoderd` 启动 |
| 17:30:30.088 | 行车 `camerad` 启动（点火后 5.6 秒） |

- 行车 camerad 确实是全新启动的三路版本，驾驶相关进程正常启动。但比原版晚了约 5 秒才有画面。
  原版 camerad 点火时一直在运行，不受 `backup_manager` 阻塞影响。
- 修复：预录进程在列表里排到行车进程前面，行车进程在同一轮里等它们退出（见上文"点火"）。已装到设备（快照 `917e68d`），**还没测**，需要停车后开着预录再点火一次。
- 测试中的失误：17:30:30 我为了测切换，把 `IsDriverViewEnabled` 设成 1，14 秒后改回 0。
  当时并不知道车已经点火。在行驶中打开驾驶员画面可能会让屏幕切到座舱画面。
  以后在设备上做任何测试前先读 `IsOnroad`，读到 1 立刻停止。
- **耗电量**：10 小时监控约 1 Ah，开座舱画面检测约 2.8 Ah。
- **停车时的其他 CPU 占用**：pandad 22%、模型管理器 11%、UI 10%、hardwared 5%。

### 第二次停车测试（2026-12-27 02:52–03:10 UTC，当地晚上，版本 `917e68d`，设备在 LTE 上）

- **夜间预录功耗翻倍**：预录比只用加速度计多 2.0 W（白天多 1.0 W）。
  - 原因是座舱红外灯：`pandad` 按座舱摄像头曝光调红外灯亮度，天黑时到 69–100%（`led:torch_2`，SoM 供电）；预录关掉后是 0。
  - 红外灯让夜间座舱画面看得清，所以没有关掉它。夜间 10 小时预录约 2.8 Ah。
- **LTE**：设备没连 Wi-Fi。下载片段走 LTE 时整机读数到 6 W 以上，所以测量前先停掉了下载。
  开机以来 `ppp0` 已发送 184 MB，大部分经过 Tailscale，不全是这次测试产生的。
- **关闭预录**：`sentryd` 5 秒内发现参数变化，预录进程在关闭后 5.1 秒退出，红外灯回到 0。
- **座舱画面检测**：发现从第一版起就没生效（184 次 `cabin camera read failed`，`memoryview` 没有 `reshape`）。
  修复后在设备上单独跑了 30 秒：1344×760 画面读取正常，空车时变化 0%，没有误触发。还没测有人动时能否触发。
  开启时不会申请 `SentryCameraUntil`，只用预录那路画面（符合设计）。
- **驾驶员画面切换**（与点火同一套互斥代码）：
  - 打开时，manager 停掉预录进程，0.12 秒后在同一轮启动行车 camerad。
  - 关闭时，行车 camerad 退出后，下一轮再启动 `camerad_sentry`。
  - 发现 `encoderd_sentry` 比 `camerad_sentry` 早 0.5 秒启动，当时行车 camerad 还没退出。
    encoderd 只在启动时选一次画面流，这样可能把前摄像头也算进去。已修复：`encoderd_sentry` 也要等行车 camerad 退出。
- **冷启动回归**：关闭预录后模拟碰撞，三路都录到，从触发到第一帧 1.76 秒，每路 866 帧，录完摄像头关闭。
- **点火测试**：这次没有点火，还没测。

## 待办

### 停车后（预录）

- [x] 推 `op` 快照、更新设备，在设备上跑单元测试和 ruff（`4a23c39`，17 个通过）
- [x] 实测两路常开预录的功耗和 SoC 温度（2.26 W，60–62 °C）
- [x] 确认预录片段能播放、`first_frame_s` 为负（−15.9 秒）
- [ ] 部署点火切换修复，开着预录点火，确认行车 camerad 在约 1 秒内启动（第一版实测晚 5.6 秒）
- [ ] 查看 17:25:34 那次不明触发的视频（232 mg，单次；约 45 MB，等设备连上 Wi-Fi 再拉）
- [ ] 部署座舱画面检测修复和 `encoderd_sentry` 等待修复；有人在车里动时测一次座舱画面检测
- [ ] 夏天高温下看预录会不会频繁因 70 °C 暂停
- [ ] 另查：`backup_manager` 收到 SIGINT 后 5 秒不退出，每次点火都让 manager 卡 5 秒（原有问题，和哨兵无关）

### 省电

| 项目 | 做法 | 预计节省 | 风险 | 状态 |
| --- | --- | --- | --- | --- |
| UI 降频 | 熄火且息屏时 `selfdrive.ui.ui` 从约 60 fps 降到约 5 Hz | 0.05–0.1 W（未测） | 低 | 未开始 |
| 模型管理器降频 | 熄火空闲时 `get_available_bundles` 从 1 Hz 降到约 30 秒一次 | 0.05–0.1 W（未测） | 低 | 未开始 |
| 关蜂窝调制解调器 | 停车且有 Wi-Fi 时关 LTE | 未知 | 中：系统设置，Wi-Fi 断了会失去远程访问，需用户同意 | 未开始 |
| pandad 降频 | 熄火时放慢 100 Hz 循环 | 0.1–0.2 W | 高：驾驶进程 | 不做 |
| 缩短 `MaxTimeOffroad` | 现在 600 分钟，调短后更早关机 | 按比例减少 | 哨兵监控时间同样变短 | 未开始 |

### 其他

- [ ] 开着哨兵真实点火一次，确认它马上停下、租约清零（目前只验证了逻辑）
- [ ] 真实场景灵敏度：开关车门、刮风、旁边车辆经过，看 150 mg 阈值是否合适
- [ ] 设备重启装上 `c92d1f2` 后，确认 `status.json` 里的 SoM 平均值正常
- [ ] homeconnect 拉取列表加上 `/data/media/0/sentry/`
- [ ] 删掉 3 段测试片段，或留作参考

## 部署方式

1. 提交，然后 `git push fork santafe-tweaks`。
2. 生成快照并推送：
   ```
   git commit-tree HEAD^{tree} -p install-snapshot -m "install snapshot of wzqvip/sunnypilot@<short> (santafe-tweaks)"
   git branch -f install-snapshot <新 commit>
   git push op install-snapshot:santafe-tweaks
   ```
3. 设备上执行 `pkill -HUP -f "system[.]updated[.]updated"`，等 `/data/safe_staging/finalized` 出现新 commit 且 `UpdateAvailable=1`，再 `sudo reboot`（开机时编译）。
4. 只在用户确认车已停好熄火后做第 2、3 步。
