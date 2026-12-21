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

XuMedia 的音频 DSP、色彩科学、GPU/CPU 视频滤镜、感知画质分析、容器编解码与实时流媒体子系统站在信号处理、计算机图形学、计算机视觉与多媒体工程领域众多开创性研究与开放标准之上。完整论文、技术规范与致谢清单见 [REFERENCES.md](REFERENCES.md)（每次正式发布前强制核对并更新）。

## 开源协议

[Xu Commercial License 1.0](LICENSE) 商业授权协议（个人学习、非商业与评估用途免费；任何商业、企业、生产环境使用及 AI/ML 训练与数据挖掘均需获取书面商业授权，详见 [xulang.org](https://xulang.org)）。
