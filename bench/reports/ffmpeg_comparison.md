# `xum` vs `FFmpeg` 等价性能测评对比报告

> 所有数据均由 [`bench/run_ffmpeg_benchmark.py`](../run_ffmpeg_benchmark.py) 在同一台主机、同一组确定性测试素材上实测生成（含预热与多次运行中位数），每个输出文件均通过 `ffprobe` 与 `ffmpeg -v error -f null -` 零错误解码验证，并执行像素/帧载荷/响度/指标等价性校验。性能对比统一采用 **运行效率倍率 = 对方耗时 / 我方耗时**（数值越大表示运行效率越高，即「运行效率是对方的 X 倍」）。

## 1. 测评环境与版本矩阵

- **测评时间 (UTC)**：`2026-12-08T11:03:05Z`
- **硬件与系统**：`Apple M4` (`10` 核, `Darwin 27.0.0` / `arm64`)
- **Xu 编译器**：`v0.18.1`
- **FFmpeg 对照版本**：`FFmpeg 9.0.1` (`ffmpeg version 9.0.1 Copyright (c) 2000-2026 the FFmpeg developers`)

| 版本 | Git Commit | 后端状态 | 通过用例 | 效率 ≥1.00× 占比 | 相对 FFmpeg 运行效率（几何平均） |
| --- | --- | --- | ---: | ---: | ---: |
| **`xum v0.3.3`** | — | Metal/VT + Portable | 34/34 | 30/30 | **3.84×** |

## 2. 分维度汇总（相对 FFmpeg 运行效率几何平均）

| 类别 | 负载数 | `xum v0.3.3` 运行效率倍率（vs FFmpeg） |
| --- | ---: | ---: |
| Inspection & Hashing | 3 | **9.47×** |
| Zero-Copy Containers & Remux | 9 | **5.19×** |
| GPU / Hardware Video & ABR | 6 | **1.40×** |
| Cross-Platform Portable CPU | 2 | **2.22×** |
| Broadcast Audio DSP | 8 | **5.52×** |
| Quality, Visuals & Agent Runtime | 6 | **3.81×** |

## 3. 全量分项实测明细（Wall Time 中位数）

### Inspection & Hashing

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `probe` MP4 (28.1 MiB 1080p) | 26.04 ms | **2.40 ms** | **10.84×** | JSON OK (2 streams) |
| `bitrate` packet profile (28.1 MiB) | 29.80 ms | **1.87 ms** | **15.90×** | JSON OK (exact 29,281,355 B) |
| `hash` SHA-256 streams (28.1 MiB) | 76.89 ms | **15.58 ms** | **4.93×** | JSON OK |

### Zero-Copy Containers & Remux

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `remux` MP4 faststart (28.1 MiB) | 63.10 ms | **9.19 ms** | **6.87×** | bit-exact framemd5 (769 pkts), 0 decode errs (h264 1920x1080, audio:aac) |
| `remux` MKV (28.1 MiB) | 58.42 ms | **9.73 ms** | **6.00×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `remux` MPEG-TS (28.1 MiB) | 60.14 ms | **11.55 ms** | **5.21×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `--ffmpeg` FLV remux (28.1 MiB) | 53.87 ms | **13.17 ms** | **4.09×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `--ffmpeg` AVI remux (28.1 MiB) | 58.38 ms | **13.46 ms** | **4.34×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `tag` MP4 metadata (28.1 MiB) | 61.44 ms | **9.50 ms** | **6.46×** | bit-exact framemd5 (769 pkts), 0 decode errs (h264 1920x1080, audio:aac) |
| `concat` 3x 720p clips (zero-copy) | 28.36 ms | **3.32 ms** | **8.54×** | exact video payload MD5 (180/180f), 0 decode errs (h264 1280x720, audio:aac) |
| `split --every 2` (10s -> 5 clips) | 59.79 ms | **28.31 ms** | **2.11×** | 5/5 clips verified, 0 decode errs |
| `loop --count 4` (zero-copy 2s -> 8s) | 28.52 ms | **4.65 ms** | **6.13×** | exact video payload MD5 (240/240f), 0 decode errs (h264 1280x720, audio:aac) |

