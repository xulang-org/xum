# `xum` vs `FFmpeg` 版本化性能测评对比报告

> 所有数据均由 [`bench/run_ffmpeg_benchmark.py`](../run_ffmpeg_benchmark.py) 在同一台主机、同一组确定性测试素材上实测生成（含预热与多次运行中位数），每个输出文件均通过 `ffprobe` 与 `ffmpeg -v error -f null -` 零错误解码验证，并执行像素/帧载荷/响度/指标等价性校验。性能对比统一采用 **运行效率倍率 = 对方耗时 / 我方耗时**（数值越大表示运行效率越高，即「运行效率是对方的 X 倍」）。

## 1. 测评环境与版本矩阵

- **测评时间 (UTC)**：`2026-12-13T17:50:15Z`
- **硬件与系统**：`Apple M4` (`10` 核, `Darwin 27.0.0` / `arm64`)
- **Xu 编译器**：`v0.18.4`
- **FFmpeg 对照版本**：`FFmpeg 9.0.1` (`ffmpeg version 9.0.1 Copyright (c) 2000-2026 the FFmpeg developers`)

| 版本 | Git Commit | 后端状态 | 通过用例 | 效率 ≥1.00× 占比 | 相对 FFmpeg 运行效率（几何平均） |
| --- | --- | --- | ---: | ---: | ---: |
| **`xum v0.3.3`** | — | Metal/VT + Portable | 34/34 | 30/30 | **3.50×** |
| **`xum v0.3.4`** | `461fc6e` | Metal/VT + Portable | 34/34 | 30/30 | **3.26×** |

## 2. 版本演进对比（`v0.3.3` → `v0.3.4`）

- **全套 34 项负载几何平均**：`v0.3.4` 运行效率是 `v0.3.3` 的 **1.18×**（其中 **23** 项达到 ≥1.10×）
- **相对 `FFmpeg 9.0.1` 几何平均运行效率**：`v0.3.3` 为 FFmpeg 的 **3.50×** → `v0.3.4` 为 FFmpeg 的 **3.26×**

### 效率提升最显著的 Top 优化项

| 负载 | `v0.3.3` | `v0.3.4` | 运行效率倍率（新/旧） |
| --- | ---: | ---: | ---: |
| `split --every 2` (10s -> 5 clips) | 34.96 ms | **17.23 ms** | **2.03×** |
| `--ffmpeg` FLV remux (28.1 MiB) | 27.84 ms | **14.29 ms** | **1.95×** |
| `--ffmpeg` AVI remux (28.1 MiB) | 32.31 ms | **17.88 ms** | **1.81×** |
| `watch -o sheet.png --smart` warm cache hit | 3.99 ms | **2.24 ms** | **1.78×** |
| `spectrogram` 1280x512 STFT PNG (10s WAV) | 14.73 ms | **9.03 ms** | **1.63×** |
| `waveform` 1280x360 stereo PNG (10s WAV) | 13.21 ms | **8.62 ms** | **1.53×** |
| `probe` MP4 (28.1 MiB 1080p) | 4.78 ms | **3.17 ms** | **1.51×** |
| `concat` 3x 720p clips (zero-copy) | 5.13 ms | **3.42 ms** | **1.50×** |

## 3. 分维度汇总（相对 FFmpeg 运行效率几何平均）

| 类别 | 负载数 | `v0.3.3` vs FFmpeg | `v0.3.4` vs FFmpeg | `v0.3.4` vs `v0.3.3` |
| --- | ---: | ---: | ---: | ---: |
| Inspection & Hashing | 3 | **8.34×** | **6.93×** | **1.11×** |
| Zero-Copy Containers & Remux | 9 | **2.98×** | **2.99×** | **1.08×** |
| GPU / Hardware Video & ABR | 6 | **1.72×** | **1.55×** | **1.08×** |
| Cross-Platform Portable CPU | 2 | **1.99×** | **2.05×** | **1.36×** |
| Broadcast Audio DSP | 8 | **6.68×** | **5.23×** | **1.18×** |
| Quality, Visuals & Agent Runtime | 6 | **4.34×** | **4.41×** | **1.49×** |

## 4. 全量分项实测明细（Wall Time 中位数）

