# `xum` vs `FFmpeg` 等价性能测评对比报告

> 所有数据均由 [`bench/run_ffmpeg_benchmark.py`](../run_ffmpeg_benchmark.py) 在同一台主机、同一组确定性测试素材上实测生成（含预热与多次运行中位数），每个输出文件均通过 `ffprobe` 与 `ffmpeg -v error -f null -` 零错误解码验证，并执行像素/帧载荷/响度/指标等价性校验。性能对比统一采用 **运行效率倍率 = 对方耗时 / 我方耗时**（数值越大表示运行效率越高，即「运行效率是对方的 X 倍」）。

## 1. 测评环境与版本矩阵

- **测评时间 (UTC)**：`2026-12-01T19:29:41Z`
- **硬件与系统**：`Apple M4` (`10` 核, `Darwin 27.0.0` / `arm64`)
- **Xu 编译器**：`v0.16.3`
- **FFmpeg 对照版本**：`FFmpeg 9.0.1` (`ffmpeg version 9.0.1 Copyright (c) 2000-2026 the FFmpeg developers`)

| 版本 | Git Commit | 后端状态 | 通过用例 | 效率 ≥1.00× 占比 | 相对 FFmpeg 运行效率（几何平均） |
| --- | --- | --- | ---: | ---: | ---: |
| **`xum v0.2.1`** | — | Metal/VT + Portable | 34/34 | 30/30 | **3.06×** |

## 2. 分维度汇总（相对 FFmpeg 运行效率几何平均）

| 类别 | 负载数 | `xum v0.2.1` 运行效率倍率（vs FFmpeg） |
| --- | ---: | ---: |
| Inspection & Hashing | 3 | **6.79×** |
| Zero-Copy Containers & Remux | 9 | **4.30×** |
| GPU / Hardware Video & ABR | 6 | **1.59×** |
| Cross-Platform Portable CPU | 2 | **2.29×** |
| Broadcast Audio DSP | 8 | **2.87×** |
| Quality, Visuals & Agent Runtime | 6 | **2.67×** |

## 3. 全量分项实测明细（Wall Time 中位数）

### Inspection & Hashing

| 负载 | FFmpeg 9.0.1 | `xum v0.2.1` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `probe` MP4 (28.2 MiB 1080p) | 26.49 ms | **2.59 ms** | **10.23×** | JSON OK (2 streams) |
| `bitrate` packet profile (28.2 MiB) | 30.41 ms | **3.00 ms** | **10.14×** | JSON OK (exact 29,327,422 B) |
| `hash` SHA-256 streams (28.2 MiB) | 83.76 ms | **27.68 ms** | **3.02×** | JSON OK |

### Zero-Copy Containers & Remux

| 负载 | FFmpeg 9.0.1 | `xum v0.2.1` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `remux` MP4 faststart (28.2 MiB) | 43.96 ms | **15.10 ms** | **2.91×** | bit-exact framemd5 (769 pkts), 0 decode errs (h264 1920x1080, audio:aac) |
| `remux` MKV (28.2 MiB) | 42.16 ms | **10.16 ms** | **4.15×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `remux` MPEG-TS (28.2 MiB) | 40.44 ms | **15.58 ms** | **2.60×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `--ffmpeg` FLV remux (28.2 MiB) | 38.48 ms | **10.39 ms** | **3.70×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `--ffmpeg` AVI remux (28.2 MiB) | 40.30 ms | **13.82 ms** | **2.92×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `tag` MP4 metadata (28.2 MiB) | 46.69 ms | **9.32 ms** | **5.01×** | bit-exact framemd5 (769 pkts), 0 decode errs (h264 1920x1080, audio:aac) |
| `concat` 3x 720p clips (zero-copy) | 31.27 ms | **3.42 ms** | **9.15×** | exact video payload MD5 (180/180f), 0 decode errs (h264 1280x720, audio:aac) |
| `split --every 2` (10s -> 5 clips) | 39.05 ms | **8.76 ms** | **4.46×** | 5/5 clips verified, 0 decode errs |
| `loop --count 4` (zero-copy 2s -> 8s) | 33.24 ms | **4.62 ms** | **7.19×** | exact video payload MD5 (240/240f), 0 decode errs (h264 1280x720, audio:aac) |

### GPU / Hardware Video & ABR

