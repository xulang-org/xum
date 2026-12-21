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

XuMedia's audio DSP, color science, GPU/CPU video filtering, perceptual quality analysis, container codecs, and live streaming subsystems stand on the shoulders of seminal research and open standards across signal processing, computer graphics, computer vision, and multimedia engineering. We extend sincere thanks to the authors of the papers, specifications, and technical notes below, as well as the broader research and standards communities (IEEE, ACM SIGGRAPH, DAFx, ICASSP, ICCV, ITU-R/ITU-T, SMPTE, EBU, ISO/IEC, IETF, W3C, and beyond). In addition to the literature below, XuMedia's CLI compatibility and engineering ergonomics also benefited from [FFmpeg](https://ffmpeg.org/) and the [W3C Web Audio](https://www.w3.org/TR/audio-eq-cookbook/) ecosystem.

### Audio DSP, Loudness & Music Information Retrieval

- **Broadcast Loudness & True-Peak Measurement**: ITU-R (2015), [*Recommendation ITU-R BS.1770-4: Algorithms to measure audio programme loudness and true-peak audio level*](https://www.itu.int/rec/R-REC-BS.1770); EBU (2020), [*EBU R128: Loudness normalisation and permitted maximum level of audio signals*](https://tech.ebu.ch/publications/r128) — implemented in `dsp/loudness/mod.xu`.
- **Fast Fourier Transform (Radix-2 Cooley–Tukey)**: James W. Cooley & John W. Tukey (Mathematics of Computation, 1965), [*An Algorithm for the Machine Calculation of Complex Fourier Series*](https://doi.org/10.1090/S0025-5718-1965-0178586-1) — implemented in `dsp/enhance/mod.xu`, `dsp/key/mod.xu`, `dsp/stems/mod.xu`, and `preview/visual/spectrogram.xu`.
- **STFT Spectral Subtraction & Wiener Denoising**: Steven F. Boll (IEEE TASSP, 1979), [*Suppression of Acoustic Noise in Speech Using Spectral Subtraction*](https://doi.org/10.1109/TASSP.1979.1163209) — implemented in `dsp/enhance/mod.xu`.
- **Audio EQ Biquad Filter Cookbook**: Robert Bristow-Johnson (W3C Audio Working Group Note), [*Cookbook Formulae for Audio EQ Biquad Filter Coefficients*](https://www.w3.org/TR/audio-eq-cookbook/) — implemented in `dsp/enhance/mod.xu`, `dsp/master/mod.xu`, `dsp/voice/mod.xu`, and `cli/compat/wave9_audio.xu`.
- **Harmonic/Percussive Source Separation (Median-Filter HPSS)**: Derry FitzGerald (DAFx 2010), [*Harmonic/Percussive Separation Using Median Filtering*](https://arrow.tudublin.ie/argcon/67/) — implemented in `dsp/stems/mod.xu`.
- **Waveform Similarity Overlap-Add (WSOLA) Time-Stretching**: Werner Verhelst & Marc Roelands (IEEE ICASSP 1993), [*An Overlap-Add Technique Based on Waveform Similarity (WSOLA) for High Quality Time-Scale Modification of Speech*](https://doi.org/10.1109/ICASSP.1993.319366) — implemented in `dsp/timestretch/mod.xu` and `format/speed/pitch.xu`.
- **GCC-PHAT Audio/Video Synchronization**: Charles H. Knapp & G. Clifford Carter (IEEE TASSP, 1976), [*The Generalized Correlation Method for Estimation of Time Delay*](https://doi.org/10.1109/TASSP.1976.1162830) — implemented in `dsp/sync/mod.xu`.
- **Beat & Tempo Tracking**: Daniel P. W. Ellis (Journal of New Music Research, 2007), [*Beat Tracking by Dynamic Programming*](https://doi.org/10.1080/09298210701653344) — onset-flux and comb-autocorrelation tempo estimation in `dsp/beats/mod.xu`.
- **Musical Key Estimation (Krumhansl–Schmuckler Profiles)**: Carol L. Krumhansl (Oxford University Press, 1990), *Cognitive Foundations of Musical Pitch* — probe-tone key correlation in `dsp/key/mod.xu`.
- **Artificial Reverberation & Spatial Audio**: Manfred R. Schroeder (JAES 1962, 10(3): 219–223), [*Natural Sounding Artificial Reverberation*](https://www.aes.org/e-lib/browse.cfm?elib=659); George F. Kuhn (JASA 1977), [*Model for the interaural time differences in the azimuthal plane*](https://doi.org/10.1121/1.381498) — implemented in `dsp/spatial/mod.xu` and `cli/compat/wave9_audio.xu`.
- **Pitch Analysis, Broadcast Mixing & Surround Downmix**: Paul Boersma (IFA Proceedings 17, 1993), *Accurate Short-Term Analysis of the Fundamental Frequency and the Harmonics-to-Noise Ratio of a Sampled Sound* — normalized autocorrelation F0 in `dsp/tts/voice_profile.xu` and `dsp/tts/mod.xu`; ITU-R BS.775-3 5.1 downmix in `dsp/audio_enc/mod.xu` and broadcast automixing in `dsp/podcast/mod.xu`.

### Color Science, HDR & Tone Mapping

- **HDR Transfer Functions, Color Spaces & CICP**: ITU-T (2021), [*Recommendation ITU-T H.273: Coding-independent code points for video signal type identification*](https://www.itu.int/rec/T-REC-H.273); ITU-R (2018), [*Recommendation ITU-R BT.2100: Image parameter values for high dynamic range television*](https://www.itu.int/rec/R-REC-BT.2100) (PQ / SMPTE ST 2084 & HLG / ARIB STD-B67) — implemented in `core/color/mod.xu` and `gpu_filter/codegen/{msl,hlsl,glsl,wgsl,xu_gpu}.xu`.
- **HDR Tone Mapping (BT.2390, Reinhard, Hable & ACES Filmic)**: ITU-R (2022), [*Report ITU-R BT.2390: High dynamic range television for production and international programme exchange*](https://www.itu.int/pub/R-REP-BT.2390); Erik Reinhard, Michael Stark, Peter Shirley, James Ferwerda (SIGGRAPH 2002), [*Photographic Tone Reproduction for Digital Images*](https://doi.org/10.1145/566570.566575); John Hable (GDC 2010), [*Uncharted 2: HDR Lighting*](https://www.gdcvault.com/play/1012351/Uncharted-2-HDR); Krzysztof Narkowicz (2016), [*ACES Filmic Tone Mapping Curve*](https://knarkowicz.wordpress.com/2016/01/06/aces-filmic-tone-mapping-curve/) — implemented in `gpu_filter/codegen/msl.xu` and `gpu_filter/codegen/hlsl.xu`.
- **Perceptual `l-α-β` Color Space & Statistical Color Transfer**: Daniel L. Ruderman, Thomas W. Cronin, Chuan-Chin Chiao (JOSA A, 1998), [*Statistics of cone responses to natural images: implications for visual coding*](https://doi.org/10.1364/JOSAA.15.002036); Erik Reinhard, Michael Ashikhmin, Bruce Gooch, Peter Shirley (IEEE CG&A, 2001), [*Color Transfer between Images*](https://doi.org/10.1109/38.946629) — implemented in `graph/colormatch/mod.xu` and `gpu_filter/lut/mod.xu`.

### Video Filtering, Computer Vision & Perceptual Quality

- **Edge-Preserving Bilateral Filtering**: Carlo Tomasi & Roberto Manduchi (IEEE ICCV 1998), [*Bilateral Filtering for Gray and Color Images*](https://doi.org/10.1109/ICCV.1998.710815) — implemented in `gpu_filter/codegen/msl.xu` and `cli/compat/wave9_video.xu`.
- **Stylized Filters, Cellular Noise, Ordered Dithering & Shading**: Steven Worley (SIGGRAPH 1996), [*A Cellular Texture Basis Function*](https://doi.org/10.1145/237170.237267); Bryce E. Bayer (IEEE ICC 1973), *An Optimum Method for Two-Level Rendition of Continuous-Tone Pictures*; James F. Blinn (SIGGRAPH 1977), [*Models of Light Reflection for Computer Synthesized Pictures*](https://doi.org/10.1145/563858.563893) — implemented in `gpu_filter/codegen/fx.xu`, `cli/compat/wave7_video.xu`, and `cli/compat/wave9_video.xu`.
- **Robust Motion Estimation & Video Stabilization (MSAC / RANSAC)**: Philip H. S. Torr & Andrew Zisserman (CVIU, 2000), [*MLESAC: A New Robust Estimator with Application to Estimating Image Geometry*](https://doi.org/10.1006/cviu.1999.0832) — 12-tile MSAC 3-DoF stabilization in `graph/stabilize/mod.xu` and bidirectional pyramid block-matching motion estimation in `native/videotoolbox/xum_metal_motion.m`.
- **Structural Similarity (SSIM), Focus Sharpness & Flash Hazard**: Zhou Wang, Alan C. Bovik, Hamid R. Sheikh, Eero P. Simoncelli (IEEE TIP, 2004), [*Image Quality Assessment: From Error Visibility to Structural Similarity*](https://doi.org/10.1109/TIP.2003.819861); José Luis Pech-Pacheco, Gabriel Cristóbal, Jesús Chamorro-Martínez, Joaquín Fernández-Valdivia (IEEE ICPR 2000), [*Diatom autofocusing in brightfield microscopy: a comparative study*](https://doi.org/10.1109/ICPR.2000.903548); ITU-R (2019), [*Recommendation ITU-R BT.1702: Guidance for the reduction of photosensitive epileptic seizures caused by television*](https://www.itu.int/rec/R-REC-BT.1702) — implemented in `metrics/mod.xu`, `metrics/fingerprint.xu`, `metrics/anomalies.xu`, `native/portable/xum_portable_media.c`, and `native/videotoolbox/xum_metal_vision.m`.

### Compression, Container Formats & Streaming Protocols

- **Median-Cut Color Quantization & LZW Compression**: Paul S. Heckbert (SIGGRAPH 1982), [*Color Image Quantization for Frame Buffer Display*](https://doi.org/10.1145/965145.801294); Terry A. Welch (IEEE Computer, 1984), [*A Technique for High-Performance Data Compression*](https://doi.org/10.1109/MC.1984.1659158) — implemented in `format/gif/mod.xu` and `native/portable/xum_portable_media.c`.
- **Image & Container Open Standards**: IETF [*RFC 9649 (WebP / VP8L)*](https://www.rfc-editor.org/rfc/rfc9649), [*RFC 2083 (PNG)*](https://www.rfc-editor.org/rfc/rfc2083), [*RFC 8794 (EBML / Matroska)*](https://www.rfc-editor.org/rfc/rfc8794), ISO/IEC 14496-12 (ISOBMFF/MP4), ISO/IEC 23000-19 (CMAF), ISO/IEC 23000-22 (MIAF/AVIF), and ISO/IEC 13818-1 (MPEG-2 TS) — implemented across `format/webp/mod.xu`, `format/apng/mod.xu`, `native/portable/xum_portable_img.c`, `format/mp4/`, `format/cmaf/`, `format/avif/`, `format/mkv/`, `format/mpegts/`, `format/bitstream/`, and `format/ogg/`.
- **Adaptive & Real-Time Streaming Protocols**: IETF [*RFC 8216 (HTTP Live Streaming / HLS)*](https://www.rfc-editor.org/rfc/rfc8216), ISO/IEC 23009-1 (MPEG-DASH), IETF [*RFC 3550 (RTP)*](https://www.rfc-editor.org/rfc/rfc3550), [*RFC 2326 (RTSP)*](https://www.rfc-editor.org/rfc/rfc2326), [*RFC 4566 (SDP)*](https://www.rfc-editor.org/rfc/rfc4566), [*RFC 6455 (WebSocket)*](https://www.rfc-editor.org/rfc/rfc6455), Adobe RTMP/AMF0, and Haivision SRT v1.4/1.5 — implemented across `protocol/hls/`, `protocol/rtmp/`, `protocol/rtsp/`, `protocol/rtp/`, and `protocol/srt/`.

## License

[Xu Commercial License 1.0](LICENSE) (free for personal, non-commercial, and evaluation use; commercial, production, and AI/ML training uses require a separate written commercial license — see [xulang.org](https://xulang.org)).
