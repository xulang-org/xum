# Changelog

All notable changes to `xum` are documented in this file.

## [0.3.4] - 2026-12-13

### Highlights
- **Xu SDK `v0.18.4` Alignment & Single Version Authority**:
  - Updated `xu.xun` to `version: !ver 0.3.4` and `xu: !ver 0.18.4`, unified all runtime/CLI/MCP/container version strings under `core/version/mod.xu` (`cfmt.XUM_VERSION`), and added portable SDK auto-discovery (`tools/find_xu_sdk.py` and `Makefile` `sdk-check`), resolving `XU_SDK` without hardcoded local developer paths.
  - Hardened division-by-zero / zero-denominator guards across DSP, container, bitrate, and metrics modules.
- **MP4 Presentation Timeline (`elst`), O(N) Concat Sync, Strict fMP4 & VFR `ffprobe` Accuracy**:
  - Added 128-bit rational precision (`math/rational`) and unified `elst` edit-list presentation timelines with half-open `[start, end)` keyframe/sample trimming across `timeline.xu`, `native/videotoolbox/xum_apple_media.m`, and `xum trim`.
  - Preserved backwards compatibility of `detect.RemuxReport` while exposing trim boundaries (`actual_start_ms`, `actual_end_ms`) via `detect.RemuxDetailedReport` / `detect.remux_file_detailed`.
  - Added structural H.264 `avcC` parameter-set and SDR/HDR transfer compatibility preflight plus O(N) drift-free `elst` alignment in `concat`, strict separated `frag_every_frame` fMP4 segmentation, and distinction between `r_frame_rate` and `avg_frame_rate` for VFR streams in `--ffprobe`.
- **Fail-Closed Redaction, Atomic Commits, Batch/DAG Checkpoints & Single-Threaded Hash Fix**:
  - Switched `redact` to fail-closed backend capability and geometry validation (supporting `--backend portable` fallback explicitly), enforced atomic temp-file writes before final rename/commit, and eliminated data races in `format/hash/mod.xu`.
  - Added batch collision detection and `XUM_BATCH_V1` state validation (`graph/batch`), content-addressed `.xum-state/gen_<sig>/` incremental checkpoints, and `XUM_WF_CP_V2` DAG workflow checkpoints.
- **Cancelable Live Source Switching, TTS `istft`/F0/`zh-TN`, Unified 173-Tool MCP Registry & Hardened Installers**:
  - Fixed live switch cancellation (`switch_gen`/`pending_gen`/`pending_is_failover`), cleared pending switch state on active-source reselect, and routed watchdog failover/recovery through `failover_channel` (`protocol/live/hub.xu`, `protocol/relay/studio_ops.xu`).
  - Restored exact `istft_f32` tail reconstruction up to `target_len > 0` (`dsp/tts/mod.xu`), switched F0 estimation (`dsp/tts/voice_profile.xu`) to zero-mean normalized autocorrelation with first-peak selection + parabolic refinement, and expanded Mandarin text normalization (`dsp/tts/text_zh.xu`) and token-aware `StreamSentenceChunker`.
  - Unified the `McpToolDef` registry driving `agent` (`19`), `core` (`36`), and `full` (`173`) MCP profiles + 31 `agent/catalog` schemas, and hardened `scripts/install.sh` / `scripts/install.ps1` with strict SHA-256 verification and sibling staging rollback.
- **Verification Hardening & `v0.3.4` Benchmarks (`Apple M4`, `Xu v0.18.4`, `FFmpeg 9.0.1`)**:
  - Enforced semantic output validators and non-zero exit codes in `bench/run_ffmpeg_benchmark.py`, updated `tools/ci_e2e_smoke.py` with Phase 2–4 correctness/parity guards, and added draft asset size checks to `.github/workflows/release.yml`.
  - **Benchmark Result (`34/34` PASS, `30/30` `100%` ≥ `1.00×`)**: **`3.26×`** overall geomean vs `FFmpeg 9.0.1` and **`1.18×`** overall geomean faster than `xum v0.3.3` (`Inspection & Hashing`: **`6.93×`**, `Broadcast Audio DSP`: **`5.23×`**, `Quality, Visuals & Agent Runtime`: **`4.41×`**, `Zero-Copy Containers & Remux`: **`2.99×`**, `Cross-Platform Portable CPU`: **`2.05×`**, `GPU / Hardware Video & ABR`: **`1.55×`**).

