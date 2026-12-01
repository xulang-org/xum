# `xum` vs `FFmpeg` 版本化性能测评对比报告

> 所有数据均由 [`bench/run_ffmpeg_benchmark.py`](../run_ffmpeg_benchmark.py) 在同一台主机、同一组确定性测试素材上实测生成（含预热与多次运行中位数），每个输出文件均通过 `ffprobe` 与 `ffmpeg -v error -f null -` 零错误解码验证。性能对比统一采用 **运行效率倍率 = 对方耗时 / 我方耗时**（数值越大表示运行效率越高，即「运行效率是对方的 X 倍」）。

## 1. 测评环境与版本矩阵

- **测评时间 (UTC)**：`2026-12-01T12:21:43Z`
- **硬件与系统**：`Apple M4` (`10` 核, `Darwin 27.0.0` / `arm64`)
- **Xu 编译器**：`v0.16.3`
- **FFmpeg 对照版本**：`FFmpeg 9.0.1` (`ffmpeg version 9.0.1 Copyright (c) 2000-2026 the FFmpeg developers`)

| 版本 | Git Commit | 后端状态 | 通过用例 | 效率 ≥1.00× 占比 | 相对 FFmpeg 运行效率（几何平均） |
| --- | --- | --- | ---: | ---: | ---: |
| **`xum v0.1.0`** | `v0.1.0` | Metal/VT + Portable | 34/34 | 29/30 | **2.87×** |
| **`xum v0.2.0`** | — | Metal/VT + Portable | 34/34 | 30/30 | **3.05×** |

## 2. 版本演进对比（`v0.1.0` → `v0.2.0`）

- **全套 34 项负载几何平均**：`v0.2.0` 运行效率是 `v0.1.0` 的 **1.15×**（其中 **19** 项达到 ≥1.10×）
- **相对 `FFmpeg 9.0.1` 几何平均运行效率**：`v0.1.0` 为 FFmpeg 的 **2.87×** → `v0.2.0` 为 FFmpeg 的 **3.05×**

### 效率提升最显著的 Top 优化项

| 负载 | `v0.1.0` | `v0.2.0` | 运行效率倍率（新/旧） |
| --- | ---: | ---: | ---: |
| `gif` 720p -> 480w 12fps animated GIF89a | 214.40 ms | **42.20 ms** | **5.08×** |
| `scenes` 3-cut detection (720p 180f) | 126.00 ms | **41.20 ms** | **3.06×** |
| `bitrate` packet profile (28.5 MiB) | 6.15 ms | **2.46 ms** | **2.50×** |
| `quality` 1080p60 PSNR + 8x8 SSIM (240f) | 403.24 ms | **239.03 ms** | **1.69×** |
| `silence` RMS detector (10s WAV, 2 gaps) | 11.31 ms | **7.09 ms** | **1.60×** |
| `watch -o sheet.png --smart` warm cache hit | 3.37 ms | **2.12 ms** | **1.59×** |
| `fx --backend portable --preset noir` 1080p60 (CPU libx264, 240f) | 747.82 ms | **510.19 ms** | **1.47×** |
| `key` STFT chroma & musical key (10s MP4) | 29.70 ms | **21.14 ms** | **1.40×** |

## 3. 分维度汇总（相对 FFmpeg 运行效率几何平均）

| 类别 | 负载数 | `v0.1.0` vs FFmpeg | `v0.2.0` vs FFmpeg | `v0.2.0` vs `v0.1.0` |
| --- | ---: | ---: | ---: | ---: |
| Inspection & Hashing | 3 | **10.78×** | **15.63×** | **1.51×** |
| Zero-Copy Containers & Remux | 9 | **2.77×** | **2.11×** | 0.67× |
| GPU / Hardware Video & ABR | 6 | **2.73×** | **2.56×** | 1.05× |
| Cross-Platform Portable CPU | 2 | **1.53×** | **1.90×** | **1.40×** |
| Broadcast Audio DSP | 8 | **3.50×** | **3.79×** | **1.29×** |
| Quality, Visuals & Agent Runtime | 6 | **1.55×** | **2.64×** | **2.01×** |

## 4. 全量分项实测明细（Wall Time 中位数）

### Inspection & Hashing

| 负载 | FFmpeg 9.0.1 | `xum v0.1.0` | `xum v0.2.0` | `v0.2.0` vs `v0.1.0` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `probe` MP4 (28.5 MiB 1080p) | 25.07 ms | 4.24 ms | **3.31 ms** | **1.28×** | **7.58×** | JSON OK (2 streams) |
| `bitrate` packet profile (28.5 MiB) | 28.69 ms | 6.15 ms | **2.46 ms** | **2.50×** | **11.67×** | JSON OK |
| `hash` SHA-256 streams (28.5 MiB) | 1.20 s | 30.09 ms | **27.79 ms** | **1.08×** | **43.13×** | JSON OK |

