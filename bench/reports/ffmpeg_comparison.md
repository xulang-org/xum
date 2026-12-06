# `xum` vs `FFmpeg` 等价性能测评对比报告

> 所有数据均由 [`bench/run_ffmpeg_benchmark.py`](../run_ffmpeg_benchmark.py) 在同一台主机、同一组确定性测试素材上实测生成（含预热与多次运行中位数），每个输出文件均通过 `ffprobe` 与 `ffmpeg -v error -f null -` 零错误解码验证，并执行像素/帧载荷/响度/指标等价性校验。性能对比统一采用 **运行效率倍率 = 对方耗时 / 我方耗时**（数值越大表示运行效率越高，即「运行效率是对方的 X 倍」）。

## 1. 测评环境与版本矩阵

- **测评时间 (UTC)**：`2026-12-06T02:54:50Z`
- **硬件与系统**：`Apple M4` (`10` 核, `Darwin 27.0.0` / `arm64`)
- **Xu 编译器**：`v0.17.1`
- **FFmpeg 对照版本**：`FFmpeg 9.0.1` (`ffmpeg version 9.0.1 Copyright (c) 2000-2026 the FFmpeg developers`)

| 版本 | Git Commit | 后端状态 | 通过用例 | 效率 ≥1.00× 占比 | 相对 FFmpeg 运行效率（几何平均） |
| --- | --- | --- | ---: | ---: | ---: |
| **`xum v0.3.3`** | — | Metal/VT + Portable | 34/34 | 30/30 | **2.94×** |

## 2. 分维度汇总（相对 FFmpeg 运行效率几何平均）

| 类别 | 负载数 | `xum v0.3.3` 运行效率倍率（vs FFmpeg） |
| --- | ---: | ---: |
| Inspection & Hashing | 3 | **8.57×** |
| Zero-Copy Containers & Remux | 9 | **2.20×** |
| GPU / Hardware Video & ABR | 6 | **1.45×** |
| Cross-Platform Portable CPU | 2 | **2.34×** |
| Broadcast Audio DSP | 8 | **5.19×** |
| Quality, Visuals & Agent Runtime | 6 | **3.76×** |

## 3. 全量分项实测明细（Wall Time 中位数）

### Inspection & Hashing

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `probe` MP4 (28.2 MiB 1080p) | 27.44 ms | **2.40 ms** | **11.42×** | JSON OK (2 streams) |
| `bitrate` packet profile (28.2 MiB) | 29.58 ms | **2.55 ms** | **11.61×** | JSON OK (exact 29,351,555 B) |
| `hash` SHA-256 streams (28.2 MiB) | 78.97 ms | **16.65 ms** | **4.74×** | JSON OK |

### Zero-Copy Containers & Remux

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `remux` MP4 faststart (28.2 MiB) | 57.44 ms | **30.06 ms** | **1.91×** | bit-exact framemd5 (769 pkts), 0 decode errs (h264 1920x1080, audio:aac) |
| `remux` MKV (28.2 MiB) | 53.05 ms | **35.28 ms** | **1.50×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `remux` MPEG-TS (28.2 MiB) | 60.77 ms | **31.91 ms** | **1.90×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `--ffmpeg` FLV remux (28.2 MiB) | 57.80 ms | **46.80 ms** | **1.24×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `--ffmpeg` AVI remux (28.2 MiB) | 60.76 ms | **31.51 ms** | **1.93×** | exact video payload MD5 (300/300f), 0 decode errs (h264 1920x1080, audio:aac) |
| `tag` MP4 metadata (28.2 MiB) | 67.21 ms | **24.78 ms** | **2.71×** | bit-exact framemd5 (769 pkts), 0 decode errs (h264 1920x1080, audio:aac) |
| `concat` 3x 720p clips (zero-copy) | 31.26 ms | **4.02 ms** | **7.77×** | exact video payload MD5 (180/180f), 0 decode errs (h264 1280x720, audio:aac) |
| `split --every 2` (10s -> 5 clips) | 63.62 ms | **43.06 ms** | **1.48×** | 5/5 clips verified, 0 decode errs |
| `loop --count 4` (zero-copy 2s -> 8s) | 35.12 ms | **11.86 ms** | **2.96×** | exact video payload MD5 (240/240f), 0 decode errs (h264 1280x720, audio:aac) |