## [0.3.3] - 2026-12-08

### Highlights
- **Audio DSP, Visual Analysis & Hashing Optimizations (Built with Xu `v0.18.2`)**:
  - **Overall Benchmark Summary**: `34/34` PASS and `30/30 >= 1.00×` head-to-head vs `FFmpeg 9.0.1` (**3.50×** overall geomean on Apple M4), with category speedups in **Inspection & Hashing (`8.34×`)**, **Broadcast Audio DSP (`6.68×`)**, **Quality, Visuals & Agent Runtime (`4.34×`)**, and **Zero-Copy Containers & Remux (`2.98×`)**.
  - **Zero-Allocation WAV/PCM & Loudness (`format/wav/mod.xu`, `dsp/loudness/mod.xu`)**: Bulk `unsafe` pointer `ffi.read_i16`/`ffi.write_i16`/`ffi.memcpy` and `resize_zero` paths for 16-bit PCM/WAV I/O, direct `&[]f32` stereo/mono `R128Meter` feeds, Catmull-Rom `tp_guard` fast path, hoisted loudnorm headroom reciprocal, and batched 48 kHz/MP3/FLAC PCM copies (`loudness`: `19.23 ms → 6.79 ms`, `2.83×` vs `v0.3.2` / `8.09×` vs FFmpeg; `silence`: `7.33 ms → 3.55 ms`, `2.07×` vs `v0.3.2` / `13.80×` vs FFmpeg).
  - **Shared FFT Plans, Fused Biquad/EQ & Zero-Alloc Limiting (`dsp/enhance/mod.xu`, `dsp/master/mod.xu`, `dsp/timestretch/mod.xu`, `dsp/key/mod.xu`, `dsp/beats/mod.xu`)**: Specialized `FftPlan` radix stages (`len==2`/`4`), SIMD noise-floor estimation, fused biquad pairs and 4-band stereo EQ, sliding-register true-peak limiter (eliminating 960K `[0.25, 0.50, 0.75]` heap allocations), and single-precision `f32` WSOLA/Hann/autocorrelation loops (`master`: `136.09 ms → 88.88 ms`, `1.53×` vs `v0.3.2` / `4.40×` vs FFmpeg; `enhance`: `161.90 ms → 108.44 ms`, `1.49×` vs `v0.3.2` / `3.35×` vs FFmpeg; `speed`: `44.50 ms → 36.84 ms`, `1.21×` vs `v0.3.2` / `2.29×` vs FFmpeg).
  - **M:N Parallel Stems, Spectrogram, Waveform & Concurrent File Hashing (`dsp/stems/mod.xu`, `preview/visual/`, `format/hash/mod.xu`)**: `#sync/pool` parallel STFT/HPSS passes with squared-magnitude bins and 28-compare-swap median filter (`stems_hpss`: `181.15 ms → 27.59 ms`, `6.56×` vs `v0.3.2`), 2-column complex FFT packing and direct pixel writes (`spectrogram`: `20.86 ms → 8.95 ms`, `2.33×` vs `v0.3.2` / `9.25×` vs FFmpeg; `waveform`: `24.64 ms → 9.26 ms`, `2.66×` vs `v0.3.2` / `6.16×` vs FFmpeg), and concurrent whole-file + per-stream SHA-256 (`hash`: `27.32 ms → 16.65 ms`, `1.64×` vs `v0.3.2` / `4.74×` vs FFmpeg).
- **Reusable Portable JPEG Encoder, 4:2:2 Encoding & Live VideoToolbox Baseline**:
  - Added reusable `PortableJpegEncoder` (`xum_port_jpeg_enc_create`/`rgba`/`rgba_422`/`rgb24`/`destroy` in `native/portable/xum_portable_img.c` and `codec/hw/portable.xu`, including `PortableJpegEncoder.encode_rgba_422` for 4:2:2 chroma subsampling) reusing libturbojpeg handles with zero disk I/O, plus unit coverage (`test_reusable_jpeg_encoder`).
  - Added `CODEC_MJPEG` and `CODEC_PCM_S16LE` live codec constants (`protocol/live/mod.xu`), VideoToolbox H.264 Constrained Baseline profile (`codec_id == 3` in `native/videotoolbox/xum_apple_live_enc.m`), and `LiveIngestConfig.continuous` + `run_live_ingest_cancelable` channel-based stop control (`protocol/relay/ingest.xu`).