### Zero-Copy Containers & Remux

| 负载 | FFmpeg 9.0.1 | `xum v0.1.0` | `xum v0.2.0` | `v0.2.0` vs `v0.1.0` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `remux` MP4 faststart (28.5 MiB) | 65.27 ms | 26.86 ms | **39.08 ms** | 0.69× | **1.67×** | bit-exact framemd5 (769 pkts), 0 decode errs (h264 1920x1080, audio:aac) |
| `remux` MKV (28.5 MiB) | 59.91 ms | 14.75 ms | **39.01 ms** | 0.38× | **1.54×** | 0 decode errs (h264 1920x1080, audio:aac) |
| `remux` MPEG-TS (28.5 MiB) | 59.49 ms | 27.84 ms | **39.19 ms** | 0.71× | **1.52×** | 0 decode errs (h264 1920x1080, audio:aac) |
| `--ffmpeg` FLV remux (28.5 MiB) | 57.54 ms | 31.47 ms | **33.90 ms** | 0.93× | **1.70×** | 0 decode errs (h264 1920x1080, audio:aac) |
| `--ffmpeg` AVI remux (28.5 MiB) | 57.17 ms | 34.48 ms | **32.66 ms** | **1.06×** | **1.75×** | 0 decode errs (h264 1920x1080, audio:aac) |
| `tag` MP4 metadata (28.5 MiB) | 60.76 ms | 40.68 ms | **39.39 ms** | 1.03× | **1.54×** | 0 decode errs (h264 1920x1080, audio:aac) |
| `concat` 3x 720p clips (zero-copy) | 29.44 ms | 4.19 ms | **3.80 ms** | **1.10×** | **7.75×** | 0 decode errs (h264 1280x720, audio:aac) |
| `split --every 2` (10s -> 5 clips) | 60.72 ms | 8.58 ms | **35.83 ms** | 0.24× | **1.70×** | 5 clips, 0 decode errs |
| `loop --count 4` (zero-copy 2s -> 8s) | 28.98 ms | 4.45 ms | **8.03 ms** | 0.55× | **3.61×** | 0 decode errs (h264 1280x720, audio:aac) |

### GPU / Hardware Video & ABR

| 负载 | FFmpeg 9.0.1 | `xum v0.1.0` | `xum v0.2.0` | `v0.2.0` vs `v0.1.0` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `run` 4K60 HDR10 -> 1080p SDR + Full GPU FX (180f) | 2.93 s (61.5 fps) | 1.03 s (174.2 fps) | **1.00 s (179.8 fps)** | 1.03× | **2.92×** | 0 decode errs (hevc 1920x1080, audio:aac) |
| `run` 4K60 HDR10 -> 1080p SDR scale (180f) | 1.04 s (172.9 fps) | 1.02 s (177.2 fps) | **995.87 ms (180.8 fps)** | 1.02× | 1.04× | 0 decode errs (hevc 1920x1080, audio:aac) |
| `run` 1080p60 Portrait (`--rotate 90 --blur 1.5 --timecode`, 240f) | 1.56 s (154.0 fps) | 1.25 s (191.9 fps) | **1.24 s (194.2 fps)** | 1.01× | **1.26×** | 0 decode errs (hevc 1080x1920, audio:aac) |
| `run --vcodec prores` 1080p60 -> ProRes 422 (240f) | 3.59 s (66.8 fps) | 415.36 ms (577.8 fps) | **373.29 ms (642.9 fps)** | **1.11×** | **9.62×** | 0 decode errs (prores 1920x1080, audio:aac) |
| `package` 4K60 -> 3-Rendition ABR CMAF/HLS (180f) | 8.87 s (20.3 fps) | 1.83 s (98.2 fps) | **1.78 s (101.0 fps)** | 1.03× | **4.98×** | master.m3u8 + CMAF 0 decode errs |
| `compose --mode chromakey` Dual 720p (60f) | 485.51 ms (123.6 fps) | 343.01 ms (174.9 fps) | **316.18 ms (189.8 fps)** | **1.08×** | **1.54×** | 0 decode errs (hevc 1280x720, audio:aac) |

### Cross-Platform Portable CPU

