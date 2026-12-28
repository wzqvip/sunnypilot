# santafe-tweaks（sunnypilot 个人修改版）

基于 **sunnypilot v2026.002.005**，为 **2023 Hyundai Santa Fe PHEV（CAN）+ comma four** 做的修改。
每项改动的目的、做法、涉及文件和测试情况见 **[SANTAFE_TWEAKS.md](SANTAFE_TWEAKS.md)**。

- **安装**：在 comma 设备上输入 `installer.comma.ai/wzqvip/santafe-tweaks`
- **开发分支**：[wzqvip/sunnypilot `santafe-tweaks`](https://github.com/wzqvip/sunnypilot/tree/santafe-tweaks)
  （[wzqvip/openpilot](https://github.com/wzqvip/openpilot/tree/santafe-tweaks) 的同名分支是同一份代码的安装快照）
- **opendbc 子模块**：[wzqvip/opendbc](https://github.com/wzqvip/opendbc)，只加了扭矩上限参数和挡位读取（仅显示用）
- **panda 安全固件和 `opendbc/safety/` 未修改。** 除防撞语音外，新功能默认关闭；不打开时和原版 sunnypilot 一样。
  所有设置都在 sunnylink 里，名称带 `(fork)`。

## 功能一览

| 类别 | 功能 | 参数 | 默认 |
|---|---|---|---|
| 转向 | 可调转向扭矩上限（0–384，0 为原厂 255；384 是原版安全固件已允许的值） | `HyundaiCustomSteerMax` | 0 |
| 纵向 | 踩油门超过设定速度后，设定速度跟随提高 | `SetSpeedFollowGas` | 关 |
| 纵向 | 按 RES 恢复到道路限速（不加偏移）或原设定速度（取较高者） | `ResumeToSpeedLimit` | 关 |
| 纵向 | 最大加速度百分比（50–100） | `AccelLimitPercent` | 100 |
| 纵向 | 弯道减速力度百分比 | `CurveSlowdownPercent` | 100 |
| 纵向 | 红灯/停车标志提前刹车：模型一规划停车就开始刹，后段逐渐变轻（仅实验模式，只会增加刹车） | `EarlyStopBrake` | 关 |
| 纵向 | 刹车力度不足补偿：车实际减速不够时多请求最多 0.6 m/s²（只会增加刹车） | `BrakeShortfallComp` | 关 |
| 纵向 | 前方停止或急刹车辆提前刹车：雷达和摄像头都看到停着或急刹的前车就开始平稳刹车，停在约 6 m 后（ACC 和实验模式都生效，只会增加刹车） | `StoppedLeadBrake` | 关 |
| 语音 | 中文语音提示：开启/退出、变道、注意盲区、前方停车、弯道减速、限速变化等 | `VoicePrompts` | 关 |
| 语音 | 弯道语音只在弯道速度比当前和设定速度都低一定值时播报 | `CurveVoiceMargin` | 5 |
| 语音 | 巡航退出后前方有碰撞风险时语音提醒（只提醒，不控制） | `DisengagedCollisionVoice` | 开 |
| 语音 | 语音音量、随车速提高音量 | `VoiceGainPercent`、`SpeedAdaptiveVolume` | 100、关 |
| 界面 | 右上角速度面板：当前车速（达到设定速度变绿）、挡位 P/R/N/D1–D6、弯道目标速度 `CURVE`；有前车时显示前车速度和车距 | `HudShowSpeeds` | 关 |
| 界面 | 车距显示单位：自动（跟随速度单位）/ 米 / 英尺 / 秒（时距） | `HudGapUnit` | 自动 |
| 界面 | 识别不到人脸时，驾驶员监控图标显示红色禁止符号 | `DmNoFaceIcon` | 关 |
| 录像 | 座舱视频改为 1 Mbps 低码率（约 7.5 MB/分钟，原来约 38 MB） | `RecordFrontLowBitrate` | 关 |
| 上传 | 座舱视频不上传给 comma（行车视频照常；sunnylink 和 SSH 拉取不受影响） | `BlockDriverCamUploadComma` | 关 |
| 停车 | 停车监控（哨兵模式）：熄火后监测碰撞和倾斜，触发时录前方、广角和座舱视频到 `/data/media/0/sentry/` | `SentryMode` | 关 |

## 刻意没有做的

扭矩超过 384、踩油门或松刹车自动开启巡航、soft hold：这些都需要修改 panda 安全固件，本分支不做。
驾驶员监控没有关闭或削弱。

---

![](https://user-images.githubusercontent.com/47793918/233812617-beab2e71-57b9-479e-8bff-c3931347ca40.png)

## 🌞 What is sunnypilot?
[sunnypilot](https://github.com/sunnyhaibin/sunnypilot) is a fork of comma.ai's openpilot, an open source driver assistance system. sunnypilot offers the user a unique driving experience for over 300+ supported car makes and models with modified behaviors of driving assist engagements. sunnypilot complies with comma.ai's safety rules as accurately as possible.

## 💭 Join our Community Forum
Join the official sunnypilot community forum to stay up to date with all the latest features and be a part of shaping the future of sunnypilot!
* https://community.sunnypilot.ai/

## Documentation
https://docs.sunnypilot.ai/ is your one stop shop for everything from features to installation to FAQ about the sunnypilot

## 🚘 Running on a dedicated device in a car
First, check out this list of items you'll need to [get started](https://community.sunnypilot.ai/t/getting-started-using-sunnypilot-in-your-supported-car/251).

## Installation
Next, refer to the sunnypilot community forum for [installation instructions](https://community.sunnypilot.ai/t/read-before-installing-sunnypilot/254), as well as a complete list of [Recommended Branch Installations](https://community.sunnypilot.ai/t/recommended-branch-installations/235).

## 🎆 Pull Requests
We welcome both pull requests and issues on GitHub. Bug fixes are encouraged.

Pull requests should be against the most current `master` branch.

## 📊 User Data

By default, sunnypilot uploads the driving data to comma servers. You can also access your data through [comma connect](https://connect.comma.ai/).

sunnypilot is open source software. The user is free to disable data collection if they wish to do so.

sunnypilot logs the road-facing camera, CAN, GPS, IMU, magnetometer, thermal sensors, crashes, and operating system logs.
The driver-facing camera and microphone are only logged if you explicitly opt-in in settings.

By using this software, you understand that use of this software or its related services will generate certain types of user data, which may be logged and stored at the sole discretion of comma. By accepting this agreement, you grant an irrevocable, perpetual, worldwide right to comma for the use of this data.

## Licensing

sunnypilot is released under the [MIT License](LICENSE). This repository includes original work as well as significant portions of code derived from [openpilot by comma.ai](https://github.com/commaai/openpilot), which is also released under the MIT license with additional disclaimers.

The original openpilot license notice, including comma.ai’s indemnification and alpha software disclaimer, is reproduced below as required:

> openpilot is released under the MIT license. Some parts of the software are released under other licenses as specified.
>
> Any user of this software shall indemnify and hold harmless Comma.ai, Inc. and its directors, officers, employees, agents, stockholders, affiliates, subcontractors and customers from and against all allegations, claims, actions, suits, demands, damages, liabilities, obligations, losses, settlements, judgments, costs and expenses (including without limitation attorneys’ fees and costs) which arise out of, relate to or result from any use of this software by user.
>
> **THIS IS ALPHA QUALITY SOFTWARE FOR RESEARCH PURPOSES ONLY. THIS IS NOT A PRODUCT.
> YOU ARE RESPONSIBLE FOR COMPLYING WITH LOCAL LAWS AND REGULATIONS.
> NO WARRANTY EXPRESSED OR IMPLIED.**

For full license terms, please see the [`LICENSE`](LICENSE) file.

## 💰 Support sunnypilot
If you find any of the features useful, consider becoming a [sponsor on GitHub](https://github.com/sponsors/sunnyhaibin) to support future feature development and improvements.


By becoming a sponsor, you will gain access to exclusive content, early access to new features, and the opportunity to directly influence the project's development.


<h3>GitHub Sponsor</h3>

<a href="https://github.com/sponsors/sunnyhaibin">
  <img src="https://user-images.githubusercontent.com/47793918/244135584-9800acbd-69fd-4b2b-bec9-e5fa2d85c817.png" alt="Become a Sponsor" width="300" style="max-width: 100%; height: auto;">
</a>
<br>

<h3>PayPal</h3>

<a href="https://paypal.me/sunnyhaibin0850" target="_blank">
<img src="https://www.paypalobjects.com/en_US/i/btn/btn_donateCC_LG.gif" alt="PayPal this" title="PayPal - The safer, easier way to pay online!" border="0" />
</a>
<br></br>

Your continuous love and support are greatly appreciated! Enjoy 🥰

<span>-</span> Jason, Founder of sunnypilot
