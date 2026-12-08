# `xum` vs `FFmpeg` 等价性能测评对比报告

> 所有数据均由 [`bench/run_ffmpeg_benchmark.py`](../run_ffmpeg_benchmark.py) 在同一台主机、同一组确定性测试素材上实测生成（含预热与多次运行中位数），每个输出文件均通过 `ffprobe` 与 `ffmpeg -v error -f null -` 零错误解码验证，并执行像素/帧载荷/响度/指标等价性校验。性能对比统一采用 **运行效率倍率 = 对方耗时 / 我方耗时**（数值越大表示运行效率越高，即「运行效率是对方的 X 倍」）。

## 1. 测评环境与版本矩阵

- **测评时间 (UTC)**：`2026-12-08T13:20:07Z`
- **硬件与系统**：`Apple M4` (`10` 核, `Darwin 27.0.0` / `arm64`)
- **Xu 编译器**：`v0.18.2`
- **FFmpeg 对照版本**：`FFmpeg 9.0.1` (`ffmpeg version 9.0.1 Copyright (c) 2000-2026 the FFmpeg developers`)

| 版本 | Git Commit | 后端状态 | 通过用例 | 效率 ≥1.00× 占比 | 相对 FFmpeg 运行效率（几何平均） |
| --- | --- | --- | ---: | ---: | ---: |
| **`xum v0.3.3`** | — | Metal/VT + Portable | 34/34 | 30/30 | **3.50×** |

## 2. 分维度汇总（相对 FFmpeg 运行效率几何平均）

| 类别 | 负载数 | `xum v0.3.3` 运行效率倍率（vs FFmpeg） |
| --- | ---: | ---: |
| Inspection & Hashing | 3 | **8.34×** |
| Zero-Copy Containers & Remux | 9 | **2.98×** |
| GPU / Hardware Video & ABR | 6 | **1.72×** |
| Cross-Platform Portable CPU | 2 | **1.99×** |
| Broadcast Audio DSP | 8 | **6.68×** |
| Quality, Visuals & Agent Runtime | 6 | **4.34×** |

## 3. 全量分项实测明细（Wall Time 中位数）

### Inspection & Hashing

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `probe` MP4 (28.1 MiB 1080p) | 34.30 ms | **4.78 ms** | **7.17×** | JSON OK (2 streams) |
| `bitrate` packet profile (28.1 MiB) | 41.26 ms | **2.67 ms** | **15.44×** | JSON OK (exact 29,252,226 B) |
| `hash` SHA-256 streams (28.1 MiB) | 117.12 ms | **22.37 ms** | **5.24×** | JSON OK |

### Zero-Copy Containers & Remux

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `remux` MP4 faststart (28.1 MiB) | 60.75 ms | **15.33 ms** | **3.96×** | bit-exact framemd5 (769 pkts), 0 decode errs (h264 1920x1080, audio:aac) |
| `remux` MKV (28.1 MiB) | 61.50 ms | **34.34 ms** | **1.79×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `remux` MPEG-TS (28.1 MiB) | 62.06 ms | **16.85 ms** | **3.68×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `--ffmpeg` FLV remux (28.1 MiB) | 58.82 ms | **27.84 ms** | **2.11×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `--ffmpeg` AVI remux (28.1 MiB) | 67.42 ms | **32.31 ms** | **2.09×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `tag` MP4 metadata (28.1 MiB) | 70.17 ms | **26.79 ms** | **2.62×** | bit-exact framemd5 (769 pkts), 0 decode errs (h264 1920x1080, audio:aac) |
| `concat` 3x 720p clips (zero-copy) | 42.41 ms | **5.13 ms** | **8.26×** | exact video payload MD5 (180/180f), 0 decode errs (h264 1280x720, audio:aac) |
| `split --every 2` (10s -> 5 clips) | 62.48 ms | **34.96 ms** | **1.79×** | 5/5 clips verified, 0 decode errs |
| `loop --count 4` (zero-copy 2s -> 8s) | 49.30 ms | **12.00 ms** | **4.11×** | exact video payload MD5 (240/240f), 0 decode errs (h264 1280x720, audio:aac) |