### GPU / Hardware Video & ABR

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `run` 4K60 HDR10 -> 1080p SDR + Full GPU FX (180f) | 2.53 s (71.2 fps) | **1.01 s (178.8 fps)** | **2.51×** | PSNR 20.42 dB, SSIM 0.9532, 180f, 0 decode errs (hevc 1920x1080, audio:aac) |
| `run` 4K60 HDR10 -> 1080p SDR scale (180f) | 1.09 s (165.2 fps) | **994.75 ms (180.9 fps)** | **1.10×** | PSNR 40.46 dB, SSIM 0.9893, 180f, 0 decode errs (hevc 1920x1080, audio:aac) |
| `run` 1080p60 Portrait (`--rotate 90 --blur 1.5`, 240f) | 1.68 s (143.1 fps) | **1.24 s (193.0 fps)** | **1.35×** | PSNR 41.05 dB, SSIM 0.9920, 240f, 0 decode errs (hevc 1080x1920, audio:aac) |
| `run --vcodec prores` 1080p60 -> ProRes 422 (240f) | 735.30 ms (326.4 fps) | **548.34 ms (437.7 fps)** | **1.34×** | PSNR 41.90 dB, SSIM 0.9913, 240f, 0 decode errs (prores 1920x1080, audio:aac) |
| `package` 4K60 -> 3-Rendition ABR CMAF/HLS (180f) | 2.60 s (69.2 fps) | **1.81 s (99.5 fps)** | **1.44×** | master.m3u8 + 1080p PSNR 39.85 dB, SSIM 0.9884, 0 decode errs |
| `compose --mode chromakey` Dual 720p (60f) | 404.64 ms (148.3 fps) | **310.89 ms (193.0 fps)** | **1.30×** | PSNR 38.49 dB, SSIM 0.9915, 60f, 0 decode errs (hevc 1280x720, audio:aac) |

### Cross-Platform Portable CPU

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `run --backend portable` 1080p60 -> 720p grade+vig (CPU libx264, 240f) | 749.18 ms (320.4 fps) | **336.74 ms (712.7 fps)** | **2.23×** | PSNR 34.83 dB, SSIM 0.9669, 240f, 0 decode errs (h264 1280x720, audio:aac) |
| `fx --backend portable --preset noir` 1080p60 (CPU libx264, 240f) | 1.30 s (184.4 fps) | **529.66 ms (453.1 fps)** | **2.46×** | RGB PSNR 29.93 dB, SSIM 0.9455, 240f, 0 decode errs (h264 1920x1080, audio:aac) |

### Broadcast Audio DSP

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `loudness` BS.1770-4 / EBU R128 (10s 48kHz WAV) | 54.90 ms | **6.79 ms** | **8.09×** | -11.03 LUFS (|Δ|=0.03 LU) |
| `silence` RMS detector (10s WAV, 2 gaps) | 49.01 ms | **3.55 ms** | **13.80×** | JSON OK (2/2 spans) |
| `enhance --preset podcast` STFT denoise+EQ+LUFS (10s MP4) | 363.33 ms | **108.44 ms** | **3.35×** | V_md5=exact (300f), -16.1 vs -15.5 LUFS, 0 decode errs (h264 640x360, audio:aac) |
| `master --lufs -14` EQ+Loudnorm+Limiter (10s MP4) | 390.87 ms | **88.88 ms** | **4.40×** | V_md5=exact (300f), -14.0 vs -12.6 LUFS, 0 decode errs (h264 640x360, audio:aac) |
| `speed --rate 2.0` WSOLA pitch-kept + 0-copy video (10s MP4) | 84.24 ms | **36.84 ms** | **2.29×** | V_md5=exact (300f), -11.6 vs -11.6 LUFS, 0 decode errs (h264 640x360, audio:aac) |
| `beats` STFT BPM & beat tracker (10s MP4) | N/A | **17.98 ms** | — | JSON OK |
| `key` STFT chroma & musical key (10s MP4) | N/A | **20.63 ms** | — | JSON OK |
| `stems --mode hpss` STFT harmonic/percussive split (10s WAV) | N/A | **27.59 ms** | — | 2 WAV stems OK |

### Quality, Visuals & Agent Runtime

| 负载 | FFmpeg 9.0.1 | `xum v0.3.3` | 运行效率倍率（vs FFmpeg） | 校验与精度 |
| --- | ---: | ---: | ---: | --- |
| `quality` 1080p60 PSNR + 8x8 SSIM (240f) | 375.92 ms (638.4 fps) | **254.49 ms (943.1 fps)** | **1.48×** | PSNR 40.90 dB, SSIM 0.9920 (|ΔPSNR|=0.17 dB, |ΔSSIM|=0.0011) |
| `scenes` 3-cut detection (720p 180f) | 92.88 ms (1938.0 fps) | **43.66 ms (4122.6 fps)** | **2.13×** | JSON OK |
| `waveform` 1280x360 stereo PNG (10s WAV) | 57.06 ms | **9.26 ms** | **6.16×** | dim=1280x360 exact, 0 decode errs (png 1280x360) |
| `spectrogram` 1280x512 STFT PNG (10s WAV) | 82.74 ms | **8.95 ms** | **9.25×** | dim=1280x512 exact, 0 decode errs (png 1280x512) |
| `gif` 720p -> 480w 12fps animated GIF89a | 196.46 ms | **47.03 ms** | **4.18×** | 24f 2.000s (|Δt|=0.000s), PSNR 22.92 dB, SSIM 0.8882 |
| `watch -o sheet.png --smart` warm cache hit | N/A | **2.46 ms** | — | sheet 282 KiB OK |

## 4. 复现方法

```sh
python3 bench/run_ffmpeg_benchmark.py --binary v0.3.3=./xum --with-ffmpeg --reports-dir bench/reports
```