| 负载 | FFmpeg 9.0.1 | `xum v0.2.1` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `run` 4K60 HDR10 -> 1080p SDR + Full GPU FX (180f) | 2.83 s (63.7 fps) | **1.00 s (179.9 fps)** | **2.83×** | PSNR 20.42 dB, SSIM 0.9532, 180f, 0 decode errs (hevc 1920x1080, audio:aac) |
| `run` 4K60 HDR10 -> 1080p SDR scale (180f) | 1.08 s (167.2 fps) | **989.04 ms (182.0 fps)** | **1.09×** | PSNR 40.46 dB, SSIM 0.9893, 180f, 0 decode errs (hevc 1920x1080, audio:aac) |
| `run` 1080p60 Portrait (`--rotate 90 --blur 1.5`, 240f) | 1.87 s (128.0 fps) | **1.24 s (193.4 fps)** | **1.51×** | PSNR 41.05 dB, SSIM 0.9920, 240f, 0 decode errs (hevc 1080x1920, audio:aac) |
| `run --vcodec prores` 1080p60 -> ProRes 422 (240f) | 673.04 ms (356.6 fps) | **375.49 ms (639.2 fps)** | **1.79×** | PSNR 41.90 dB, SSIM 0.9913, 240f, 0 decode errs (prores 1920x1080, audio:aac) |
| `package` 4K60 -> 3-Rendition ABR CMAF/HLS (180f) | 2.31 s (77.9 fps) | **1.81 s (99.2 fps)** | **1.27×** | master.m3u8 + 1080p PSNR 39.85 dB, SSIM 0.9884, 0 decode errs |
| `compose --mode chromakey` Dual 720p (60f) | 489.08 ms (122.7 fps) | **315.44 ms (190.2 fps)** | **1.55×** | PSNR 38.49 dB, SSIM 0.9915, 60f, 0 decode errs (hevc 1280x720, audio:aac) |

### Cross-Platform Portable CPU

| 负载 | FFmpeg 9.0.1 | `xum v0.2.1` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `run --backend portable` 1080p60 -> 720p grade+vig (CPU libx264, 240f) | 840.61 ms (285.5 fps) | **367.16 ms (653.7 fps)** | **2.29×** | PSNR 34.83 dB, SSIM 0.9669, 240f, 0 decode errs (h264 1280x720, audio:aac) |
| `fx --backend portable --preset noir` 1080p60 (CPU libx264, 240f) | 1.38 s (173.7 fps) | **603.20 ms (397.9 fps)** | **2.29×** | RGB PSNR 29.93 dB, SSIM 0.9455, 240f, 0 decode errs (h264 1920x1080, audio:aac) |

### Broadcast Audio DSP

| 负载 | FFmpeg 9.0.1 | `xum v0.2.1` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `loudness` BS.1770-4 / EBU R128 (10s 48kHz WAV) | 52.58 ms | **20.59 ms** | **2.55×** | -11.03 LUFS (|Δ|=0.03 LU) |
| `silence` RMS detector (10s WAV, 2 gaps) | 48.18 ms | **7.60 ms** | **6.34×** | JSON OK (2/2 spans) |
| `enhance --preset podcast` STFT denoise+EQ+LUFS (10s MP4) | 410.81 ms | **177.50 ms** | **2.31×** | V_md5=exact (300f), -16.1 vs -15.5 LUFS, 0 decode errs (h264 640x360, audio:aac) |
| `master --lufs -14` EQ+Loudnorm+Limiter (10s MP4) | 405.26 ms | **146.75 ms** | **2.76×** | V_md5=exact (300f), -14.0 vs -12.6 LUFS, 0 decode errs (h264 640x360, audio:aac) |
| `speed --rate 2.0` WSOLA pitch-kept + 0-copy video (10s MP4) | 83.28 ms | **44.24 ms** | **1.88×** | V_md5=exact (300f), -11.6 vs -11.6 LUFS, 0 decode errs (h264 640x360, audio:aac) |
| `beats` STFT BPM & beat tracker (10s MP4) | N/A | **18.25 ms** | — | JSON OK |
| `key` STFT chroma & musical key (10s MP4) | N/A | **24.54 ms** | — | JSON OK |
| `stems --mode hpss` STFT harmonic/percussive split (10s WAV) | N/A | **184.23 ms** | — | 2 WAV stems OK |

### Quality, Visuals & Agent Runtime

| 负载 | FFmpeg 9.0.1 | `xum v0.2.1` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `quality` 1080p60 PSNR + 8x8 SSIM (240f) | 514.50 ms (466.5 fps) | **241.95 ms (991.9 fps)** | **2.13×** | PSNR 40.90 dB, SSIM 0.9920 (|ΔPSNR|=0.17 dB, |ΔSSIM|=0.0011) |
| `scenes` 3-cut detection (720p 180f) | 84.42 ms (2132.3 fps) | **46.03 ms (3910.2 fps)** | **1.83×** | JSON OK |
| `waveform` 1280x360 stereo PNG (10s WAV) | 55.16 ms | **26.40 ms** | **2.09×** | dim=1280x360 exact, 0 decode errs (png 1280x360) |
| `spectrogram` 1280x512 STFT PNG (10s WAV) | 94.71 ms | **22.97 ms** | **4.12×** | dim=1280x512 exact, 0 decode errs (png 1280x512) |
| `gif` 720p -> 480w 12fps animated GIF89a | 191.91 ms | **47.25 ms** | **4.06×** | 24f 2.000s (|Δt|=0.000s), PSNR 22.92 dB, SSIM 0.8882 |
| `watch -o sheet.png --smart` warm cache hit | N/A | **2.67 ms** | — | sheet 282 KiB OK |

## 4. 复现方法

```sh
python3 bench/run_ffmpeg_benchmark.py --binary v0.2.1=./xum --with-ffmpeg --reports-dir bench/reports
```
