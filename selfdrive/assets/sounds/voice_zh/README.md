Chinese voice prompts for the `VoicePrompts` param (48 kHz, mono, 16-bit, as soundd requires).

| file | text | source |
|---|---|---|
| engage.wav | 辅助驾驶已开启 | Windows TTS (Microsoft Huihui) |
| disengage.wav | 辅助驾驶已退出 | Windows TTS (Microsoft Huihui) |
| lane_change.wav | 开始变道 | Windows TTS (Microsoft Huihui) |
| blindspot.wav | 注意盲区 | Windows TTS (Microsoft Huihui) |
| lead_depart.wav | 前车已起步 | Windows TTS (Microsoft Huihui) |
| green_light.wav | 绿灯了 | Windows TTS (Microsoft Huihui) |
| brake_now.wav | 请刹车 | Windows TTS — cruise off, lane centering on, lead closing in (`DisengagedCollisionVoice`) |
| stop_ahead.wav | 前方停车 | Windows TTS — model plans a stop with no lead car (red light, stop sign, ...) |
| curve_ahead.wav | 弯道减速 | Windows TTS — smart cruise control slowing for a curve |
| speed_limit_changed.wav | 限速变化 | Windows TTS — speed limit changed to a value without its own clip |
| limit_mph_10..85.wav | 限速10 … 限速85 | Windows TTS — new speed limit (imperial) |
| limit_kph_20..130.wav | 限速20 … 限速130 | Windows TTS — new speed limit (metric) |

Situational prompts (the last five rows) come from `sunnypilot/selfdrive/ui/voice_prompts.py` and only play when no
other alert is making a sound. The stop prompt needs Experimental Mode.