- **FFmpeg/FFprobe Compatibility & Container Pipeline Hardening (`cli/compat/`, `format/mkv/`, `format/detect/`, `graph/portable_video/`, `native/`)**:
  - Expanded end-to-end compat verification to **85/85 groups** (`bench/run_compat_verify.py`) and **15/15 agent groups**, adding `xum ffmpeg` / `xum ffprobe` subcommand aliases, true streaming binary `stdin`/`stdout` pipe I/O (`rawvideo`, `y4m`, `image2pipe`, `raw_es`, raw PCM), and Matroska (`MKV`/`WebM`) container `Info.Title` + `Tags` read/write support.
  - Hardened container/metadata/ffprobe parity across `mov`/`3gp`, `concat` directives, `stream_loop`, MKV/MP4 SAR + disposition, tag/extract remux, multi-stage DAG metadata, AVI/MPEG-TS/OGG/`tracks`/`split`/`trim`, and `ffprobe`/`ffmetadata`/`hash` intervals/flags.
  - Fixed FFmpeg `-ss`/`-to`/`-t`/`-copyts` seeking semantics, frame-accurate portable pipe & audio trimming, AudioToolbox AAC bitrate clamping, `-filter_complex` DAG Wave 8/9 audio routing, embedded MKV subtitle burn-in, `-pass 2` log validation, `-vsync cfr`, and container metadata/trim/format preservation across `run`, `remux`, `mux`, `concat`, `gif`, `speed`, `reverse`, `frames`, and Phase-2/4 pipelines.
- **Security Hardening (Phases AI–AM) & Xu SDK `v0.18.2` Alignment**:
  - Completed comprehensive Phases AI–AM security and bounds hardening across native C/ObjC bridges & FFI, containers/BSF/subtitles, GPU codegen/DSP/graph pipelines/metrics/preview, live streaming & protocols, and CLI/workflow/agent/MCP handlers.
  - Aligned `xu.xun`, build/CI toolchains, and documentation with **Xu SDK `v0.18.2`**.
- **Packaging & Compatibility Polish**:
  - Updated Matroska muxer `MuxingApp`/`WritingApp` metadata tags (`format/mkv/mux.xu`) to `"xum 0.3.3"` and aligned CLI/milestone documentation with `v0.3.3`.

## [0.3.2] - 2026-12-03

### Highlights
- **Live Broadcast Gateway, MCR Studio & Real-Time Encoders (Waves 11–23)**:
  - Low-latency real-time H.264/HEVC encoders (`native/videotoolbox/xum_apple_live_enc.m` and `native/portable/xum_portable_video.c`) with dynamic bitrate adjustment, keyframe forcing, and zero-B-frame tuning.
  - **`xum live` & `xum live ctl`**: Real-time synthetic (`lavfi:*`), camera/screen capture, looped file playout, multi-protocol stream relay, and single-decode multi-rendition ABR LL-HLS ingest with OSD, SMPTE timecode, scrolling lower-third ticker, PNG watermark, and audio tone/WAV BGM, paired with `xum live ctl` MCR remote control (`stats`, `switch`, `report`, `qc`, `audio-qc`, `gop`, `schedule`, `schedules`, `epg`, `scene-run`, `policy`, `sign`).
  - **Expanded `xum serve` Multi-Protocol Broadcast Gateway**: Unified `LiveHub` pub/sub router with `RTMP`/`RTMPS`, `SRT` (AES-128/256 CTR + ARQ NAK), `RTSP`, `UDP` MPEG-TS, `HTTP(S)-FLV`, `WS-FLV`, `WS-fMP4`, `LL-HLS` (`CAN-BLOCK-RELOAD` partial segments + preload hints + `EVENT` DVR + AES-128 CBC encryption), dynamic/static `MPEG-DASH`, crash-safe segmented `fMP4` recording, Live Studio Dashboard 9.0, 2×2 multiview/storyboard/waveform PNGs, SCTE-35 SSAI ad breaks, dual-language dubbing, live VFX, scene macros, MCR auto-watchdog, automation scheduler, EPG/XMLTV (`/epg.xml`), HMAC-SHA256 signed URLs, and Prometheus `/metrics`.
  - **Multi-Protocol `xum push` & `xum pull`**: Extended `push` and `pull` across `RTMP(S)`, `HTTP(S)-FLV`, `SRT`, `RTSP(S)`, `RTP`/`.sdp`, `UDP`, and `HTTP/HLS` with automatic zero-copy TS/MP4 container adaptation.