### Inspection & Hashing

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | `xum v0.3.4` | `v0.3.4` vs `v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `probe` MP4 (28.1 MiB 1080p) | 28.26 ms | 4.78 ms | **3.17 ms** | **1.51×** | **8.91×** | JSON OK (2 streams) |
| `bitrate` packet profile (28.1 MiB) | 30.52 ms | 2.67 ms | **3.77 ms** | 0.71× | **8.09×** | JSON OK (exact 29,265,900 B) |
| `hash` SHA-256 streams (28.1 MiB) | 80.32 ms | 22.37 ms | **17.42 ms** | **1.28×** | **4.61×** | SHA-256 exact (2 streams) |

### Zero-Copy Containers & Remux

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | `xum v0.3.4` | `v0.3.4` vs `v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `remux` MP4 faststart (28.1 MiB) | 82.17 ms | 15.33 ms | **29.67 ms** | 0.52× | **2.77×** | bit-exact framemd5 (769 pkts), 0 decode errs (h264 1920x1080, audio:aac) |
| `remux` MKV (28.1 MiB) | 130.24 ms | 34.34 ms | **24.83 ms** | **1.38×** | **5.25×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `remux` MPEG-TS (28.1 MiB) | 46.22 ms | 16.85 ms | **31.21 ms** | 0.54× | **1.48×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `--ffmpeg` FLV remux (28.1 MiB) | 46.69 ms | 27.84 ms | **14.29 ms** | **1.95×** | **3.27×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `--ffmpeg` AVI remux (28.1 MiB) | 44.71 ms | 32.31 ms | **17.88 ms** | **1.81×** | **2.50×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `tag` MP4 metadata (28.1 MiB) | 53.41 ms | 26.79 ms | **39.34 ms** | 0.68× | **1.36×** | bit-exact framemd5 (769 pkts), 0 decode errs (h264 1920x1080, audio:aac) |
| `concat` 3x 720p clips (zero-copy) | 36.17 ms | 5.13 ms | **3.42 ms** | **1.50×** | **10.57×** | exact video payload MD5 (180/180f), 0 decode errs (h264 1280x720, audio:aac) |
| `split --every 2` (10s -> 5 clips) | 49.29 ms | 34.96 ms | **17.23 ms** | **2.03×** | **2.86×** | 5/5 clips verified, 0 decode errs |
| `loop --count 4` (zero-copy 2s -> 8s) | 45.54 ms | 12.00 ms | **17.11 ms** | 0.70× | **2.66×** | exact video payload MD5 (240/240f), 0 decode errs (h264 1280x720, audio:aac) |

### GPU / Hardware Video & ABR

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | `xum v0.3.4` | `v0.3.4` vs `v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `run` 4K60 HDR10 -> 1080p SDR + Full GPU FX (180f) | 2.74 s (65.7 fps) | 1.06 s (169.9 fps) | **1.04 s (173.4 fps)** | 1.02× | **2.64×** | PSNR 20.42 dB, SSIM 0.9532, 180f, 0 decode errs (hevc 1920x1080, audio:aac) |
| `run` 4K60 HDR10 -> 1080p SDR scale (180f) | 1.09 s (164.7 fps) | 1.06 s (170.1 fps) | **1.03 s (175.2 fps)** | 1.03× | **1.06×** | PSNR 40.46 dB, SSIM 0.9893, 180f, 0 decode errs (hevc 1920x1080, audio:aac) |
| `run` 1080p60 Portrait (`--rotate 90 --blur 1.5`, 240f) | 2.07 s (116.2 fps) | 1.31 s (183.9 fps) | **1.27 s (189.2 fps)** | 1.03× | **1.63×** | PSNR 41.05 dB, SSIM 0.9920, 240f, 0 decode errs (hevc 1080x1920, audio:aac) |
| `run --vcodec prores` 1080p60 -> ProRes 422 (240f) | 710.22 ms (337.9 fps) | 550.31 ms (436.1 fps) | **461.05 ms (520.5 fps)** | **1.19×** | **1.54×** | PSNR 41.90 dB, SSIM 0.9913, 240f, 0 decode errs (prores 1920x1080, audio:aac) |
| `package` 4K60 -> 3-Rendition ABR CMAF/HLS (180f) | 2.16 s (83.3 fps) | 1.88 s (96.0 fps) | **1.82 s (98.7 fps)** | 1.03× | **1.19×** | master.m3u8 + 1080p PSNR 39.85 dB, SSIM 0.9884, 0 decode errs |
| `compose --mode chromakey` Dual 720p (60f) | 545.38 ms (110.0 fps) | 386.48 ms (155.2 fps) | **331.70 ms (180.9 fps)** | **1.17×** | **1.64×** | PSNR 38.49 dB, SSIM 0.9915, 60f, 0 decode errs (hevc 1280x720, audio:aac) |

### Cross-Platform Portable CPU

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | `xum v0.3.4` | `v0.3.4` vs `v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `run --backend portable` 1080p60 -> 720p grade+vig (CPU libx264, 240f) | 918.61 ms (261.3 fps) | 632.67 ms (379.4 fps) | **449.71 ms (533.7 fps)** | **1.41×** | **2.04×** | PSNR 34.83 dB, SSIM 0.9669, 240f, 0 decode errs (h264 1280x720, audio:aac) |
| `fx --backend portable --preset noir` 1080p60 (CPU libx264, 240f) | 1.34 s (179.5 fps) | 853.01 ms (281.4 fps) | **647.06 ms (370.9 fps)** | **1.32×** | **2.07×** | RGB PSNR 29.93 dB, SSIM 0.9455, 240f, 0 decode errs (h264 1920x1080, audio:aac) |