### GPU / Hardware Video & ABR

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `run` 4K60 HDR10 -> 1080p SDR + Full GPU FX (180f) | 3.43 s (52.5 fps) | **1.06 s (169.9 fps)** | **3.23×** | PSNR 20.42 dB, SSIM 0.9532, 180f, 0 decode errs (hevc 1920x1080, audio:aac) |
| `run` 4K60 HDR10 -> 1080p SDR scale (180f) | 1.16 s (154.6 fps) | **1.06 s (170.1 fps)** | **1.10×** | PSNR 40.46 dB, SSIM 0.9893, 180f, 0 decode errs (hevc 1920x1080, audio:aac) |
| `run` 1080p60 Portrait (`--rotate 90 --blur 1.5`, 240f) | 2.53 s (95.0 fps) | **1.31 s (183.9 fps)** | **1.94×** | PSNR 41.05 dB, SSIM 0.9920, 240f, 0 decode errs (hevc 1080x1920, audio:aac) |
| `run --vcodec prores` 1080p60 -> ProRes 422 (240f) | 906.93 ms (264.6 fps) | **550.31 ms (436.1 fps)** | **1.65×** | PSNR 41.90 dB, SSIM 0.9913, 240f, 0 decode errs (prores 1920x1080, audio:aac) |
| `package` 4K60 -> 3-Rendition ABR CMAF/HLS (180f) | 2.59 s (69.5 fps) | **1.88 s (96.0 fps)** | **1.38×** | master.m3u8 + 1080p PSNR 39.85 dB, SSIM 0.9884, 0 decode errs |
| `compose --mode chromakey` Dual 720p (60f) | 628.28 ms (95.5 fps) | **386.48 ms (155.2 fps)** | **1.63×** | PSNR 38.49 dB, SSIM 0.9915, 60f, 0 decode errs (hevc 1280x720, audio:aac) |

### Cross-Platform Portable CPU

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `run --backend portable` 1080p60 -> 720p grade+vig (CPU libx264, 240f) | 1.14 s (211.1 fps) | **632.67 ms (379.4 fps)** | **1.80×** | PSNR 34.83 dB, SSIM 0.9669, 240f, 0 decode errs (h264 1280x720, audio:aac) |
| `fx --backend portable --preset noir` 1080p60 (CPU libx264, 240f) | 1.88 s (128.0 fps) | **853.01 ms (281.4 fps)** | **2.20×** | RGB PSNR 29.93 dB, SSIM 0.9455, 240f, 0 decode errs (h264 1920x1080, audio:aac) |

### Broadcast Audio DSP

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `loudness` BS.1770-4 / EBU R128 (10s 48kHz WAV) | 77.77 ms | **7.07 ms** | **11.01×** | -11.03 LUFS (|Δ|=0.03 LU) |
| `silence` RMS detector (10s WAV, 2 gaps) | 73.28 ms | **4.06 ms** | **18.05×** | JSON OK (2/2 spans) |
| `enhance --preset podcast` STFT denoise+EQ+LUFS (10s MP4) | 609.52 ms | **137.34 ms** | **4.44×** | V_md5=exact (300f), -16.1 vs -15.5 LUFS, 0 decode errs (h264 640x360, audio:aac) |
| `master --lufs -14` EQ+Loudnorm+Limiter (10s MP4) | 584.56 ms | **112.44 ms** | **5.20×** | V_md5=exact (300f), -14.0 vs -12.6 LUFS, 0 decode errs (h264 640x360, audio:aac) |
| `speed --rate 2.0` WSOLA pitch-kept + 0-copy video (10s MP4) | 133.71 ms | **46.16 ms** | **2.90×** | V_md5=exact (300f), -11.6 vs -11.6 LUFS, 0 decode errs (h264 640x360, audio:aac) |
| `beats` STFT BPM & beat tracker (10s MP4) | N/A | **22.45 ms** | — | JSON OK |
| `key` STFT chroma & musical key (10s MP4) | N/A | **29.47 ms** | — | JSON OK |
| `stems --mode hpss` STFT harmonic/percussive split (10s WAV) | N/A | **33.03 ms** | — | 2 WAV stems OK |

### Quality, Visuals & Agent Runtime

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `quality` 1080p60 PSNR + 8x8 SSIM (240f) | 741.77 ms (323.6 fps) | **355.70 ms (674.7 fps)** | **2.08×** | PSNR 40.90 dB, SSIM 0.9920 (|ΔPSNR|=0.17 dB, |ΔSSIM|=0.0011) |
| `scenes` 3-cut detection (720p 180f) | 135.12 ms (1332.2 fps) | **61.91 ms (2907.7 fps)** | **2.18×** | JSON OK |
| `waveform` 1280x360 stereo PNG (10s WAV) | 84.15 ms | **13.21 ms** | **6.37×** | dim=1280x360 exact, 0 decode errs (png 1280x360) |
| `spectrogram` 1280x512 STFT PNG (10s WAV) | 147.50 ms | **14.73 ms** | **10.01×** | dim=1280x512 exact, 0 decode errs (png 1280x512) |
| `gif` 720p -> 480w 12fps animated GIF89a | 312.56 ms | **59.14 ms** | **5.29×** | 24f 2.000s (|Δt|=0.000s), PSNR 22.92 dB, SSIM 0.8882 |
| `watch -o sheet.png --smart` warm cache hit | N/A | **3.99 ms** | — | sheet 282 KiB OK |

## 4. 复现方法

```sh
python3 bench/run_ffmpeg_benchmark.py --binary v0.3.3=./xum --with-ffmpeg --reports-dir bench/reports
```
