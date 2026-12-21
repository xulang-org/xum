# `xum` — GPU-First Multi-Core Media & AI Engine in Xu

[English](README.md) · [简体中文](README.zh-CN.md)

`xum` is a memory-safe, zero-GC, AOT-compiled cross-platform multimedia & AI engine (`v0.3.4`, built with [Xu](https://xulang.org) `v0.18.4`) shipping native binaries and dynamic bridges for **macOS** (`arm64` / `x64`), **Linux** (`x64` / `arm64`), and **Windows** (`x64`).

[CLI Guide](docs/CLI.md) · [FFmpeg Benchmarks](bench/reports/ffmpeg_comparison.md) · [Releases](https://github.com/xulang-org/xum/releases) · [Contributing](CONTRIBUTING.md)

## Highlights

- **Zero-Copy Containers & Inspection**: Pure-Xu MP4/MOV/fMP4 (faststart), MKV/WebM, MPEG-TS/M2TS, FLV, AVI, Ogg, AIFF, CAF, AVIF, and CMAF/HLS/DASH; sub-10 ms `probe`, `inspect`, `bitrate`, `hash`, `remux`, `concat`, `split`, `loop`, `tag`, `fix`, `mux`, and `tracks`.
- **GPU-First Single-Pass Video & VFX**: Zero-copy Metal + VideoToolbox filter fusion (`run`, `fx` with 76 VFX / 66 presets, 10-bit HDR10 `P010` BT.2020/PQ, 3D LUTs, CoreText CJK captions/banners, `compose`, `compare`, `layout`, `grid`, `timeline`, `stabilize`, `fps --mode flow`, `reverse`, `timelapse`, and `package` ABR CMAF/HLS/DASH), plus cross-platform Portable C11/SIMD (`libavcodec` + HW offload) fallbacks across macOS, Linux, and Windows.
- **Live Broadcast Gateway & MCR Studio**: Real-time low-latency `xum live` ingest/capture/relay/ABR LL-HLS, `xum live ctl` MCR remote control, multi-protocol `push`/`pull`, and `xum serve` gateway (`RTMP`/`RTMPS`/`SRT`/`RTSP`/`UDP`/`HTTP-FLV`/`WS-FLV`/`WS-fMP4`/`LL-HLS`/`DASH`, Live Studio 9.0, SCTE-35 SSAI, EPG/XMLTV, Prometheus `/metrics`).
- **Broadcast Audio DSP**: Pure-Xu ITU-R BS.1770-4 / EBU R128 `loudness`, `silence`, STFT `enhance`, `master`, `voice` de-esser, `podcast` cross-gate, `mix` auto-ducking, WSOLA `speed`/`pitch`, `beats`, `key`, `stems`, `spatial`, `waveform`, and `spectrogram`.
- **AI & Vision**: Apple ANE (`ocr`, `auto-reframe`, `auto-redact`, `bg-matte`, `audio-events`, `coreml`, `smart-thumb`, `digest`), cross-platform ONNX Runtime (`onnx`), Tesseract OCR, and offline Whisper ASR (`transcribe`, `text-edit`).
- **Drop-In FFmpeg / FFprobe Compatibility**: `xum --ffmpeg` (multi-branch `-filter_complex` DAGs, 12 BSFs, native capture, `-f tee`, introspection) and `xum --ffprobe` (JSON/CSV/Flat), plus `--explain`, `--dry-run`, and `--emit-workflow`.
- **Agent-Native Runtime & MCP 2.0**: `deliver`, `workflow`, `watch`, `find`, `job`, `verify-edit`, and a 3-profile MCP 2.0 server (`agent`: 19 / `core`: 36 / `full`: 173 tools, stdio & HTTP).

## Install

### macOS & Linux

```sh
curl -fsSL https://github.com/xulang-org/xum/releases/latest/download/install.sh | sh
```

### Windows (`x64`, PowerShell)

```powershell
irm https://github.com/xulang-org/xum/releases/latest/download/install.ps1 | iex
```

Or download `xum-v0.3.4-windows-x64.zip` from [GitHub Releases](https://github.com/xulang-org/xum/releases), keep `xum.exe` alongside `native/`, and add the folder to `PATH`.

### Platform Support

| Target | Release Bundle | Native Bridges |
| --- | --- | --- |
| **macOS `arm64`** | `xum-macos-arm64.tar.gz` | Apple Metal, VideoToolbox, AudioToolbox, ANE, Portable C11/SIMD |
| **macOS `x64`** | `xum-macos-x64.tar.gz` | Apple VideoToolbox, AudioToolbox, Portable C11/SIMD |
| **Linux `x64`** | `xum-linux-x64.tar.gz` | Portable C11/SSE2 (`libavcodec` 8/10-bit, NVENC/VAAPI/QSV/AMF/V4L2, `libopus`, `libturbojpeg`, `zlib`, ONNX) |
| **Linux `arm64`** | `xum-linux-arm64.tar.gz` | Portable C11/NEON (`libavcodec` 8/10-bit, V4L2/VAAPI, `libopus`, `libturbojpeg`, `zlib`, ONNX) |
| **Windows `x64`** | `xum-windows-x64.zip` | Portable C11/SSE2 (`avcodec` 8/10-bit, NVENC/AMF/QSV/MF, UTF-8 Win32 I/O, `zlib`, ONNX) |

> Zero-copy container commands (`probe`, `remux`, `concat`, `split`, `loop`, `tag`, `hash`) and pure-Xu audio DSP (`loudness`, `silence`, `waveform`, `spectrogram`) run with zero external dependencies. Creative/video pipelines on Linux and Windows use system FFmpeg shared libraries (`libavcodec`/`libavutil`) when available on `PATH` / `LD_LIBRARY_PATH`.

## Quick Start

```sh
xum --version --verbose               # Version, GPU/Portable backend & plugins
xum doctor                            # Hardware, native bridge & codec readiness
xum --help                            # Categorized command overview + examples
xum help run                          # Per-command flags & examples
xum probe input.mp4 --json            # Zero-copy container/HDR10/GOP inspection
xum remux input.mp4 faststart.mp4     # Zero-copy faststart MP4 / MKV / TS remux
xum run 4k_hdr.mp4 -o 1080p.mp4 --resize 1080p --hdr sdr --tonemap bt2390 --vcodec hevc
xum enhance talk.mp4 -o clean.mp4 --preset podcast
xum --ffmpeg -i in.mp4 -vf scale=1280:-2 -c:v libx264 out.mp4
xum serve --rtmp 127.0.0.1:1935 --srt 127.0.0.1:9000 --http-flv 127.0.0.1:8080 --ll-hls
xum live --in lavfi:testsrc2 --size 1280x720 --fps 30 --audio --out rtmp://127.0.0.1:1935/live/main
xum serve --mcp --profile agent       # MCP 2.0 server (agent: 19 / core: 36 / full: 173)
```

See [docs/CLI.md](docs/CLI.md) for the full command catalog, `--ffmpeg` / `--ffprobe` migration guide, and Agent/MCP usage.

## Benchmarks (`xum` vs `FFmpeg 9.0.1`)

Measured on **Apple M4 (`10` cores, `macOS arm64`, `Xu v0.18.4`, `FFmpeg 9.0.1`)** using deterministic result-equivalent workloads, median wall time, zero-error decode verification, and payload/pixel/LUFS/metric parity (`efficiency = FFmpeg time / xum time`):

- **Native (`34/34` PASS)**: `30/30` (100%) comparable workloads ≥ 1.00×, **3.26×** geometric mean vs `FFmpeg 9.0.1` and **1.18×** faster than `v0.3.3` (`Inspection & Hashing`: **6.93×**, `Broadcast Audio DSP`: **5.23×**, `Quality, Visuals & Agent Runtime`: **4.41×**, `Zero-Copy Containers & Remux`: **2.99×**).

| Category | Workloads | Efficiency vs `FFmpeg 9.0.1` |
| --- | ---: | ---: |
| Inspection & Hashing | 3 | **6.93×** |
| Zero-Copy Containers & Remux | 9 | **2.99×** |
| GPU / Hardware Video & ABR | 6 | **1.55×** |
| Cross-Platform Portable CPU | 2 | **2.05×** |
| Broadcast Audio DSP | 8 | **5.23×** |
| Quality, Visuals & Agent Runtime | 6 | **4.41×** |
| **Overall (`34/34 PASS`, `30/30 ≥ 1.00×`)** | **34** | **3.26×** |

Full per-workload results: [bench/reports/ffmpeg_comparison.md](bench/reports/ffmpeg_comparison.md) ([JSON](bench/reports/ffmpeg_bench_v0.3.4.json)). Reproduce locally with:

```sh
python3 bench/run_ffmpeg_benchmark.py --binary v0.3.4=./xum --with-ffmpeg --reports-dir bench/reports
```

## Build from Source

Requires the Xu SDK matching [xu.xun](xu.xun) (`v0.18.4`), a host C/ObjC toolchain, and Python 3.

```sh
make build          # Build native bridges + xum binary
make check          # Static Xu type/borrow/safety check
make test           # Unit & container test suite
make build-linux    # Cross-compile Linux arm64 ELF + .so bridges
make build-windows  # Cross-compile Windows x64 PE32+ + .dll bridges
make bench-ffmpeg   # Run versioned xum vs FFmpeg benchmark
make verify-all     # Full cross-milestone regression suite
```

## References & Acknowledgments

XuMedia's audio DSP, color science, GPU/CPU video filtering, perceptual quality analysis, container codecs, and live streaming subsystems stand on seminal research and open standards across signal processing, computer graphics, computer vision, and multimedia engineering. See [REFERENCES.md](REFERENCES.md) for the complete bibliography (audited and updated before every release).

## License

[Xu Commercial License 1.0](LICENSE) (free for personal, non-commercial, and evaluation use; commercial, production, and AI/ML training uses require a separate written commercial license — see [xulang.org](https://xulang.org)).