- **Wave 9–10 FFmpeg Compatibility, Containers, Bitstream Filters & Native Capture**:
  - **Introspection & CLI Flags**: Added `-demuxers`, `-muxers`, `-protocols`, `-hwaccels`, `-sample_fmts`, `-layouts`, `-colors`, `-devices`, `-buildconf`, `-h filter=<name>`, `-sseof`, `-readrate`, `-benchmark`, `-vstats_file`, `-f tee`, `concat:a|b`, and hardware scale aliases (`scale_vt`/`scale_cuda`/`scale_vaapi`/`scale_qsv`).
  - **21 New A/V Filters & 12 Bitstream Filters (`format/bitstream/bsf.xu`)**: Added `lumakey`, `gradfun`, `deblock`, `fillborders`, `scroll`, `shear`, `prewitt`, `roberts`, `selectivecolor`, `histogram`, `v360`, `haldclut`, `lowshelf`, `highshelf`, `biquad`, `asoftclip`, `acrusher`, `crystalizer`, `stereowiden`, `crossfeed`, `superequalizer`, `firequalizer`, plus BSFs (`h264_metadata`, `hevc_metadata`, `av1_metadata`, `filter_units`, `setts`, `chomp`, `dump_extra`, `remove_extra`, `noise`, `vp9_superframe`, `dca_core`, `truehd_core`).
  - **New Containers, Protocols & Capture**: Pure-Xu `AIFF` (`format/aiff`), Apple `CAF` (`format/caf`), `AVIF` still image (`format/avif`), 192-byte Blu-ray `M2TS` (`format/mpegts`), `MXF` probe (`format/detect/extra.xu`), `RTP`/`SRT` protocols, and native screen/device capture (`avfoundation`, `v4l2`, `x11grab`, `gdigrab`, `dshow`).
- **Performance Accelerations & 100% Agent/MCP Runtime Parity**:
  - **Zero-Copy Streaming Muxers & Hardware Hash/SIMD Kernels**: Buffered streaming `FileWriter` + direct `mmap.write_to_file` across `MP4`/`MKV`/`MPEG-TS`/`FLV`/`AVI`, ARMv8 Crypto `SHA2` + portable `SHA-256` bridge, fused multi-row NEON/SSE2 `8×8` SSIM, single-pass audio fusion + warm contact-sheet cache in `xum watch`, precomputed STFT trig LUT + stereo-packed Wiener `enhance`, zero-copy FFI PCM/AAC encode & decode paths + `f32` WSOLA + `aac_coder=fast`, thread-local portable crop-scale/vignette LUT caches, and 8 headless/portable VFX fallbacks (`animate`, `fps`, `timelapse`, `slate`, `banner`, `captions`, `grid`, `layout`).
  - **31/31 Catalog & MCP `tools/call` Parity + Cross-Platform Stability**: Wired `xum_remux`, `xum_live` (synthetic/capture/file ingest, ABR LL-HLS, relay, MCR `ctl_*`), `xum_serve` (gateway plan & async job launch), and multi-protocol `xum_push`/`xum_pull` (`RTMP(S)`/`HTTP(S)-FLV`/`SRT`/`RTSP(S)`/`RTP`/`UDP`/`HTTP-HLS`), synchronized all 31 `agent/catalog` schemas & `SKILL.md` flags, eliminated headless SDL3 GPU `stderr` noise on macOS sandboxed hosts (`0` bytes on `doctor --json` & `gpu-compute --json`), and aligned `live.now_ms()` to Unix epoch wall-clock milliseconds + portable temp directories across macOS/Linux/Windows.