| 负载 | FFmpeg 9.0.1 | `xum v0.1.0` | `xum v0.2.0` | `v0.2.0` vs `v0.1.0` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `run --backend portable` 1080p60 -> 720p grade+vig (CPU libx264, 240f) | 896.61 ms (267.7 fps) | 570.00 ms (421.1 fps) | **423.25 ms (567.0 fps)** | **1.35×** | **2.12×** | 0 decode errs (h264 1280x720, audio:aac) |
| `fx --backend portable --preset noir` 1080p60 (CPU libx264, 240f) | 867.08 ms (276.8 fps) | 747.82 ms (320.9 fps) | **510.19 ms (470.4 fps)** | **1.47×** | **1.70×** | 0 decode errs (h264 1920x1080, audio:aac) |

### Broadcast Audio DSP

| 负载 | FFmpeg 9.0.1 | `xum v0.1.0` | `xum v0.2.0` | `v0.2.0` vs `v0.1.0` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `loudness` BS.1770-4 / EBU R128 (10s 48kHz WAV) | 57.72 ms | 22.16 ms | **19.03 ms** | **1.16×** | **3.03×** | -11.03 LUFS (|Δ|=0.03 LU) |
| `silence` RMS detector (10s WAV, 2 gaps) | 48.24 ms | 11.31 ms | **7.09 ms** | **1.60×** | **6.80×** | JSON OK |
| `enhance --preset podcast` STFT denoise+EQ+LUFS (10s MP4) | 364.56 ms | 178.21 ms | **165.50 ms** | **1.08×** | **2.20×** | 0 decode errs (h264 640x360, audio:aac) |
| `master --lufs -14` EQ+Loudnorm+Limiter (10s MP4) | 379.55 ms | 178.83 ms | **139.82 ms** | **1.28×** | **2.71×** | 0 decode errs (h264 640x360, audio:aac) |
| `speed --rate 2.0` WSOLA pitch-kept + 0-copy video (10s MP4) | 268.10 ms | 56.14 ms | **42.21 ms** | **1.33×** | **6.35×** | 0 decode errs (h264 640x360, audio:aac) |
| `beats` STFT BPM & beat tracker (10s MP4) | N/A | 22.48 ms | **17.11 ms** | **1.31×** | — | JSON OK |
| `key` STFT chroma & musical key (10s MP4) | N/A | 29.70 ms | **21.14 ms** | **1.40×** | — | JSON OK |
| `stems --mode hpss` STFT harmonic/percussive split (10s WAV) | N/A | 217.21 ms | **181.91 ms** | **1.19×** | — | 2 WAV stems OK |

### Quality, Visuals & Agent Runtime

| 负载 | FFmpeg 9.0.1 | `xum v0.1.0` | `xum v0.2.0` | `v0.2.0` vs `v0.1.0` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `quality` 1080p60 PSNR + 8x8 SSIM (240f) | 380.19 ms (631.3 fps) | 403.24 ms (595.2 fps) | **239.03 ms (1004.0 fps)** | **1.69×** | **1.59×** | PSNR 41.36 dB, SSIM 0.9884 (|ΔPSNR|=0.12 dB, |ΔSSIM|=0.0023) |
| `scenes` 3-cut detection (720p 180f) | 85.74 ms (2099.3 fps) | 126.00 ms (1428.6 fps) | **41.20 ms (4369.1 fps)** | **3.06×** | **2.08×** | JSON OK |
| `waveform` 1280x360 stereo PNG (10s WAV) | 53.78 ms | 30.15 ms | **24.44 ms** | **1.23×** | **2.20×** | 0 decode errs (png 1280x360) |
| `spectrogram` 1280x512 STFT PNG (10s WAV) | 86.92 ms | 27.05 ms | **20.83 ms** | **1.30×** | **4.17×** | 0 decode errs (png 1280x512) |
| `gif` 720p -> 480w 12fps animated GIF89a | 177.43 ms | 214.40 ms | **42.20 ms** | **5.08×** | **4.21×** | 0 decode errs (gif 480x270) |
| `watch -o sheet.png --smart` warm cache hit | N/A | 3.37 ms | **2.12 ms** | **1.59×** | — | sheet 248 KiB OK |

## 5. 复现与后续版本纵向对比方法

```sh
# 测评当前版本并保存版本快照（例如 v0.1.0 或后续 v0.2.0）：
python3 bench/run_ffmpeg_benchmark.py --binary v0.1.0=./xum --with-ffmpeg --reports-dir bench/reports

# 汇总历代版本快照自动生成跨版本对比报告：
python3 bench/run_ffmpeg_benchmark.py --compare bench/reports/ffmpeg_bench_v*.json --md-out bench/reports/ffmpeg_comparison.md
```
