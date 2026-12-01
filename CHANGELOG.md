# Changelog

All notable changes to `xum` are documented in this file.

## [0.1.0] - 2026-12-01

### Highlights
- **Pure-Xu Zero-Copy Container & Bitstream Core**: High-throughput buffered streaming muxers/demuxers for MP4/MOV/fMP4 (faststart), Matroska/WebM, MPEG-TS, FLV, AVI, Ogg, CMAF/HLS/DASH, animated WebP/APNG, and GIF89a.
- **GPU-First Zero-Copy Video Pipeline & Shaders**: Single-pass Metal/VideoToolbox filter fusion (`run`, `fx`, `compose`, `compare`, `layout`, `grid`, `timeline`, `stabilize`, `fps --mode flow`, `reverse`, `timelapse`, `animate`, `slate`, `visualizer`) with 10-bit HDR10 `P010` BT.2020/PQ support, 76 VFX / 66 presets, plus headless `#gpu` compute & 4-target shader codegen (MSL, GLSL 450, HLSL CS 6.0, WGSL).
- **Cross-Platform Portable & AI Bridges (macOS / Linux / Windows)**:
  - Multi-threaded ARM64 NEON / x86-64 SSE2 C11 portable media/video/image bridge (`libxum_portable_media`) with dynamic `libavcodec`/`libz`/`libturbojpeg` & hardware offload (`--hw-enc`) plus full headless VFX/parallel/fan-out fallbacks.
  - Dynamic `dlopen` ONNX Runtime bridge (`libxum_onnx_bridge`), Audio/Whisper bridge (`libxum_audio_bridge`), optional SVT-AV1 + `dav1d` plugin (`libxum_av1_plugin`), and Apple ANE Vision/CoreML/SoundAnalysis bridges (`libxum_apple_media`, `libxum_apple_ai`).
- **Broadcast Audio DSP**: Pure-Xu ITU-R BS.1770-4 / EBU R128 loudness, silence detection, STFT-accelerated `enhance`, `master`, `voice`, `beats`, `key`, `stems`, `spatial`, WSOLA `speed`/`pitch`, `mix` auto-ducking, and `podcast` cross-gate.
- **Deep `--ffmpeg` / `--ffprobe` Compat & Agent-Native Runtime**:
  - Generalized `-filter_complex` DAG execution (`fc_dag`), `--ffprobe` JSON/CSV/Flat, `--explain` / `--dry-run` / `--emit-workflow`.
  - Agent runtime (`deliver`, `workflow`, `watch` with warm contact-sheet cache, `find`, `job`, `cache`, `schema`, `catalog`, `skill`) and 3-profile MCP 2.0 server (`agent` 19 / `core` 36 / `full` 158 tools, stdio & HTTP).
- **Versioned FFmpeg 9.0.1 Benchmark (`bench/reports/ffmpeg_comparison.md`)**:
  - 34/34 workloads verified with zero decode errors on Apple M4 (`Xu v0.16.3`); overall geometric-mean efficiency is **2.87×** vs `FFmpeg 9.0.1` (`29/30` head-to-head workloads `>= 1.00×`).
- **Cross-Platform CI & Release Pipeline**: Automated GitHub Actions CI & tag-driven Release workflow shipping prebuilt binaries + native bridges for `macos-arm64`, `macos-x64`, `linux-x64`, `linux-arm64`, and `windows-x64` with `SHA256SUMS`.
