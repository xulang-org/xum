# `xum` CLI Help & User Guide (`v0.2.0`)

`xum` is a GPU-first, zero-GC, AOT-compiled multimedia & AI engine written in [Xu](https://xulang.org) with native cross-platform bridges for **macOS** (`arm64` / `x64`), **Linux** (`x64` / `arm64`), and **Windows** (`x64`).

---

## 1. Installation & First Run

### macOS & Linux (One-Line Installer)

```sh
curl -fsSL https://github.com/xulang-org/xum/releases/latest/download/install.sh | sh
```

Install a specific version or custom directory:

```sh
XUM_VERSION=v0.2.0 XUM_BIN_DIR="$HOME/.local/bin" \
  curl -fsSL https://github.com/xulang-org/xum/releases/download/v0.2.0/install.sh | sh
```

### Windows (`x64`, PowerShell One-Line Installer)

```powershell
irm https://github.com/xulang-org/xum/releases/latest/download/install.ps1 | iex
```

Or manually:

1. Download `xum-v0.2.0-windows-x64.zip` from [GitHub Releases](https://github.com/xulang-org/xum/releases).
2. Extract the archive keeping `xum.exe` and the `native\` directory together.
3. Add the extracted directory to your `PATH`, then run `xum.exe --version`.

### Verify Installation & Hardware Readiness

```sh
xum --version --verbose     # Version, GPU/Portable backend, CPU cores & plugins
xum doctor                  # Full hardware, native bridge & codec readiness report
xum selftest                # 7-subsystem in-process engine self-test (< 200 ms)
xum --help                  # Categorized command index + quick-start examples
xum help <command>          # Detailed flags & examples for any command
xum <command> --help        # Same per-command help
```

> **Note on native bridges**: `xum` automatically loads its shared libraries (`libxum_*.dylib` / `libxum_*.so` / `xum_*.dll`) from `<exe_dir>/native/` first. Keep the `native/` folder next to the `xum` binary (the `install.sh` wrapper handles this automatically).

---

## 2. Common Workflows & Examples

### A. Inspection, Quality & Integrity

```sh
# Fast zero-copy container, stream, HDR10 & GOP inspection (human or JSON)
xum probe input.mp4
xum probe input.mp4 --json --boxes --packets 5

# Deep ISOBMFF box tree & GOP pattern
xum inspect input.mp4

# Bitrate profiler (+ PNG bitrate chart)
xum bitrate input.mp4 --chart bitrate.png --json

# Zero-copy FIPS 180-4 SHA-256 hash of file & elementary media streams
xum hash input.mp4 --json
xum hash a.mp4 --compare b.mp4

# Multi-core PSNR + 8x8 SSIM video quality evaluation
xum quality reference.mp4 encoded.mp4 --json

# Broadcast automated QC scorecard
xum qc deliverable.mp4 --ref master.mp4 --target-lufs -14 --max-tp -1.0 --min-psnr 35
```

### B. Zero-Copy Container Remux & Lossless Editing

```sh
# Instant zero-copy container conversion & faststart moov relocation
xum remux input.mp4 faststart.mp4
xum remux input.mp4 output.mkv
xum remux input.mp4 output.ts

# Zero-copy multi-clip concatenation (no list.txt needed)
xum concat clip1.mp4 clip2.mp4 clip3.mp4 -o merged.mp4

# Zero-copy split & loop
xum split input.mp4 -o ./clips --every 10
xum split input.mp4 -o ./scenes --by-scenes
xum loop clip.mp4 -o looped.mp4 --count 4

# Zero-copy metadata tags, cover art, chapters & soft subtitles
xum tag input.mp4 -o tagged.mp4 \
  --title "Episode 01" --artist "Studio" \
  --cover poster.png --chapters "0:Intro,30:Main" --sub subs.srt

# Zero-copy faststart & BT.709 CICP repair
xum fix broken.mp4 -o fixed.mp4
```

### C. GPU Video Transcode, Filter Fusion, VFX & ABR Streaming

```sh
# 1-pass zero-copy 4K60 10-bit HDR10 -> 1080p SDR tone-mapped HEVC
xum run hdr4k.mp4 -o sdr1080.mp4 \
  --resize 1080p --hdr sdr --tonemap bt2390 \
  --contrast 1.05 --saturation 1.1 --sharpen 0.3 --vignette 0.2 \
  --vcodec hevc --bitrate 8M

# 1-pass GPU portrait rotation + Gaussian blur + SMPTE timecode HUD
xum run input.mp4 -o portrait.mp4 --rotate 90 --blur 1.5 --timecode --vcodec hevc

# Apple ProRes 422 hardware ASIC encode
xum run input.mp4 -o master.mov --vcodec prores

# 3D LUT (.cube) + PNG watermark + UTF-8/CJK subtitle burn-in in 1 GPU pass
xum run input.mp4 -o graded.mp4 --lut film.cube --overlay logo.png --burn-sub subs.srt

# Cross-platform Portable CPU/SIMD backend (macOS / Linux / Windows)
# Note: run/fx/slideshow/compare/colormatch/stabilize/visualizer/scenes/gif/quality all run cross-platform across macOS, Linux, and Windows!
xum run input.mp4 -o out.mp4 --backend portable --resize 1280x720 --contrast 1.15 --vcodec h264

# 76 VFX & 66 creative presets
xum fx --list
xum fx input.mp4 -o noir.mp4 --preset noir
xum fx input.mp4 -o cyber.mp4 --preset cyberpunk

# Dual-video composition & transitions
xum compose bg.mp4 fg.mp4 -o pip.mp4 --mode pip --pip-scale 0.30 --pip-pos br
xum compose bg.mp4 green.mp4 -o keyed.mp4 --mode chromakey
xum compose a.mp4 b.mp4 -o xfade.mp4 --mode xfade --trans-sec 1.0

# 1-decode multi-rendition ABR CMAF / HLS (+ DASH MPD)
xum package 4k.mp4 -o ./abr --ladder 1080p:6M,720p:3M,480p:1.2M --seg-sec 2.0 --dash
```

### D. Broadcast Audio DSP & Mastering

```sh
# ITU-R BS.1770-4 / EBU R128 loudness & RMS silence detection
xum loudness audio.wav --json
xum silence audio.wav --threshold -35 --min-sec 0.5 --json

# STFT spectral denoise + EQ + compressor + loudnorm (0-copy video)
xum enhance talk.mp4 -o clean.mp4 --preset podcast

# Broadcast mastering (5-band EQ + loudnorm + brickwall true-peak limiter)
xum master audio.mp4 -o mastered.mp4 --lufs -14 --ceiling -1.0

# Pitch-preserving WSOLA 2x speed with 0-copy video
xum speed lecture.mp4 -o fast.mp4 --rate 2.0

# Sidechain auto-ducking BGM mixer
xum mix voice.mp4 --bgm music.wav -o mixed.mp4 --bgm-db -8 --duck-db -12 --loudnorm -14

# Musical BPM, Camelot key, HPSS stems & GCC-PHAT auto-sync
xum beats track.mp4 --json
xum key track.mp4 --json
xum stems track.wav -o ./stems --mode hpss
xum sync ref.mp4 cam2.mp4 -o synced.mp4
```

### E. Visual Analysis & Previews

```sh
xum waveform audio.wav -o wave.png --width 1280 --height 360
xum spectrogram audio.wav -o spec.png --width 1280 --height 512 --palette inferno
xum scopes video.mp4 -o scopes.png
xum scenes video.mp4 --export-thumbs ./covers --json
xum gif clip.mp4 -o preview.gif --width 480 --fps 12
xum sprites video.mp4 -o ./sprites --interval 2.0
```

---

## 3. Drop-In `--ffmpeg` & `--ffprobe` Compatibility

`xum` translates FFmpeg / FFprobe invocations—including multi-input `-filter_complex` DAGs—directly into native `xum` pipelines:

```sh
# Remux to FLV, AVI, MKV, MP4, TS, or fMP4
xum --ffmpeg -y -i input.mp4 -c copy out.flv
xum --ffmpeg -y -i input.mp4 -c copy out.avi

# Inspect execution plan without running (--explain / --dry-run)
xum --ffmpeg -i a.mp4 -i b.mp4 \
  -filter_complex "[0:v][1:v]hstack[top];[top]scale=1280:360[out]" \
  -map "[out]" out.mp4 --explain --json

# Convert an FFmpeg command into a declarative xum workflow JSON DAG
xum --ffmpeg -i in.mp4 -vf scale=1280:-2 -c:v libx264 out.mp4 --emit-workflow | xum workflow -

# Drop-in FFprobe JSON / CSV / Flat output
xum --ffprobe -v quiet -print_format json -show_format -show_streams input.mp4
xum --ffprobe -select_streams v:0 -show_entries stream=codec_name,width,height -of csv=p=0 input.mp4
```

---

## 4. Agent-Native Media Runtime & MCP 2.0 Server

`xum` is designed for AI agents with structured JSON envelopes, guardrails (`--sandbox-dir`, `--no-clobber`, `--no-network`), cached video reading, and 3 token-budgeted MCP profiles:

```sh
# Platform-targeted delivery with automatic --max-size bitrate/resolution solver
xum deliver raw.mp4 -o douyin.mp4 --target douyin --max-size 15MB --json

# Cached timestamped contact-sheet video reader (warm hit ~3 ms)
xum watch video.mp4 -o sheet.png --smart --cache-dir .xum-cache --json

# Cross-modal search & EDL export
xum find video.mp4 --event scene --export-edl cuts.json --json

# Export schemas for OpenAI / Anthropic / Gemini / MCP
xum schema deliver --format openai
xum catalog --category video --format mcp
xum skill --profile agent

# Start MCP 2.0 server (stdio or HTTP)
xum serve --mcp --profile agent           # 19 high-level tools (~7.1 KiB schema)
xum serve --mcp --profile core            # 36 core tools (~11.9 KiB schema)
xum serve --mcp --profile full            # 158 full tools
xum serve --mcp-http 127.0.0.1:8788 --profile agent
```

---

## 5. Building from Source & Running Benchmarks

Requires **Xu SDK `v0.16.3`** (pinned in `xu.xun`) and a host C/ObjC compiler (`clang` on macOS, `gcc`/`clang` on Linux, MinGW-w64 `gcc` on Windows).

```sh
# Build host native bridges + xum binary
make build

# Static safety check & unit/regression tests
make check
make test

# Reproducible xum vs FFmpeg benchmark & multi-version comparison report
make bench-ffmpeg

# Cross-compile Linux ARM64 & Windows x64 from macOS
make build-linux
make build-windows
```

See also:
- [Benchmark Report vs FFmpeg 9.0.1](../bench/reports/ffmpeg_comparison.md)
- [Changelog](../CHANGELOG.md)
- [README](../README.md)