### GPU / Hardware Video & ABR

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `run` 4K60 HDR10 -> 1080p SDR + Full GPU FX (180f) | 2.20 s (81.9 fps) | **1.01 s (179.1 fps)** | **2.19×** | PSNR 20.42 dB, SSIM 0.9532, 180f, 0 decode errs (hevc 1920x1080, audio:aac) |
| `run` 4K60 HDR10 -> 1080p SDR scale (180f) | 1.06 s (169.9 fps) | **993.29 ms (181.2 fps)** | **1.07×** | PSNR 40.46 dB, SSIM 0.9893, 180f, 0 decode errs (hevc 1920x1080, audio:aac) |
| `run` 1080p60 Portrait (`--rotate 90 --blur 1.5`, 240f) | 1.46 s (163.9 fps) | **1.23 s (194.9 fps)** | **1.19×** | PSNR 41.05 dB, SSIM 0.9920, 240f, 0 decode errs (hevc 1080x1920, audio:aac) |
| `run --vcodec prores` 1080p60 -> ProRes 422 (240f) | 640.90 ms (374.5 fps) | **388.36 ms (618.0 fps)** | **1.65×** | PSNR 41.90 dB, SSIM 0.9913, 240f, 0 decode errs (prores 1920x1080, audio:aac) |
| `package` 4K60 -> 3-Rendition ABR CMAF/HLS (180f) | 2.32 s (77.7 fps) | **1.78 s (101.2 fps)** | **1.30×** | master.m3u8 + 1080p PSNR 39.85 dB, SSIM 0.9884, 0 decode errs |
| `compose --mode chromakey` Dual 720p (60f) | 388.73 ms (154.3 fps) | **310.18 ms (193.4 fps)** | **1.25×** | PSNR 38.49 dB, SSIM 0.9915, 60f, 0 decode errs (hevc 1280x720, audio:aac) |

### Cross-Platform Portable CPU

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `run --backend portable` 1080p60 -> 720p grade+vig (CPU libx264, 240f) | 627.25 ms (382.6 fps) | **306.83 ms (782.2 fps)** | **2.04×** | PSNR 34.83 dB, SSIM 0.9669, 240f, 0 decode errs (h264 1280x720, audio:aac) |
| `fx --backend portable --preset noir` 1080p60 (CPU libx264, 240f) | 1.13 s (212.3 fps) | **469.98 ms (510.7 fps)** | **2.40×** | RGB PSNR 29.93 dB, SSIM 0.9455, 240f, 0 decode errs (h264 1920x1080, audio:aac) |

### Broadcast Audio DSP

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `loudness` BS.1770-4 / EBU R128 (10s 48kHz WAV) | 49.46 ms | **5.03 ms** | **9.82×** | -11.03 LUFS (|Δ|=0.03 LU) |
| `silence` RMS detector (10s WAV, 2 gaps) | 46.31 ms | **2.92 ms** | **15.87×** | JSON OK (2/2 spans) |
| `enhance --preset podcast` STFT denoise+EQ+LUFS (10s MP4) | 344.73 ms | **102.53 ms** | **3.36×** | V_md5=exact (300f), -16.1 vs -15.5 LUFS, 0 decode errs (h264 640x360, audio:aac) |
| `master --lufs -14` EQ+Loudnorm+Limiter (10s MP4) | 359.57 ms | **80.83 ms** | **4.45×** | V_md5=exact (300f), -14.0 vs -12.6 LUFS, 0 decode errs (h264 640x360, audio:aac) |
| `speed --rate 2.0` WSOLA pitch-kept + 0-copy video (10s MP4) | 75.29 ms | **34.21 ms** | **2.20×** | V_md5=exact (300f), -11.6 vs -11.6 LUFS, 0 decode errs (h264 640x360, audio:aac) |
| `beats` STFT BPM & beat tracker (10s MP4) | N/A | **16.08 ms** | — | JSON OK |
| `key` STFT chroma & musical key (10s MP4) | N/A | **18.73 ms** | — | JSON OK |
| `stems --mode hpss` STFT harmonic/percussive split (10s WAV) | N/A | **24.68 ms** | — | 2 WAV stems OK |

### Quality, Visuals & Agent Runtime

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `quality` 1080p60 PSNR + 8x8 SSIM (240f) | 332.13 ms (722.6 fps) | **240.86 ms (996.4 fps)** | **1.38×** | PSNR 40.90 dB, SSIM 0.9920 (|ΔPSNR|=0.17 dB, |ΔSSIM|=0.0011) |
| `scenes` 3-cut detection (720p 180f) | 80.72 ms (2229.9 fps) | **39.17 ms (4594.9 fps)** | **2.06×** | JSON OK |
| `waveform` 1280x360 stereo PNG (10s WAV) | 55.69 ms | **8.22 ms** | **6.78×** | dim=1280x360 exact, 0 decode errs (png 1280x360) |
| `spectrogram` 1280x512 STFT PNG (10s WAV) | 80.38 ms | **8.62 ms** | **9.33×** | dim=1280x512 exact, 0 decode errs (png 1280x512) |
| `gif` 720p -> 480w 12fps animated GIF89a | 175.71 ms | **39.55 ms** | **4.44×** | 24f 2.000s (|Δt|=0.000s), PSNR 22.92 dB, SSIM 0.8882 |
| `watch -o sheet.png --smart` warm cache hit | N/A | **2.09 ms** | — | sheet 282 KiB OK |

## 4. 复现方法

```sh
python3 bench/run_ffmpeg_benchmark.py --binary v0.3.3=./xum --with-ffmpeg --reports-dir bench/reports
```