## [0.3.1] - 2026-12-02

### Highlights
- **Typed Read-Only `const` Lookup Tables**: Hoist codec, hardware symbol, bitstream probe, color, media, key-detection, hash, and CLI introspection lookup tables to top-of-file typed `const` arrays across 13 modules (`codec/hw/`, `codec/audio/`, `core/`, `format/`, `dsp/key/`, `cli/compat/introspect.xu`).
- **Xu SDK Alignment**: Align module manifest, CLI build/runtime, and CI workflows with **Xu v0.16.7**.

## [0.3.0] - 2026-12-01

### Highlights
- **Deep FFmpeg CLI Compatibility Expansion (Waves 1–8)**:
  - Introspection flags (`-version`, `-formats`, `-codecs`, `-filters`, `-pix_fmts`, `-encoders`, `-decoders`, `-bsfs`), `-f ffmetadata` + `-map_metadata`/`-map_chapters`, hash muxers (`hash`/`md5`/`framehash`/`framemd5`), and bitstream filters (`aac_adtstoasc`, `h264_metadata`/`hevc_metadata`, `filter_units`, `remove_extra`, `setts`).
  - **Video Filters & Geometry**: `drawtext` (full text + `textfile` + 5×7 ASCII glyph renderer), per-channel `eq` gamma, `setpts`/`asetpts`, `boxblur`, `unsharp`, `hqdn3d`, `noise`, `rotate` (`ow`/`oh`/`rotw`/`roth`/`fillcolor`), `setsar`/`setdar`/`-aspect` (MP4 `pasp` & SAR-scaled `tkhd`), `thumbnail`, `scale2ref`, `subtitles` (`force_style`/`si`), `palettegen`/`paletteuse` (`max_colors` median-cut GIF palette), `psnr`/`ssim` `stats_file`, extended `xfade`, `blend`/`tblend`, `alphaextract`/`alphamerge`, single-stream RGBA `colorkey`, `geq` expression evaluator, `lenscorrection`, closed-form 8-DOF `perspective`, `tmix`, `lagfun`, `deflicker`, `decimate`/`mpdecimate`, `idet`, `signalstats`, and `zscale`.
  - **Audio DSP & `lavfi` Synthetic Sources**: 2-pass `loudnorm` JSON measurement/normalization, N-input `amix`/`amerge`, `anoisesrc`, `aevalsrc`/`aeval`, `aphaser`, `flanger`, `vibrato`, `chorus`, `compand`, `speechnorm`, `deesser`, `adeclick`, `adeclip`, `channelsplit`, `join`, `asetnsamples`, plus static full-resolution `rgbtestsrc`/`yuvtestsrc`/`testsrc2`/`smptebars`/`smptehdbars`.
  - **Generalized Multi-Branch `-filter_complex` DAG & Container/Muxer Flags**: Independent `channelsplit` output pads, lossless `.wav` intermediate DAG steps, 2-input `blend`/`alphamerge`/`join` merge nodes, HLS `hls_playlist_type` (`VOD`/`EVENT`) & sliding `hls_list_size`, and 17 P1 CLI flags (`-video_size`, `-pixel_format`, `-sn`, `-dn`, `-disposition`, `-start_at_zero`, `-avoid_neg_ts`, etc.).
- **Result-Equivalent Parity & Benchmark Verification**:
  - Portable/GPU vignette, color-matrix, and `ff_eq_mode`/`hue_deg` parity fixes, plus result-equivalent `FFmpeg 9.0.1` benchmark suite (`34/34` PASS, `3.06×` geomean Native & Pure Portable).

## [0.2.1] - 2026-12-01

### Highlights
- **Complete CLI Help Across All 122 Commands & Aliases (`cli/help/mod.xu` & `docs/CLI.md`)**:
  - Added per-command summaries, verified option flags, and runnable examples for every `xum` command and alias in `xum --help`, `xum help <cmd>`, and `xum <cmd> --help`.
  - Added Section 5 (`Complete Command Reference`) to [`docs/CLI.md`](docs/CLI.md) covering all 122 commands and aliases across all 7 categories.
