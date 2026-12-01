# `xum` vs `FFmpeg` 版本化性能测评对比报告

> 所有数据均由 [`bench/run_ffmpeg_benchmark.py`](../run_ffmpeg_benchmark.py) 在同一台主机、同一组确定性测试素材上实测生成（含预热与多次运行中位数），每个输出文件均通过 `ffprobe` 与 `ffmpeg -v error -f null -` 零错误解码验证。性能对比统一采用 **运行效率倍率 = 对方耗时 / 我方耗时**（数值越大表示运行效率越高，即「运行效率是对方的 X 倍」）。

## 1. 测评环境与版本矩阵

- **测评时间 (UTC)**：`2026-12-01T08:01:29Z`
- **硬件与系统**：`Apple M4` (`10` 核, `Darwin 27.0.0` / `arm64`)
- **Xu 编译器**：`v0.16.3`
- **FFmpeg 对照版本**：`FFmpeg 9.0.1` (`ffmpeg version 9.0.1 Copyright (c) 2000-2026 the FFmpeg developers`)

| 版本 | Git Commit | 后端状态 | 通过用例 | 效率 ≥1.00× 占比 | 相对 FFmpeg 运行效率（几何平均） |
| --- | --- | --- | ---: | ---: | ---: |
| **`xum v0.1.0`** | `v0.1.0` | Metal/VT + Portable | 34/34 | 29/30 | **2.87×** |

## 2. 分维度汇总（相对 FFmpeg 运行效率几何平均）

| 类别 | 负载数 | `xum v0.1.0` 运行效率倍率（vs FFmpeg） |
| --- | ---: | ---: |
| Inspection & Hashing | 3 | **10.78×** |
| Zero-Copy Containers & Remux | 9 | **2.77×** |
| GPU / Hardware Video & ABR | 6 | **2.73×** |
| Cross-Platform Portable CPU | 2 | **1.53×** |
| Broadcast Audio DSP | 8 | **3.50×** |
| Quality, Visuals & Agent Runtime | 6 | **1.55×** |

## 3. 全量分项实测明细（Wall Time 中位数）

### Inspection & Hashing

| 负载 | FFmpeg 9.0.1 | `xum v0.1.0` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `probe` MP4 (28.5 MiB 1080p) | 26.67 ms | **4.24 ms** | **6.29×** | JSON OK (2 streams) |
| `bitrate` packet profile (28.5 MiB) | 30.31 ms | **6.15 ms** | **4.93×** | JSON OK |
| `hash` SHA-256 streams (28.5 MiB) | 1.22 s | **30.09 ms** | **40.40×** | JSON OK |

### Zero-Copy Containers & Remux

| 负载 | FFmpeg 9.0.1 | `xum v0.1.0` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `remux` MP4 faststart (28.5 MiB) | 48.37 ms | **26.86 ms** | **1.80×** | bit-exact framemd5 (769 pkts), 0 decode errs (h264 1920x1080, audio:aac) |
| `remux` MKV (28.5 MiB) | 47.88 ms | **14.75 ms** | **3.25×** | 0 decode errs (h264 1920x1080, audio:aac) |
| `remux` MPEG-TS (28.5 MiB) | 52.84 ms | **27.84 ms** | **1.90×** | 0 decode errs (h264 1920x1080, audio:aac) |
| `--ffmpeg` FLV remux (28.5 MiB) | 52.46 ms | **31.47 ms** | **1.67×** | 0 decode errs (h264 1920x1080, audio:aac) |
| `--ffmpeg` AVI remux (28.5 MiB) | 53.25 ms | **34.48 ms** | **1.54×** | 0 decode errs (h264 1920x1080, audio:aac) |
| `tag` MP4 metadata (28.5 MiB) | 67.21 ms | **40.68 ms** | **1.65×** | 0 decode errs (h264 1920x1080, audio:aac) |
| `concat` 3x 720p clips (zero-copy) | 30.04 ms | **4.19 ms** | **7.17×** | 0 decode errs (h264 1280x720, audio:aac) |
| `split --every 2` (10s -> 5 clips) | 35.51 ms | **8.58 ms** | **4.14×** | 5 clips, 0 decode errs |
| `loop --count 4` (zero-copy 2s -> 8s) | 31.01 ms | **4.45 ms** | **6.96×** | 0 decode errs (h264 1280x720, audio:aac) |

### GPU / Hardware Video & ABR

