# `xum` CLI Help & User Guide (`v0.3.4`)

`xum` is a GPU-first, zero-GC, AOT-compiled multimedia & AI engine written in [Xu](https://xulang.org) with native cross-platform bridges for **macOS** (`arm64` / `x64`), **Linux** (`x64` / `arm64`), and **Windows** (`x64`).

---

## 1. Installation & First Run

### macOS & Linux (One-Line Installer)

```sh
curl -fsSL https://github.com/xulang-org/xum/releases/latest/download/install.sh | sh
```

Install a specific version or custom directory:

```sh
curl -fsSL https://github.com/xulang-org/xum/releases/download/v0.3.4/install.sh | \
  XUM_VERSION=v0.3.4 XUM_BIN_DIR="$HOME/.local/bin" sh
```

### Windows (`x64`, PowerShell One-Line Installer)

```powershell
irm https://github.com/xulang-org/xum/releases/latest/download/install.ps1 | iex
```

Or install a specific version:

```powershell
$env:XUM_VERSION='v0.3.4'; irm https://github.com/xulang-org/xum/releases/download/v0.3.4/install.ps1 | iex
```

Or manually:

1. Download `xum-v0.3.4-windows-x64.zip` from [GitHub Releases](https://github.com/xulang-org/xum/releases).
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
xum serve --mcp --profile full            # 173 full tools
xum serve --mcp-http 127.0.0.1:8788 --profile agent
```

---

## 5. Complete Command Reference

Every `xum` command also supports `xum help <command>` and `xum <command> --help` (except `--ffmpeg` / `--ffprobe`, which follow FFmpeg/FFprobe conventions; use `xum help --ffmpeg` and `xum help --ffprobe` for those).

### 5.1 Inspection, Metrics & Diagnostics

- **`probe`** — Fast zero-copy container, stream, HDR10, GOP, and metadata inspector.
  - Usage: `xum probe <input> [--json] [--boxes] [--packets N] [--no-color]`
  - Example: `xum probe input.mp4 --json --boxes --packets 5`
- **`inspect`** — Deep ISOBMFF box/atom tree and GOP `I/P/B` frame-order analyzer.
  - Usage: `xum inspect <input> [--max-gops 16] [--json]`
  - Example: `xum inspect input.mp4 --max-gops 32 --json`
- **`bitrate`** — Sliding-window video/audio bitrate profiler with optional PNG chart.
  - Usage: `xum bitrate <input> [--stream video|audio] [--window 1.0] [--chart bitrate.png] [--json]`
  - Example: `xum bitrate input.mp4 --chart bitrate.png --json`
- **`hash`** — Zero-copy FIPS 180-4 SHA-256 hash for files and elementary media streams.
  - Usage: `xum hash <input> [--compare|-c <other>] [--json]`
  - Example: `xum hash a.mp4 --compare b.mp4 --json`
- **`quality`** — M:N multi-core PSNR and 8×8 SSIM video quality evaluator.
  - Usage: `xum quality <ref> <dist> [--threads N] [--max-frames N] [--json]`
  - Example: `xum quality reference.mp4 encoded.mp4 --json`
- **`scenes`** — Hardware-accelerated scene cut detector with optional cover thumbnails.
  - Usage: `xum scenes <input> [--threshold 0.28] [--min-sec 0.5] [--threads|-t N] [--export-thumbs dir] [--json]`
  - Example: `xum scenes video.mp4 --export-thumbs ./covers --json`
- **`qc`** — Broadcast automated QC scorecard (faststart, CICP/HDR, LUFS, silence, PSNR/SSIM).
  - Usage: `xum qc <input> [--ref <orig>] [--target-lufs -14] [--max-tp -1.0] [--min-psnr 32] [--json]`
  - Example: `xum qc deliverable.mp4 --ref master.mp4 --target-lufs -14 --min-psnr 35 --json`
- **`audio-qc`** — Audio defect detector (BS.1770-4 LUFS, true peak, DC offset, clipping, phase).
  - Usage: `xum audio-qc <input> [--json]`
  - Example: `xum audio-qc master.wav --json`
- **`anomalies`** *(aliases: `blackdetect`, `freeze`)* — Single-pass black frame, frozen frame, and ITU-R BT.1702 PSE flash detector.
  - Usage: `xum anomalies <input> [--black-thresh 20] [--freeze-thresh 1.2] [--flash-thresh 50] [--json]`
  - Example: `xum anomalies broadcast.mp4 --json`
- **`cropdetect`** — Hardware-sampled letterbox and pillarbox black-border bounding box detector.
  - Usage: `xum cropdetect <input> [--limit 24] [--samples 8] [--json]`
  - Example: `xum cropdetect letterboxed.mp4 --json`
- **`audit`** — M:N parallel directory media health audit with optional HTML dashboard.
  - Usage: `xum audit <dir> [--html report.html] [--json]`
  - Example: `xum audit ./media --html audit_report.html --json`
- **`fingerprint`** — Perceptual 2D-DCT video fingerprinting and cross-codec sub-clip matching.
  - Usage: `xum fingerprint <input> [--compare|-c <other>] [--interval 0.5] [--threshold 0.85] [--json]`
  - Example: `xum fingerprint clip.mp4 --compare full.mp4 --json`
- **`dedup`** — Directory duplicate and near-duplicate video finder using perceptual hashes.
  - Usage: `xum dedup <dir> [--threshold 0.85] [--interval 0.5] [--json]`
  - Example: `xum dedup ./library --threshold 0.85 --json`
- **`stream-check`** — Live HTTP/HLS/CMAF stream health, RFC 8216 compliance, and throughput checker.
  - Usage: `xum stream-check <http_url|master.m3u8> [--max-variants 8] [--max-segments 4] [--timeout-ms 5000] [--json]`
  - Example: `xum stream-check http://127.0.0.1:8080/master.m3u8 --json`
- **`doctor`** — System, GPU, AI runtime, native bridge, and codec readiness report.
  - Usage: `xum doctor [--json]`
  - Example: `xum doctor --json`
- **`selftest`** — 7-subsystem in-process engine self-test (GPU, plugins, DSP, LUT, subtitles).
  - Usage: `xum selftest [--json]`
  - Example: `xum selftest`
- **`platform`** — Cross-platform portable C11/SIMD self-test and ONNX model inspector.
  - Usage: `xum platform [--inspect-onnx <model.onnx>] [--test-portable] [--json]`
  - Example: `xum platform --test-portable --json`
- **`plugins`** — List dynamically loaded native codec and acceleration plugins.
  - Usage: `xum plugins [--json]`
  - Example: `xum plugins --json`

### 5.2 Zero-Copy Containers & Lossless Editing

- **`remux`** — Zero-copy container remux between MP4, fMP4, MOV, MKV, WebM, TS, M2TS, FLV, AVI, and Ogg.
  - Usage: `xum remux <input> <output> [--format mp4|fmp4|mov|mkv|webm|ts|m2ts|flv|avi|ogg] [--no-video] [--no-audio] [--track ID] [--start TIME] [--duration TIME] [--json]`
  - Example: `xum remux input.mp4 faststart.mp4`
- **`concat`** — Zero-copy multi-clip concatenation into a faststart MP4.
  - Usage: `xum concat <in1> <in2> [...] -o <output.mp4> [--json]`
  - Example: `xum concat clip1.mp4 clip2.mp4 clip3.mp4 -o merged.mp4`
- **`split`** — Zero-copy IDR-aligned MP4 splitting by duration, scenes, or chapters.
  - Usage: `xum split <input> -o <out_dir> [--every 10 | --by-scenes | --by-chapters] [--prefix part] [--json]`
  - Example: `xum split input.mp4 -o ./clips --every 10`
- **`loop`** — Zero-copy seamless video/audio looping to a canonical faststart MP4.
  - Usage: `xum loop <input> -o <looped.mp4> [--count 3 | --duration 30] [--no-audio] [--json]`
  - Example: `xum loop clip.mp4 -o looped.mp4 --count 4`
- **`tag`** — Zero-copy MP4 metadata tags, PNG/JPEG cover art, chapters, and `tx3g` subtitles.
  - Usage: `xum tag <input> -o <out.mp4> [--title T] [--artist A] [--album B] [--year|--date D] [--genre G] [--comment C] [--encoder E] [--cover poster.png|jpg] [--chapters 0:Intro,3:Main] [--auto-chapters] [--scene-threshold F] [--scene-min-sec S] [--sub|--subtitle subs.srt|vtt] [--sub-lang eng] [--clear-tags] [--json]`
  - Example: `xum tag in.mp4 -o tagged.mp4 --title "Ep 1" --cover cover.png --chapters "0:Intro,30:Main"`
- **`tracks`** — List, add, replace, drop, or re-tag multi-language audio and subtitle tracks.
  - Usage: `xum tracks <in.mp4> [--list|-l | -o <out.mp4> --add-audio lang:file --replace-audio lang:file --add-sub lang:srt --set-lang ID:lang --keep IDs --drop-sub IDs --acodec aac|opus --abitrate 192k] [--json]`
  - Example: `xum tracks movie.mp4 -o multi.mp4 --add-audio jpn:jpn.m4a --add-sub zho:zh.srt`
- **`mux`** — Zero-copy single-pass video + audio + subtitle muxer with A/V delay control.
  - Usage: `xum mux <video> -o <out.mp4> [--audio <a.mp4|wav>] [--sub <s.srt|vtt>] [--audio-delay MS] [--shortest] [--json]`
  - Example: `xum mux video.mp4 -o muxed.mp4 --audio audio.wav --sub subs.srt --shortest`
- **`extract`** — Extract audio (WAV/M4A/AAC), soft `tx3g` subtitles (SRT/VTT), or cover art.
  - Usage: `xum extract <input> -o <out.wav|m4a|aac|srt|vtt|png|jpg> [--what audio|sub|cover] [--acodec aac|opus|wav] [--abitrate 192k] [--loudnorm -14] [--json]`
  - Example: `xum extract movie.mp4 -o audio.wav --loudnorm -14`
- **`fix`** — Zero-copy MP4 faststart `moov` relocation, timeline repair, and BT.709 CICP tagging.
  - Usage: `xum fix <input> -o <fixed.mp4> [--tag-bt709|--no-tag-bt709] [--strip-sub] [--json]`
  - Example: `xum fix broken.mp4 -o fixed.mp4`
- **`chapterize`** — Auto-discover chapters from scenes, silence, or intervals (+ YouTube timestamps).
  - Usage: `xum chapterize <input> [--mode auto|scenes|silence|even] [--interval S] [--max-chapters N] [--min-sec S] [--threshold F] [--silence-db F] [--silence-min S] [--prefix P] [-o <out.mp4>] [--youtube <yt.txt>] [--json]`
  - Example: `xum chapterize talk.mp4 --mode auto -o chaptered.mp4 --youtube chapters.txt`
- **`sub`** — Convert, shift, scale, merge-gap, and clamp SRT / WebVTT / ASS / JSON subtitles.
  - Usage: `xum sub <in.srt|vtt|ass> [-o <out.srt|vtt|ass|json>] [--format|-f srt|vtt|ass|json] [--shift S] [--scale F] [--clamp-overlap] [--merge-gap S] [--stats] [--json]`
  - Example: `xum sub in.srt -o out.ass --shift 0.25 --clamp-overlap`
- **`sub-merge`** — Merge primary and secondary subtitle tracks into bilingual ASS, SRT, or VTT.
  - Usage: `xum sub-merge <primary.srt|vtt|ass> <secondary.srt|vtt|ass> -o <out.ass|srt|vtt> [--format|-f ass|srt|vtt] [--tolerance-ms 250] [--max-chars 42] [--json]`
  - Example: `xum sub-merge en.srt zh.srt -o bilingual.ass --max-chars 42`

### 5.3 GPU Video Transcode, VFX, Composition & Streaming

- **`run`** — Single-pass GPU/Portable transcode, HDR tonemap, 3D LUT, overlay, subtitles & VFX.
  - Usage: `xum run <input|pipeline.xun> [-o <output>] [--vcodec hevc|h264|av1|prores] [--resize 1080p|720p|4k|WxH] [--hdr auto|sdr|preserve] [--tonemap bt2390|aces|hable|reinhard] [--crop X:Y:W:H] [--rotate 90|180|270] [--flip-h] [--flip-v] [--reframe WxH] [--bg-blur F] [--pad WxH] [--lut file.cube] [--overlay logo.png] [--burn-sub subs.srt] [--timecode] [--fx preset] [--redact spec] [--acodec copy|aac|opus|none] [--abitrate 128k] [--loudnorm -14] [--backend auto|metal|portable] [--hw-enc auto|on|off|--no-hw-enc] [--jobs N|auto] [--resume] [--json]`
  - Example: `xum run 4k_hdr.mp4 -o 1080p.mp4 --resize 1080p --hdr sdr --tonemap bt2390 --vcodec hevc`
- **`plan`** — Compile and inspect filter graphs and generated Metal/Vulkan/WebGPU shaders.
  - Usage: `xum plan <input|pipeline.xun> [filter & encode flags] [--backend metal|vulkan|webgpu] [--show-shader] [--json]`
  - Example: `xum plan in.mp4 --resize 1080p --contrast 1.1 --backend metal --show-shader`
- **`fx`** — Apply 76 stackable GPU/Portable VFX and 66 presets (+ audio-reactive FX).
  - Usage: `xum fx <in.mp4> -o|--out <out.mp4> [--fx "dream-glow:0.7,light-leak:0.4" | --preset noir|cinema|promist|music-pulse] [--start S] [--end E] [--fade F] [--resize WxH] [--vcodec hevc|h264|prores] [--bitrate 8M] [--no-audio] [--backend auto|metal|portable] [--hw-enc auto|on|off|--no-hw-enc] [--jobs N|auto] [--audio-reactive|--reactive] [--audio-src|--music a.wav] [--list|-l] [--json]`
  - Example: `xum fx in.mp4 -o cyber.mp4 --preset cyberpunk --audio-reactive`
- **`compose`** — Dual-video PiP, split-screen (`hstack`/`vstack`), transitions, and GPU chromakey.
  - Usage: `xum compose <a.mp4> <b.mp4> -o <out.mp4> [--mode|-m pip|hstack|vstack|xfade|wipe|iris|zoom|glitch-cut|spin|burn|chromakey] [--trans-sec 1.0] [--pip-scale 0.30] [--pip-pos br|bl|tr|tl] [--pip-margin 16] [--pip-radius 12] [--pip-opacity 1.0] [--key-color #00ff00] [--similarity 0.18] [--smoothness 0.08] [--spill 0.5] [--vcodec hevc|h264|prores] [--acodec aac|opus] [--bitrate 8M] [--quality 0..1] [--json]`
  - Example: `xum compose bg.mp4 fg.mp4 -o pip.mp4 --mode pip --pip-scale 0.30 --pip-pos br`
- **`compare`** — Dual-video A/B comparator with animated wipe, fixed split, or side-by-side layout.
  - Usage: `xum compare <vid_a> <vid_b> -o <out.mp4> [--mode wipe|split|sbs] [--split 0.5] [--cycles 1.5] [--label-a A] [--label-b B] [--resize WxH] [--vcodec hevc|h264|prores] [--bitrate 8M] [--no-audio] [--json]`
  - Example: `xum compare orig.mp4 graded.mp4 -o ab.mp4 --mode wipe --label-a Before --label-b After`
- **`layout`** — Multi-camera studio layout composer (`dual-card`, `streamer`, `triptych`).
  - Usage: `xum layout <v1> <v2> [v3] -o <out.mp4> [--template|-t dual-card|streamer|triptych] [--title T] [--radius 18] [--resize 1920x1080] [--vcodec hevc|h264|prores] [--bitrate 8M] [--no-audio] [--json]`
  - Example: `xum layout host.mp4 guest.mp4 -o podcast.mp4 --template dual-card --title "Episode 12"`
- **`grid`** — 2-to-9 camera synchronized video wall grid with `cover`/`contain` aspect fitting.
  - Usage: `xum grid <v1> <v2> [v3..] -o <quad.mp4> [--cols 2] [--resize 1920x1080] [--gap 4] [--fit cover|contain] [--vcodec hevc|h264|prores] [--bitrate 8M] [--no-audio] [--json]`
  - Example: `xum grid c1.mp4 c2.mp4 c3.mp4 c4.mp4 -o quad.mp4 --cols 2 --resize 1920x1080`
- **`timeline`** — Declarative JSON EDL or CLI clip-range GPU timeline NLE with BGM ducking.
  - Usage: `xum timeline <edit.json | c1.mp4:0-2 c2.mp4:1-3 ...> -o <out.mp4> [--trans|--transition xfade|fade|cut|wipe|iris|zoom|glitch-cut|spin|burn] [--trans-sec 0.5] [--bgm m.wav] [--bgm-db -12] [--loudnorm -14] [--resize WxH] [--fps 30] [--vcodec hevc|h264|prores] [--acodec aac|opus] [--bitrate 8M] [--json]`
  - Example: `xum timeline a.mp4:0-3 b.mp4:1-4 -o edit.mp4 --trans xfade --bgm music.wav --loudnorm -14`
- **`stabilize`** — 2-pass optical-flow + 12-tile RANSAC 3-DoF video stabilization.
  - Usage: `xum stabilize <input> -o <out.mp4> [--smooth 12] [--zoom 1.08] [--vcodec hevc|h264|prores] [--bitrate 8M] [--json]`
  - Example: `xum stabilize shaky.mp4 -o smooth.mp4 --smooth 12 --zoom 1.08`
- **`fps`** — GPU optical-flow, temporal-blend, or nearest frame rate conversion (e.g. 30→60fps).
  - Usage: `xum fps <input> -o <out.mp4> [--fps|-r 60] [--mode flow|blend|nearest] [--vcodec hevc|h264|prores] [--bitrate 8M] [--no-audio] [--json]`
  - Example: `xum fps clip30.mp4 -o clip60.mp4 --fps 60 --mode flow`
- **`reverse`** — `O(1-GOP)` constant-memory video/audio reversal and boomerang generator.
  - Usage: `xum reverse <input> -o <out.mp4> [--boomerang] [--vcodec hevc|h264|prores] [--bitrate 8M] [--acodec aac|opus|none] [--abitrate 192k] [--json]`
  - Example: `xum reverse clip.mp4 -o boom.mp4 --boomerang`
- **`timelapse`** — Accelerated GPU timelapse with FP16 motion trails and IDR `--keyframe-fast` mode.
  - Usage: `xum timelapse <input> -o <out.mp4> [--speed 10 | --target-sec S] [--trails 1..8] [--trail-mode avg|exp|max] [--keyframe-fast] [--fps 30] [--hdr|--hdr10] [--vcodec hevc|h264|prores] [--bitrate 8M] [--audio m.wav] [--json]`
  - Example: `xum timelapse walk.mp4 -o tl.mp4 --speed 10 --trails 3 --trail-mode exp`
- **`animate`** — GPU Ken Burns camera motion presets with black video and audio fades.
  - Usage: `xum animate <input> -o <out.mp4> [--preset zoom-in|zoom-out|pan-left|pan-right|pulse|kenburns] [--zoom 1.22] [--fade-in 0.8] [--fade-out 0.8] [--vcodec hevc|h264|prores] [--bitrate 8M] [--acodec aac|opus] [--json]`
  - Example: `xum animate shot.mp4 -o kb.mp4 --preset kenburns --fade-in 0.5 --fade-out 0.5`
- **`banner`** — Animated frosted-glass lower-third speaker nameplate with UTF-8/CJK support.
  - Usage: `xum banner <in.mp4> -o <out.mp4> --title T [--subtitle S] [--start 0.3] [--end 3.5] [--pos bl|br|tl|tr|bottom] [--theme cyber|news|gold|minimal] [--anim slide|fade] [--vcodec hevc|h264|prores] [--bitrate 8M] [--no-audio] [--json]`
  - Example: `xum banner talk.mp4 -o titled.mp4 --title "Jane Doe" --subtitle "Host" --theme cyber`
- **`captions`** — Animated word-by-word karaoke viral captions with UTF-8/CJK CoreText rendering.
  - Usage: `xum captions <in.mp4> -s|--sub <s.srt|vtt> -o|--out <out.mp4> [--theme viral|cyber|cinema|minimal] [--words-per-line 4] [--pos bottom|center|top] [--scale 1.0] [--preserve-case] [--vcodec hevc|h264|prores] [--no-audio] [--json]`
  - Example: `xum captions talk.mp4 --sub subs.srt -o viral.mp4 --theme viral --words-per-line 4`
- **`colormatch`** — Automatic Ruderman color matching from reference video/image (+ `.cube` LUT export).
  - Usage: `xum colormatch <src.mp4> --ref <ref.mp4|png> [-o|--out <out.mp4>] [--export-lut m.cube] [--lut-size 33] [--samples 8] [--strength 1.0] [--vcodec hevc|h264|prores] [--no-audio] [--json]`
  - Example: `xum colormatch cam2.mp4 --ref cam1.mp4 -o matched.mp4 --export-lut match.cube`
- **`beatcut`** — Music-beat-locked automatic multi-clip GPU video montage editor.
  - Usage: `xum beatcut <c1> [c2...] -m|--music <audio> -o <out.mp4> [--beats-per-cut 2] [--trans cut|xfade] [--trans-sec 0.25] [--max-sec S] [--resize WxH] [--fps 30] [--vcodec hevc|h264|prores] [--json]`
  - Example: `xum beatcut c1.mp4 c2.mp4 --music song.wav -o mv.mp4 --beats-per-cut 2 --trans xfade`
- **`slideshow`** *(alias: `encode-seq`)* — GPU Ken Burns image slideshow and image-sequence video encoder.
  - Usage: `xum slideshow <img1 img2...|dir> -o <out.mp4> [--seq] [--slide-sec 2] [--trans-sec 0.5] [--ken-burns|--no-ken-burns] [--resize 1920x1080] [--fps 30] [--vcodec hevc|h264|prores] [--bitrate 8M] [--acodec aac|opus] [--audio bgm] [--json]`
  - Example: `xum slideshow a.png b.png c.png -o show.mp4 --slide-sec 2.5 --audio bgm.wav`
- **`slate`** — Broadcast SMPTE countdown leader generator with radar sweep and 1 kHz 2-pop.
  - Usage: `xum slate -o <slate.mp4> [--title T] [--client C] [--seconds|--duration 5] [--resize 1920x1080] [--fps 30] [--vcodec hevc|h264|prores] [--bitrate 8M] [--acodec aac|opus] [--json]`
  - Example: `xum slate -o leader.mp4 --title "Spot A" --client "Studio" --seconds 5`
- **`generate`** — Synthetic SMPTE bars, grid, gradient, or checker pattern + audio tone generator.
  - Usage: `xum generate -o <out.mp4|wav> [--pattern bars|grid|gradient|checker] [--resize 1920x1080] [--fps 30] [--duration 5] [--tone 1000] [--tone-db -12] [--chirp|--sync|--sync-beeps] [--vcodec hevc|h264|prores] [--bitrate 8M] [--acodec aac|opus] [--no-audio] [--json]`
  - Example: `xum generate -o bars.mp4 --pattern bars --duration 5 --tone 1000`
- **`visualizer`** — Audio-reactive GPU spectrum bars, ring, or waveform music video renderer.
  - Usage: `xum visualizer <input> -o <out.mp4> [--style bars|ring|wave] [--theme cyber|sunset|emerald|studio] [--title T] [--artist A] [--resize 1280x720] [--fps 30] [--duration|--max-sec S] [--vcodec hevc|h264|prores] [--bitrate 8M] [--acodec aac|opus] [--json]`
  - Example: `xum visualizer song.wav -o viz.mp4 --style ring --theme cyber --title "Track 1"`
- **`gif`** — Palette + Bayer dithered animated GIF89a encoder.
  - Usage: `xum gif <input> -o <out.gif> [--width 480] [--fps 12] [--start 0] [--duration S] [--no-dither] [--json]`
  - Example: `xum gif clip.mp4 -o preview.gif --width 480 --fps 12`
- **`trim`** — Zero-copy or frame-accurate time-range trim and silence jumpcut editor.
  - Usage: `xum trim <input> -o <out.mp4> [--remove-silence] [--threshold -35] [--min-sec 0.5] [--pad 0.10] [--start S] [--end E] [--accurate] [--acodec aac|opus] [--json]`
  - Example: `xum trim talk.mp4 -o clean.mp4 --remove-silence --accurate`
- **`highlights`** — Assemble manual timestamp ranges or top high-energy audio moments into a reel.
  - Usage: `xum highlights <input> -o <out.mp4> [--ranges 0.5-2,4-6 | --auto-top 3 --clip-sec 2] [--accurate] [--acodec aac|opus] [--json]`
  - Example: `xum highlights stream.mp4 -o best.mp4 --auto-top 3 --clip-sec 4`
- **`package`** — 1-decode multi-rendition ABR CMAF + HLS (and optional DASH MPD) packager.
  - Usage: `xum package <input> -o <out_dir> [--ladder 1080p:5M,720p:2.5M,480p:1M] [--seg-sec 2.0] [--dash|--no-dash] [--vcodec hevc|h264] [--hdr auto|sdr|preserve] [--tonemap bt2390|aces|hable|reinhard] [--no-audio] [--json]`
  - Example: `xum package 4k.mp4 -o ./abr --ladder 1080p:6M,720p:3M,480p:1.2M --seg-sec 2.0 --dash`
- **`live`** — Low-latency real-time live ingest, screen/camera capture, looped file playout, multi-protocol relay, and ABR LL-HLS packager.
  - Usage: `xum live [--in|-i <avatar:...|xuhead:...|lavfi:...|capture:...|file|url>] [--out|-o <target> ...] [--abr <dir> --ladder name:WxH:kbps,...] [--size|-s WxH] [--fps N] [--vb kbps] [--gop N] [--codec h264|hevc] [--duration|-t S] [--realtime|-re] [--loop] [--ll-hls] [--hls-dvr] [--audio] [--audio-file wav] [--avatar-model path.xuhead] [--avatar-params path.json|ndjson] [--avatar-emotion neutral|happy|warm|focused|surprised|serious] [--avatar-bg studio|green|blue|#RRGGBB] [--avatar-track capture:0] [--avatar-ctl host:port --avatar-ctl-key key] [--osd text] [--timecode] [--ticker text] [--logo png]`
  - Example: `xum live --in lavfi:testsrc2 --size 1280x720 --fps 30 --vb 2000 --audio --ll-hls --out ./live/index.m3u8`
- **`live ctl`** *(help topic: `live-ctl`)* — Remote Master Control Room (MCR) CLI client for live telemetry, seamless channel switching, QC, schedules, and EPG.
  - Usage: `xum live ctl [--server|-s host:port] [--token|-t tok] <stats|switch|report|qc|audio-qc|gop|schedule|schedules|epg|scene-run|policy|sign|avatar|avatar-state> [args...]`
  - Example: `xum live ctl --server 127.0.0.1:8080 switch pgm camA camB`
- **`pull`** — Pull HTTP/HLS/CMAF, HTTP-FLV, RTMP(S), SRT, RTSP(S), RTP/SDP, or UDP streams into MP4 or MPEG-TS.
  - Usage: `xum pull <stream_url|m3u8|sdp> -o <output.mp4|ts> [--duration|-t S] [--timeout-ms MS] [--json]`
  - Example: `xum pull http://127.0.0.1:8080/master.m3u8 -o saved.mp4 --duration 5`
- **`push`** — Push a local media file over RTMP(S), SRT, RTSP(S), RTP (+SDP), or UDP with optional `--realtime` pacing.
  - Usage: `xum push <input> <stream_url> [--realtime|-re] [--sdp-file out.sdp] [--json]`
  - Example: `xum push input.mp4 rtmp://127.0.0.1:1935/live/stream --realtime`
- **`batch`** — M:N parallel directory batch transcode/pipeline processor with skip & resume.
  - Usage: `xum batch <in_dir> -o <out_dir> [--pipeline job.xun] [--workers|-w N] [--skip-existing] [--suffix S] [--ext .mp4] [--out-ext .mp4] [run flags] [--json]`
  - Example: `xum batch ./raw -o ./out --workers 4 --skip-existing --resize 1080p --vcodec hevc`
- **`gpu-compute`** — Headless `#gpu` compute capabilities check, benchmark, and 3D LUT pipeline.
  - Usage: `xum gpu-compute [--caps|--bench|--lut-preset P] [<in.mp4> -o <out.mp4>] [--width W] [--height H] [--frames N] [--sharpen F] [--vignette F] [--json]`
  - Example: `xum gpu-compute --bench --width 1920 --height 1080 --frames 60`
- **`shader`** — Emit generated GPU compute shaders for Metal, Vulkan, D3D12, WebGPU, or `#gpu`.
  - Usage: `xum shader [--backend metal|vulkan|d3d12|webgpu|gpu-msl|gpu-glsl|gpu-hlsl] [--json]`
  - Example: `xum shader --backend webgpu`

### 5.4 Broadcast Audio DSP & Mastering

- **`loudness`** — Pure-Xu ITU-R BS.1770-4 / EBU R128 integrated loudness and true-peak meter.
  - Usage: `xum loudness <input> [--json]`
  - Example: `xum loudness audio.wav --json`
- **`silence`** — Pure-Xu RMS silence span detector.
  - Usage: `xum silence <input> [--threshold -35] [--min-sec 0.5] [--json]`
  - Example: `xum silence audio.wav --threshold -35 --min-sec 0.5 --json`
- **`enhance`** — STFT spectral denoise, EQ, compressor, noise gate, and EBU R128 loudnorm.
  - Usage: `xum enhance <input> -o <out.mp4|wav> [--preset podcast|broadcast|music|clean] [--denoise 0..1] [--hpf 80] [--presence 2] [--air 1.5] [--gate -45] [--loudnorm -16] [--acodec aac|opus|wav] [--abitrate 192k] [--json]`
  - Example: `xum enhance talk.mp4 -o clean.mp4 --preset podcast`
- **`master`** — 5-band parametric EQ, BS.1770-4 loudnorm, and lookahead brickwall limiter.
  - Usage: `xum master <input> -o <out.mp4|wav> [--preset streaming|broadcast|club|vocal|warm|flat] [--eq 80:+2,10k:+1.5] [--lufs -14] [--ceiling -1.0] [--acodec aac|opus|wav] [--json]`
  - Example: `xum master mix.wav -o master.wav --preset streaming --lufs -14 --ceiling -1.0`
- **`voice`** — 5-stage broadcast speech chain (85 Hz HPF, EQ, 6.5 kHz de-esser, comp, LUFS).
  - Usage: `xum voice <input> -o <out.mp4|wav> [--preset podcast|narration|broadcast|bright] [--hpf 85] [--deess 0.7] [--lufs|--loudnorm -16] [--acodec aac|opus|wav] [--abitrate 192k] [--json]`
  - Example: `xum voice mic.mp4 -o polished.mp4 --preset podcast --deess 0.7 --lufs -16`
- **`mix`** — Sidechain auto-ducking BGM mixer with looping, raised-cosine fades & loudnorm.
  - Usage: `xum mix <input> [--bgm music.wav] -o <out.mp4|wav> [--main-db 0] [--bgm-db -8] [--duck-db -12] [--duck-threshold -28] [--fade-in 0.5] [--fade-out 1.0] [--no-loop] [--loudnorm -14] [--acodec aac|opus|wav] [--abitrate 192k] [--json]`
  - Example: `xum mix voice.mp4 --bgm music.wav -o mixed.mp4 --bgm-db -8 --duck-db -12 --loudnorm -14`
- **`podcast`** — Multi-speaker Dugan auto-cross-gate mixer with ducked BGM and LUFS mastering.
  - Usage: `xum podcast <spk1> [spk2...] -o <out.m4a|wav> [--bgm m.wav] [--bgm-db -14] [--gate -16] [--spread 0.18] [--lufs|--loudnorm -16] [--acodec aac|opus|wav] [--abitrate 192k] [--json]`
  - Example: `xum podcast host.wav guest.wav -o episode.m4a --bgm intro.wav --lufs -16`
- **`speed`** — Zero-copy video speed ramping with WSOLA pitch-preserving audio time-stretch.
  - Usage: `xum speed <input> -o <out.mp4|wav> [--rate 2.0] [--no-keep-pitch] [--acodec aac|opus|wav|none] [--json]`
  - Example: `xum speed lecture.mp4 -o fast.mp4 --rate 2.0`
- **`pitch`** — Duration-preserving semitone pitch shifter (`-12..+12`) with zero-copy video.
  - Usage: `xum pitch <input> -o <out.mp4|wav> [--semitones -12..12] [--acodec aac|opus|wav] [--json]`
  - Example: `xum pitch vocal.mp4 -o shifted.mp4 --semitones -2`
- **`spatial`** — Stereo M/S width, binaural pan, Freeverb room reverb & center karaoke cancel.
  - Usage: `xum spatial <input> -o <out.mp4|wav> [--width 1.4] [--pan -1..1] [--reverb 0.3] [--karaoke] [--mono] [--json]`
  - Example: `xum spatial song.wav -o wide.wav --width 1.4 --reverb 0.25`
- **`beats`** — STFT onset-flux BPM tempo and beat/downbeat bar grid detector.
  - Usage: `xum beats <input> [--min-bpm 60] [--max-bpm 200] [--export-chapters bars.txt] [--json]`
  - Example: `xum beats track.mp4 --export-chapters bars.txt --json`
- **`key`** — STFT pitch-class chroma and Camelot / Open Key musical key analyzer.
  - Usage: `xum key <input> [--tuning 440] [--max-sec 90] [--json]`
  - Example: `xum key track.mp4 --json`
- **`stems`** — Pure-Xu STFT stem separator (`vocals` / `bass` / `instruments` or `hpss`).
  - Usage: `xum stems <input> -o|--out-dir <out_dir> [--mode vocals|hpss] [--json]`
  - Example: `xum stems song.wav -o ./stems --mode hpss`
- **`sync`** — GCC-PHAT sub-millisecond A/V offset detection and sample-exact MP4 alignment.
  - Usage: `xum sync <ref> <target> [-o <synced.mp4>] [--max-sec 15] [--no-shortest] [--json]`
  - Example: `xum sync cam1.mp4 cam2.mp4 -o cam2_synced.mp4`
- **`audio-events`** — Apple ANE SoundAnalysis 300-class environmental & music audio event detector.
  - Usage: `xum audio-events <input> [--min-conf 0.35] [--window 1.5] [--json]`
  - Example: `xum audio-events clip.mp4 --min-conf 0.35 --json`

### 5.5 Visual Previews & Image FX

- **`waveform`** — Broadcast stereo Peak + RMS audio waveform PNG generator.
  - Usage: `xum waveform <input> -o <wave.png> [--width|-w 1280] [--height 360] [--json]`
  - Example: `xum waveform audio.wav -o wave.png --width 1280 --height 360`
- **`spectrogram`** — M:N multi-core STFT audio spectrogram PNG with Inferno/Viridis/Magma palettes.
  - Usage: `xum spectrogram <input> -o <spec.png> [--width|-w 1280] [--height 512] [--max-hz 20000] [--palette inferno|viridis|magma] [--json]`
  - Example: `xum spectrogram audio.wav -o spec.png --palette inferno`
- **`scopes`** — 1800×600 broadcast colorist scopes PNG (luma waveform, RGB parade, vectorscope).
  - Usage: `xum scopes <input> -o <scopes.png> [--time 0.5 | --frame N] [--json]`
  - Example: `xum scopes input.mp4 -o scopes.png --time 1.0`
- **`thumb`** — Hardware IDR keyframe contact sheet thumbnail grid PNG generator.
  - Usage: `xum thumb <input> -o <sheet.png> [--cols 4] [--rows 3] [--tile-w 320] [--json]`
  - Example: `xum thumb input.mp4 -o sheet.png --cols 4 --rows 3`
- **`diff`** — 3-panel amplified visual difference heatmap PNG comparing two videos.
  - Usage: `xum diff <ref> <dist> -o <diff.png> [--frame N] [--amp 6.0] [--json]`
  - Example: `xum diff ref.mp4 dist.mp4 -o diff.png --amp 6.0`
- **`frames`** — M:N multi-core PNG frame sequence exporter (fixed FPS or IDR keyframes).
  - Usage: `xum frames <input> -o|--out-dir <out_dir> [--fps 2.0 | --keyframes|-k] [--width|-w W] [--max-frames N] [--json]`
  - Example: `xum frames input.mp4 -o ./frames --fps 2`
- **`filmstrip`** — 35mm sprocket filmstrip or full-video color DNA barcode PNG generator.
  - Usage: `xum filmstrip <input> -o <out.png> [--mode strip|barcode] [--frames N] [--tile-w 240] [--json]`
  - Example: `xum filmstrip input.mp4 -o barcode.png --mode barcode`
- **`sprites`** — Web player scrubbing sprite sheet PNG and WebVTT `#xywh=` cue generator.
  - Usage: `xum sprites <input> -o|--out-dir <out_dir> [--interval 1.0] [--cols 5] [--tile-w 160] [--max-tiles N] [--json]`
  - Example: `xum sprites input.mp4 -o ./sprites --interval 2.0 --cols 5`
- **`lutgen`** — Generate Adobe `.cube` 3D LUT files (`17³` / `33³` / `65³`) from cinema styles.
  - Usage: `xum lutgen -o <look.cube> [--style teal-orange|kodak2383|fuji3513|bleach-bypass|noir|cyberpunk|vintage] [--size 33] [--strength 1.0] [--exposure F] [--contrast F] [--saturation F] [--gamma F] [--lift F] [--temp F] [--tint F] [--title T] [--json]`
  - Example: `xum lutgen -o kodak.cube --style kodak2383 --size 33`
- **`imgfx`** — Cross-platform C11 PNG/JPEG crop, resize, color grade, and creative presets.
  - Usage: `xum imgfx <input.png|jpg> -o <out.png|jpg> [--preset cinema|noir|vintage|vivid|cyber|warm|cool] [--crop X:Y:W:H] [--resize WxH] [--exposure F] [--contrast F] [--saturation F] [--gamma F] [--sharpen F] [--blur F] [--vignette F] [--sepia F] [--invert] [--posterize N] [--json]`
  - Example: `xum imgfx photo.jpg -o graded.png --preset cinema --resize 1920x1080`

### 5.6 AI Vision, Neural Bridges & Agent Runtime

- **`ocr`** — Video/image OCR text recognition (Apple ANE Vision or Tesseract) + SRT export.
  - Usage: `xum ocr <in.mp4|img> [--fps 1.0] [--langs zh,en] [--backend auto|ane|tesseract] [--fast] [--srt out.srt] [-o out.txt] [--json]`
  - Example: `xum ocr slides.mp4 --fps 1.0 --langs zh,en --srt ocr.srt --json`
- **`smart-thumb`** — AI saliency-scored hero cover frame selector and PNG exporter.
  - Usage: `xum smart-thumb <in.mp4> -o <cover.png> [--samples 16] [--width 1280] [--json]`
  - Example: `xum smart-thumb video.mp4 -o hero.png --samples 16`
- **`auto-reframe`** — Subject-tracking 16:9 → 9:16 dynamic vertical reframe encoder.
  - Usage: `xum auto-reframe <in.mp4> -o <out.mp4> [--aspect 9:16 | --resize 1080x1920] [--smooth 15] [--zoom 1.0] [--sample-step 5] [--vcodec hevc] [--bitrate 8M] [--json]`
  - Example: `xum auto-reframe wide.mp4 -o vertical.mp4 --aspect 9:16`
- **`auto-redact`** — Dynamic face and saliency tracking privacy redaction (mosaic, blur, or solid).
  - Usage: `xum auto-redact <in.mp4> -o <out.mp4> [--target faces|saliency|both] [--style mosaic|blur|solid] [--strength 18] [--pad 0.03] [--sample-step 3] [--vcodec hevc|h264] [--bitrate 8M] [--json]`
  - Example: `xum auto-redact street.mp4 -o blurred.mp4 --target faces --style blur`
- **`bg-matte`** *(aliases: `portrait-bokeh`, `bg-remove`)* — Per-frame person segmentation matte (bokeh, background remove, or stylized background).
  - Usage: `xum bg-matte <in.mp4> -o <out.mp4> [--mode|-m bokeh|remove|color|noir-bg|cyber-bg|warm-bg] [--strength 1.0] [--bg-color #0f172a] [--quality fast|balanced|accurate] [--vcodec hevc|h264] [--bitrate 8M] [--json]`
  - Example: `xum bg-matte talk.mp4 -o bokeh.mp4 --mode bokeh`
- **`coreml`** — Run custom CoreML (`.mlmodelc` / `.mlmodel`) image-to-image video neural filters.
  - Usage: `xum coreml <in.mp4> -m|--model <net.mlmodelc|mlmodel> -o <out.mp4> [--units all|ane|gpu|cpu] [--blend 1.0] [--resize WxH] [--vcodec hevc] [--bitrate 8M] [--inspect <model>] [--json]`
  - Example: `xum coreml in.mp4 --model filter.mlmodelc -o styled.mp4 --units ane`
- **`onnx`** — Inspect or run ONNX Runtime models on PNG/JPEG images or MP4 videos.
  - Usage: `xum onnx [-m|--model] <model.onnx> [<input.png|jpg|mp4> -o <output.png|mp4>] [--provider auto|coreml|cpu] [--blend 1.0] [--scale|--input-scale F] [--vcodec hevc|h264] [--bitrate 8M] [--inspect] [--json]`
  - Example: `xum onnx model.onnx input.png -o out.png --provider auto`
- **`transcribe`** — Offline ASR speech-to-text (SRT, VTT, word JSON, and optional karaoke burn).
  - Usage: `xum transcribe <input> [--model tiny|base|small] [--engine auto|faster-whisper|whisper-cli|whisper|mlx] [--lang|--language en|zh] [--srt out.srt] [--vtt out.vtt] [--json-out out.json] [--burn out.mp4] [--theme viral|cyber|cinema|minimal] [--json]`
  - Example: `xum transcribe talk.mp4 --model small --srt subs.srt --burn captioned.mp4`
- **`text-edit`** — Transcript-driven video cut editor (remove words, fillers, or keep selected).
  - Usage: `xum text-edit <in.mp4> -o <out.mp4> [--transcript file.json|srt] [--model tiny|base|small] [--lang|--language en|zh] [--fast] [--remove-words w1,w2] [--remove-fillers] [--keep-words k1,k2] [--pad 0.06] [--accurate|--zero-copy] [--acodec aac|opus] [--json]`
  - Example: `xum text-edit talk.mp4 -o tight.mp4 --remove-fillers --accurate`
- **`digest`** — Compact (`<1 KiB`) multimodal AI video context packet + contact sheet PNG.
  - Usage: `xum digest <in.mp4> [--contact-sheet sheet.png] [--max-ocr 12] [--ocr-fps 0.5] [--min-sound-conf 0.30] [--json]`
  - Example: `xum digest video.mp4 --contact-sheet sheet.png --json`
- **`verify-edit`** — Closed-loop technical/QC edit verifier with aspect/LUFS/OCR checks & `--auto-fix`.
  - Usage: `xum verify-edit --after <out.mp4> [--before <orig.mp4>] [--expect-aspect 9:16] [--expect-min-dur S] [--expect-max-dur S] [--expect-lufs -14] [--lufs-tol 2.0] [--expect-hdr10] [--expect-no-black] [--expect-no-freeze] [--expect-no-silence] [--expect-ocr kw] [--auto-fix] [--max-rounds N] [--out fixed.mp4] [--json]`
  - Example: `xum verify-edit --after out.mp4 --before raw.mp4 --expect-aspect 9:16 --expect-lufs -14 --auto-fix --json`
- **`deliver`** — Goal-driven platform delivery encoder with automatic `--max-size` bitrate/scale solver.
  - Usage: `xum deliver <input> -o <out> [-t|--target|--preset douyin|tiktok|shorts|reels|wechat|slack|youtube|podcast|web] [--max-size|--max-bytes 10MB] [--vcodec hevc|h264] [--list|--profiles] [--dry-run] [--sandbox|--sandbox-dir D] [--no-clobber] [--no-network] [--max-duration S] [--max-output-bytes B] [--progress ndjson] [--json]`
  - Example: `xum deliver raw.mp4 -o out.mp4 --target douyin --max-size 15MB --json`
- **`workflow`** — Declarative JSON DAG workflow runner with dry-run, checkpoints & sandboxing.
  - Usage: `xum workflow <spec.json|-> [--dry-run] [--checkpoint P] [--workdir D] [--keep-intermediates] [--sandbox|--sandbox-dir D] [--no-clobber] [--no-network] [--max-duration S] [--max-output-bytes B] [--progress ndjson] [--json]`
  - Example: `xum workflow pipeline.json --dry-run --json`
- **`watch`** *(alias: `peek`)* — Token-efficient cached video reader outputting timestamped contact sheets.
  - Usage: `xum watch <input> [-o|--sheet sheet.png] [--range S..E] [--start S] [--end E] [--cols 4] [--rows 3] [--tile-w 320] [--max-tiles N] [--smart] [--cache-dir D] [--no-cache] [--sub s.srt] [--base64] [--sandbox|--sandbox-dir D] [--no-network] [--json]`
  - Example: `xum watch video.mp4 -o sheet.png --smart --cache-dir .xum-cache --json`
- **`find`** — Cross-modal timeline search (text, audio/video events, ref image) + EDL export.
  - Usage: `xum find <input> [-q|--query Q] [-e|--event scene|silence|speech|black|freeze|loud] [--ref-image png] [--sub s.srt] [--threshold F] [--max-hits N] [--export-edl edl.json] [--sandbox|--sandbox-dir D] [--no-clobber] [--no-network] [--json]`
  - Example: `xum find video.mp4 --event scene --export-edl cuts.json --json`
- **`job`** — Manage persistent async background jobs (`submit`, `status`, `list`, `logs`, `wait`, `cancel`).
  - Usage: `xum job <submit|status|list|logs|wait|cancel> [args...] [--jobs-dir D] [--timeout S] [--max-bytes B] [--json]`
  - Example: `xum job submit -- xum run raw.mp4 -o out.mp4 --resize 1080p`
- **`cache`** — Inspect or clear the content-addressed agent media cache.
  - Usage: `xum cache [stats|clear] [--dir D] [--json]`
  - Example: `xum cache stats --json`
- **`schema`** — Export JSON tool schemas for MCP, OpenAI, Anthropic, or Gemini function calling.
  - Usage: `xum schema [--cmd <name>|<name>] [-f|--format mcp|openai|anthropic|gemini] [--json]`
  - Example: `xum schema deliver --format openai`
- **`catalog`** — List categorized tool definitions for agent discovery and schema export.
  - Usage: `xum catalog [-c|--category C] [-f|--format mcp|openai|anthropic|gemini] [--json]`
  - Example: `xum catalog --category video --format mcp`
- **`skill`** — Print compact agent skill prompt instructions for a given MCP tool profile.
  - Usage: `xum skill [--profile agent|core|full] [--json]`
  - Example: `xum skill --profile agent`
- **`serve`** — Run MCP 2.0 server (`stdio` or HTTP), Byte-Range HTTP server, or multi-protocol Live Broadcast Gateway & MCR Studio (`RTMP`/`RTMPS`/`SRT`/`RTSP`/`UDP`/`HTTP-FLV`/`LL-HLS`/`DASH`).
  - Usage: `xum serve [--mcp [--profile agent|core|full] | --mcp-http 127.0.0.1:8788 | --http <dir> --addr 127.0.0.1:8080 | --rtmp <addr> [--rtmps <addr>] [--srt <addr>] [--rtsp <addr>] [--udp <addr>] [--http-flv <addr>] [--out-dir <dir>] [--ll-hls] [--hls-dvr] [--dash] [--record [out.mp4]] [--transcode specs] [--forward url] [--pull key=url] [--slate spec] [--playout spec]]`
  - Example: `xum serve --rtmp 127.0.0.1:1935 --srt 127.0.0.1:9000 --http-flv 127.0.0.1:8080 --ll-hls --dash --out-dir ./live`
- **`studio`** — Launch the zero-dependency interactive local Web Media Studio & REST API.
  - Usage: `xum studio [dir] [--dir D] [--addr 127.0.0.1:8787] [--port 8787] [--max-requests N]`
  - Example: `xum studio ./media --port 8787`

### 5.7 FFmpeg / FFprobe Compatibility & Utility Commands

- **`--ffmpeg`** *(help topic: `ffmpeg`)* — Drop-in FFmpeg CLI compatibility layer with `-filter_complex` DAG & `--explain`.
  - Usage: `xum --ffmpeg <ffmpeg args...> [--explain] [--emit-workflow] [--dry-run] [--strict] [--json]`
  - Example: `xum --ffmpeg -i in.mp4 -vf scale=1280:-2 -c:v libx264 out.mp4`
- **`--ffprobe`** *(alias: `ffprobe`)* — Drop-in FFprobe CLI compatibility layer supporting JSON, CSV, Flat & default.
  - Usage: `xum --ffprobe [options] [-i] <input> [-show_streams] [-show_format] [-select_streams S] [-show_entries E] [-of json|default|csv|flat]`
  - Example: `xum --ffprobe -v quiet -print_format json -show_format -show_streams input.mp4`
- **`version`** *(aliases: `--version`, `-v`)* — Print `xum` version, OS, CPU cores, and hardware/bridge summary.
  - Usage: `xum version [--verbose|-V]`
  - Example: `xum --version --verbose`
- **`help`** *(aliases: `--help`, `-h`)* — Print categorized command overview or detailed help for a specific command.
  - Usage: `xum help [<command>]`
  - Example: `xum help run`

---

## 6. Building from Source & Running Benchmarks

Requires **Xu SDK `v0.18.4`** (pinned in `xu.xun`) and a host C/ObjC compiler (`clang` on macOS, `gcc`/`clang` on Linux, MinGW-w64 `gcc` on Windows).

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
- [Engineering Log & Milestones](MILESTONES.md)
- [Changelog](../CHANGELOG.md)
- [README](../README.md)