- **Streamlined README & Standalone Engineering Log**:
  - Condensed [`README.md`](README.md) into a concise user-facing overview (~100 lines) covering highlights, installation, platform support, quick start, benchmark summary, and source build.
  - Moved the full `M0–M48` engineering milestone archive, historical verification benchmarks, known limitations, and milestone `Makefile` targets into [`docs/MILESTONES.md`](docs/MILESTONES.md) with portable relative links.

## [0.2.0] - 2026-12-01

### Highlights
- **100% ≥ 1.00× Efficiency Across All Comparable Benchmarks vs `FFmpeg 9.0.1` (`30/30` Native, `24/24` Pure Portable)**:
  - Overall geometric-mean efficiency improves from **2.87× → 3.05×** vs `FFmpeg 9.0.1` (`v0.2.0` vs `v0.1.0` = **1.15×** across 34 workloads), and **3.96×** geomean in pure Portable mode (`XUM_FORCE_PORTABLE=1`, `24/24 ≥ 1.00×`).
  - **`xum gif` (`214.40 ms → 42.20 ms`, `4.21×` vs FFmpeg / `5.08×` vs `v0.1.0`)**: Multi-threaded C11 Median-Cut palette, parallel 32K LUT build, parallel Bayer dithering, and parallel frame-delta LZW compression (`xum_port_gif_save_frames_mt`) plus faster pure-Xu GIF fallback.
  - **`xum scenes` (`126.00 ms → 41.20 ms`, `4369.1 fps`, `2.08×` vs FFmpeg / `3.06×` vs `v0.1.0`)**: Split `apple_vt_available()` to skip 39 ms Metal device cold-start on decode-only paths, and added direct point-sampled portable tiny-luma decode.
  - **`xum quality` (`403.24 ms → 239.03 ms`, `1004.0 fps`, `1.59×` vs FFmpeg / `1.69×` vs `v0.1.0`)**: Fused SSE computation into NEON/SSE2 `xum_port_ssim_8x8_rows` and scaled full-res `y_only` decode threads cleanly (`1.53×` in forced Portable mode too).
  - Eliminated 1-pass redundant full-res RGB24 buffer in `pvdec_yuv_scale_to_rgb24` and added `--fps` skip filter inside `pvdec`.
- **Full 3-OS Command Parity (macOS + Linux + Windows)**:
  - Added cross-platform Portable fallbacks to **`slideshow`**, **`compare`** (`wipe`/`split`/`sbs`), **`colormatch`** (trilinear 3D LUT pass), **`stabilize`** (2-pass `160x90` luma + zoom/pan/roll warp), and **`visualizer`** (`bars`/`ring`/`wave` × 4 themes), eliminating the final macOS-only command restrictions.
  - Added **10-bit HDR (`yuv420p10le` / `p010le`)** portable decode downconversion so 10-bit HEVC/H.264 inputs work out-of-the-box on Linux & Windows.
- **Windows & Linux Runtime Hardening**:
  - Added Windows UTF-8 path support (`_wfopen` via `xum_utf8_to_wide` and `LoadLibraryW` across C11 bridges), guarded `mmap.advise_sequential()` on Windows, added FFmpeg 8/9 (`avcodec-62/63`) and distro library paths (`libturbojpeg`, `libz`), and added AMD AMF (`h264_amf`/`hevc_amf`) + Linux `hevc_v4l2m2m` HW encoder candidates.
- **Cross-Platform Installer, Real E2E CI & Benchmark Workflow**:
  - Added Windows PowerShell one-line installer [`scripts/install.ps1`](scripts/install.ps1).
  - Upgraded CI (`.github/workflows/ci.yml`) to install FFmpeg shared runtime libs across Linux/Windows/macOS and run the **26-check** real media E2E verification suite (`tools/ci_e2e_smoke.py`) on every platform.
  - Added manual cross-platform `.github/workflows/benchmark.yml` workflow (`macos-arm64`, `linux-x64`, `linux-arm64`, `windows-x64`) and Windows/Linux support to `bench/run_ffmpeg_benchmark.py`.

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