| 负载 | FFmpeg 9.0.1 | `xum v0.1.0` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `run` 4K60 HDR10 -> 1080p SDR + Full GPU FX (180f) | 3.29 s (54.8 fps) | **1.03 s (174.2 fps)** | **3.18×** | 0 decode errs (hevc 1920x1080, audio:aac) |
| `run` 4K60 HDR10 -> 1080p SDR scale (180f) | 1.05 s (170.9 fps) | **1.02 s (177.2 fps)** | 1.04× | 0 decode errs (hevc 1920x1080, audio:aac) |
| `run` 1080p60 Portrait (`--rotate 90 --blur 1.5 --timecode`, 240f) | 1.88 s (127.6 fps) | **1.25 s (191.9 fps)** | **1.50×** | 0 decode errs (hevc 1080x1920, audio:aac) |
| `run --vcodec prores` 1080p60 -> ProRes 422 (240f) | 4.09 s (58.7 fps) | **415.36 ms (577.8 fps)** | **9.84×** | 0 decode errs (prores 1920x1080, audio:aac) |
| `package` 4K60 -> 3-Rendition ABR CMAF/HLS (180f) | 9.74 s (18.5 fps) | **1.83 s (98.2 fps)** | **5.31×** | master.m3u8 + CMAF 0 decode errs |
| `compose --mode chromakey` Dual 720p (60f) | 553.64 ms (108.4 fps) | **343.01 ms (174.9 fps)** | **1.61×** | 0 decode errs (hevc 1280x720, audio:aac) |

### Cross-Platform Portable CPU

| 负载 | FFmpeg 9.0.1 | `xum v0.1.0` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `run --backend portable` 1080p60 -> 720p grade+vig (CPU libx264, 240f) | 942.91 ms (254.5 fps) | **570.00 ms (421.1 fps)** | **1.65×** | 0 decode errs (h264 1280x720, audio:aac) |
| `fx --backend portable --preset noir` 1080p60 (CPU libx264, 240f) | 1.05 s (228.0 fps) | **747.82 ms (320.9 fps)** | **1.41×** | 0 decode errs (h264 1920x1080, audio:aac) |

### Broadcast Audio DSP

| 负载 | FFmpeg 9.0.1 | `xum v0.1.0` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `loudness` BS.1770-4 / EBU R128 (10s 48kHz WAV) | 63.17 ms | **22.16 ms** | **2.85×** | -11.03 LUFS (|Δ|=0.03 LU) |
| `silence` RMS detector (10s WAV, 2 gaps) | 49.70 ms | **11.31 ms** | **4.39×** | JSON OK |
| `enhance --preset podcast` STFT denoise+EQ+LUFS (10s MP4) | 473.49 ms | **178.21 ms** | **2.66×** | 0 decode errs (h264 640x360, audio:aac) |
| `master --lufs -14` EQ+Loudnorm+Limiter (10s MP4) | 456.16 ms | **178.83 ms** | **2.55×** | 0 decode errs (h264 640x360, audio:aac) |
| `speed --rate 2.0` WSOLA pitch-kept + 0-copy video (10s MP4) | 348.18 ms | **56.14 ms** | **6.20×** | 0 decode errs (h264 640x360, audio:aac) |
| `beats` STFT BPM & beat tracker (10s MP4) | N/A | **22.48 ms** | — | JSON OK |
| `key` STFT chroma & musical key (10s MP4) | N/A | **29.70 ms** | — | JSON OK |
| `stems --mode hpss` STFT harmonic/percussive split (10s WAV) | N/A | **217.21 ms** | — | 2 WAV stems OK |

### Quality, Visuals & Agent Runtime

| 负载 | FFmpeg 9.0.1 | `xum v0.1.0` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `quality` 1080p60 PSNR + 8x8 SSIM (240f) | 480.54 ms (499.4 fps) | **403.24 ms (595.2 fps)** | **1.19×** | PSNR 41.36 dB, SSIM 0.9884 (|ΔPSNR|=0.12 dB, |ΔSSIM|=0.0023) |
| `scenes` 3-cut detection (720p 180f) | 93.05 ms (1934.5 fps) | **126.00 ms (1428.6 fps)** | 0.74× | JSON OK |
| `waveform` 1280x360 stereo PNG (10s WAV) | 59.08 ms | **30.15 ms** | **1.96×** | 0 decode errs (png 1280x360) |
| `spectrogram` 1280x512 STFT PNG (10s WAV) | 138.30 ms | **27.05 ms** | **5.11×** | 0 decode errs (png 1280x512) |
| `gif` 720p -> 480w 12fps animated GIF89a | 220.73 ms | **214.40 ms** | 1.03× | 0 decode errs (gif 480x270) |
| `watch -o sheet.png --smart` warm cache hit | N/A | **3.37 ms** | — | sheet 248 KiB OK |

## 4. 复现与后续版本纵向对比方法

```sh
# 测评当前版本并保存版本快照（例如 v0.1.0 或后续 v0.2.0）：
python3 bench/run_ffmpeg_benchmark.py --binary v0.1.0=./xum --with-ffmpeg --reports-dir bench/reports

# 汇总历代版本快照自动生成跨版本对比报告：
python3 bench/run_ffmpeg_benchmark.py --compare bench/reports/ffmpeg_bench_v*.json --md-out bench/reports/ffmpeg_comparison.md
```
