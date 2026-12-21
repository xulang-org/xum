# `xum` — 基于 Xu 的 GPU 优先多核音视频与 AI 引擎

[English](README.md) · [简体中文](README.zh-CN.md)

`xum` 是一个内存安全、零 GC、AOT 编译的跨平台多媒体与 AI 引擎（`v0.3.4`，基于 [Xu](https://xulang.org) `v0.18.4` 构建），为 **macOS**（`arm64` / `x64`）、**Linux**（`x64` / `arm64`）和 **Windows**（`x64`）提供原生二进制与动态加速桥接库。

[CLI 使用指南](docs/CLI.zh-CN.md) · [FFmpeg 性能横测](bench/reports/ffmpeg_comparison.md) · [发布版本](https://github.com/xulang-org/xum/releases) · [贡献指南](CONTRIBUTING.md)

## 核心特性

- **零拷贝容器与探测分析**：纯 Xu 实现 MP4/MOV/fMP4（faststart）、MKV/WebM、MPEG-TS/M2TS、FLV、AVI、Ogg、AIFF、CAF、AVIF 及 CMAF/HLS/DASH；亚 10 ms 完成 `probe`、`inspect`、`bitrate`、`hash`、`remux`、`concat`、`split`、`loop`、`tag`、`fix`、`mux` 与 `tracks`。
- **GPU 优先单通道视频与 VFX**：零拷贝 Metal + VideoToolbox 滤镜融合（`run`、包含 76 项 VFX / 66 个预设的 `fx`、10-bit HDR10 `P010` BT.2020/PQ、3D LUT、CoreText CJK 字幕与名牌横幅、`compose`、`compare`、`layout`、`grid`、`timeline`、`stabilize`、`fps --mode flow`、`reverse`、`timelapse` 及 `package` ABR CMAF/HLS/DASH），并在 macOS、Linux 与 Windows 上提供跨平台 Portable C11/SIMD（`libavcodec` + 硬件加速卸载）后端。
- **直播网关与播控中心（MCR Studio）**：支持实时低延迟 `xum live` 推流/采集/中继/ABR LL-HLS、`xum live ctl` MCR 远程播控、多协议 `push`/`pull`，以及 `xum serve` 网关（`RTMP`/`RTMPS`/`SRT`/`RTSP`/`UDP`/`HTTP-FLV`/`WS-FLV`/`WS-fMP4`/`LL-HLS`/`DASH`、Live Studio 9.0、SCTE-35 SSAI、EPG/XMLTV、Prometheus `/metrics`）。
- **广播级音频 DSP**：纯 Xu 实现 ITU-R BS.1770-4 / EBU R128 `loudness`、`silence`、STFT `enhance`、`master`、`voice` 去齿音、`podcast` 交叉门限、`mix` 自动闪避、WSOLA 保调变速 `speed`/`pitch`、`beats`、`key`、`stems`、`spatial`、`waveform` 与 `spectrogram`。
- **AI 与视觉感知**：集成 Apple ANE（`ocr`、`auto-reframe`、`auto-redact`、`bg-matte`、`audio-events`、`coreml`、`smart-thumb`、`digest`）、跨平台 ONNX Runtime（`onnx`）、Tesseract OCR 及离线 Whisper 语音识别（`transcribe`、`text-edit`）。
- **开箱即用的 FFmpeg / FFprobe 兼容层**：支持 `xum --ffmpeg`（多分支 `-filter_complex` DAG、12 种 BSF、原生采集、`-f tee`、执行计划内省）与 `xum --ffprobe`（JSON/CSV/Flat），并提供 `--explain`、`--dry-run` 和 `--emit-workflow`。
- **智能体原生运行时与 MCP 2.0**：内置 `deliver`、`workflow`、`watch`、`find`、`job`、`verify-edit` 以及三级渐进式 MCP 2.0 服务（`agent`：19 / `core`：36 / `full`：173 个工具，支持 stdio 与 HTTP）。

## 安装

### macOS 与 Linux

```sh
curl -fsSL https://github.com/xulang-org/xum/releases/latest/download/install.sh | sh
```

### Windows（`x64`，PowerShell）

```powershell
irm https://github.com/xulang-org/xum/releases/latest/download/install.ps1 | iex
```

或从 [GitHub Releases](https://github.com/xulang-org/xum/releases) 下载 `xum-v0.3.4-windows-x64.zip`，保持 `xum.exe` 与 `native/` 目录位于同一路径下，并将该目录添加到 `PATH`。

### 平台支持

| 目标平台 | 发布压缩包 | 原生桥接库 |
| --- | --- | --- |
| **macOS `arm64`** | `xum-macos-arm64.tar.gz` | Apple Metal、VideoToolbox、AudioToolbox、ANE、Portable C11/SIMD |
| **macOS `x64`** | `xum-macos-x64.tar.gz` | Apple VideoToolbox、AudioToolbox、Portable C11/SIMD |
| **Linux `x64`** | `xum-linux-x64.tar.gz` | Portable C11/SSE2（`libavcodec` 8/10-bit、NVENC/VAAPI/QSV/AMF/V4L2、`libopus`、`libturbojpeg`、`zlib`、ONNX） |
| **Linux `arm64`** | `xum-linux-arm64.tar.gz` | Portable C11/NEON（`libavcodec` 8/10-bit、V4L2/VAAPI、`libopus`、`libturbojpeg`、`zlib`、ONNX） |
| **Windows `x64`** | `xum-windows-x64.zip` | Portable C11/SSE2（`avcodec` 8/10-bit、NVENC/AMF/QSV/MF、UTF-8 Win32 I/O、`zlib`、ONNX） |

> 零拷贝容器命令（`probe`、`remux`、`concat`、`split`、`loop`、`tag`、`hash`）与纯 Xu 音频 DSP（`loudness`、`silence`、`waveform`、`spectrogram`）无需任何外部依赖即可运行。Linux 与 Windows 上的创意/视频管线在 `PATH` / `LD_LIBRARY_PATH` 存在系统 FFmpeg 共享库（`libavcodec`/`libavutil`）时自动启用。

## 快速开始

```sh
xum --version --verbose               # 查看版本、GPU/Portable 后端与插件状态
xum doctor                            # 检查硬件、原生桥接与编解码就绪状态
xum --help                            # 查看分类命令总览与示例
xum help run                          # 查看指定命令的参数与示例
xum probe input.mp4 --json            # 零拷贝容器 / HDR10 / GOP 探测
xum remux input.mp4 faststart.mp4     # 零拷贝 faststart MP4 / MKV / TS 重封装
xum run 4k_hdr.mp4 -o 1080p.mp4 --resize 1080p --hdr sdr --tonemap bt2390 --vcodec hevc
xum enhance talk.mp4 -o clean.mp4 --preset podcast
xum --ffmpeg -i in.mp4 -vf scale=1280:-2 -c:v libx264 out.mp4
xum serve --rtmp 127.0.0.1:1935 --srt 127.0.0.1:9000 --http-flv 127.0.0.1:8080 --ll-hls
xum live --in lavfi:testsrc2 --size 1280x720 --fps 30 --audio --out rtmp://127.0.0.1:1935/live/main
xum serve --mcp --profile agent       # 启动 MCP 2.0 服务（agent: 19 / core: 36 / full: 173）
```

完整命令目录、`--ffmpeg` / `--ffprobe` 迁移指南及智能体 / MCP 用法请参见 [docs/CLI.zh-CN.md](docs/CLI.zh-CN.md)。

## 性能横测（`xum` vs `FFmpeg 9.0.1`）

以下数据在 **Apple M4（`10` 核，`macOS arm64`，`Xu v0.18.4`，`FFmpeg 9.0.1`）** 上通过确定性等价负载实测获得，统计多次运行 Wall Time 中位数，并通过零错误解码验证与载荷/像素/LUFS/指标一致性校验（`运行效率倍率 = FFmpeg 耗时 / xum 耗时`）：

- **原生实测（`34/34` 通过）**：`30/30`（100%）可比负载效率 ≥ 1.00×，相对 `FFmpeg 9.0.1` 几何平均提速 **3.26×**，较 `v0.3.3` 提速 **1.18×**（`Inspection & Hashing`：**6.93×**，`Broadcast Audio DSP`：**5.23×**，`Quality, Visuals & Agent Runtime`：**4.41×**，`Zero-Copy Containers & Remux`：**2.99×**）。

| 类别 | 负载数 | 相对 `FFmpeg 9.0.1` 运行效率 |
| --- | ---: | ---: |
| Inspection & Hashing（探测与哈希） | 3 | **6.93×** |
| Zero-Copy Containers & Remux（零拷贝容器与重封装） | 9 | **2.99×** |
| GPU / Hardware Video & ABR（GPU / 硬件视频与自适应码流） | 6 | **1.55×** |
| Cross-Platform Portable CPU（跨平台通用 CPU 后端） | 2 | **2.05×** |
| Broadcast Audio DSP（广播级音频 DSP） | 8 | **5.23×** |
| Quality, Visuals & Agent Runtime（画质、可视化与智能体） | 6 | **4.41×** |
| **总计（`34/34 PASS`，`30/30 ≥ 1.00×`）** | **34** | **3.26×** |

完整分项实测明细见 [bench/reports/ffmpeg_comparison.md](bench/reports/ffmpeg_comparison.md)（[JSON](bench/reports/ffmpeg_bench_v0.3.4.json)）。本地复现命令：

```sh
python3 bench/run_ffmpeg_benchmark.py --binary v0.3.4=./xum --with-ffmpeg --reports-dir bench/reports
```

## 从源码构建

需要与 [xu.xun](xu.xun) 匹配的 Xu SDK（`v0.18.4`）、宿主机 C/ObjC 工具链以及 Python 3。

```sh
make build          # 编译原生桥接库与 xum 二进制
make check          # 执行 Xu 静态类型 / 借用 / 安全检查
make test           # 运行单元测试与容器测试套件
make build-linux    # 交叉编译 Linux arm64 ELF 与 .so 桥接库
make build-windows  # 交叉编译 Windows x64 PE32+ 与 .dll 桥接库
make bench-ffmpeg   # 运行版本化 xum vs FFmpeg 性能横测
make verify-all     # 运行全量跨里程碑回归套件
```

## 参考文献与致谢

XuMedia 的音频 DSP、色彩科学、GPU/CPU 视频滤镜、感知画质分析、容器编解码与实时流媒体子系统站在信号处理、计算机图形学、计算机视觉与多媒体工程领域众多开创性研究与开放标准之上。谨向以下论文、技术规范与技术笔记的作者，以及更广泛的学术与标准社区（IEEE、ACM SIGGRAPH、DAFx、ICASSP、ICCV、ITU-R/ITU-T、SMPTE、EBU、ISO/IEC、IETF、W3C 等）致以诚挚感谢；除下文文献外，XuMedia 的命令行兼容体验与工程实践亦受益于 [FFmpeg](https://ffmpeg.org/) 与 [W3C Web Audio](https://www.w3.org/TR/audio-eq-cookbook/) 生态。

### 音频 DSP、响度计量与音乐信息检索

- **广播级响度与真峰值计量**：ITU-R (2015), [*Recommendation ITU-R BS.1770-4: Algorithms to measure audio programme loudness and true-peak audio level*](https://www.itu.int/rec/R-REC-BS.1770)；EBU (2020), [*EBU R128: Loudness normalisation and permitted maximum level of audio signals*](https://tech.ebu.ch/publications/r128) — 对应 `dsp/loudness/mod.xu`。
- **快速傅里叶变换（基-2 Cooley–Tukey FFT）**：James W. Cooley & John W. Tukey (Mathematics of Computation, 1965), [*An Algorithm for the Machine Calculation of Complex Fourier Series*](https://doi.org/10.1090/S0025-5718-1965-0178586-1) — 对应 `dsp/enhance/mod.xu`、`dsp/key/mod.xu`、`dsp/stems/mod.xu` 与 `preview/visual/spectrogram.xu`。
- **STFT 谱减法与维纳降噪**：Steven F. Boll (IEEE TASSP, 1979), [*Suppression of Acoustic Noise in Speech Using Spectral Subtraction*](https://doi.org/10.1109/TASSP.1979.1163209) — 对应 `dsp/enhance/mod.xu`。
- **双二阶音频均衡滤波器（Audio EQ Biquad Cookbook）**：Robert Bristow-Johnson (W3C Audio Working Group Note), [*Cookbook Formulae for Audio EQ Biquad Filter Coefficients*](https://www.w3.org/TR/audio-eq-cookbook/) — 对应 `dsp/enhance/mod.xu`、`dsp/master/mod.xu`、`dsp/voice/mod.xu` 与 `cli/compat/wave9_audio.xu`。
- **谐波/打击乐音源分离（中值滤波 HPSS）**：Derry FitzGerald (DAFx 2010), [*Harmonic/Percussive Separation Using Median Filtering*](https://arrow.tudublin.ie/argcon/67/) — 对应 `dsp/stems/mod.xu`。
- **基于波形相似度的重叠加变速（WSOLA）**：Werner Verhelst & Marc Roelands (IEEE ICASSP 1993), [*An Overlap-Add Technique Based on Waveform Similarity (WSOLA) for High Quality Time-Scale Modification of Speech*](https://doi.org/10.1109/ICASSP.1993.319366) — 对应 `dsp/timestretch/mod.xu` 与 `format/speed/pitch.xu`。
- **GCC-PHAT 音视频时延同步**：Charles H. Knapp & G. Clifford Carter (IEEE TASSP, 1976), [*The Generalized Correlation Method for Estimation of Time Delay*](https://doi.org/10.1109/TASSP.1976.1162830) — 对应 `dsp/sync/mod.xu`。
- **节拍与速度跟踪**：Daniel P. W. Ellis (Journal of New Music Research, 2007), [*Beat Tracking by Dynamic Programming*](https://doi.org/10.1080/09298210701653344) — 对应 `dsp/beats/mod.xu` 中的起始通量与梳状自相关测速实现。
- **调性识别（Krumhansl–Schmuckler 音高轮廓）**：Carol L. Krumhansl (Oxford University Press, 1990), *Cognitive Foundations of Musical Pitch* — 对应 `dsp/key/mod.xu` 中的探音相关调性估算。
- **人工混响与空间音频**：Manfred R. Schroeder (JAES 1962, 10(3): 219–223), [*Natural Sounding Artificial Reverberation*](https://www.aes.org/e-lib/browse.cfm?elib=659)；George F. Kuhn (JASA 1977), [*Model for the interaural time differences in the azimuthal plane*](https://doi.org/10.1121/1.381498) — 对应 `dsp/spatial/mod.xu` 与 `cli/compat/wave9_audio.xu`。
- **基频分析、广播自动混音与环绕下混**：Paul Boersma (IFA Proceedings 17, 1993), *Accurate Short-Term Analysis of the Fundamental Frequency and the Harmonics-to-Noise Ratio of a Sampled Sound* — 对应 `dsp/tts/voice_profile.xu` 与 `dsp/tts/mod.xu` 的归一化自相关 F0 提取；ITU-R BS.775-3 5.1 下混对应 `dsp/audio_enc/mod.xu`，广播自动混音对应 `dsp/podcast/mod.xu`。

### 色彩科学、HDR 与色调映射

- **HDR 传递函数、色域矩阵与 CICP**：ITU-T (2021), [*Recommendation ITU-T H.273: Coding-independent code points for video signal type identification*](https://www.itu.int/rec/T-REC-H.273)；ITU-R (2018), [*Recommendation ITU-R BT.2100: Image parameter values for high dynamic range television*](https://www.itu.int/rec/R-REC-BT.2100)（PQ / SMPTE ST 2084 与 HLG / ARIB STD-B67） — 对应 `core/color/mod.xu` 与 `gpu_filter/codegen/{msl,hlsl,glsl,wgsl,xu_gpu}.xu`。
- **HDR 色调映射（BT.2390、Reinhard、Hable 与 ACES Filmic）**：ITU-R (2022), [*Report ITU-R BT.2390: High dynamic range television for production and international programme exchange*](https://www.itu.int/pub/R-REP-BT.2390)；Erik Reinhard, Michael Stark, Peter Shirley, James Ferwerda (SIGGRAPH 2002), [*Photographic Tone Reproduction for Digital Images*](https://doi.org/10.1145/566570.566575)；John Hable (GDC 2010), [*Uncharted 2: HDR Lighting*](https://www.gdcvault.com/play/1012351/Uncharted-2-HDR)；Krzysztof Narkowicz (2016), [*ACES Filmic Tone Mapping Curve*](https://knarkowicz.wordpress.com/2016/01/06/aces-filmic-tone-mapping-curve/) — 对应 `gpu_filter/codegen/msl.xu` 与 `gpu_filter/codegen/hlsl.xu`。
- **感知 `l-α-β` 色彩空间与统计色彩迁移**：Daniel L. Ruderman, Thomas W. Cronin, Chuan-Chin Chiao (JOSA A, 1998), [*Statistics of cone responses to natural images: implications for visual coding*](https://doi.org/10.1364/JOSAA.15.002036)；Erik Reinhard, Michael Ashikhmin, Bruce Gooch, Peter Shirley (IEEE CG&A, 2001), [*Color Transfer between Images*](https://doi.org/10.1109/38.946629) — 对应 `graph/colormatch/mod.xu` 与 `gpu_filter/lut/mod.xu`。

### 视频滤波、计算机视觉与感知画质

- **保边双边滤波**：Carlo Tomasi & Roberto Manduchi (IEEE ICCV 1998), [*Bilateral Filtering for Gray and Color Images*](https://doi.org/10.1109/ICCV.1998.710815) — 对应 `gpu_filter/codegen/msl.xu` 与 `cli/compat/wave9_video.xu`。
- **风格化滤镜、胞元噪声、有序抖动与光照模型**：Steven Worley (SIGGRAPH 1996), [*A Cellular Texture Basis Function*](https://doi.org/10.1145/237170.237267)；Bryce E. Bayer (IEEE ICC 1973), *An Optimum Method for Two-Level Rendition of Continuous-Tone Pictures*；James F. Blinn (SIGGRAPH 1977), [*Models of Light Reflection for Computer Synthesized Pictures*](https://doi.org/10.1145/563858.563893) — 对应 `gpu_filter/codegen/fx.xu`、`cli/compat/wave7_video.xu` 与 `cli/compat/wave9_video.xu`。
- **稳健运动估计与视频稳像（MSAC / RANSAC）**：Philip H. S. Torr & Andrew Zisserman (CVIU, 2000), [*MLESAC: A New Robust Estimator with Application to Estimating Image Geometry*](https://doi.org/10.1006/cviu.1999.0832) — 对应 `graph/stabilize/mod.xu` 的 12 分块 MSAC 三自由度稳像及 `native/videotoolbox/xum_metal_motion.m` 的双向金字塔块匹配运动估计。
- **结构相似性（SSIM）、对焦清晰度与闪光安全检测**：Zhou Wang, Alan C. Bovik, Hamid R. Sheikh, Eero P. Simoncelli (IEEE TIP, 2004), [*Image Quality Assessment: From Error Visibility to Structural Similarity*](https://doi.org/10.1109/TIP.2003.819861)；José Luis Pech-Pacheco, Gabriel Cristóbal, Jesús Chamorro-Martínez, Joaquín Fernández-Valdivia (IEEE ICPR 2000), [*Diatom autofocusing in brightfield microscopy: a comparative study*](https://doi.org/10.1109/ICPR.2000.903548)；ITU-R (2019), [*Recommendation ITU-R BT.1702: Guidance for the reduction of photosensitive epileptic seizures caused by television*](https://www.itu.int/rec/R-REC-BT.1702) — 对应 `metrics/mod.xu`、`metrics/fingerprint.xu`、`metrics/anomalies.xu`、`native/portable/xum_portable_media.c` 与 `native/videotoolbox/xum_metal_vision.m`。

### 压缩编码、容器格式与流媒体协议

- **中位切分色彩量化与 LZW 压缩**：Paul S. Heckbert (SIGGRAPH 1982), [*Color Image Quantization for Frame Buffer Display*](https://doi.org/10.1145/965145.801294)；Terry A. Welch (IEEE Computer, 1984), [*A Technique for High-Performance Data Compression*](https://doi.org/10.1109/MC.1984.1659158) — 对应 `format/gif/mod.xu` 与 `native/portable/xum_portable_media.c`。
- **图像与媒体容器开放标准**：IETF [*RFC 9649 (WebP / VP8L)*](https://www.rfc-editor.org/rfc/rfc9649)、[*RFC 2083 (PNG)*](https://www.rfc-editor.org/rfc/rfc2083)、[*RFC 8794 (EBML / Matroska)*](https://www.rfc-editor.org/rfc/rfc8794)、ISO/IEC 14496-12 (ISOBMFF/MP4)、ISO/IEC 23000-19 (CMAF)、ISO/IEC 23000-22 (MIAF/AVIF) 与 ISO/IEC 13818-1 (MPEG-2 TS) — 对应 `format/webp/mod.xu`、`format/apng/mod.xu`、`native/portable/xum_portable_img.c`、`format/mp4/`、`format/cmaf/`、`format/avif/`、`format/mkv/`、`format/mpegts/`、`format/bitstream/` 与 `format/ogg/`。
- **自适应与实时流媒体协议**：IETF [*RFC 8216 (HTTP Live Streaming / HLS)*](https://www.rfc-editor.org/rfc/rfc8216)、ISO/IEC 23009-1 (MPEG-DASH)、IETF [*RFC 3550 (RTP)*](https://www.rfc-editor.org/rfc/rfc3550)、[*RFC 2326 (RTSP)*](https://www.rfc-editor.org/rfc/rfc2326)、[*RFC 4566 (SDP)*](https://www.rfc-editor.org/rfc/rfc4566)、[*RFC 6455 (WebSocket)*](https://www.rfc-editor.org/rfc/rfc6455)、Adobe RTMP/AMF0 与 Haivision SRT v1.4/1.5 — 对应 `protocol/hls/`、`protocol/rtmp/`、`protocol/rtsp/`、`protocol/rtp/` 与 `protocol/srt/`。

## 开源协议

[Xu Commercial License 1.0](LICENSE) 商业授权协议（个人学习、非商业与评估用途免费；任何商业、企业、生产环境使用及 AI/ML 训练与数据挖掘均需获取书面商业授权，详见 [xulang.org](https://xulang.org)）。