### Broadcast Audio DSP

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | `xum v0.3.4` | `v0.3.4` vs `v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `loudness` BS.1770-4 / EBU R128 (10s 48kHz WAV) | 57.20 ms | 7.07 ms | **6.47 ms** | **1.09×** | **8.84×** | -11.03 LUFS (|Δ|=0.03 LU) |
| `silence` RMS detector (10s WAV, 2 gaps) | 51.90 ms | 4.06 ms | **4.68 ms** | 0.87× | **11.09×** | JSON OK (2/2 spans) |
| `enhance --preset podcast` STFT denoise+EQ+LUFS (10s MP4) | 441.95 ms | 137.34 ms | **117.17 ms** | **1.17×** | **3.77×** | V_md5=exact (300f), -16.1 vs -15.5 LUFS, 0 decode errs (h264 640x360, audio:aac) |
| `master --lufs -14` EQ+Loudnorm+Limiter (10s MP4) | 432.94 ms | 112.44 ms | **86.28 ms** | **1.30×** | **5.02×** | V_md5=exact (300f), -14.0 vs -12.6 LUFS, 0 decode errs (h264 640x360, audio:aac) |
| `speed --rate 2.0` WSOLA pitch-kept + 0-copy video (10s MP4) | 87.18 ms | 46.16 ms | **41.19 ms** | **1.12×** | **2.12×** | V_md5=exact (300f), -11.6 vs -11.6 LUFS, 0 decode errs (h264 640x360, audio:aac) |
| `beats` STFT BPM & beat tracker (10s MP4) | N/A | 22.45 ms | **16.97 ms** | **1.32×** | — | 170.5 BPM (29 beats) |
| `key` STFT chroma & musical key (10s MP4) | N/A | 29.47 ms | **20.61 ms** | **1.43×** | — | A minor (8A) |
| `stems --mode hpss` STFT harmonic/percussive split (10s WAV) | N/A | 33.03 ms | **27.61 ms** | **1.20×** | — | 2 WAV stems OK |

### Quality, Visuals & Agent Runtime

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | `xum v0.3.4` | `v0.3.4` vs `v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `quality` 1080p60 PSNR + 8x8 SSIM (240f) | 463.66 ms (517.6 fps) | 355.70 ms (674.7 fps) | **245.92 ms (975.9 fps)** | **1.45×** | **1.89×** | PSNR 40.90 dB, SSIM 0.9920 (|ΔPSNR|=0.17 dB, |ΔSSIM|=0.0011) |
| `scenes` 3-cut detection (720p 180f) | 93.22 ms (1931.0 fps) | 61.91 ms (2907.7 fps) | **45.97 ms (3915.9 fps)** | **1.35×** | **2.03×** | 3 scenes (cuts [2.0, 4.0]) |
| `waveform` 1280x360 stereo PNG (10s WAV) | 57.97 ms | 13.21 ms | **8.62 ms** | **1.53×** | **6.73×** | dim=1280x360 exact, 0 decode errs (png 1280x360) |
| `spectrogram` 1280x512 STFT PNG (10s WAV) | 102.26 ms | 14.73 ms | **9.03 ms** | **1.63×** | **11.32×** | dim=1280x512 exact, 0 decode errs (png 1280x512) |
| `gif` 720p -> 480w 12fps animated GIF89a | 263.45 ms | 59.14 ms | **46.04 ms** | **1.28×** | **5.72×** | 24f 2.000s (|Δt|=0.000s), PSNR 22.92 dB, SSIM 0.8882 |
| `watch -o sheet.png --smart` warm cache hit | N/A | 3.99 ms | **2.24 ms** | **1.78×** | — | sheet 282 KiB OK |

## 5. 复现方法

```sh
python3 bench/run_ffmpeg_benchmark.py --binary v0.3.4=./xum --with-ffmpeg --reports-dir bench/reports
```
