# `xum` 工程日志与里程碑（M0 – M49）

内部工程里程碑（`M0–M49`）、协同设计的 `xu` 升级记录、历史验收基准测试、已知限制以及各里程碑 `Makefile` 验证目标归档。

[README](../README.zh-CN.md) · [CLI 指南](CLI.zh-CN.md) · [变更日志](../CHANGELOG.md) · [FFmpeg 性能横测](../bench/reports/ffmpeg_comparison.md)

## 已实现并验收的里程碑（M0 – M49 · `v0.3.4` · Xu `v0.18.4` 正确性、呈现时间线、直播切台、TTS 与验证加固）

> 版本策略：`xum` 遵循与 [xu.xun](../xu.xun)（`0.3.4`）和 `xu`（`0.18.4`）对齐的 1.0 前 SemVer 规范，唯一事实来源为 [`core/version/mod.xu`](../core/version/mod.xu)，并重导出为 `cfmt.XUM_VERSION = "0.3.4"`。`M0–M49` 仅作为内部工程里程碑编号使用。

### 协同设计的 `xu-dev` 底层升级
- **U3**：`#os/mmap`（零拷贝内存映射文件与内核态 `write_to_file`）、`#bytes/aligned`（64B / 页对齐缓冲区及 YUV420/NV12 内存布局）、`#ffi` 批量 `memcpy` 辅助函数、`#math/bits`（`reverse_bytes32`、`bit_extract`）。
- **U4**：`#gpu/layout` 10/16-bit 视频格式（`R16_UNORM`、`RG16_UNORM`、`RGBA16_UNORM`、`RGB10A2_UNORM`）+ `#gpu/video` 多平面表面描述符（`NV12`、`P010`、`YUV420P`、`YUV420P10`、`BGRA8`、`RGBA16F`）及外部表面契约（`IOSurface` / `DMA-BUF` / `D3D12`）。
- **U5 – U7（Phase A · 自举 `Gen2 == Gen3`）**：内置零初始化数组分配器（`make_bytes`、`make_f32s`、`make_f64s`）、`c_memcpy` 批量 `#ffi` 辅助函数、`#image.RGBA8`/`RGB24`/`Gray8`（`[]u8`，**像素内存降低 8 倍**）+ 紧凑型 `png.encode_rgba8`/`decode_rgba8` + `zlib.compress_bytes`/`decompress_bytes`、`#ffi/dl` 线程安全 `Library` + `atomic_get_or_alloc_ptr`、`&@repr("C") struct` 零偏移动态 FFI 调用，以及**三系统 `#sync/pool`**（新增 Windows Win32 `CreateThread` + `SRWLOCK` + `CONDITION_VARIABLE` + 原子 `OFF_BUSY` 嵌套并行保护）。
- **U8 – U10（Phase B · 自举 `Gen2 == Gen3`）**：编译器直接生成 **ARM64 NEON（908 B）与 x86-64 SSE2（877 B）SIMD 桩代码**（`-175..-182` 内建原语及标量回退），驱动 **`#simd`**（`U8x16`/`I16x8`/`U16x8`/`I32x4`/`F32x4`/`F64x2` 16B 对齐值类型 + `sad_u8`/`ssd_u8`/`dot_f32`/`sum_sq_f32`/`rgb24_to_rgba32`/`rgba32_to_rgb24`/`u8_to_f32_norm`/`lut_u8` + `yuv420p_to_rgb24`/`nv12_to_rgb24`）、零拷贝 **`#bytes/span`**（`ByteSpan`/`MutByteSpan`/`F32Span`/`PlaneView` 与 `#os/mmap` 及 `#bytes/aligned` 深度集成），以及**原生单精度 `f32` MIR（`BIN_F32_ADD..BIN_F32_GE`）**，直接发射硬件 `fadd`/`fmul s` 与 `addss`/`mulss` 指令。
- **U11（Phase C · 自举 `Gen2 == Gen3`）**：无头 `#gpu` 计算（`HeadlessOptions` / `open_headless` / `is_headless_available` / `Device.is_headless` + `offscreen`/`dummy` 回退）、`#gpu/layout.TextureLayout3D` + **`#gpu.Texture3D`**（`33×33×33` `RGBA16_FLOAT` / `RGBA8_UNORM` 硬件 3D LUT + `sampler_3d` / `write_texture_3d`）、带批量暂存传输的多平面 `R8_UNORM`/`RG8_UNORM`/`R16_UNORM`/`RG16_UNORM` 存储纹理，以及 **`#gpu/video` + `video_import.xu`**（`ExternalSurfaceDesc` / `import_external_video_plane`，支持 `EXT_IOSURFACE` 实时锁定上传 + `EXT_DMABUF` mmap + `EXT_D3D12_RESOURCE` + `ExportedExternalFence`）。
- **原生 M:N 多核调度与网络栈**：`#sync/pool`（`pool.set_max_procs` M:N 操作系统线程调度器支持 `xu` 协程与 `chan`，以及 `pool.ThreadPool.parallel_for_raw`）、`#net/http`（支持 Byte-Range `206` 的 kqueue 多连接服务器与 HTTP/1.1 keep-alive 客户端），以及 `#net` TCP 套接字驱动的纯 Xu RTMP 1.0 直播流与本地 Web 媒体工作台。

### `xum` 引擎能力演进（`v0.1.0`）
- **M0 — 100% 纯 Xu 容器与比特流核心（`xum probe` / `xum remux`）**：
  - `core/rational`、`core/color`（H.273 CICP + HDR10/HLG/PQ）、`format/bitstream`（H.264/HEVC+SPS 一致性裁剪/AV1/VP9/AAC/Opus）、`format/mp4`（MP4/MOV/fMP4 + faststart `co64` + `edts`）、`format/mkv`（EBML/Matroska/WebM + B 帧 DTS 重建）。
- **M1 — GPU 优先零拷贝图编译器与 Metal 着色器融合（`xum plan` / `xum run`）**：
  - 将 `crop + rotate + flip + scale(bilinear/bicubic/lanczos) + blur + cas_sharpen + hdr_eotf(PQ/HLG) + gamut(BT.2020->BT.709) + tonemap(BT.2390/ACES/Hable/Reinhard) + color_grade + 3D LUT + vignette + RGBA overlay + GPU subtitles + SMPTE timecode HUD` 编译融合为 **1 个单通道 Metal 计算管线**，直接将 2×2 NV12/P010 块写入池化的 `IOSurface` 帧。
- **M2 — 原生 M:N GOP 并行、原子级 `--resume`、多核 `xum quality`、`.xun` DSL 与动态插件**：
  - IDR / Open-GOP 安全分块切分（`--jobs N|auto`、`--chunk-gops G`）、原子 `.xum-state` 检查点（`--resume`）、O(1)-FD 无损 MP4/MKV 拼接、10 核 `#sync/pool` PSNR + 8×8 SSIM（`xum quality`）、声明式 `.xun` 管线（`#encoding/xun`）以及动态 `dlopen` 编解码插件发现（`xum plugins`）。
- **M3 — 动态 SVT-AV1 + `dav1d`、3D LUT 与 PNG 水印融合、单解码 ABR CMAF/HLS、`--ffmpeg` 与 MCP 服务**：
  - **AV1**：GPU 预处理驱动动态 `dlopen` SVT-AV1 4.x 编码器（`--vcodec av1 --preset --crf`）、ISO-BMFF `av01`/`av1C` 与 MKV/WebM 复用封装、`xum quality` 集成动态 `dav1d` 解码，以及场景自适应 `--target-psnr` / `--target-ssim` 码率控制。
  - **专业视觉**：纯 Xu PNG/JPEG 水印加载（`--overlay logo.png`）+ 纯 Xu Adobe `.cube` 3D LUT 运行于硬件 `MTLTextureType3D`（`--lut film.cube`），并在 **1 个 GPU 通道**内完成融合。
  - **ABR 流媒体（`xum package`）**：单解码多档位 ABR GPU 扇出分发 + 100% 纯 Xu CMAF（`init.mp4` + `seg_XXXX.m4s`）及 RFC 8216 HLS（`master.m3u8` / `media.m3u8`）。
- **M4 — 广播级音频 DSP（BS.1770-4 / Opus）、CoreText GPU 字幕与视觉检查器**：
  - **音频**：macOS AudioToolbox AAC 解码 + 动态 `dlopen` `libopus` 编解码 + 纯 Xu WAV + 纯 Xu **ITU-R BS.1770-4 / EBU R128**（`xum loudness`）+ 闭环 `--loudnorm <LUFS> --acodec opus`（MP4 `dOps` 与 MKV `A_OPUS`）+ 纯 Xu RMS 静音检测器（`xum silence`）。
  - **字幕**：纯 Xu SRT/WebVTT 解析器 + CoreText 缓存 UTF-8/CJK 字幕 `MTLTexture`，在**同一 Metal 通道**内直接融合烧录（`--burn-sub`）。
  - **视觉检查器**：`xum thumb`（硬件 IDR 关键帧接触表）与 `xum diff`（H.264/HEVC/AV1 三联误差热力图 PNG）。
- **M5 — 纯 Xu MPEG-TS、ProRes 422 / GPU 旋转+模糊+时间码、M:N `xum scenes`、零拷贝 `xum concat`、HTTP/HLS 服务与拉流器、广播级 QC 与 13 工具 MCP**：
  - **纯 Xu MPEG-TS（`format/mpegts`）**：188 字节 ISO/IEC 13818-1 双向复用/解复用器（`MP4/MKV <-> .ts`、CRC-32/MPEG-2 PAT/PMT、PCR、Annex-B + ADTS 帧封包、`xum probe file.ts`）。
  - **GPU 专业剪辑与 ProRes 422**：单通道 GPU `--rotate 90|180|270`（自动交换竖屏宽高）、9 抽头 `--blur`、零 CPU 开销 GPU SMPTE `HH:MM:SS:FF` `--timecode` HUD，以及 Apple Silicon 硬件 ASIC **`--vcodec prores`**（Apple ProRes 422 `apcn`）。
  - **智能剪辑（`xum scenes` 与 `xum concat`）**：M:N 多会话硬件解码场景切换检测器（`1,100+ fps`），支持全彩 RGB24 场景封面导出（`--export-thumbs`）；以及零拷贝多片段 Faststart MP4 拼接（`xum concat c1.mp4 c2.mp4 ... -o out.mp4`）。
  - **纯 Xu HTTP/HLS 流媒体（`xum serve --http` 与 `xum pull`）**：kqueue Byte-Range `206` HLS/CMAF 服务器 + 纯 Xu HTTP/HLS 网络拉流器（自动选择最高 ABR 档位及独立 CMAF 音轨 → Faststart MP4）。
  - **广播级自动 QC（`xum qc`）与 13 工具 MCP**：一键输出 PASS/WARN/FAIL QC 评分卡（faststart、HDR/CICP、BS.1770-4 LUFS/真峰值、静音断播、可选 PSNR/SSIM）、**13 个 MCP 工具**，以及扩展的 `xum --ffmpeg` 命令翻译。
- **M6 — 原生 AudioToolbox AAC-LC、自动闪避混音器、静音跳剪、GPU 竖屏重构图、纯 Xu GIF89a 与 RTMP 1.0 直播**：
  - **AudioToolbox AAC-LC 与侧链自动闪避混音器（`--acodec aac`、`xum mix`）**：硬件/CoreAudio AAC-LC 编码（`esds`/`mp4a`）、纯 Xu 包络跟随侧链闪避、无缝 BGM 循环、升余弦淡入淡出、EBU R128 响度归一化与视频零拷贝直通。
  - **智能静音自动跳剪（`xum trim --remove-silence`）**：毫秒级零拷贝关键帧对齐静音裁剪，以及 `--accurate` 帧精确 VideoToolbox+Metal GPU 跳剪（直接跳过静音 GOP），配合 10ms 等功率余弦音频交叉淡入淡出。
  - **单通道 GPU 竖屏重构图（`--reframe WxH --bg-blur` / `--pad WxH`）**：16:9→9:16 竖屏转换，在 **1 个零拷贝 Metal 计算通道**内完成放大 13 抽头散景虚化背景与投影融合。
  - **100% 纯 Xu 硬件解码 GIF89a（`xum gif`）**：VideoToolbox 硬件 RGB24 解码 + 255 色 Heckbert 中位切分调色板 + 4×4 Bayer 抖动 + 帧间差分透明 + O(1) 清零哈希表 LZW。
  - **100% 纯 Xu RTMP 1.0 + 增强 HEVC 直播引擎（`xum serve --rtmp` 与 `xum push`）**：符合规范的 RTMP 握手、Chunk 分帧、AMF0、FLV H.264 + 增强 HEVC（`hvc1`）+ AAC 实时接入并落盘 Faststart MP4 与 CMAF HLS，同时兼容 `xum push` 与 `ffmpeg -f flv rtmp://...`，并扩展至 **17 个 MCP 工具**。
- **M7 — 双视频零拷贝 GPU 合成器、M:N 批处理引擎、跨平台 Vulkan/WebGPU 代码生成、音频波形与 20 工具 MCP**：
  - **双视频零拷贝 GPU 合成器（`xum compose`）**：并发双路 VideoToolbox 硬件解码（支持混合 H.264 + HEVC！）→ 6 帧在途异步零拷贝 Metal 单通道着色器 → VideoToolbox 编码，支持 `pip`（SDF 圆角、边框与投影）、`hstack`/`vstack` 分屏、`xfade` 叠化以及发光 `wipe` 擦除转场，并辅以纯 Xu 等功率音频交叉淡入淡出。
  - **多文件 M:N 批处理引擎（`xum batch`）**：目录媒体扫描、原生 `xu-dev` M:N 工作池、单文件错误隔离、`--skip-existing` 增量模式（`4 ms`）与结构化 JSON/表格汇总。
  - **跨平台 GPU 着色器后端（`--backend metal|vulkan|webgpu`）**：将同一套 `FusionConfig` IR 编译为 Apple Metal MSL、Vulkan 1.2 / GLSL 450 Compute 以及 WebGPU WGSL Compute 着色器，并配套 `codec/hw/backend.xu` 能力注册表。
  - **广播级音频波形图 PNG（`xum waveform`）与 20 工具 MCP**：100% 纯 Xu 立体声 Peak+RMS 演播室波形图 PNG + BS.1770-4 响度指标、**20 个 MCP 工具**，以及多输入 `--ffmpeg`（`hstack`/`vstack`/`xfade`）兼容翻译。
- **M8 — 纯 Xu WSOLA 变速、零拷贝 MP4 元数据/封面/章节/`tx3g` 字幕、资产提取器、M:N 帧序列与 24 工具 MCP**：
  - **零拷贝变速 + 纯 Xu WSOLA 音频时间拉伸（`xum speed`）**：在**零视频重编码**下重缩放 MP4 视频呈现/解码时间线（`pts`/`dts`/`duration`，完整保留 B 帧 CTS），同时运行 100% 纯 Xu 单通道 WSOLA 保调时间拉伸（`0.25×..4.0×`，Hann 50% 重叠 + 相位相干相关性）并支持 AudioToolbox AAC/Opus/WAV 输出。
  - **零拷贝 MP4 元数据、封面图、章节与 `tx3g` 软字幕（`xum tag` / `xum probe`）**：纯 Xu ISOBMFF `udta`（`chpl` v1 章节 + `meta/hdlr/ilst` UTF-8 标签及 `covr` PNG/JPEG 封面）+ 3GPP Timed-Text（`tx3g` / `mov_text`）软字幕解复用器与零拷贝 Faststart 复用器，并提供由 M:N 硬件场景检测驱动的一键 **`--auto-chapters`**。
  - **零拷贝资产提取器（`xum extract`）**：基于 `#os/mmap` 瞬时提取内嵌 `covr` 封面（字节级一致 `<3 ms`）、`tx3g` → SRT/WebVTT 往返转换（`<3 ms`，支持 UTF-8/CJK），以及 WAV（支持 BS.1770-4 `--loudnorm`）/ M4A（AudioToolbox AAC）/ ADTS AAC / Opus 音频提取。
  - **M:N 硬件帧序列导出器（`xum frames`）与 24 工具 MCP**：VideoToolbox RGB24 流水线解码与 M:N 多核 PNG 编码重叠执行（`--keyframes` 仅导出 IDR 或 `--fps N`）、**24 个 MCP 工具**（`xum_speed`、`xum_tag`、`xum_extract`、`xum_frames`），以及 `--ffmpeg` `atempo`/`setpts`/`mov_text` 兼容翻译。
- **M9（`v1.0.0`）— 广播级音频修复 DSP、GPU Ken Burns 幻灯片与图像序列编码、感知视频指纹/查重、统一 CMAF MPEG-DASH 与 28 工具 MCP**：
  - **纯 Xu 广播级音频修复与母带处理（`xum enhance`）**：原地基-2 Cooley-Tukey FFT/IFFT（`N=1024`，75% 重叠 Hann STFT）、自动噪底跟踪谱减/维纳降噪器、RBJ 参量二阶滤波器 EQ（高通 + 人声临场 + 空气感高频架）、前馈 RMS 压缩器与噪声门、闭环 EBU R128 响度归一化、演播室预设（`podcast`、`broadcast`、`music`、`clean`）以及视频零拷贝直通。
  - **GPU Ken Burns 幻灯片与 M:N 图像序列视频编码器（`xum slideshow` / `xum encode-seq`）**：M:N 10 核并行纯 Xu PNG/JPEG 解码 → Apple Metal 单通道比例适配 + Ken Burns 缩放平移 + smoothstep 交叉叠化写入零拷贝 NV12 `IOSurface` 池 → VideoToolbox 硬件 HEVC/H.264/ProRes + 可选同步 AAC 音频。
  - **感知视频指纹与跨编码查重（`xum fingerprint` / `xum dedup`）**：硬件 VideoToolbox/dav1d Y 平面解码 + 均值中心化 32×32 → 8×8 2D-DCT 64 位 pHash 与滑动窗口时域对齐（可精准匹配跨编码 H.264↔HEVC、降采样 1080p↔480p 及裁剪子片段的精确时间偏移）。
  - **统一 CMAF HLS + ISO/IEC 23009-1 MPEG-DASH（`xum package --dash`）**：零额外开销生成双清单（`master.m3u8` + `manifest.mpd` 共享同一套 CMAF `init.mp4`/`seg_XXXX.m4s` 分片），新增 **`xum doctor`** 就绪度评分卡并扩展至 **28 个 MCP 工具**。
- **M10（`v1.1.0`）— 硬件自动黑边裁剪、M:N 10 核音频频谱图、O(1-GOP) 倒放/Boomerang、WebVTT 预览雪碧图与 32 工具 MCP**：
  - **硬件黑边自动检测与裁剪（`xum cropdetect` 与 `xum run --auto-crop`）**：半分辨率 VideoToolbox IDR 关键帧采样精确检测偶数对齐的 Letterbox/Pillarbox 边界（`X:Y:W:H`），`xum run --auto-crop` 在**单次零拷贝 GPU 通道**内完成检测并裁剪。
  - **M:N 10 核广播级音频频谱图（`xum spectrogram`）**：纯 Xu 10 核并行 `N=1024` STFT + 科学级 Inferno/Viridis/Magma 色带 + `#image/png` 绘制 dB 色标图例。
  - **O(1-GOP) 恒定内存硬件倒放与 Boomerang（`xum reverse` / `--boomerang`）**：逆序遍历 IDR GOP，每次仅解码 1 个 GOP（超长 4K 视频也绝不 OOM！）→ 8 槽非阻塞 Metal NV12 + VideoToolbox 硬件编码 + 纯 Xu 音频倒放。
  - **WebVTT 进度条雪碧图生成器（`xum sprites`）与 32 工具 MCP**：硬件 VideoToolbox RGB24 拼图 `sprites.png` + 开箱即用的 `sprites.vtt` `#xywh=` 定位索引、**32 个 MCP 工具**，以及 `--ffmpeg` `cropdetect`/`reverse`/`showspectrumpic` 兼容支持。
- **M11（`v1.2.0`）— 零拷贝 GPU 色度抠像、2 阶段视频防抖、纯 Xu 保时移调、智能高光集锦与 36 工具 MCP**：
  - **零拷贝单通道 GPU 色度抠像（`xum compose --mode chromakey`）**：广播级 YCbCr 色度距离抠像 + 绿/蓝溢色抑制 + 边缘羽化直接融合进 6 帧在途双 VideoToolbox Metal 着色器（`100%` 零拷贝 IOSurface 执行）。
  - **硬件 2 阶段视频防抖稳定（`xum stabilize`）**：VideoToolbox Y 平面解码 → 由粗到精 2D 块匹配与亚像素抛物线光流 → 高斯轨迹平滑 → 无黑边 Metal GPU 缩放/平移补偿 + 无损零拷贝音频直通。
  - **纯 Xu 时长不变移调（`xum pitch`）**：通过 WSOLA 时间拉伸 + 线性重采样实现 `-12..+12` 半音移调（严格保持原始时长）及视频零拷贝直通。
  - **智能高光集锦（`xum highlights`）与 36 工具 MCP**：支持手动 `--ranges` 或自动 `--auto-top N` 滑动 RMS 高能片段聚合（毫秒级零拷贝或帧精确 GPU）、**36 个 MCP 工具**，以及 `--ffmpeg` `chromakey`/`vidstab`/`asetrate` 兼容。
- **M12（`v1.3.0`）— 单通道 GPU 多区域隐私脱敏、纯 Xu 空间/混响音频、硬件广播测试信号发生器、零拷贝码率分析器与 40 工具 MCP**：
  - **单通道 GPU 多区域隐私脱敏（`--redact` / `--mosaic`）**：最多支持 16 个并发区域（`mosaic:x:y:w:h[:block]`、`blur:x:y:w:h[:rad]`、`solid:x:y:w:h`）直接编译进同一融合 Metal 计算着色器（4 抽头抗锯齿马赛克、宽半径 9×9 高斯模糊、调色后纯色遮挡），**0 额外 GPU 通道**且 **0 ABI 变更**。
  - **纯 Xu 空间音频与演播室混响（`xum spatial`）**：Mid/Side 立体声展宽（`--width`）、保留低频的 120Hz 二阶 Butterworth 中置人声消除（`--karaoke`，**`-38.3 dB`** 衰减）、双耳 ITD+ILD 头影声像定位（`--pan`），以及 Jezar Freeverb/Schroeder 立体声房间混响（每声道 4 个阻尼梳状滤波器 + 2 个全通滤波器，`--reverb`），全程视频零拷贝直通。
  - **硬件广播测试信号发生器（`xum generate`）**：Apple Metal + VideoToolbox 生成 SMPTE HD RP 219 彩条（`bars`）、广播校准网格（`grid`）、`gradient` 与 `checker`，搭配纯 Xu 2-FLOP 谐波标准正弦音（`--tone 1000`）、对数扫频（`--chirp`）或 1-Hz 音画同步闪光+蜂鸣（`--sync`）。
  - **零拷贝码率与 GOP 分析器（`xum bitrate`）与 40 工具 MCP**：亚毫秒级 `#os/mmap` 滑动窗口码率分析（`min/avg/p95/max kbps`、突发性、I 帧字节占比 %、GOP 统计）+ 深色演播室风格 PNG 时间线图表（`--chart`）、**40 个 MCP 工具**，以及 `--ffmpeg` `delogo`/`stereotools`/`-f lavfi` 兼容。
- **M13（`v1.4.0`）— 单通道 GPU 双边降噪 / 胶片颗粒 / 白平衡、纯 Xu 字幕工坊、广播示波器、硬件四宫格与 44 工具 MCP**：
  - **单通道 GPU 双边降噪 + 胶片颗粒 + 白平衡（`--denoise`、`--grain`、`--temp`、`--tint`）**：5×5 保边空间双边降噪器、广播级冷暖色温与绿/品红偏色矩阵，以及基于亮度加权的动态 PCG 胶片颗粒，全部直接融合进**同一个零拷贝 Metal 计算通道**。
  - **纯 Xu 字幕工坊（`xum sub`）**：支持 `SRT <-> WebVTT <-> ASS (v4+) <-> JSON` 无损互转，提供毫秒级 `--shift`、NTSC/PAL 帧率 `--scale`、`--clamp-overlap`、`--merge-gap`、HTML/ASS 标签清理及 CPS 可读性指标。
  - **硬件广播调色示波器（`xum scopes`）**：VideoToolbox 单帧解码 → **1800×600** 三联 PNG 仪表盘（**亮度波形示波器** + **RGB 分量图** + 带 75% 目标框与肤色 I 轴线的 **YCbCr 矢量示波器**），并输出精确的 IRE/削波/饱和度遥测数据。
  - **硬件多视频网格 / 2×2 四分屏（`xum grid`）与 44 工具 MCP**：2–9 路并发硬件 VideoToolbox RGBA 解码/缩放 → ARM64 SIMD 位块传输 → Metal NV12 + VideoToolbox HEVC/H.264/ProRes 编码 + 零拷贝音频直通、**44 个 MCP 工具**，以及 `--ffmpeg` `hqdn3d`/`colortemperature`/`xstack`/`vectorscope` 兼容。
- **M14（`v1.5.0`）— 纯 Xu 专业音频母带、3D LUT `.cube` 工坊生成器、零拷贝智能分段器、容器深度修复与 48 工具 MCP**：
  - **纯 Xu 专业音频母带（`xum master`）**：多段 RBJ 参量均衡器（预设 `streaming`、`broadcast`、`club`、`vocal`、`warm`、`flat` 及自定义 `--eq`）、闭环 ITU-R BS.1770-4 响度归一化，以及 O(N) 5ms 前瞻 **4× Catmull-Rom 三次样条采样间砖墙真峰值限幅器**（`--ceiling -1.0 dBTP`），视频流零拷贝直通。
  - **纯 Xu 3D LUT `.cube` 工坊生成器（`xum lutgen`）**：生成行业标准 `17³ / 33³ / 65³` Adobe `.cube` 3D LUT 文件（`teal-orange`、`kodak2383`、`fuji3513`、`bleach-bypass`、`noir`、`cyberpunk`、`vintage` 及参数化调色控制），可直接用于 DaVinci Resolve / Premiere / `xum run --lut`（`MTLTexture3D`）。
  - **零拷贝智能自动分段器（`xum split`）**：毫秒级 `#os/mmap` IDR 对齐切分为独立 Faststart MP4 片段，支持按固定时长（`--every N`）、硬件 M:N 场景切换（`--by-scenes`）或内嵌 MP4 `chpl` 章节（`--by-chapters`）。
  - **零拷贝容器深度修复（`xum fix`）与 48 工具 MCP**：在零重编码下将 `moov` 前移（`+faststart`）、修复非零/非单调 DTS/PTS 时间线、剔除损坏的 0 字节样本与空轨道，并补全缺失的 BT.709/BT.601 CICP 色彩元数据；同步扩展 **48 个 MCP 工具**与 `--ffmpeg` `alimiter`/`-f segment` 兼容。
- **M15（`v1.6.0`）— 纯 Xu BPM/节拍检测器、零拷贝无缝循环器、GPU 运镜动画+淡入淡出、M:N 媒体库审计与 52 工具 MCP**：
  - **纯 Xu 音频 BPM 与节拍网格检测器（`xum beats`）**：双频带打击乐起振通量包络 + 梳状自相关与抛物线滞后细化（精度 `±0.3 BPM`）+ 锁相节拍与 4/4 小节强拍跟踪（`--export-chapters`）。
  - **零拷贝无缝循环器（`xum loop`）**：毫秒级 `#os/mmap` 音视频循环（`--count N` 或 `--duration S`），在零重编码下重建精确累积单调 DTS/PTS 与 B 帧 CTS，输出标准 Faststart MP4。
  - **硬件 GPU 运镜动画与电影级淡入淡出（`xum animate`）**：Smoothstep 关键帧运镜动画（`zoom-in`、`zoom-out`、`pan-left`、`pan-right`、`pulse`、`kenburns`）+ Metal GPU 黑场淡入淡出 + 匹配的升余弦音频淡入淡出。
  - **M:N 并行媒体库审计器与 HTML 看板（`xum audit`）及 52 工具 MCP**：多核零拷贝目录健康审计（`faststart`、CICP 色彩、VFR、空轨道、音频存在性），生成单文件深色演播室交互式 HTML 报告（`--html`）、**52 个 MCP 工具**，以及 `--ffmpeg` `-stream_loop`/`zoompan`/`fade` 兼容。
- **M16（`v1.7.0`）— 纯 Xu 音频分轨（HPSS + 人声）、广播倒计时片头、35mm 胶片条与色彩 DNA 条形码、GPU 帧率转换与 56 工具 MCP**：
  - **纯 Xu 音频分轨器（`xum stems`）**：`--mode vocals` 采用 Mid/Side STFT 维纳掩膜 + 160 Hz 低音分频实现 3 轨分离（`vocals.wav`、`bass.wav`、`instruments.wav`，代数重构误差 **`-155.6 dB`**）；`--mode hpss` 实现 Fitzgerald (2010) 2D 中值滤波 STFT 谐波/打击乐分离（`harmonic.wav`、`percussive.wav`，重构误差 **`-191.9 dB`**）。
  - **硬件广播倒计时片头（`xum slate`）**：1080p/4K Apple Metal + VideoToolbox SMPTE 倒计时引导片头，包含 3×5 点阵 HUD 字体、360° 雷达扫描表盘、元数据场记板以及 `T-2.0s` 处精确 1 帧 1 kHz SMPTE **2-pop** 闪帧与蜂鸣。
  - **硬件 35mm 胶片条与电影色彩 DNA 条形码（`xum filmstrip`）**：`--mode strip` 生成电影级 35mm 齿孔胶片条 PNG；`--mode barcode` 生成 **1440×360** 电影色彩 DNA 条形码及 Top-5 主色调十六进制色卡。
  - **硬件 GPU 帧率转换（`xum fps`）与 56 工具 MCP**：双槽 16 纹理乒乓 Metal GPU 时间帧混合（`--mode blend` / `--mode nearest`，每个源帧仅上传 1 次，0 管线停顿）+ 100% 零拷贝音频直通、**56 个 MCP 工具**，以及 `--ffmpeg` `minterpolate`/`tile` 兼容。
- **M17（`v1.8.0`）— 纯 Xu 音乐调性/Camelot 分析器、硬件黑帧/静帧/PSE 闪烁检测、音频律动可视化、零拷贝多轨混流与 60 工具 MCP**：
  - **纯 Xu 音乐调性与色度分析器（`xum key`）**：`N=4096` Hann 窗基-2 FFT + 对数频率音高类色度折叠（`62..2400 Hz`，支持 `--tuning`）+ Krumhansl-Schmuckler 24 调性皮尔逊相关分析，输出调性（`A minor`）、**Camelot Wheel**（`8A`）、**Open Key**（`1m`）、关系大小调、置信度、Top-3 候选及 12 维色度分布。
  - **单通道硬件广播异常检测器（`xum anomalies`）**：VideoToolbox 10 帧前瞻 Y 平面扫描（`1,150+ fps`），在**单次遍历**中同时检测**黑帧**、**静帧**与 **ITU-R BT.1702 光敏癫痫（PSE）闪烁风险**（`>=3 Hz`）。
  - **硬件音频律动音乐/播客视频可视化（`xum visualizer`）**：纯 Xu 48 频段对数 STFT（带起振/释放包络、峰值保持帽、节拍驱动径向光晕）与 3 种演播室风格（`bars`、`ring`、`wave` × 4 主题），经由 Metal GPU 16 环形缓冲 + VideoToolbox HEVC/H.264/ProRes + AudioToolbox AAC 渲染输出。
  - **零拷贝多轨媒体混流器（`xum mux`）与 60 工具 MCP**：单通道 `#os/mmap` Faststart MP4 封装，整合外挂视频 + 外挂音频（MP4/M4A 零拷贝或 WAV 采样精确转 AAC）+ SRT/WebVTT `tx3g` 软字幕，支持 `--audio-delay <ms>` 与 `--shortest`、**60 个 MCP 工具**，以及 `--ffmpeg` `blackdetect`/`freezedetect`/`showspectrum` + 多输入 `-c copy` 兼容。
- **M18（`v1.9.0`）— 纯 Xu GCC-PHAT 自动同步、硬件前后对比、自动章节生成、零拷贝 Atom/GOP 解析器与 64 工具 MCP**：
  - **纯 Xu GCC-PHAT 多机位 / 外录音频自动同步（`xum sync`）**：8 kHz FFT 相位白化互相关（GCC-PHAT）结合 3 点抛物线亚采样插值细化（`0.00 ms` 偏移精度，`200σ` PSR 锁定），并支持一键完成 WAV/AAC priming 补偿的零拷贝 MP4 对齐（`-o synced.mp4`，残差 `-0.0 ms`！）。
  - **硬件动态前后对比器（`xum compare`）**：并发双路 VideoToolbox 解码 → 发光往复帘幕 `wipe`、固定分屏 `split` 或并排 `sbs` 画布（带 `A/B` HUD 徽章）→ Metal GPU 16 环形缓冲 + VideoToolbox HEVC/H.264/ProRes + 零拷贝音频（`219–238 fps`）。
  - **智能自动章节生成器（`xum chapterize`）**：从 M:N 硬件场景切换、播客静音间隙或固定间隔自动发现章节，支持导出 YouTube 时间戳（`0:00 Intro`）并零拷贝注入 ISOBMFF `chpl` 章节。
  - **零拷贝深度 Atom 树与 GOP 解析器（`xum inspect`）与 64 工具 MCP**：80 微秒（核心耗时 `0.08 ms`）`#os/mmap` 递归 ISOBMFF Box 树解析器（含 UTF-8 QuickTime `©` FourCC 清洗）、faststart/封装开销校验、逐 GOP `I/P/B` 帧序分析，以及 **64 个 MCP 工具**。
- **M19（`v2.0.0` 旗舰版）— 声明式 GPU 多片段时间线 NLE、广播级人声去齿音、纯 Xu Web 媒体工作台、全栈自检与 68 工具 MCP**：
  - **声明式 GPU 非线性时间线 NLE（`xum timeline`）**：支持 JSON EDL 或命令行 `clip.mp4:start-end` 简写，单条命令即可完成多源片段裁剪拼接，支持 Apple Metal 16 环形缓冲 GPU `xfade` 叠化 / `fade` 浸黑转场、等功率升余弦音频交叉淡入淡出、循环自动闪避 `--bgm` 与 BS.1770-4 `--loudnorm`（`146+ fps`）。
  - **广播级人声处理器与分频动态去齿音器（`xum voice`）**：5 级纯 Xu 语音母带链（85 Hz Butterworth 防喷麦高通、人声塑形 EQ 预设 `podcast|narration|broadcast|bright`、6.5 kHz RBJ 带通侧链动态去齿音实现 `10.8 dB` 齿音衰减、3:1 软拐点压缩器、`-16.00 LUFS` BS.1770-4 响度归一化 + `-1.0 dBTP` 限幅天花板），视频 100% 零拷贝直通。
  - **纯 Xu 交互式本地 Web 媒体工作台（`xum studio`）**：零外部依赖 `#net` TCP HTTP/1.1 深色工作台 Web 应用与 REST API（`/`、`/api/health`、`/api/files`、`/api/probe`、`/api/inspect`、`/api/key`），内置严格路径穿越沙箱防护（遇到 `..` 返回 `400 Bad Request`）。
  - **全栈进程内引擎自检（`xum selftest`）与 68 工具 MCP**：在 `156 ms` 内完成 Metal GPU、VideoToolbox、AudioToolbox、动态 AV1/Opus 插件、M:N 核心、BS.1770-4、GCC-PHAT 同步、Key/Camelot、去齿音、3D LUT `.cube` 与 SRT↔ASS 全链路自检。
- **M20（`v2.1.0`）— 零拷贝多语言轨道打包器、动态下三分之一铭牌横幅、广播音频技术 QC、Studio v2.1 SVG 图表与 72 工具 MCP**：
  - **零拷贝多语言轨道打包器（`xum tracks`）**：单通道 `#os/mmap` Faststart MP4 打包器，支持将 1 路视频 + N 路 ISO-639-2 语言音轨（`eng`/`zho`/`jpn`，MP4/M4A 零拷贝或 WAV 自动 AAC 编码）+ N 路 `tx3g` 软字幕轨合流（`--add-audio`、`--add-sub`、`--set-lang`、`--keep`、`--list`）。
  - **硬件动态下三分之一铭牌横幅（`xum banner`）**：VideoToolbox 解码 + 三次缓动毛玻璃动态铭牌（`--pos bl|br|tl|tr|bottom`、`--theme cyber|news|gold|minimal`）+ Metal 16 环形缓冲 VideoToolbox HEVC/H.264/ProRes 编码 + 100% 零拷贝音频（`150+ fps`）。
  - **纯 Xu 广播音频技术 QC（`xum audio-qc`）**：8ms 内完成 6 维度母带级质检，测量 BS.1770-4 LUFS/真峰值、波峰因数/DR、直流偏置、数字削波连续样本、立体声相位相关性与 FFT 95% 有效带宽滚降。
  - **Web 媒体工作台 v2.1（`xum studio`）与 72 工具 MCP**：7 页签交互式深色仪表盘，内置实时 SVG 码率时间线与 12 维音乐色度图，提供 8 个 REST API（`/api/bitrate`、`/api/audio-qc`、`/api/beats`、`/api/anomalies` 等）。
- **M21（`v2.2.0`）— 多人播客自动混音器、演播室多机位布局引擎、零拷贝 SHA-256 流哈希器与 76 工具 MCP**：
  - **纯 Xu 多人播客自动混音与交叉门限（`xum podcast`）**：支持 1..4 位发言人输入，集成 85 Hz 防喷麦高通、自动 RMS 电平平衡、**Dugan 风格自动交叉门限**（最高降低 `-18 dB` 串音泄漏）、微调立体声摆位、循环闪避 BGM 与精确 `-16.00 LUFS` 母带输出。
  - **硬件演播室多机位布局合成器（`xum layout`）**：并发 VideoToolbox 解码器 → SDF 圆角强调边框演播室卡片（`dual-card` 播客布局、`streamer` 屏幕+主播画中画、`triptych` 三机位分屏）→ Metal GPU 16 环形缓冲 + VideoToolbox HEVC/H.264/ProRes + 100% 零拷贝音频（`167–181 fps`）。
  - **零拷贝 FIPS 180-4 SHA-256 媒体流哈希器（`xum hash`）与 76 工具 MCP**：O(1) 内存 `#os/mmap` 密码学 SHA-256，同时计算完整文件与容器无关基本流哈希（`media_sha256` 在 `remux`/`fix`/`tag` 后保持比特级一致，比 FFmpeg `framemd5` **快 41.33 倍**！）、**76 个 MCP 工具**及 `make verify-all` 主回归套件。
- **M22（`v2.3.0`）— 双语字幕合并与自动换行、硬件电影级延时摄影与运动拖尾、节拍卡点自动剪辑与 80 工具 MCP**：
  - **纯 Xu 双语字幕合并与智能换行器（`xum sub-merge`）**：按时间重叠时长对齐主副 SRT/WebVTT/ASS 字幕轨，应用 UTF-8/CJK 感知与英文单词边界换行（`--max-chars`），输出双样式 ASS v4+（`Primary`/`Secondary`）或双语堆叠 SRT/VTT，并计算 CPS 可读性指标。
  - **硬件电影级延时摄影与运动拖尾引擎（`xum timelapse`）**：VideoToolbox + Metal 16 环形缓冲延时编码器，支持 `--speed N`、`--target-sec S`、多帧长曝光 `--trails 1..8` 运动模糊、极速纯 IDR **`--keyframe-fast`**（0 帧 P/B 解码！）与可选 `--audio` 配乐混流。
  - **节拍同步音乐视频自动剪辑器（`xum beatcut`）与 80 工具 MCP**：单条命令串联纯 Xu BPM/节拍检测（`beats`）→ 节拍锁定多片段 GPU 时间线合成（`timeline`、`--every-beats N`、`cut`/`xfade`/`fade`）→ 零拷贝配乐混流（`mux`）（`155+ fps`），同步扩展 **80 个 MCP 工具**与 7/7 `make verify-all` 跨里程碑回归。
- **M23（`v2.4.0`）— 硬件自动色彩匹配与 3D LUT 工坊、逐词动态卡拉 OK 字幕、实时 HTTP/HLS/CMAF 流健康审计与 84 工具 MCP**：
  - **硬件多机位自动色彩匹配与 33³ 3D LUT 引擎（`xum colormatch`）**：从参考视频或 PNG/JPEG 静帧采样 IDR 关键帧，计算 Ruderman lαβ Reinhard 统计色彩迁移，导出工业标准 33³ Adobe `.cube` 3D LUT（`--export-lut`），并在 **1 个 100% 零拷贝 Metal `MTLTextureType3D` 计算通道**内完成全片调色（实测 Lab 色差距离降低 **`-80.9%`**！）。
  - **硬件逐词动态卡拉 OK / 爆款字幕烧录器（`xum captions`）**：从 SRT/WebVTT 按比例插值生成逐词语音时间戳，以 **`248+ fps`** 渲染锐利 5×7 点阵字体 + 深色 SDF 圆角底衬 + 发光高亮词胶囊 + 弹跳入场动效（`viral`/`cyber`/`cinema`/`minimal`），并 100% 零拷贝直通音频。
  - **纯 Xu 实时 HTTP/HLS/CMAF 流健康度与 RFC 8216 审计器（`xum stream-check`）与 84 工具 MCP**：在 `4.5 ms` 内审计线上 HTTP 或本地 `.m3u8` 主/媒体播放列表，校验 `TARGETDURATION` 合规性、CMAF（`ftyp`/`moov`/`moof`/`mdat`）与 MPEG-TS（`0x47`）二进制完整性、TTFB 延迟（`0.14 ms`）与聚合吞吐（`182.8 Mbps`），并扩展 **84 个 MCP 工具**与 **8/8** `make verify-all` 回归。
- **M24（`v2.5.0`）— 18 项零拷贝单通道 GPU VFX 着色器、12 个电影预设、3 种零拷贝双 GPU 转场与 88 工具 MCP**：
  - **零拷贝单通道创意 GPU VFX 引擎（`xum fx` 与 `xum run --fx`）**：将 **18 项可叠加 VFX**（`kaleidoscope`、`fisheye`、`mirror`、`shake`、`glitch`、`pixelate`、`chromatic`、`bloom`、`radial-blur`、`tilt-shift`、`neon`、`vhs`、`duotone`、`thermal`、`posterize`、`invert`、`sepia`、`letterbox`）与 **12 个电影级预设**（`cyberpunk`、`vhs90s`、`dreamy`、`action`、`noir-neon`、`miniature`、`thermal-cam`、`surreal`、`cinema239`、`retro8bit`、`comic`、`vintage-film`）连同时间窗 smoothstep 缓动（`--start/--end/--fade`）直接编译进 **1 个 100% 零拷贝 Metal 计算通道**（1080p 达 `88–142 fps`，4K 达 `46.9–47.6 fps`，0 CPU 拷贝！）。
  - **3 种全新零拷贝双视频 GPU 电影转场（`xum compose --mode iris|zoom|glitch-cut`）与 88 工具 MCP**：发光圆形虹膜 `iris` 擦除（`165.1 fps`）、甩镜冲击模糊 `zoom`（`228.1 fps`）与赛博朋克故障切 `glitch-cut`（`230.6 fps`），全部在双 VideoToolbox IOSurface 上 100% 零拷贝运行并配等功率音频交叉淡入淡出，同步扩展 **88 个 MCP 工具**与 **9/9** `make verify-all` 回归。
- **M25（`v2.6.0`）— 定向瓶颈突破、持久化 `MTLBinaryArchive` 缓存、音频律动零拷贝 GPU VFX（24 项特效 / 16 个预设）、GLSL/WGSL 全量对齐与 92 工具 MCP**：
  - **`xum colormatch` 提速 2.00 倍**：用内存直传 RGBA32F `[]f32` 3D LUT 上传取代 `.cube` ASCII 磁盘序列化与重解析（`982.0 ms / 71 fps` → **`492.3 ms / 164.3 GPU fps`**，同时精确保持 **`-80.9%`** Lab 收敛度）。
  - **`cyberpunk` 提速 1.90 倍与持久化 `MTLBinaryArchive` 缓存**：将 `neon` Sobel 切换为直接读取 `srcY` 亮度（纹理采样减半）、合并 `chromatic`+`glitch` 色散去重，并引入进程内 + 磁盘持久化 `MTLBinaryArchive` 管线缓存（`88.3 fps` → 冷启动 **`127.9 fps`** → 热缓存 **`168.2 fps`**，每次运行节省 **168 ms**！）。
  - **6 项全新电影级与音频律动零拷贝 GPU VFX（24 项 VFX / 16 个预设）**：新增 16 抽头黄金角斐波那契圆盘 `dream-glow`（消除 8 角星芒振铃的黑柔光效果）、`light-leak`、`film-scratch`、`prism`、`halftone`，以及硬件**音频律动 `beat-pulse`**（`--audio-reactive`，直接将逐帧 180 Hz 底鼓能量与 RMS 曲线注入 GPU Uniform，1080p 零拷贝跑出 **`129.7 fps`**！），并达成 **24/24 Vulkan GLSL 与 WebGPU WGSL 全量对齐（0 桩实现）** 与 **92 个 MCP 工具**。
- **M26（`v2.7.0`）— 100% 零拷贝 CoreText CJK 字幕与名牌横幅、真 3 通道 FP16 可分离高斯泛光（`bloom-hq`）、LRU 缓存治理与 96 工具 MCP**：
  - **100% 零拷贝 CoreText UTF-8/CJK 卡拉 OK 字幕（`xum captions`）**：彻底消除 CPU RGBA 帧回传与 ASCII 5×7 点阵限制；通过 CoreText 渲染锐利抗锯齿中日韩与英文矢量排版，支持中文自动 2 字词组切分，并直接绑定为 Metal `MTLTexture` 参与单通道 IOSurface 着色器合成（**`100%` 零拷贝**，1080p **`99.1 fps`**，4K **`47.4 fps`**）。
  - **100% 零拷贝 CoreText UTF-8/CJK 广播级横幅（`xum banner`）**：通过 CoreText 一次性预栅格化毛玻璃 CJK/UTF-8 下三分之一演讲者铭牌，并在 Metal GPU Uniform 中直接驱动三次缓动滑入/滑出动画，**0 逐帧重光栅化**（1080p **`171.4 fps`**，4K **`54.3 fps`**，`100%` 零拷贝）。
  - **真 3 通道半分辨率 `RGBA16F` 可分离 13×13 高斯电影泛光（`bloom-hq` / `hollywood`）**：在单个 `MTLCommandBuffer` 内新增 4 槽乒乓半分辨率 `RGBA16F` Metal 计算通道（`bloom_h` → `bloom_v` → `fused_main`，0 CPU 同步）作为**第 25 项 GPU VFX / 第 17 个预设**，1080p 跑出 **`173.6 fps`**（比单通道 `promist` `172.5 fps` 更快！），4K 达 **`50.0 fps`**；同时为 `/tmp/xum_mtl_cache_*.bin` 加入 **32 文件自动 LRU 淘汰**、达成 **25/25 GLSL/WGSL 全对齐（0 桩）**、**96 个 MCP 工具**与 **11/11** `make verify-all` 回归。
- **M27（`v2.8.0`）— 并行 CoreText 预烘焙（字幕提速 `+59%`）、100% 零拷贝双 GPU `compare`、30 项 GPU VFX / 21 个预设 / 7 种 GPU 转场、多 Worker 音频律动与 100 工具 MCP**：
  - **并行 CoreText 字幕预烘焙与 `CTFontRef` 缓存**：通过进程级线程安全 `CTFontRef` 缓存与 GCD `dispatch_apply` 多核并行纹理预烘焙，消除 `xum captions` 约 350 ms 的串行 CoreText 阻塞，将 1080p CJK 卡拉 OK 字幕从 `99.1 fps (949 ms)` 提升至 **`157.8 fps (606.4 ms)`**（**`+59.2%`**），4K 从 `47.4 fps` 提升至 **`50.4 fps`**（`100%` 零拷贝）。
  - **100% 零拷贝双 GPU `xum compare`**：将 `wipe`、`split` 与 `sbs` 从 CPU RGBA 迁移至 6 帧在途双 VideoToolbox Metal 管线（Mode 9 与 10，支持发光拖拽手柄与 SDF A/B 徽章），4K 下跑出 **`44.3–49.7 fps`**（`100%` 零拷贝，音频零拷贝 AAC）。
  - **5 项全新零拷贝 GPU VFX（30 项 VFX / 21 个预设）与 2 种新双 GPU 转场（共 `7` 种）**：新增 Kuwahara 四象限油画风格 `oil-paint`（`oil-cinema 136.7 fps`）、11 抽头 Panavision 变形宽银幕眩光 `anamorphic`（`scifi-flare 140.2 fps`）、同心水波 `ripple`（`liquid-dream 138.4 fps`）、径向漩涡 `swirl` + 动态轨道色散 `rgb-split`（`vortex-pulse 129.1 fps`），以及零拷贝双 GPU **`spin`**（`174.2 fps`）和等离子火焰擦除 **`burn`**（`175.7 fps`）转场；解锁多 Worker 分块 `--audio-reactive --jobs N`，保持 **30/30 GLSL/WGSL 全对齐（0 桩）**，达成 **100 个 MCP 工具**与 **12/12** `make verify-all` 回归。
- **M28（`v2.9.0`）— 双管线 `MTLBinaryArchive` 缓存（`-520 ms`）、通用全分辨率 2 通道 `RGBA16F` 乒乓链式滤镜、36 项 GPU VFX / 26 个预设、100% 零拷贝双 GPU `layout`、智能 `--jobs auto` 与 104 工具 MCP**：
  - **双管线 `MTLBinaryArchive` 缓存（`compare`/`compose` 提速 `1.92×`）**：将 `xum_dual_pipe_open` 接入 `xum_compile_cached_pso`，使 1080p 90 帧 `xum compare` 从冷启动 `83.1 fps (1087.2 ms)` 飙升至热缓存 **`159.9 fps (567.3 ms)`**（**单次节省 `-519.9 ms`！**）。
  - **通用 2 通道全分辨率 `RGBA16F` 乒乓空间串联**：当叠加 2 个及以上邻域卷积特效时，在单个 `MTLCommandBuffer` 内自动激活 `xum_stage1_kernel → stageTex (RGBA16F) → xum_fused_kernel`（0 CPU 同步），`arcane-cel`（Kuwahara `oil-paint` → `cel-shade` 墨线描边）在 1080p 热缓存下跑出 **`174.0 fps`**（4K 达 **`48.8 fps`**，`100%` 零拷贝！），同时保留 `cyberpunk` 的单通道极速模式。
  - **6 项全新零拷贝 GPU VFX（36 项 VFX / 26 个预设）与 100% 零拷贝双 GPU `xum layout`**：新增 `cel-shade`、9 抽头方向性 `motion-blur`、`crt-curve`、宏块故障 `tilt-glitch`、程序化 `matrix-rain` 与体积聚光灯 `spotlight` 及 5 个预设（`arcane-cel`、`arcade-crt`、`matrix-code`、`datamosh`、`stage-spot`，1080p 冷启动 `135.8–141.4 fps`）；将 `xum layout`（`dual-card` Mode 13 与 `streamer` Mode 14）迁至 100% 零拷贝 Metal（1080p **`158.1 fps`**，4K **`45.0 fps`**）；优化 `--jobs auto` 启发式策略，避免基础款 M4 单媒体引擎在 4K→4K 场景出现负扩展；验证 **36/36 GLSL/WGSL 对齐（0 桩）**、**104 个 MCP 工具**与 **13/13** `make verify-all` 回归。
- **M29（`v3.0.0` 旗舰版）— 双 GPU `compare`/`layout` CoreText CJK 标签、100% 零拷贝 Metal GPU 程序化 `visualizer` 与 `RGBA16F` 拖尾 `timelapse`、40 项 GPU VFX / 30 个预设与 108 工具 MCP**：
  - **100% 零拷贝双 GPU（`compare` 与 `layout`）自定义 CoreText UTF-8/CJK 标签**：将 3 个预乘 RGBA8 CoreText 徽章纹理槽（`labelATex`、`labelBTex`、`titleTex`，Metal 纹理索引 6..8）连同磨砂圆角胶囊和彩色强调边框绑定至 `xum_dual_kernel`，在 `compare --label-a/--label-b` 1080p 热缓存下跑出 **`153.6 fps`**（4K SBS **`47.6 fps`**），`layout --title` 4K 跑出 **`50.8 fps`**，100% 零拷贝。
  - **100% 零拷贝 Metal GPU 程序化 `xum visualizer`（原生 1080p/4K + CoreText CJK HUD）**：用 `MTLBinaryArchive` 缓存的程序化 Metal 计算着色器（`bars` / `ring` / `wave` × 4 主题，每帧仅上传 768 B Uniform，0 CPU 像素操作，原生 CoreText CJK 标题/艺术家 HUD）替换旧版 640×360 CPU 像素循环，1080p 达到 **`159.6–162.4 fps`**，原生 4K 达到 **`53.6 fps`**（`100%` 零拷贝）。
  - **100% 零拷贝 Metal GPU `xum timelapse`（`RGBA16F` 拖尾 + 零拷贝 IDR `--keyframe-fast`）**：通过 `xum_pipe_set_timelapse` 与 Metal `RGBA16F` `read_write` 时域累加器彻底移除 CPU RGBA 解码与纯 Xu 字节累加循环（1080p `6× + 3f trails + AAC` 仅 **`337.0 ms`**，1080p IDR `--keyframe-fast` 仅 **`228.4 ms`**，**4K `3× + 3f GPU trails` 仅 `754.2–803.9 ms`**，`100%` 零拷贝！）。
  - **40 项零拷贝 GPU VFX / 30 个电影预设（40/40 GLSL+WGSL 对齐，0 桩）与 108 工具 MCP**：新增 `kaleido-tunnel`（`hypno-tunnel 161.9 fps`）、`thermal-edge`（`predator-hud 168.1 fps`）、`watercolor`（`watercolor-art` 自动 2 通道 `RGBA16F` 乒乓 **`165.4 fps`**）与 `cinema-lut`（`blockbuster 173.3 fps`），扩展 MCP 至 **108 个工具**，并通过 **14/14** `make verify-all` 套件（**84/84 项检查**，**0 警告**）。
- **M30（`v3.1.0`）— 模块化 100% 零拷贝 9 机位 Metal 网格与 3 机位三联画、真任意 N 通道 `RGBA16F` 乒乓（最多 4 通道）、46 项 GPU VFX / 36 个预设、主题同步 HUD + 指数/星轨延时摄影与 112 工具 MCP**：
  - **模块化 100% 零拷贝 N 机位 Metal GPU 网格与 3 机位三联画（`native/videotoolbox/xum_metal_grid.m`，818 LOC）**：开启原生桥接库模块化拆分，将多机位合成（通过 `array<texture2d<float>, 9>` 并发接入 2–9 路 VideoToolbox NV12 `IOSurface` 流）独立成单文件，替换 `xum grid`（Mode 0）与 `xum layout --template triptych`（Mode 1 + SDF 发光边框 + CoreText CJK 标题）中的 CPU RGBA 循环。4 机位 1080p 网格达 **`154.8 fps`（热缓存 `585.4 ms`）**，4 机位 4K 网格达 **`52.9 fps`（`1.71 s`）**，3 机位 4K CJK 三联画达 **`52.7 fps`（`1.72 s`）**（`100%` 零拷贝；至此全部 3 种 `layout` 模板均实现 100% 零拷贝！）。
  - **真 N 通道全分辨率 `RGBA16F` 乒乓（单个 `MTLCommandBuffer` 内最多 4 通道，0 CPU 同步）**：将 `XumApplePipe` 与 MSL 代码生成从 2 跳乒乓升级为任意 1..4 通道全分辨率 `RGBA16F` 流水线（`xum_stage1..3_kernel` → `xum_fused_kernel`），3 通道 `anime-action`（`oil-paint → motion-blur → cel-shade`）在 1080p 热缓存下达 **`167.9 fps`**（4K `45.1–46.6 fps`），4 通道自定义组合（`kuwahara → watercolor → motion-blur → cel-shade`）在 1080p 热缓存下达 **`165.9 fps`**（`100%` 零拷贝！）。
  - **6 项全新零拷贝 GPU VFX（46 项 VFX / 36 个预设，46/46 GLSL+WGSL 对齐，0 桩）**：新增中国水墨 `ink-wash`（`shuimo` 2 通道 **`170.6 fps`**）、`pencil-sketch`（`sketchbook 167.8 fps`）、13 抽头倾斜六边形 `bokeh-dof`（`cinema-bokeh 167.0 fps`）、6 射线变形 `starburst`（`night-glint 166.9 fps`）、复古 `vaporwave` + 有机胶片烧灼 `film-burn`（`outrun 168.9 fps`）以及 3 通道 `anime-action`。
  - **M29 细节打磨与 112 工具 MCP**：使 `xum visualizer` CoreText HUD 横幅配色与 `--theme sunset|emerald|studio|cyber` 同步（热缓存 **`143.9 fps`**），将 `xum timelapse --trail-mode exp|avg|max` 升级为支持电影级指数衰减（`304.6 ms`）与峰值保持星轨/光绘模式（`304.8 ms`），MCP 扩展至 **112 个工具**，并通过 **15/15** `make verify-all` 套件（**90/90 项检查**，`273 files / 5,915 decls OK`，**0 警告**）。
- **M31（`v3.2.0`）— 模块化 Metal GPU 双向光流（`xum fps --mode flow`）、100% 零拷贝 `animate` 与 `stabilize` 第二阶段、`grid --fit cover|contain|stretch`、52 项 GPU VFX / 42 个预设与 116 工具 MCP**：
  - **模块化 100% 零拷贝 Metal GPU 运动与光流引擎（`native/videotoolbox/xum_metal_motion.m`，872 LOC）**：拆分出第二个独立原生 Metal 模块，内置 3 个由 `MTLBinaryArchive` 缓存的内核（`xum_flow_est_kernel` 2 层由粗到精 5×5 双向 SAD + 抛物线亚像素拟合、`xum_flow_smooth_kernel` 3×3 前后向一致性滤波，以及 `xum_motion_render_nv12`），配备 4 槽无竞争 `RGBA16F` 光流环形缓冲。
  - **100% 零拷贝光流插帧 `xum fps --mode flow`（摇摄画面 PSNR 提升 `+2.99 dB`）**：彻底消除 CPU RGBA 往返与摇摄重影（奇数帧真值 PSNR 达 `27.18 dB`，对比 `blend` 为 `24.19 dB`），1080p 30→60 跑出 **`173.3–175.4 fps`**（`blend`：**`181.9–182.9 fps`**），原生 **4K 30→60** 跑出 **`51.9–52.5 fps`**（`100%` 零拷贝！）。
  - **100% 零拷贝 Metal GPU `xum animate` 与 `xum stabilize` 第二阶段 + `xum grid --fit cover|contain|stretch`**：将 `animate`（1080p `kenburns`+淡入淡出 **`150.3 fps`**，4K **`46.0–46.8 fps`**）与 `stabilize` 第二阶段（**`224.2 fps / 408.6 ms`**，抖动降低 `-98.4%`，总耗时比 CPU 第二阶段快 `1.40×`！）全部迁至 `XumMotionPipe`；为 `xum grid` 与 `triptych` 增加保持宽高比的 `--fit cover|contain|stretch`（混合 16:9 + 9:16 跑出 **`174.9–184.1 fps`**）。
  - **6 项全新电影级零拷贝 GPU VFX（52 项 VFX / 42 个预设，52/52 GLSL+WGSL 对齐，0 桩）与 116 工具 MCP**：新增 CineStill 800T `halation`（`cinestill800 169.5 fps`）、16 抽头体积丁达尔光束 `god-rays`（`sunbeams` 2 通道 `165.8 fps`）、折射雨滴玻璃 `rain-glass`（`rainy-window` 2 通道 `bokeh-dof → rain-glass` **`165.7 fps`**）、Voronoi 拼砖 `mosaic-tile`（`stained-glass` 2 通道 **`165.8 fps`**）、激光雷达 `cyber-scan`（`holo-lidar 162.5 fps`）与 E-6/C-41 负冲 `cross-process`（`xpro-90s 168.8 fps`），MCP 扩展至 **116 个工具**，并通过 **16/16** `make verify-all` 套件（**96/96 项检查**，`273 files / 5,950 decls OK`，**0 警告**）。
- **M32（`v3.3.0` 零拷贝大满贯）— 100% 零拷贝 Metal GPU `slate`、`reverse` 与流式 `timeline` NLE（`xum_metal_nle.m`）、模块化 CLI 拆分（`main.xu` 精简 `-43.3%`）、58 项 GPU VFX / 48 个预设与 120 工具 MCP**：
  - **100% 零拷贝视频大满贯（`native/videotoolbox/xum_metal_nle.m`，1,140 LOC）**：一举消灭最后 3 条 CPU RGBA 视频管线！
    - **程序化 Metal GPU 广播场记板（`xum slate`）**：用 `MTLBinaryArchive` 缓存的程序化 Metal 雷达/SMPTE 彩条 + 预烘焙 CoreText UTF-8/CJK 矢量标题/客户/规格/10 位数字倒计时图集 + 精确 1 帧 2-pop 替换 3×5 CPU 点阵像素（1080p 4s 热缓存：**`174.8 fps / 690.8 ms`**，比旧 CPU 快 `1.37×`；**原生 4K CJK**：**`53.6 fps / 1.68 s`**）。
    - **O(1-GOP) 零拷贝 Metal GPU 倒放与 Boomerang（`xum reverse`）**：将 1 个 GOP 直接解码为 NV12 `CVPixelBufferRef` `IOSurface`，按 PTS 排序后在显存中倒序并立即释放缓冲（1080p 倒放：**`151.5 fps / 598.2 ms`**，1080p boomerang：**`173.1–175.9 fps`**，**4K 倒放**：**`46.3–46.9 fps`**，`100%` 零拷贝！）。
    - **流式零拷贝多片段 Metal GPU NLE（`xum timeline` 与 `xum beatcut`）**：通过 O(transition) NV12 `IOSurface` 尾部环形缓冲（约 `15` 个句柄）、混合分辨率 `aspect-cover` 缩放以及 **8 种 GPU 转场**（`xfade`、`fade`、`wipe`、`iris`、`zoom`、`glitch-cut`、`spin`、`burn`）彻底告别全片 CPU RGBA 内存缓冲（此前 4K 下高达 10 GB！）：1080p+4K 混合 3 片段（`burn`+`wipe`+闪避 BGM+`-14 LUFS`）跑出 **`162.1 fps (707.9 ms)`**，原生 **4K 双片段 `spin`** 跑出 **`51.0–51.1 fps (1.47 s)`**（`100%` 零拷贝！）。
  - **大刀阔斧拆分 CLI 单体文件（`main.xu` 精简 `-43.3%`）**：抽离 4 个职责单一的 CLI 子包（`cli/fmt/mod.xu`、`cli/help/mod.xu`、`cli/cmd_audio/mod.xu`、`cli/cmd_gpu/mod.xu`），将 `cmd/xum/main.xu` 从 **`6,169 → 3,495 LOC`**，保持 0 警告。
  - **6 项全新电影级零拷贝 GPU VFX（58 项 VFX / 48 个预设，58/58 GLSL+WGSL 对齐，0 桩）与 120 工具 MCP**：新增 `frost-glass`（`frozen-ice 168.8 fps`）、`pixel-sort`（`glitch-sort 168.0 fps`）、3D 浮雕 `emboss`（`bronze-relief 172.4 fps`）、Kodak EIR 红外伪彩 `infrared`（`aerochrome 167.8 fps`）、三代微光夜视 `night-vision`（`nvg-ops 170.7 fps`）与体育场点阵 `dot-matrix`（`led-wall` 3 通道 `bloom-hq` **`166.6 fps`**），MCP 扩展至 **120 个工具**，并通过 **17/17** `make verify-all` 套件（**102/102 项检查**，`277 files / 5,996 decls OK`，**0 警告**）。
- **M33（`v3.4.0`）— 无上限 >256-GOP `reverse`、真 4× 高斯金字塔 `8×8` 光流（`+6.19 dB`）、异步流水线全 GPU Pass 1+2 `stabilize`、PTS 范围跳转解码音频 `timeline`、10-bit HDR10 `P010` `timelapse`、CLI 模块化 `-83.1%`、64 项 GPU VFX / 54 个预设与 124 工具 MCP**：
  - **彻底治愈 M32 坦诚指出的全部 5 项短板**：
    - **无上限 >256 帧单 GOP `xum reverse`（`burst_mode`）**：在 `xum_metal_nle.m` 中加入标志位控制的 `burst_mode`，在全 GOP 解码期间绕过 `dec_sem = 256` 信号量上限——已在 **300 帧、1 个 IDR（`-g 600`）** 视频上实测通过：**0 死锁**、**`280.6 fps (1,074.1 ms)`**、`100%` 零拷贝，亮度 `255→0`。
    - **真 4× 盒式滤波高斯金字塔 + 稠密 `8×8` 光流（`xum_metal_motion.m`）**：新增 `xum_pyr_down4_kernel`（16 像素硬件低通金字塔），将光流网格从 `16×16` 加密至 **`8×8`**（`4×` 密度），采用 3 层由粗到精搜索（`±40*sc..±100*sc px` L2 → `±4*sc` L1 → `±2*sc` L0 + 抛物线亚像素）与 `5×5` 前后向一致性双边平滑。在 **32 px/帧高速甩镜** 场景下奇数帧 PSNR 比 `blend` 高出 **`+6.19 dB`**（`29.19 dB` vs `23.00 dB`），在 12 px/f 锐利几何平移下保持 **`+2.99 dB`**（`27.18 dB` vs `24.19 dB`），并稳定维持 1080p **`176.7–177.2 fps`** / 4K **`52.1–52.5 fps`**（`100%` 零拷贝！）。
    - **异步流水线 100% 零拷贝 Metal GPU `stabilize` Pass 1（`xum_luma160_kernel`）**：在 `mot_dec_cb` 内通过 16 槽异步 Metal 4 抽头抗锯齿 `160×90` 亮度降采样环消除整帧 Y 平面 CPU 回读（4K 下 CPU 内存流量减少 **`576×`**！且 0 逐帧 `waitUntilCompleted` 停顿）：720p **`222.4 fps (411.9 ms, 抖动 -98.4%)`**，1080p **`139.2 fps (547.2 ms)`**，**4K `44.6 fps (1.35 s)`**（Pass 1+2 全程 `100%` 零拷贝！）。
    - **PTS 区间直达音频解码（`dsp/loudness/mod.xu`）**：新增 `decode_file_audio_range_f32`，在 `xum timeline` 中直接跳转到 `[start - 0.25s .. end + 0.15s]` 数据包——从 30s 源视频末尾（`24–28s`）截取两段 2s 片段并叠加 GPU `burn` 转场，总耗时仅 **`453.0 ms (234.5 fps)`**（`100%` 零拷贝！）。
    - **10-bit HDR10 `P010` GPU `xum timelapse`（`--hdr10` 与自动 HDR 保留）**：将 `xum_tlp_acc_kernel` / `xum_tlp_emit_kernel` 升级为 `MTLPixelFormatR16Unorm`/`RG16Unorm` + BT.2020 YCbCr 矩阵 + HEVC Main10（1080p HDR10 `--trails 3` 达 `93.9 fps / 324.8 ms`，经 `ffprobe` 验证为 `yuv420p10le`、`bt2020`、`smpte2084`，`100%` 零拷贝！）。
  - **第二阶段 CLI 模块化拆分（`main.xu` 精简 `-83.1%`）**：抽离 `cli/cmd_inspect/mod.xu`（1,362 LOC）与 `cli/cmd_format/mod.xu`（1,164 LOC），将 `cmd/xum/main.xu` 从 `6,169 → 3,495 →` **`1,043 LOC`**。
  - **6 项全新零拷贝 GPU VFX（64 项 VFX / 54 个预设，64/64 GLSL+WGSL 对齐，0 桩）与 124 工具 MCP**：新增多镜片 `lens-flare`（`jj-optics` 2p **`158.3 fps`**）、CRT 行同步 `glitch-wave`（`video-synth 156.2 fps`）、斜角 CMYK Ben-Day 网点 `comic-dots`（`spider-comic` 2p **`155.0 fps`**）、科幻 `hologram`（`star-holo` 3p `bloom-hq` **`161.1 fps`**）、24K Blinn-Phong `gold-foil`（`luxury-gold` 2p **`161.8 fps`**）与银盐留银冲洗 `bleach-cinema`（`saving-silver 157.9 fps`），扩展 MCP 至 **124 个工具**，并通过 **18/18** `make verify-all` 套件（**108/108 项检查**，`279 files / 6,002 decls OK`，**0 警告**）。
- **M34（`v3.5.0`）— 3-DoF（X/Y + 横滚角 Roll）全 GPU `stabilize`、运动与 NLE 引擎全线支持 10-bit HDR10 `P010`、6 模块原生 Metal 桥接（`xum_apple_media.m` 精简 `-46.4%`）、4 文件模块化 MCP（`mod.xu` 精简 `-64.5%`）、70 项 GPU VFX / 60 个预设与 128 工具 MCP**：
  - **全 GPU 3-DoF（X/Y 平移 + 横滚角旋转）视频防抖（`graph/stabilize/mod.xu` + `xum_metal_motion.m` Mode 4）**：新增左右/上下差分四象限横滚角估计器（`estimate_3dof_flow`，具备前景运动共识剔除）+ 累积高斯横滚角平滑 + 缩放边界自适应 Aspect-Correct Metal 旋转翘曲。将象限 SAD 从 `7×7` 各向同性步长 2（`94.3 fps`）优化为方向性 `3×7`/`7×3` 步长 3 + 步长 2 抛物线亚像素（提速 **`2.18×`**！）后，720p 热缓存达 **`213.8 fps (427.1 ms)`**（`100%` 零拷贝），X/Y 抖动从 `19.61→0.58 px`（**`-97.0%`**），机身横滚抖动从 `1.76°→0.04°`（**`-97.6%`**）。
  - **运动与 NLE 引擎端到端 10-bit HDR10/HLG `P010` BT.2020/PQ 支持（`xum_metal_motion.m` 与 `xum_metal_nle.m`）**：将 10-bit HDR 元数据无损打包至编解码参数高位（0 FFI ABI 破坏！），将 Metal 纹理升级为 `R16Unorm`/`RG16Unorm`（包括 Pass-1 `luma160` 与 SDR/HDR 混合时间线转场），在 **`fps --mode flow`**（1080p60 **`163.4–165.8 fps`**）、**`animate`**（**`133.7–137.2 fps`**）、**`stabilize`**（**`130.6–131.7 fps`**）、**`reverse`**（热缓存 **`127.4 fps`**）以及 **`timeline --trans burn`**（**`146.4 fps`**）中全部启用 `HEVC Main10` + `BT.2020` + `PQ/HLG`——全部经 `ffprobe` 验证为 `yuv420p10le / bt2020 / smpte2084`，`100%` 零拷贝。
  - **核心单体文件大拆分（`native/videotoolbox/` 与 `cli/mcp/`）**：
    - 将 `native/videotoolbox/xum_apple_media.m`（`5,122 → 2,747 LOC`，**`-46.4%`**）拆分为 **6 个高内聚 Metal 模块** + `xum_apple_internal.h`（`118 LOC`），新增 `xum_metal_abr.m`（`541 LOC`）与 `xum_metal_dual.m`（`1,753 LOC`），并在全部 6 个模块中统一 `XUM_CODEC_PRORES = 6`。
    - 将 `cli/mcp/mod.xu`（`2,627 → 933 LOC`，**`-64.5%`**）拆分为 **4 个 <940 行的文件**（`mod.xu` `933`、`handlers_v2.xu` `920`、`handlers_v3.xu` `763`、`schema.xu` `138` LOC）。
  - **6 项全新零拷贝 GPU VFX（70 项 VFX / 60 个预设，70/70 GLSL+WGSL 对齐，0 桩）与 128 工具 MCP**：新增 6 频段光谱 `chroma-prism`（`rainbow-glass` 2p **`161.8 fps`**）、金线勾边 `stained-mosaic`（`mosaic-gold` 2p **`159.7 fps`**）、复古 8×8 字符 `ascii-art`（`terminal-80s` **`158.8 fps`**）、T-1000 `liquid-chrome`（`mercury-t1000` 3p `bloom-hq` **`158.5 fps`**）、湍流热浪 `heat-haze`（`desert-mirage` **`158.9 fps`**）与 Bayer 抖动 `retro-pal`（`gameboy-dmg` **`159.5 fps`**），扩展 MCP 至 **128 个工具**（`xum_stabilize_3dof`、`xum_fps_hdr10`、`xum_reverse_hdr10`、`xum_v35_summary`），并通过 **19/19** `make verify-all` 套件（**114/114 项检查**，`282 files / 6,008 decls OK`，**0 警告**）。
- **M35（`v3.6.0` 100% HDR10 大满贯）— 双路与 N 机位网格引擎全线 10-bit HDR10 `P010`、7 模块原生 Metal 桥接（`xum_metal_dual.m` 精简 `-52.7%`）、前景抗干扰 12 分块（`4×3`）RANSAC 3-DoF `stabilize`、76 项 GPU VFX / 66 个预设与 132 工具 MCP**：
  - **100% 全引擎 10-bit HDR10/HLG `P010` BT.2020/PQ 大满贯（`xum_metal_dual.m`、`xum_metal_grid.m`、`compose_msl.xu`）**：将最后两个多输入 GPU 引擎（`compose`、`compare`、`layout` `dual-card`/`streamer`/`triptych` 以及 2–9 机位 `grid`）升级为通过零 ABI 破坏编解码高字节位打包自动保留 10-bit `P010` BT.2020/PQ/HLG（`R16Unorm`/`RG16Unorm`、逐流 BT.2020 NCL 色彩矩阵、HEVC Main10）——至此 `xum` 中**每一个视频 GPU 引擎**均实现 100% 零拷贝保留 10-bit HDR10（`compose burn` **`160.3–178.2 fps`**、带 CJK 标签的 `compare wipe` **`140.8–154.7 fps`**、`layout dual-card` **`149.8–177.0 fps`**、4 机位 `grid` **`133.9–140.3 fps`**、3 机位 `triptych` **`140.7–151.4 fps`**——全部经 `ffprobe` 验证为 `yuv420p10le / bt2020 / smpte2084`）。
  - **7 模块原生 Metal 拆分**：从 `xum_metal_dual.m`（`1,753 → 829 LOC`，**`-52.7%`**）抽离 Ken Burns 图像序列编码器与程序化音频律动可视化器至 `native/videotoolbox/xum_metal_proc.m`（`957 LOC`）。
  - **抗前景遮挡 12 分块（`4×3`）RANSAC 3-DoF 防抖（`graph/stabilize/mod.xu`）**：将 2 区域 LR/TB 估计替换为 12 分块（`4×3`）穷举双块 MSAC RANSAC 刚体 3-DoF 估计器 + 2D 角点度/孔径门限守卫（要求 `acc_x` 与 `acc_y` 同时达标以过滤 1D 彩条/条纹）+ 全局种子假设 #0 + 背景内点闭式最小二乘精修。在同时存在横滚+抖动与 `340×340` 高纹理前景横穿遮挡的 720p 视频上，跑出 **`189.8–190.6 fps (476 ms)`**（`100%` 零拷贝），将 X/Y 抖动从 `17.44→1.80 px`（**`-89.7%`**），横滚从 `2.10°→0.19°`（**`-91.0%`**），并将纯净场景 3-DoF 防抖精度推升至 **X/Y `-97.7%` / 横滚 `-98.4%`**！
  - **6 项全新零拷贝 GPU VFX（76 项 VFX / 66 个预设，76/76 GLSL+WGSL 对齐，0 桩）与 132 工具 MCP**：新增六重对称 `kaleido-hex`（`hex-crystal` **`159.1–174.4 fps`**）、模拟磁头切换/寻迹干扰 `vhs-drop`（`vhs-damaged` **`167.2–184.1 fps`**）、厚涂笔触浮雕 `oil-impasto`（`van-gogh` 2p **`164.9–175.5 fps`**）、3D 透视 `neon-grid`（`synthwave-84` 3p `bloom-hq` **`168.6–181.8 fps`**）、青阴影/金高光三色调 `tri-tone`（`teal-gold` **`171.0–176.2 fps`**）与 Scharr 虹彩描边 `edge-glow`（`cyber-outline` 2p **`163.2–182.5 fps`**），扩展 MCP 至 **132 个工具**（`xum_compose_hdr10`、`xum_grid_hdr10`、`xum_stabilize_ransac`、`xum_v36_summary`），并通过 **20/20** `make verify-all` 套件（**120/120 项检查**，`282 files / 6,009 decls OK`，**0 警告**）。
- **M36（`v3.7.0` AI 原生 ANE 感知与 MCP 2.0）— 零拷贝 Apple 神经网络引擎视觉（`ocr`/`smart-thumb`/`auto-reframe`/`auto-redact`/`bg-matte`）、`SoundAnalysis` 300 类音频事件、多模态 `xum digest`、8 模块 Metal/ANE 桥接与双档位 MCP 2.0（`core` 28 / `full` 140 工具）**：
  - **第 8 个原生 Metal/ANE 桥接模块（`native/videotoolbox/xum_metal_vision.m`，1,781 LOC + `xum_vision_abi.h`）与 `#ffi` 8 号槽（`codec/hw/vision.xu`）**：直接在 VideoToolbox `CVPixelBufferRef` `IOSurface` 帧上运行 Apple `Vision.framework`（`VNDetectFaceRectanglesRequest`、`VNGenerateAttentionBasedSaliencyImageRequest`、`VNRecognizeTextRequest` CJK+EN、`VNGeneratePersonSegmentationRequest`），**0 CPU 视频拷贝**，并融合进支持 8-bit `NV12` BT.709 与 10-bit HDR10 `P010` BT.2020/PQ 的 `MTLBinaryArchive` 缓存 Metal 计算管线！
  - **ANE 多语言 OCR（`xum ocr`）与 AI 智能封面选帧（`xum smart-thumb`）**：识别中文（`zh-Hans`）、英文（`en-US`）、日文（`ja-JP`）与韩文（`ko-KR`）画面文字并支持时间戳去重与 UTF-8 `.srt` 导出（热缓存 **`1,222.9 ms`**，精准验证 `"XUM AI ENGINE 2026"` + `"智能零拷贝"`）；`xum smart-thumb` 综合 Vision 人脸、拉普拉斯清晰度与曝光美学在 **`757.3 ms`** 内选出最佳 PNG 封面（`hero_score = 70.9`）。
  - **零拷贝 AI 自动构图（`xum auto-reframe`）、动态隐私脱敏（`xum auto-redact`）与 ANE 人像抠图（`xum bg-matte`）**：
    - `auto-reframe`（`16:9 → 9:16` / `1:1` / `4:5`）优先追踪人脸并以注意力显著性兜底，结合一维高斯平滑运镜与 100% 零拷贝 Metal 裁剪缩放（SDR 1080×1920 达 **`61.2 fps`**，10-bit HDR10 `P010` `yuv420p10le/bt2020/smpte2084` 达 **`58.8 fps`**，`audio_zero_copy=True`）。
    - `auto-redact`（`--target faces|saliency|both --style mosaic|blur|solid`）每帧动态追踪并脱敏最多 16 个移动目标框，达 **`60.8 fps`**（`100%` 零拷贝）。
    - `bg-matte`（别名 `portrait-bokeh`、`bg-remove`）在 1080p 下以 **`50.9–57.4 fps`** 运行逐帧 ANE 人像分割（`--mode bokeh|remove|color|noir-bg|cyber-bg|warm-bg`，`--quality fast|balanced|accurate`），直接注入零拷贝 Metal（`100%` 零拷贝）。
  - **Apple ANE `SoundAnalysis.framework` 300 类音频事件检测器（`native/audio/xum_sound_ai.m`、`dsp/sound_ai/mod.xu`、`xum audio-events`）**：通过 `#ffi` 9 号槽在 ANE 上分类 300+ 声学事件（人声、音乐、掌声、笑声、警笛、键盘等），4s 48kHz 立体声 WAV 仅耗时 **`240.8 ms`**（约 16.6× 实时速度）。
  - **多模态 AI 上下文数据包（`xum digest`）与双档位 MCP 2.0（`xum serve --mcp --profile core|full`）**：
    - `xum digest` 在 **`1,003.7 ms`** 内聚合容器探测、HDR10、BS.1770-4 LUFS/真峰值、场景切换、ANE OCR、SoundAnalysis 事件、人脸占比 %、高光帧时间戳与 3×2 接触表 PNG，输出仅 **`994 B`**（`< 1 KiB`）的 LLM 友好 JSON 载荷。
    - MCP 2.0 新增 **`--profile core`**（**`28` 个统一 AI 优先工具，`9,425 B`**），对比默认 `--profile full`（**`140` 个工具，`58,286 B`**）将 LLM 上下文 Schema Token 开销削减 **`-83.8%`**，同时 `tools/call` 仍无缝路由全部 140 个工具！通过 **21/21** `make verify-all` 套件（**126/126 项检查**，`287 files / 6,174 decls OK`，**0 警告**）。
- **M37（`v3.8.0` AI 闭环剪辑与自定义 CoreML ANE 运行时）— 9 模块原生 Metal/ANE/CoreML 桥接（`xum coreml`）、离线词级语音识别（`xum transcribe`）、文稿驱动视频剪辑（`xum text-edit`）、AI 剪辑后置校验（`xum verify-edit`）、OCR `--langs` 提速与 MCP 2.0（`core` 32 / `full` 145 工具）**：
  - **第 9 个原生 Metal/ANE 桥接模块 — 零拷贝通用 CoreML 自定义神经视频引擎（`native/videotoolbox/xum_metal_coreml.m`，1,555 LOC + `xum_coreml_abi.h` + `codec/hw/coreml.xu` 10 号槽 + `graph/coreml/mod.xu`，`xum coreml`）**：
    - 可加载任意用户 `.mlmodelc` 目录或通过 `MLModel` 自动编译 `.mlmodel`/`.mlpackage`，检视输入输出 `MLFeatureTypeImage` 张量（`--inspect`），并执行 `VideoToolbox 硬件解码 → Metal NV12/P010-to-BGRA IOSurface → CoreML ANE/GPU 推理（IOSurface 零拷贝！）→ Metal Blend + BGRA-to-NV12/P010 → VideoToolbox 硬件编码 + 零拷贝音频 → Faststart MP4`，支持 `--units all|ane|gpu|cpu`、`--blend 0..1` 与自动 10-bit HDR10 `P010` BT.2020/PQ 保留！
    - 已在真实编译的 640×360 RGB 3×3 锐化 CNN 上端到端验证：**720p SDR `116.2 fps (521.2 ms)`**（`100%` 零拷贝，`frame15_MAD=10.21` 且 RGB 均值守恒）与 **1080p HDR10 `P010` `142.4 fps (430.2 ms)`**（`100%` 零拷贝，`ffprobe` 验证 `yuv420p10le / bt2020 / smpte2084`）。
  - **M36 OCR 语言过滤加速（`xum ocr --langs zh,en`）**：在 `xum_metal_vision.m` 中加入 `xum_vis_ai_set_langs` 并将默认语言从 4 语（`zh,en,ja,ko`）收敛为 `"zh,en"`，使热缓存 OCR 延迟接近**腰斩**（`zh,en` 从 `1,222.9 ms → 631.4 ms`，`--langs en` 仅 **`559.0 ms`**；M36 全套测试耗时从 `16.21s → 10.93s`）。
  - **离线词级语音转文字（`dsp/transcribe/mod.xu`，`xum transcribe`）**：纯 Xu 音频解码 + 16 kHz 单声道 WAV 提取 + 离线本地 Whisper（`tiny`/`base`/`small`/`large-v3`）生成词级时间戳、中英文语气词标记（`um/uh/umm/嗯/啊/那个`）、`.srt`/`.vtt`/`.json` 导出，并支持一步零拷贝烧录卡拉 OK 字幕（`--burn out.mp4`，4.63s 语音端到端 **`5.05 s`** 完成，11/11 词精确匹配）。
  - **Descript 风格文稿驱动视频编辑器（`graph/textedit/mod.xu`，`xum text-edit`）**：基于 JSON/SRT 文稿（或即时自动转录）删除指定词语（`--remove-words`）、清除语气填充词（`--remove-fillers`）或提取主题片段（`--keep-words`），通过帧精确 Metal GPU + 10ms 等功率余弦交叉淡入淡出（`--accurate`）或零拷贝跳剪完成剪辑（**`621.7 ms`**，干净移除 `"mistake"`，`4.66s → 4.06s`，`-0.60s`）。
  - **AI 闭环剪辑后置校验器（`graph/verify/mod.xu`，`xum verify-edit`）与 MCP 2.0（`core` 32 / `full` 145 工具）**：
    - 依据 `--before`、`--expect-aspect`、`--expect-min-dur`/`--expect-max-dur`、`--expect-lufs`、`--expect-hdr10`、`--expect-no-black`、`--expect-no-freeze`、`--expect-no-silence` 与 `--expect-ocr` 校验成片，返回 `PASS|WARN|RETRY`、`score (0..100)` 与可执行的 `repair_hints`（`152.8 ms` PASS 100 分 vs `124.4 ms` RETRY 17 分附带 4 条修复命令）。
    - MCP 2.0 升级至 **145 个完整工具（`61.1 KiB`）** vs **32 个核心工具（`11.2 KiB`，Schema Token 减少 `-81.6%`）**，通过 **22/22** `make verify-all` 套件（**132/132 项检查**，`293 files / 6,366 decls OK`，**0 警告**）。
- **M38（`v3.9.0` macOS + Linux + Windows 三系统跨平台架构）— 零硬编码宿主机路径（`core/platform`）、Portable C11 桥接（`xum_portable_media` / `xum_onnx_bridge` / 三系统 `audio` 与 `av1`）、4 后端 GPU 注册表、Linux `ubuntu:24.04` 实机执行、Windows PE32+ `.exe`/`.dll` 交叉构建与 MCP 2.0（`core` 33 / `full` 147 工具）**：
  - **三系统平台抽象与零路径技术债（`core/platform/mod.xu`、`native/portable/xum_platform.h`）**：统一 OS 检测（`macos` / `linux` / `windows`）、动态库后缀（`.dylib`/`.so`/`.dll`）、临时目录（`platform.temp_dir()`）及跨平台 `xum_dl_open`/`LoadLibraryA` + `xum_call_once` 封装；在全部 25 个 `codec/` + `dsp/` 模块中**100% 清除**硬编码 `/Users/dmy` 与 `/tmp/` 字面量，并将 `dsp/transcribe/mod.xu` 中的 `/bin/sh -c` 替换为直接 `os/exec`。
  - **2 个全新 Portable C11 原生桥接与现有桥接三系统化**：
    - `native/portable/xum_portable_media.c`（634 LOC，`#ffi` 11 号槽，`codec/hw/portable.xu`）：动态探测 Vulkan、D3D12、VA-API、CUDA、MediaFoundation 与 libavcodec，并提供 C11 双线性 RGB24 缩放与 BT.709 NV12↔RGB24 内核（`3.3 ms` 内测得 **`MAD = 0.842`**）。
    - `native/ai/xum_onnx_bridge.c`（604 LOC，`#ffi` 12 号槽，`codec/hw/onnx.xu`）：零头文件动态 `OrtApiBase` 运行时探测与流式 64-bit ONNX `ModelProto` 解析器（`--inspect-onnx` 在 **`4.3 ms`** 内输出 `ir_version`、`opset`、`producer`、`graph_name`）。
    - 在 `xum_audio_bridge.c` 中隔离 Apple 专属 AudioToolbox，并移植 `xum_av1_plugin.c`（`dlopen` + Windows `.dll` 候选路径 + `XUM_EXPORT`），通过 `native/build.py --target host|macos|linux|windows` 直接产出现实可用的 `.dll`/`.so`/`.dylib`。
  - **4 后端 GPU 注册表、Tesseract OCR 回退、`xum platform` CLI 与 MCP 2.0（`core` 33 / `full` 147 工具）**：
    - 将 `codec/hw/backend.xu` 扩展为 4 后端（`metal`、`vulkan`、`d3d12`、`webgpu`），为 Linux/Windows 新增 `tesseract` CLI OCR 回退（`vision.ocr_backend_name()`），新增 `xum platform [--test-portable] [--inspect-onnx model.onnx] [--json]`，并将 MCP 2.0 扩展至 **147 个完整工具（`61,846 B`）** vs **33 个核心工具（`11,523 B`，`-81.4%` Schema Token）**。
  - **真实三系统验证（`bench/run_m38_verify.py` + `make verify-all`）**：
    - 跨三目标通过静态安全检查（`macos-arm64`、`linux-arm64`、`windows-x64`：**`296 files / 6,452 decls OK`**，**0 警告**）。
    - 交叉编译出真实 **`4,397 KB` ELF64 AArch64** 二进制并在原生 `ubuntu:24.04` Docker 内运行 **27 条实时命令（`853 ms`）**（`version`、`doctor`、`platform`、`probe`、`remux`、`concat`、`fix`、`loop`、`split` 经 FFmpeg 验证 + 11 个纯 Xu 音频 DSP 工具 + `sub` + `lutgen` + MCP 2.0 `33/147`）。
    - 通过 MinGW-w64 交叉编译出真实 **`6,974 KB` PE32+ AMD64 `xum.exe`** 与 **3 个 Windows `.dll` 桥接库**（`xum_portable_media.dll` `111 KB` / 7 导出、`xum_onnx_bridge.dll` `115 KB` / 4 导出、`xum_audio_bridge.dll` `103 KB` / 12 导出）。
    - 通过 **23/23** `make verify-all` 套件（**`255.55 s`**，**0 警告**）。
- **M39（`v4.0.0` 实时 ONNX 神经推理运行时、真实 Linux `.so` + Wine 实机执行、Portable C11 图像 VFX、Tesseract OCR 与 10 模块 Apple Metal 拆分）**：
  - **跨平台实时 ONNX Runtime 推理引擎（`native/ai/xum_onnx_bridge.c` 1,422 LOC、`codec/hw/onnx.xu`、`graph/onnx/mod.xu`、`xum onnx`）**：
    - 新增零头文件 C11 `OrtApi` 虚表会话运行器（`xum_onnx_session_create`/`info_json`/`run_rgb24`/`stats_json`/`destroy`），采用跨 macOS/Linux/Windows 共享 ABI 的 `CreateSessionFromArray`，支持可选 CoreML EP（`OrtSessionOptionsAppendExecutionProvider_CoreML`）、动态 NCHW/NHWC 识别、内联双线性缩放，以及通过 `opendir`/`readdir` 自动发现 Python/Conda/系统 `libonnxruntime`。
    - 支持 `.onnx` 图/张量 `--inspect`（**`179.4 ms`**，`ORT v1.26.0`，`ir_version=8`）、**三系统实时图像推理**（320×180 锐化卷积网 **`379.0 ms`**，与 Python `onnxruntime.InferenceSession` 像素差 **`0.001`**！），以及 **MP4 视频推理**（`45` 帧 HEVC+AAC **`307.3 ms`**，`audio_zero_copy=True`，`MAD=8.70`，`0` 解码错误）。
  - **真实 Linux ARM64 `.so` 交叉构建（`native/build.py --target linux`）与 `ubuntu:24.04` 实时 `dlopen()` + Windows Wine-10.0 执行**：
    - 自动发现 `aarch64-linux-gnu-gcc`（GCC 13.3.0）并在 **`783 ms`** 内交叉编译出真实 ELF64 AArch64 共享库（`libxum_portable_media.so` `27 KB`、`libxum_onnx_bridge.so` `31 KB`、`libxum_audio_bridge.so` `14 KB`）；与 `4,469 KB` Linux `xum` 一同挂载至 `ubuntu:24.04` Docker 运行（`549 ms`），验证 **`portable_bridge=True`**、**`onnx_bridge_loaded=True`**、**`MAD=0.842`**，且 macOS 与 Linux `xum imgfx --preset cinema` 输出逐比特一致（**`max_diff = 0`**）。
    - 交叉编译 **`7,086 KB` PE32+ `xum.exe`** 与更新后的 3 个 Windows `.dll`（`1,660 ms`，分别校验 `10/9/12` 个导出符号），并在 **Wine 10.0 中实机运行 `xum.exe platform --test-portable --json`（`Wine 10.0 LIVE PASS`，`MAD=0.842`，`12.28s`）**！
  - **Portable C11 图像裁剪/缩放/VFX 引擎（`graph/imgfx/mod.xu`、`xum imgfx`）与显式 Tesseract OCR（`xum ocr --backend tesseract`）**：
    - 新增 3 个 C11 内核（`xum_port_rgb24_crop_scale`、O(N) 可分离 H+V 盒式模糊/锐化/调色/怀旧/暗角/色调分离/反色 `xum_port_rgb24_grade_fx`、`xum_port_rgb24_mad_x10000`）与 `xum imgfx`（`cinema`、`noir`、`vintage`、`vivid`、`cyber`、`warm`、`cool`，如裁剪+黑白仅 **`13.5 ms`**，`MAD=73.82`）。
    - 为 `xum ocr` 增加 `--backend auto|ane|tesseract`（Tesseract 5.5.2 识别 `800×240` PNG 仅 **`199.0 ms`**，`backend_used="tesseract-cli"`，精确输出 `"XUM ENGINE 2026"` 与 SRT）。
  - **10 模块 Apple Metal 拆分与 MCP 2.0（`core` 35 / `full` 150 工具）**：
    - 从 `xum_apple_media.m`（`2,747 → 1,831 LOC`，**`-33.3%`**）抽离 CoreText 字体/字幕光栅化器、异步 VideoToolbox 硬件解码器与关键帧提取器至 [native/videotoolbox/xum_metal_decode.m](../native/videotoolbox/xum_metal_decode.m)（`886 LOC`），10 个模块合计 `11,669 LOC`，0 警告。
    - MCP 2.0 升级至 **150 个完整工具（`63,226 B`）** vs **35 个核心工具（`12,310 B`，`-80.5%` Schema Token）**（`xum_onnx`、`xum_imgfx`、`xum_v40_summary`），并通过 **24/24** `make verify-all` 套件（**`293.53 s`**，`298 files / 6,512 decls OK`，**0 警告**）。
- **M40（`v4.1.0` 跨三系统实时视频转码、视频 VFX、视频 MP4 OCR 与跨平台动态 `libavcodec` 视频 + AAC 引擎）**：
  - **零头文件动态 `libavcodec` 视频编解码器与非 Apple AAC（`native/portable/xum_portable_video.c` 1,389 LOC、`native/audio/xum_audio_bridge.c` 1,140 LOC）**：
    - 实现版本无关的 C11 动态 `libavcodec`/`libavutil` H.264/HEVC/AV1 解码与编码器（`xum_port_video_codec_caps`、`xum_pvdec_*`、`xum_pvenc_*`，`xum_portable_media` 合计 `25` 个导出），通过 `avcodec_find_decoder_by_name` 解析编解码器，通过 `av_opt_set`/`av_opt_set_int` 设置选项，并在 `libavcodec 60`（`ubuntu:24.04`）与 `libavcodec 63`（macOS）间无缝完成 Annex-B ↔ MP4 `avcC`/`hvcC`/`av1C` 及 4 字节大端 NALU 转换。
    - 在 [xum_audio_bridge.c](../native/audio/xum_audio_bridge.c) 的 `#else`（`!__APPLE__`）分支中新增动态 `libavcodec` AAC 编解码，并在 [codec/hw/portable.xu](../codec/hw/portable.xu) 中解锁 `PortableVideoDecoder`/`PortableVideoEncoder`，在 `macos-arm64`、`linux-arm64` 与 `windows-x64` 三端均实现 0 警告。
  - **跨平台 Portable 视频转码、视频 VFX、ONNX 视频与视频 MP4 OCR（`graph/portable_video/mod.xu`、`graph/fx/mod.xu`、`graph/onnx/mod.xu`、`graph/vision/mod.xu`）**：
    - 新增纯 Xu + C11 [graph/portable_video/mod.xu](../graph/portable_video/mod.xu)（`run_portable_transcode`），驱动 Linux/Windows/macOS 上的 `xum run`、`xum fx`（`noir`、`cinema` 等）及 `--backend portable`（支持 `scale`、`crop`、`contrast`、`vignette`、零拷贝音频 / `audio_enc` AAC+Opus、faststart MP4/MKV 封装），同时为非 Apple 平台启用 `.mp4` `xum onnx`（`run_onnx_portable_video`）与抽帧 `.mp4`/`.mkv`/`.mov` `xum ocr --backend tesseract`（`run_ocr_tesseract_video`）。
    - 在 **Linux ARM64 `mcr.microsoft.com/playwright:v1.64.1-noble` Docker** 内实机验证（`xum run` 45f `h264+aac` `MAD_vs_in=24.13`、`xum fx noir` 45f `mean|R-G|=0.00`、`xum enhance --preset podcast --acodec aac` `-16.02 LUFS`、`xum enhance --preset broadcast --acodec opus` `-14.00 LUFS`），并且 macOS `--backend portable`（`libavcodec 63`）与 Linux（`libavcodec 60`）第 15 帧像素**逐比特一致（`MAD = 0.000`）**！
  - **Windows PE32+ 导出（`25` 个）、Wine 10.0 实机探测与 MCP 2.0（`core` 36 / `full` 152 工具）**：
    - 交叉编译 `xum.exe`（**`7,219 KB`** PE32+ AMD64）与 3 个 DLL（`xum_portable_media.dll` **`143 KB` / `25` 导出**、`xum_onnx_bridge.dll` **`127 KB` / `9` 导出**、`xum_audio_bridge.dll` **`116 KB` / `12` 导出**），并通过 **Wine 10.0** 实机验证（`MAD=0.842`）。
    - MCP 2.0 升级至 **152 个完整工具（`64,167 B`）** vs **36 个核心工具（`12,723 B`，`-80.2%` Schema Token）**（`xum_portable_video`、`xum_v41_summary`），并通过 **25/25** `make verify-all` 套件（**`332.86 s`**，`299 files / 6,594 decls OK`，**0 警告**）。
- **M41（`v4.2.0` 跨平台运行时极致效率：多线程 SIMD C11 内核、Direct-YUV 重叠式 Portable 管线、零抖动 ONNX/Apple Vision 与 M:N Portable GOP 并行）**：
  - **C11 多线程 SIMD 内核与双线程重叠 Portable 视频管线（`native/portable/xum_platform.h` 193 LOC、`xum_portable_media.c` 1,903 LOC、`xum_portable_video.c` 1,930 LOC）**：
    - 新增懒加载跨平台 C11 工作线程池（最多 `min(cores, 8)`，带 TLS 重入保护及 POSIX `pthread` / Win32 `SRWLOCK`+`_beginthreadex`）、**精确 BT.709 Q14 与 Q8×Q8->Q16** 整数双线性/YUV 内核、**ARM64 NEON + x86_64 SSE2** `RGB24 <-> RGBA32`（`vld3q_u8`/`vst4q_u8`）与 `MAD`（macOS `.dylib` / Linux `.so` / Windows `.dll` 均验证 `36` 个导出）、**0-`powf()`** `gamma_lut[4096]` + 单通道灰度 `noir` 快路径 + **缓存友好行优先**垂直模糊（4K `noir+blur4+sharpen` 内核仅 **`22.31 ms`**！）。
    - 新增 **`xum_pvpipe_*`**，支持 Direct-YUV420P/NV12 缩放与直通（`portable-yuv-direct`，当未启用 `grade` 时彻底跳过 RGB24 往返）、可复用暂存缓冲及 2 线程生产者-消费者 4 槽重叠环形队列，并配合 [graph/portable_video/mod.xu](../graph/portable_video/mod.xu) 中的 **M:N `#sync/pool` GOP 并行分块转码**。
    - 将 1080p 120 帧 Portable 转码推升至 **`181.6 fps`（对比 v4.1 `53.1 fps` 提速 `3.42×`，`grade+scale` 1280×720）**、**`152.0 fps`（对比 v4.1 `28.6 fps` 提速 `5.31×`，`fx noir` 1080p）** 与 **`176.4 fps`（`portable-yuv-direct` 1080p 直通）**；在 Linux ARM64 Docker 内亦跑出 **`93.8–95.5 fps`**，且跨操作系统帧误差 **`MAD = 0.0000`**。
  - **零抖动 ONNX、Apple Metal 2×2 散景 / 异步 ANE 与纯 Xu DSP 快路径**：
    - 在 [xum_onnx_bridge.c](../native/ai/xum_onnx_bridge.c) 中复用会话暂存缓冲 + `u8_lut[256]` + 同分辨率融合混叠（60f MP4 达 **`163.9 fps`**，与 Python ORT 误差 `0.00012`）；在 [xum_metal_decode.m](../native/videotoolbox/xum_metal_decode.m) 中消除逐像素 64 位整数除法；在 [xum_metal_vision.m](../native/videotoolbox/xum_metal_vision.m) 中新增 2×2 共享散景着色器 + 2 槽并发 ANE 分割 + 人脸优先显著性短路（`bg-matte bokeh balanced` 从 `63.4 → 73.2 fps`，`fast` 达 **`148.8 fps`**）。
    - 重写 [dsp/loudness/mod.xu](../dsp/loudness/mod.xu)（`R128Meter` 寄存器提升与零分配 `feed_f32_ptr`）、[metrics/mod.xu](../metrics/mod.xu)（64-bit `read_u64` 加载，`chunk=8`）、[graph/onnx/mod.xu](../graph/onnx/mod.xu)（直接 `ffi.bytes_mut_ptr` + NEON RGBA 打包）以及 [graph/imgfx/mod.xu](../graph/imgfx/mod.xu)（`ffi.memcpy`）。
    - MCP 2.0 升级至 **153 个完整工具（`64,615 B`）** vs **36 个核心工具（`12,723 B`，`-80.3%` Schema Token）**（`xum_v42_summary`），并通过跨 macOS/Linux/Windows 的 **26/26** `make verify-all` 套件（**`363.41 s`**，`299 files / 6,645 decls OK`，**0 警告**）。
- **M42（`v4.3.0` 跨平台原生图像编解码引擎、Direct-YUV 单色调色与原生 ARM64 NEON / x86_64 SSE2 视频 SIMD）**：
  - **零头文件三系统 C11 原生 PNG 与 JPEG 桥接（`native/portable/xum_portable_img.c`，新增 8 导出 -> `libxum_portable_media` 共 `44` 导出）**：
    - 通过 `xum_call_once` 动态加载 `libz`（`compress2`/`uncompress`/`crc32`，level-1 多线程 Sub 滤波 PNG）、`libturbojpeg`（`TJPF_RGB`/`TJPF_RGBA`/`TJSAMP_420`）以及内置 `libavcodec` `mjpeg` 回退（`YUV420P`/`YUV422P`/`YUV444P`/`GRAY8`），配合 `#os/mmap` 零拷贝解码与直接 C11 文件写入（`xum_port_img_save_png_file` / `xum_port_img_save_jpeg_file`）。
    - 全面接入 `imgfx`（含 JPEG 输出支持与纯 Xu 回退）、`onnx` 图像模式、`vision`（`smart-thumb` 与 Tesseract OCR 临时 PNG）、`overlay` 以及 `preview/visual/frames`：将 macOS 4K→4K PNG `imgfx` 从 `988.4 ms → 149.4 ms`（**`6.62×`**，峰值 `116.9 ms`），4K JPG→PNG 从 `861.2 ms → 93.3 ms`（**`9.23×`**，峰值 `83.8 ms`），`onnx` 图像从 `379.0 ms → 222.8 ms`（`delta=0.00012`），`smart-thumb` 从 `669.2 ms → 592.1 ms`，Linux Docker 4K PNG 仅 **`189.7 ms`** / 4K JPG 仅 **`113.6 ms`**，且 PNG RGB24/RGBA32 往返 `max_diff = 0`。
  - **Direct-YUV420P 黑白/`noir` 调色、原生 NEON/SSE2 视频内核与 TLS 空间暂存（`native/portable/xum_portable_media.c` 与 `xum_portable_video.c`）**：
    - 在 `xum_pvpipe` 内新增 Direct-YUV `xum_port_y8_grade_fx_mt`（`filter='portable-yuv-grade'`，对 `noir`/灰度直接通过 256 项 LUT+暗角+单通道 Q10 锐化处理 `Y` 并将色度 `U/V=128`，完全绕过 `YUV420P↔RGB24`），并采用原生 ARM64 NEON（`<arm_neon.h>`）与 x86_64 SSE2（`<emmintrin.h>`）向量化 `yuv420p_to_rgb24`、`nv12_to_rgb24`、`rgb24_to_yuv420p`、`rgb24_to_nv12` 与 Q10 3×3 `sharpen`（`_Thread_local` 缓存暂存最高 64 MiB）、通道无关 `base_lut[256] * vig_q8` 调色、8 槽 `pvpipe` 环形队列，以及 `xum_port_probe_json()` 中的硬件编码器能力位 `6..7` + `img_caps`。
    - 将 1080p 120 帧 Portable `grade+scale` 720p 推升至 **`215.0 fps`（比 FFmpeg CPU `166.9 fps` 快 `1.29×`！）**，`fx noir` 达 **`145.0 fps`** / `run --fx noir` 达 **`133.9 fps`**（`portable-yuv-grade`），Linux Docker `grade720` 达 **`108.5–142.1 fps`**、`noir (-j 1)` 达 **`80.8–127.8 fps`**；修复 [codec/hw/portable.xu](../codec/hw/portable.xu) 中的 5 参数 `c_pvpipe_feed` ABI 与 `resize_zero`，将 Windows `xum_portable_media.dll` 扩展至 **`44` 导出**（`233 KB`，`xum.exe` `7,303 KB`），通过全部 3 个编译器 × 3 个文件严格 ISO C11 `-std=c11 -Wpedantic -Wall -Wextra -Werror` 编译（`9/9`），并将 MCP 2.0 扩展至 **154 个完整工具** vs **36 个核心工具**（`xum_v43_summary`）。
- **M43（`v4.4.0` 三系统硬件视频编码卸载、线程争用消除、100% 全量 C11 PNG 与多后端离线 ASR）**：
  - **三系统 `libavcodec` 硬件视频编码器卸载与智能 Worker 调度器（`native/portable/xum_portable_video.c` 与 `graph/portable_video/mod.xu`，`46` 导出）**：
    - 新增 `hw_enc_mode`（`offset 184`，`192 B` ABI 经 `_Static_assert` 校验）、`xum_pvpipe_encoder_name()` 与 `--hw-enc auto|on|off|force` / `--no-hw-enc`（覆盖 `gpu`/`fx`），将 Portable 视频编码卸载至平台硬件 ASIC（`h264_videotoolbox`/`hevc_videotoolbox`、`h264_nvenc`/`hevc_nvenc`、`h264_qsv`/`hevc_qsv`、`h264_v4l2m2m`、`h264_mf`/`hevc_mf`）并支持透明回退 `libx264`/`libx265`，分离硬件码率（`6M`/`3M`）与软件码率（`2M`），限制软编线程（`min(cpus, 8)`），设置 `color_range="tv"`，并通过 `_Thread_local` `tls_mt_disabled`（`xum_port_set_mt_disabled`）与智能自动 Worker 选择（硬件目标或短片 `<=180f` `>=1080p` Direct-YUV 采用 `workers=1`）彻底消除多块线程池争用。
    - 实测 macOS `portable-video --hw-enc on` 达 **`177.5 fps`**（H.264 `noir`，`libavcodec-h264_videotoolbox`，`|R-G|=0.00`）、**`231.6 fps`**（HEVC `720p`，`libavcodec-hevc_videotoolbox`），软件 H.264 `noir` 达 **`134.6 fps`**（无多 Worker 争用），并将 Linux ARM64 Docker `noir` 推升至 **`91.2 fps`**、`grade720` 至 **`139.5 fps`**（`workers=1`，干净回退 `libx264`）。
  - **100% 全覆盖原生 C11 PNG 引擎（`native/portable/xum_portable_img.c`，`46` 导出）**：
    - 新增 `xum_port_img_save_png_i64rgba_file(path, pix_i64, w, h)` 直接将 `[]int` `image.RGBA.pix` 打包为动态 `libz` Sub 滤波 PNG 并接入剩余全部 8 个视觉/图表模块（[scopes.xu](../preview/visual/scopes.xu)、[diff/mod](../preview/visual/mod.xu)、[thumb](../preview/visual/mod.xu)、[sprites.xu](../preview/visual/sprites.xu)、[filmstrip.xu](../preview/visual/filmstrip.xu)、[waveform.xu](../preview/visual/waveform.xu)、[spectrogram.xu](../preview/visual/spectrogram.xu)、[scenes.xu](../metrics/scenes.xu)、[bitrate.xu](../metrics/bitrate.xu)）——达成 100% 原生 C11 PNG 覆盖（`13/13` 个生成模块；`scopes` `126.2 ms`、`diff` `124.8 ms`、`thumb` `146.4 ms`、`waveform` `63.2 ms`、`spectrogram` `47.9 ms`、`bitrate` `17.6 ms`，`max_diff=0`）。
  - **多后端离线 ASR 与零头文件 `libwhisper` 桥接（`native/audio/xum_whisper_bridge.c`，`14` 导出）**：
    - 新增跨三系统编译的动态 `xum_whisper_bridge.c`（`xum_whisper_native_available`、`xum_whisper_system_info`，音频导出增至 `14` 个），接入 `dsp/transcribe` 与 `xum transcribe --engine auto|whisper-cli|faster-whisper|whisper|mlx`，支持离线 CTranslate2 INT8 `faster-whisper`（`small`，7.52s WAV 输出 16 个单调递增词级时间戳）、`whisper-cli`、OpenAI `whisper` 与 `mlx-whisper`，并提供 `transcribe_backends_json()`、`12/12` 严格 ISO C11 `-Werror` 构建（`xum.exe` `7,366 KB`、`xum_portable_media.dll` `238 KB` / `46` 导出、`xum_audio_bridge.dll` `117 KB` / `14` 导出）与 MCP 2.0 **155 完整 / 36 核心工具**（`xum_v44_summary`）。
- **M44（`v4.5.0` 协同设计 `xu-dev` U5–U7 全面落地：`image.RGBA8` 内存 `-8×`、零偏移 `@repr("C")` FFI 与 `#ffi/dl`）**：
  - **100% 紧凑 `image.RGBA8`（`[]u8`）视觉/图表与图像回退迁移（像素内存 `-8×`）**：
    - 将全部 8 个视觉/图表生成器（[mod.xu](../preview/visual/mod.xu)、[scopes.xu](../preview/visual/scopes.xu)、[sprites.xu](../preview/visual/sprites.xu)、[filmstrip.xu](../preview/visual/filmstrip.xu)、[waveform.xu](../preview/visual/waveform.xu)、[spectrogram.xu](../preview/visual/spectrogram.xu)、[scenes.xu](../metrics/scenes.xu)、[bitrate.xu](../metrics/bitrate.xu)）以及 [imgfx](../graph/imgfx/mod.xu)、[onnx](../graph/onnx/mod.xu) 与 [vision](../graph/vision/mod.xu) 全面迁移至 `xu-dev` **`image.RGBA8`（`[]u8`）** + `make_bytes()` + `hw.portable_img_save_rgba8` / 纯 Xu `png.encode_rgba8`（`max_diff=0`），进一步压缩延迟至：`waveform` **`25.7 ms`**（原 `63.2 ms`）、`spectrogram` **`26.9 ms`**（原 `47.9 ms`）、`bitrate` **`9.5 ms`**（原 `17.6 ms`）、`thumb` **`73.9 ms`**（原 `146.4 ms`）、`scopes` **`104.5 ms`**、`diff` **`105.4 ms`**、`sprites` **`105.5 ms`**、`filmstrip` **`128.3 ms`**。
  - **零偏移 `@repr("C") NativePvPipeConfig` 与 `#ffi/dl` 原子加载器（`codec/hw/{portable,onnx}.xu`、`codec/audio/mod.xu`）**：
    - 在 [codec/hw/portable.xu](../codec/hw/portable.xu) 中用直接 `&NativePvPipeConfig`（`@repr("C")`，28 个字段与 `XumPvPipeConfig` 精确对齐）替代 24 处手动 `ffi.write_i64`/`ffi.write_f32` 字节偏移写入，并将 `portable`、`onnx`、`audio` 动态加载器迁移至 `#ffi/dl`（`dl.atomic_get_or_alloc_ptr`、`dl.open_any`、`dl.resolve_all`）：实测 macOS HW H.264 `noir` **`182.9 fps`**、HW HEVC `720p` **`261.8 fps`**、SW H.264 `noir` **`171.7 fps`**、Linux Docker `noir` **`135.2 fps`** / `grade720` **`190.6 fps`**、三系统 `xu check`（`300 files / 6,784 decls`，**0 警告**）、Windows PE32+（`xum.exe` `7,404 KB`，`46`/`14` DLL 导出）与 MCP 2.0 **156 完整 / 36 核心工具**（`xum_v45_summary`）。
- **M45（`v4.6.0` 协同设计 `xu-dev` U8–U10 原生 NEON/SSE2 `#simd`、`#bytes/span` 与原生 `f32` MIR）**：
  - **纯 Xu `#simd` 与 C11 同台对决（1920×1080）**：
    - 在 [metrics/mod.xu](../metrics/mod.xu)（`simd.ssd_u8_ptr` PSNR）、[metrics/scenes.xu](../metrics/scenes.xu)（`simd.sad_u8`、零拷贝 `span.copy_from`、`simd.rgb24_to_rgba32_ptr`）、[dsp/loudness/mod.xu](../dsp/loudness/mod.xu)（`F32Span` + `simd.sum_sq_f32_ptr`）、[graph/onnx/mod.xu](../graph/onnx/mod.xu)（`simd.u8_to_f32_norm` / `rgb24_to_rgba32`）以及 [codec/hw/portable.xu](../codec/hw/portable.xu) 的纯 Xu 回退路径中全面接入编译器发射的 NEON/SSE2 `#simd` 原语与零拷贝 `#bytes/span` 视图。
    - 在 `1920×1080` 分辨率下，纯 Xu `#simd` 实测：`sad_u8` **`0.297 ms (41.89 GB/s)`** vs C11 `0.296 ms`、`ssd_u8` **`0.600 ms (20.74 GB/s)`** vs C11 `1.221 ms`（**快 2.04 倍！**）、`rgb24_to_rgba32` **`0.134 ms (108.32 GB/s)`**、`rgba32_to_rgb24` **`0.137 ms (105.95 GB/s)`**、`u8_to_f32_norm` **`0.165 ms (62.84 GB/s)`**、`dot_f32` **`0.461 ms (35.98 GB/s)`** vs C11 `1.158 ms`（**快 2.51 倍！**）、`sum_sq_f32` **`0.453 ms (18.31 GB/s)`** vs C11 `1.162 ms`（**快 2.56 倍！**），以及 `lut_u8` **`0.467 ms`**，达到 `u8` 比特级一致 / `f32 <1e-4` 精度一致；实测 CLI `quality`（`PSNR Δ=0.05 dB`，`SSIM Δ=0.0005`）、`loudness`（`-21.78 LUFS`，`|Δ|=0.020 LU`，`22 ms`）、`scenes`（`102 ms`）、Linux Docker `noir 129.7 fps` + `test_u8_u10_phase_b`、Win64 PE32+（`7,413 KB`，三系统 `302 files / 6,982 decls` **0 警告**）及 MCP 2.0 **157 完整 / 36 核心工具**（`xum_v46_summary`）。
- **M46（`v0.1.0` 协同设计 `xu-dev` U11 无头 `#gpu` 计算、33³ `Texture3D` LUT、外部视频表面与 4 目标着色器）**：
  - **统一 `#gpu` 计算与 4 目标着色器代码生成（`graph/gpu_compute/mod.xu`、`gpu_filter/codegen/{msl,glsl,hlsl,wgsl,xu_gpu}.xu`、`xum gpu-compute`、`xum shader`）**：
    - 接入 `HeadlessOptions`/`open_headless`、硬件 `Texture3D`（`33×33×33` `RGBA16_FLOAT`/`RGBA8_UNORM`）、多平面 `NV12`/`P010` 存储视图与 `ExternalSurfaceDesc`（`EXT_IOSURFACE`/`EXT_DMABUF`/`EXT_D3D12_RESOURCE`），1080p 稳态 Metal 计算派发达到 **`0.729 ms/frame (1,372.4 fps)`**（`max_luma_delta = 1 <= 2`），端到端 60f 1080p MP4 转码达 **`36.6 fps`**，MCP 2.0 扩展至 **158 完整 / 36 核心工具**（`xum_v50_summary`）。
- **M47（`v0.1.0` 深度 FFmpeg/FFprobe Wave 2–4 兼容、通用 `-filter_complex` DAG 与多格式容器/编解码器）**：
  - **通用 `-filter_complex` DAG、多输出与 `--ffprobe`（`cli/compat/{parser,dispatch,dag,pipeline,io,ffprobe,explain,phase2,phase4}.xu`，`14,402 LOC`）**：
    - 新增完整 `xum --ffprobe`（`-show_streams`、`-show_format`、`-select_streams`、`-show_entries`、`-of json|default|csv|flat`）、通用带标签 `-filter_complex` DAG 执行（`split`/`asplit`、多跳合并、合并后滤镜、双输出 `-map [v] -map [a]`）及语义化 `fc_dag` `--explain` / `--dry-run` / `--emit-workflow` 报告、单解码多输出 GPU 扇出、二次编码（`-pass 1/2`）、动态表达式求值（`eval_ff_expr` 支持 `if/gt/clip/between/pow/sqrt`）、`pipe:0`/`pipe:1` 标准输入输出以及 `file://` URI。
  - **扩展容器、流媒体协议与音视频编解码器（`format/{webp,apng,flv,ogg,avi}`、`protocol/{rtsp,udp}`、`native/audio/xum_audio_bridge.c`）**：
    - 新增动态 WebP（`format/webp`）、APNG（`format/apng`）、FLV、AVI、Ogg、fMP4（`+frag_keyframe+empty_moov`）、RTSP SDP 解析器（`protocol/rtsp`）、UDP 承载 MPEG-TS（`protocol/udp`）、`GenericAudioEncoder`（`mp3`、`flac`、`alac`、`ac3`、`vorbis`）以及当 CoreAudio XPC 不可用时的无头 macOS `libavcodec` AAC 回退和 `vp9`/`vp8`/`mpeg2video` Portable 路由（覆盖 [bench/run_compat_verify.py](../bench/run_compat_verify.py) 中第 1–42 组测试与 [bench/run_linux_arm64_verify.py](../bench/run_linux_arm64_verify.py) 中的 Linux ARM64 Docker 端到端测试）。
- **M48（`v0.1.0` 智能体原生媒体运行时、安全护栏、声明式工作流与 3 档位 MCP 2.0）**：
  - **智能体原生子系统（`agent/{contract,catalog,cache,deliver,workflow,watch,jobs}/mod.xu`，`5,927 LOC` + `cli/mcp/agent_ext.xu`）**：
    - **工具发现与安全护栏（`xum schema`、`xum catalog`、`xum skill`、`agent/contract`）**：将 29 个高层命令 Schema 导出为 OpenAI、Anthropic、Gemini 与 MCP 工具定义及 `SKILL.md`，提供 `--sandbox-dir` 路径沙箱、`--no-clobber`、`--no-network`、字节预算限制与结构化 `E_*` 错误封包。
    - **目标导向交付与声明式工作流 DAG（`xum deliver`、`xum workflow`、`xum cache`）**：内置平台交付预设（`douyin`、`tiktok`、`shorts`、`reels`、`wechat`、`slack`、`youtube`、`podcast`、`web`）及 `--max-size` 码率/分辨率迭代求解器、多步 `$vars`/`$step.output` JSON 工作流（`--dry-run`、`--checkpoint`、`--progress ndjson` 及 `xum --ffmpeg ... --emit-workflow | xum workflow -`）、闭环 `xum verify-edit --auto-fix` 以及内容寻址缓存（`xum cache stats|clear`）。
    - **分层视频读取、跨模态检索、异步任务与 3 档位 MCP（`xum watch`、`xum find`、`xum job`、`xum serve --mcp --profile agent|core|full` / `--mcp-http`）**：输出带 `[MM:SS.t]` 时间戳的接触表并支持 `--range` 局部下钻、跨模态检索（`--query`、`--event`、`--ref-image`、`--export-edl`）、持久化后台任务（`submit|status|list|logs|wait|cancel`），以及 **`--profile agent`（`19` 个工具，`7,061 B`，较 `full` `158` 工具 `63,117 B` 减少 `-88.8%` Schema 字节数）** 与 `core`（`36` 个工具，`11,924 B`）、`Content-Length:` 帧协议、`resources`、`prompts`、`ImageContent` 与实时 HTTP MCP（`--mcp-http`），并在 `macos-arm64`、`linux-arm64` 与 `windows-x64` 上通过 **362 files / 9,904 decls** 检查。
- **M49（`v0.3.2` Waves 9–23 直播广播网关、零拷贝流式复用器、Portable VFX 回退与 100% Agent/MCP 一致性）**：
  - **直播广播网关与 MCR Studio（`protocol/{live,rtmp,httpflv,srt,rtsp,rtp,udp,relay}`、`xum live`、`xum serve`）**：低延迟 Apple VT 与 Portable H.264/HEVC 直播编码器、`LiveHub` 发布/订阅路由器（`RTMP(S)`/`SRT` AES-128/256 CTR + ARQ/`RTSP(S)`/`UDP`/`HTTP(S)-FLV`/`WS-FLV`/`WS-fMP4`/`LL-HLS`/`MPEG-DASH`/分段 `fMP4` 录制）、Live Studio 9.0 控制台、SCTE-35 SSAI 广告插播、双语配音、直播实时特效、场景宏、MCR 自动看门狗、自动化排播调度器、EPG/XMLTV、签名 URL 与 Prometheus `/metrics`。
  - **Waves 9–10 容器/BSF/滤镜、零拷贝流式加速与 31/31 Catalog-MCP 一致性**：新增 `AIFF`、`CAF`、`AVIF`、`M2TS`、`MXF` 探测、12 种 BSF、21 项 Wave 9 音视频滤镜、`-f tee`、`concat:`、跨 `MP4`/`MKV`/`MPEG-TS`/`FLV`/`AVI` 的缓冲流式复用器（`mmap.write_to_file`）、ARMv8 Crypto `SHA-256` + 多行 SIMD `8×8` SSIM、8 项无头/Portable VFX 回退、对齐 **Xu `v0.16.7`** 的类型化 `const` 查找表、47/47 端到端兼容测试组，以及 `agent/catalog`（`31` 个命令）↔ MCP `tools/call` 100% 一致性与零字节无头 `stderr`。


## 实测基准对比（Apple Silicon M4、Linux `.so` Docker + Wine 10.0 PE32+ 实机运行）

| 负载 | `xum`（`v0.1.0`） | `FFmpeg` / `ffprobe` | 加速比 | 精度 / 完整性校验 |
| --- | --- | --- | --- | --- |
| `probe`（56.14 MiB MP4） | **1.99 ms** | 25.08 ms | **12.60×** | 完整 HDR10 / GOP / 诊断 JSON |
| `remux`（MP4 faststart） | **54.17 ms** | 87.03 ms | **1.61×** | 100% 比特精确 `framemd5` |
| `remux` MPEG-TS（`MP4 -> TS -> Probe -> MP4`） | **70.4 ms** / **29.4 ms** / **99.3 ms** | 43.3 ms（`MP4->TS`） | 纯 Xu 188B | 0 FFmpeg 错误，精确 `1920x1080` + AAC 48kHz |
| `concat`（3 片段 HEVC+AAC → Faststart MP4） | **17.3 ms** | 37.9 ms | **2.20×** | 零拷贝，无需 `list.txt`，0 错误 |
| `run` 4K60 HDR10 → 1080p SDR + 全量 GPU 滤镜链（HEVC，600f） | **2.80 s (214.7 fps)** | 14.13 s (42.5 fps) | **5.05×** | 100% 零拷贝，1 个 GPU 通道，0 错误 |
| `run` 4K60 → `1080×1920` 竖屏（`--rotate 90 --blur 1.5 --timecode`，360f） | **1.93 s (187.3 fps)** | 6.15 s (58.5 fps) | **3.18×** | 1 个 GPU 通道，100% 零拷贝，实时走字 HUD |
| `run --vcodec prores` 1080p60 → Apple ProRes 422（`apcn`，360f） | **0.73 s (498.6 fps)** | 8.06 s（`prores_ks`） | **11.06×** | 硬件 ProRes ASIC，0 错误 |
| `run --vcodec av1` 4K60 HDR10 → 1080p AV1（p8/crf32，480f） | **4.90 s (98.2 fps)** | 11.44 s (41.9 fps) | **2.33×** | 动态 `dlopen` SVT-AV1 + `dav1d` 验证 |
| `run --lut 33³ --overlay logo.png --burn-sub cjk.srt` 4K60→1080p（480f） | **3.22 s (149.3 fps)**（`2.57 s` @ `j=4`） | N/A（默认无 `libass`） | **3.5×+** | 1 个 GPU 通道，100% 零拷贝，CJK 字幕已验证 |
| `package` 4K60 HDR10 → 1080p+720p+480p+AAC CMAF/HLS（480f） | **4.51 s (106.6 src fps)** | 25.74 s (18.6 src fps) | **5.71×** | 单解码扇出，`master.m3u8` 0 错误 |
| `serve --http` + `pull`（HLS CMAF 7 分片 → Faststart MP4） | **20.3 ms**（`206` Byte-Range） | — | 纯 Xu HTTP | 音视频混流，0 FFmpeg 错误 |
| `scenes`（1080p HEVC 3 场景切换检测 + 3 张 RGB PNG 封面） | **245.4 ms (1137.4 fps)** | 424.4 ms（`scdet`，无 PNG） | **1.73×** | 精确切点 `(0, 3.0, 6.0, 9.0s)` + 3 张封面 |
| `quality` 1080p60 PSNR + 8×8 SSIM（300f，10 线程 + 硬件 VT） | **494.7 ms (611.1 fps)** | 670.0 ms (447.7 fps) | **1.35×** | `\|ΔPSNR\| = 0.00 dB`，`\|ΔSSIM\| = 0.0043` |
| `loudness` BS.1770-4 / EBU R128（10s WAV / AAC MP4） | **21.3 ms** / **28.5 ms** | 89.2 ms / 76.9 ms | **4.18× / 2.70×** | `\|ΔI\| = 0.00 LU`（WAV）/ `0.01 LU`（AAC） |
| `silence` RMS 静音检测器（8s 立体声 WAV） | **10.0 ms** | 46.6 ms | **4.68×** | 精确匹配 2 段 `[2.0–3.5s, 5.5–7.0s]` |
| `qc` 广播级自动质检评分卡（`--ref` + `--target-lufs -14`） | **1.38 s**（`PASS`） | — | 单命令完成 | Faststart + CICP + `-14.00 LUFS` + `PSNR 48.4 dB` |
| `mix` 自动闪避 BGM + 响度归一化 `-14` + AAC + 零拷贝视频（9s） | **219.8 ms** | 512.9 ms | **2.33×** | `-14.01 LUFS`，`-14.0 dB` 闪避，`h264+aac`，0 错误 |
| `trim --remove-silence`（9s 人声片段，2 段静音） | **23.4 ms**（零拷贝）/ **1.99 s**（`--accurate`） | 2.17 s（两步法） | **92.8× / 1.09×** | `9.00s -> 7.06s` / `6.49s`，10ms 交叉淡入淡出，0 错误 |
| `run --reframe 1080x1920 --bg-blur 20`（1080p60 → 9:16 虚化，360f） | **2.15 s (167.6 fps)** | 4.09 s（VT+gblur） | **1.90×** | 1 个 GPU 通道，100% 零拷贝，HEVC+AAC，0 错误 |
| `gif`（1080p60 → `480×270` 12fps 4s 动态 GIF89a，49f） | **277.3 ms**（`562.9 KiB`） | 660.0 ms（两遍法） | **2.38×** | 纯 Xu 中位切分 + Bayer + LZW，0 错误 |
| `serve --rtmp` + `push` / `ffmpeg -f flv`（120v/189a → MP4 + HLS） | **26.9 ms**（`536 Mbps`）/ **58.5 ms**（FFmpeg） | — | 纯 Xu RTMP | 100% 兼容 FFmpeg RTMP，MP4 + CMAF HLS 0 错误 |
| `compose --mode pip`（双路 1080p60 H.264+HEVC + SDF 圆角） | **1.61 s (186.7 fps)** | 1.70 s（普通叠加） | **1.05×** | 100% 零拷贝，1 个 GPU 通道 + SDF 圆角/阴影 |
| `compose --mode hstack / xfade / wipe`（3840×1080 与 540f 转场） | **2.80 s** / **2.69 s**（`201 fps`） | 2.92 s / 2.79 s | **1.04×** | 零拷贝 GPU + 等功率 AAC 音频交叉淡入淡出 |
| `batch`（6× 1080p→720p HEVC+AAC + 1 项隔离失败，3 个 M:N Worker） | **1.36 s (265.3 agg fps)**（跳过 `4.1 ms`） | 2.36 s（循环） | **1.73×** | 单文件错误隔离 + `--skip-existing` |
| `waveform`（1280×360 广播级立体声 Peak+RMS + LUFS PNG） | **34.5 ms**（`13.5 KiB`） | 42.6 ms（`showwavespic`） | **1.24×** | 100% 纯 Xu PNG + BS.1770-4 指标，0 错误 |
| `speed --rate 2.0`（1080p H.264+AAC 6s → 2× 变速保调） | **51.6 ms**（`0.5×`: `117.9 ms`） | 687.8 ms（`setpts+atempo`） | **13.32×** | 零拷贝视频，纯 Xu WSOLA 精确 `440 Hz`，0 错误 |
| `tag`（5 项 UTF-8 标签 + PNG `covr` + 3 项 `chpl` 章节 + `tx3g` 字幕） | **7.7 ms**（`--auto-chapters`: `148.0 ms`） | 42.2 ms（无章节） | **5.45×** | 100% 通过 `ffprobe` 与 `xum probe` 校验，0 错误 |
| `extract`（`covr` PNG / `tx3g`→SRT / WAV `-14 LUFS` / M4A） | **2.6 ms** / **2.7 ms** / **30.8 ms** / **53.0 ms** | — | 零拷贝 | 字节一致 PNG、UTF-8/CJK SRT、`-14.00 LUFS` |
| `frames`（1080p → 640w PNG 序列：`--keyframes` / `--fps 2`） | **170.7 ms**（6 IDR）/ **232.7 ms**（12f） | 229.0 ms（`fps=2`） | **1.34× / 0.98×** | VideoToolbox RGB24 + M:N 10 核纯 Xu PNG |
| `enhance --preset podcast`（STFT 降噪 + EQ + 压缩 + `-16 LUFS`，6s MP4） | **203.1 ms** | 355.0 ms（`afftdn+comp+loudnorm`） | **1.75×** | **`+11.9 dB` 信噪比提升**、`-16.00 LUFS`、零拷贝视频 |
| `slideshow`（3 张 PNG → 1080p30 Ken Burns + 叠化 + AAC，180f） | **1.09 s (165.3 fps)** | 4.71 s（`zoompan`，无叠化） | **4.30×** | Metal GPU NV12 + VideoToolbox HEVC，0 错误 |
| `encode-seq`（15 张 PNG → 1080p15 HEVC） | **405.1 ms** | 494.8 ms | **1.22×** | M:N 10 核纯 Xu PNG 解码 + VT HEVC |
| `fingerprint` / `dedup`（1080p H.264 vs 480p HEVC + 子片段 + 3 文件查重） | **232.0 ms**（3 文件 M:N） | N/A（FFmpeg 无此功能） | 原生支持 | 跨编码 **95.3%**，`2.00s` 子片段 **99.5%** |
| `package --dash`（统一 CMAF HLS `master.m3u8` + DASH `manifest.mpd`） | **1.03 s (176.0 src fps)** | — | 单通道双清单 | 严格 XML 合规 + 全部 CMAF 轨道 0 FFmpeg 错误 |
| `cropdetect` + `run --auto-crop`（1080p 上下黑边 → `1920×800` HEVC） | **137.2 ms** / **711.6 ms**（单命令） | 798.9 ms（两步法） | **1.12×** | 自动精准检测并裁剪 `0:140:1920:800` |
| `spectrogram`（1280×512 Inferno STFT PNG，M:N 10 核 FFT） | **59.9 ms**（`56 KiB`） | 63.8 ms（`showspectrumpic`） | **1.07×** | 100% 纯 Xu 10 核 FFT + PNG + dB 图例 |
| `reverse` / `--boomerang`（O(1-GOP) 720p30 + AAC，90f / 179f） | **547.2 ms** / **849.2 ms (212 fps)** | 437.9 ms（O(N) 内存） | O(1-GOP) 内存 | 最多缓冲 30 帧，第 0 帧验证已倒序，0 错误 |
| `sprites`（进度条雪碧图 `sprites.png` + `sprites.vtt` `#xywh=`） | **130.3 ms** | N/A（FFmpeg 无此功能） | 原生支持 | 兼容 Video.js / Vidstack 的 WebVTT `#xywh=` |
| `compose --mode chromakey`（双路 1080p60 绿幕 + 去溢色，240f） | **1.35 s (178.2 fps)** | 4.02 s（`chromakey+overlay`） | **2.97×** | 100% 零拷贝 Metal GPU，干净抠像，0 错误 |
| `stabilize`（2 阶段光流 + 高斯平滑 + GPU 缩放/平移，120f） | **571.3 ms (212.5 fps)** | N/A（无 `libvidstab`） | 原生支持 | 抖动 `14.8px -> 0.4px`（**`-97.0%`**），音频零拷贝 |
| `pitch --semitones 12`（440Hz → 880Hz，时长不变，视频零拷贝） | **47.5 ms** | 62.7 ms（`asetrate+atempo`） | **1.32×** | 精确 `880 Hz`，时长 `4.07s`，视频零拷贝 |
| `highlights`（`--auto-top 2` 能量检测 / `--ranges` 零拷贝） | **28.9 ms** / **7.2 ms** | N/A（多步骤） | 原生支持 | 精确选中高能峰值片段，0 FFmpeg 错误 |
| `run --redact`（1080p60 马赛克 + 9×9 模糊 + 纯色遮罩，240f） | **1.32 s (182.8 fps)** | 1.34 s（`filter_complex`） | **1.01×** | 100% 零拷贝 1 个 GPU 通道，模糊 `-75%`，马赛克 `-90%` |
| `spatial`（`--karaoke` / MP4 零拷贝视频 + 混响 + 声像 + 展宽） | **33.3 ms** / **46.6 ms** | — / 111.7 ms | **2.39×** | 卡拉 OK 中置人声衰减 **`-38.3 dB`**，视频零拷贝 |
| `generate`（1080p30 5s SMPTE HD 彩条 + 1 kHz 音调 HEVC+AAC） | **875.1 ms (172.7 fps)** | 1.02 s（`lavfi`） | **1.17×** | 精确 150f + 48kHz 音频（`grid --sync` 0 错误） |
| `bitrate`（1080p60 240f 码率分析 / + 1280×440 PNG 图表） | **3.9 ms**（核心 `0.17 ms`）/ **46.0 ms** | 73.7 ms（`ffprobe`） | **18.89×** | 比特精确 `6,185,445 B`，GOP/突发性 + PNG 图表 |
| `run --denoise 0.85 --temp 0.45`（+ `--grain`，1080p60 180f） | **1.08 s (167.3 fps)** / **1.07 s (169.6 fps)** | 2.62 s（`bilateral+ct`） | **2.42×** | 100% 零拷贝，噪声标准差 `-72.9%`，暖色温已验证 |
| `sub`（SRT → ASS → VTT → JSON + 平移 + 重叠钳制 + CJK） | **5.0 ms** | — | 纯 Xu | 0 重叠，80ms 间隙合并，UTF-8/CJK 无损 |
| `scopes`（1800×600 亮度波形 + RGB 分量 + 矢量示波器 PNG） | **221.9 ms**（`52 KiB`） | 多滤镜图 | 原生支持 | 精确 IRE（`38.0 / 1.9 / 100.0`）+ 饱和度 `51.5%` |
| `grid`（4× 720p30 → 1080p30 2×2 四分屏 HEVC + 零拷贝 AAC） | **695.6 ms (130.4 fps)** | 641.3 ms（`xstack`） | **130 fps** | 单命令 2×2 四分屏，零拷贝 AAC，0 解码错误 |
| `master`（5 段 EQ + `-14 LUFS` + `-1 dBTP` 砖墙 + 零拷贝 MP4） | **42.4 ms**（WAV）/ **72.0 ms**（MP4） | 260.0 ms（`loudnorm+alimiter`） | **3.61×** | 精确 `-1.08 dBTP` 上限（`4.0 dB` GR），视频零拷贝 |
| `lutgen`（`33³` Kodak 2383 `.cube` 35,937 项 → GPU `--lut`） | **25.3 ms**（`970 KiB`） | N/A | 纯 Xu | 100% 符合 Adobe `.cube` 规范，已在 Metal `MTLTexture3D` 验证 |
| `split`（`--every 2s` / `--by-chapters` 零拷贝 Faststart MP4） | **5.6 ms** / **6.9 ms** | 29.9 ms（`-f segment`） | **5.38×** | 独立 Faststart MP4 片段，0 FFmpeg 解码错误 |
| `fix`（零拷贝非 faststart `moov` 前移 + BT.709 CICP 修复） | **4.9 ms** | — | 零拷贝 | `faststart: False -> True`，补全 BT.709 CICP，0 错误 |
| `beats`（8s 128 BPM 曲目速度 + 17 拍 / 5 小节 + 章节导出） | **12.1 ms** | N/A（FFmpeg 无此功能） | 原生支持 | **`127.74 BPM`**（`100%` 置信度，`±0.26 BPM` 误差） |
| `loop`（零拷贝 2s × 4 → 8s Faststart MP4，240f + AAC） | **6.0 ms** | 33.8 ms（`-stream_loop`） | **5.60×** | 精确单调 8.0s 时间线，0 FFmpeg 解码错误 |
| `animate`（GPU Ken Burns + 0.5/0.5s 黑场与音频淡入淡出，60f） | **473.7 ms (128.3 fps)** | 362.1 ms（`zoompan`） | GPU 原生 | 精确淡入淡出曲线（`luma 0.0 -> 99.8 -> 0.0`），0 错误 |
| `audit`（M:N 4 文件目录健康审计 + HTML 看板） | **4.7 ms**（`2.8 KiB` HTML） | N/A | M:N 零拷贝 | 精准检出 `NON_FASTSTART`，PASS=3 / WARN=1 |
| `stems`（3s 立体声 WAV：`vocals/bass/inst` / Fitzgerald `hpss`） | **65.4 ms** / **178.6 ms** | N/A（FFmpeg 无此功能） | 纯 Xu STFT | 比特精确代数求和误差：**`-155.6 dB` / `-191.9 dB`** |
| `slate`（1080p30 4s SMPTE 倒计时片头 + 1 帧 2-pop） | **949.2 ms (128.1 fps)** | N/A（自定义脚本） | GPU 原生 | 精确 120f + 1 kHz SMPTE 2-pop 闪帧与蜂鸣，0 错误 |
| `filmstrip`（35mm 6 格 `1496×188` / 色彩条形码 `1440×360` 90f） | **177.5 ms** / **168.6 ms** | N/A | 硬件 VT + PNG | 35mm 齿孔 + 90 切片 DNA 条形码 + 十六进制色板 |
| `fps`（720p 30→60fps Metal GPU `--mode blend`，180f + 零拷贝 AAC） | **735.0 ms (246.9 fps)** | 685.6 ms（`minterpolate`） | 4.1× 实时 | 乒乓 16 环 Metal GPU 混合，零拷贝 AAC，0 错误 |
| `key`（3.2s 和声进行 WAV：Am `8A` / Cmaj `8B`） | **10.0 ms** / **9.6 ms** | N/A（FFmpeg 无此功能） | 纯 Xu FFT | 精确 `A minor (8A)` 与 `C major (8B)` + 12 维色度 |
| `anomalies`（720p30 150f 黑帧 + 静帧 + 5 Hz PSE 闪烁） | **136.4 ms (1,151 fps)** | 187.0 ms（`black+freeze`） | **1.37×** | 检出全部 3 项异常（`black=1, freeze=1, flash=1`，`FAIL`） |
| `visualizer`（音频 → 720p30 HEVC+AAC `bars` 96f / `ring` 60f） | **525.6 ms (184.4 fps)** / **358.7 ms (169.6 fps)** | N/A（自定义滤镜） | GPU 原生 | 48 频段 STFT + 峰值保持帽 + 节拍光晕，0 解码错误 |
| `mux`（零拷贝 V + A + SRT `tx3g` + `100ms` 延迟 + `--shortest`） | **9.1 ms** | 31.5 ms（`-c copy`） | **3.47×** | 3 轨（`video+audio+tx3g`）经 `ffprobe` 验证，0 错误 |
| `sync`（GCC-PHAT `+275.0 ms` 偏移检测 / 单命令对齐 MP4） | **12.4 ms** / **37.6 ms** | N/A（FFmpeg 无此功能） | 纯 Xu FFT | **`0.00 ms` 误差**（`200.2σ` PSR），**`-0.0 ms` 残差** |
| `compare`（720p30 105f `wipe` / `sbs` + 零拷贝 AAC） | **484.7 ms (219.4 fps)** / **446.0 ms (238.0 fps)** | 复杂 `filter_complex` | GPU 原生 | 动态分割线 + A/B 徽章，零拷贝 AAC，0 错误 |
| `chapterize`（3 场景视频 → `chpl` + YT / 7s 播客静音 → YT） | **90.0 ms** / **6.6 ms** | N/A | 原生支持 | 精确嵌入 3 个章节并输出 YouTube 时间戳 |
| `inspect`（零拷贝 28-atom ISOBMFF 树 + 15-GOP `I/P/B` 映射） | **2.3 ms**（核心 `0.08 ms`） | N/A（`ffprobe` 无 Box 树） | 零拷贝 | 精确 `moov`/`mdat` 偏移、封装开销 %、GOP 模式 |
| `timeline`（3 片段 JSON EDL + `xfade` + `fade` + 闪避 BGM + `-14 LUFS`） | **746.5 ms (146.1 fps)** | 复杂 `filter_complex` | GPU NLE | 精确 108f + 2 个 GPU 转场 + BGM 闪避，0 错误 |
| `voice`（广播级高通 + EQ + 6.5kHz 去齿音 + `-16 LUFS`，零拷贝 MP4） | **31.0 ms**（WAV）/ **37.3 ms**（MP4） | 88.8 ms（`hp+eq+comp+ln`） | **2.38×** | **`10.8 dB` 去齿音 GR**，精确 `-16.00 LUFS`，视频零拷贝 |
| `studio`（纯 Xu HTTP/1.1 Web 媒体工作台 + REST API + 路径沙箱） | **实时 HTTP UI + 5 API** | N/A | 零依赖 | `/` UI + `/api/*` JSON + 拦截 `400` 路径穿越 |
| `selftest`（7 大子系统全栈进程内硬件 + DSP 自检） | **160.8 ms**（核心 `155.9 ms`） | N/A | 原生支持 | **7/7 PASS**（GPU、插件、R128、Key、Sync、De-ess、LUT） |
| `tracks`（5 轨零拷贝 `1V+2A+2S` / 6 轨 `1V+3A[eng/jpn/zho]+2S`） | **49.8 ms** / **386.1 ms** | 73.4 ms（5 轨） | **1.47×** | 全部 6 轨与 ISO-639-2 标签经 `ffprobe` 验证，0 错误 |
| `banner`（720p30 75f 动态毛玻璃下三分之一横幅 + 零拷贝 AAC） | **505.4 ms (150.8 fps)** | 复杂 `drawbox+text` | GPU 原生 | 三次缓动滑入/淡出 + 56 叠加帧，0 解码错误 |
| `audio-qc`（纯净母带 `PASS` vs 直流+削波+反相 `FAIL`） | **7.4 ms** / **6.1 ms** | 多滤镜图 | 纯 Xu DSP | 检出全部 5 项缺陷（`3,520` 次削波连续段，相位 `-1.0`） |
| `studio v2.1`（7 页签 SVG 码率/色度 UI + 8 个实时 REST API） | **实时 HTTP + SVG** | N/A | 零依赖 | `/`, `/api/bitrate`, `/api/audio-qc`, `/api/anomalies` 正常 |
| `podcast`（双人对话 + Dugan 交叉门限 + 闪避 BGM → M4A） | **41.0 ms** | 复杂 `sidechain+amix` | 纯 Xu DSP | 精确 **`-16.00 LUFS`**，**`50.0%`** 串音受控，`audio-qc PASS` |
| `layout`（720p30 60f `dual-card` / `streamer` / 3 机位 `triptych`） | **355.1 ms (171 fps)** / **362.6 ms** / **335.6 ms (181 fps)** | 复杂 `filter_complex` | GPU 原生 | SDF 圆角卡片 + 边框，零拷贝 AAC，0 错误 |
| `hash`（零拷贝 FIPS 180-4 SHA-256 文件与基本流哈希） | **3.3 ms**（核心 `0.48 ms`） | 136.8 ms（`framemd5`） | **41.33×** | 与 Python `hashlib` 一致；重封装不变 `media_identical=True` |
| `sub-merge`（双语 EN+ZH SRT→ASS v4+ 含 UTF-8 CJK 换行） | **2.9 ms** | N/A | 纯 Xu | 2 组对齐双样式字幕（`1,094 B`），`wrapped=2` |
| `timelapse`（720p30 180f：`6×`+3f 拖尾+AAC / `--keyframe-fast`） | **559.4 ms** / **209.9 ms** | 复杂 `tblend+setpts` | GPU + IDR | 30f 平滑拖尾 + 12 IDR 帧（0 P/B 解码），0 错误 |
| `beatcut`（120 BPM WAV + 2 片段 → 4 个节拍锁定 GPU `xfade` 切点） | **780.5 ms (155.4 fps)** | N/A | 端到端 | 精确锁定 `120.0 BPM`，120f H.264+AAC faststart，0 错误 |
| `colormatch`（内存直传 33³ 3D LUT + 100% 零拷贝 Metal，M25 优化） | **492.3 ms (164.3 GPU fps)** *（原 982 ms）* | N/A | **相比 M23 提速 2.00×** | Lab 距离 `1.619 -> 0.310`（**`-80.9%`**），0 磁盘 LUT 往返 |
| `captions`（720p30 90f 动态卡拉 OK 胶囊 + 零拷贝 AAC） | **367.2 ms (248.4 fps)** | 复杂 ASS/Python | GPU 原生 | 12 词/4 组，75 字幕帧，零拷贝 AAC，0 错误 |
| `stream-check`（实时 HTTP CMAF HLS 3 档位 / 16 请求 vs 损坏流） | **4.5 ms**（`PASS`）/ **2.0 ms**（`FAIL`） | N/A | 纯 Xu HTTP | 平均 TTFB `0.14 ms`，**`182.8 Mbps`**，RFC 8216 + CMAF 已验证 |
| `fx`（1080p30 90f `cyberpunk` M25 Y-Sobel+去重冷启动 / `MTLBinaryArchive` 热缓存） | **127.9 fps (740 ms)** / **168.2 fps (572 ms)** | 复杂 `filter_complex` | **相比 M24 提速 1.90×** | 100% 零拷贝 Metal，冷启动节省 **168 ms**，0 错误 |
| `fx`（1080p30 90f：`promist` / `cinema35mm` / `pop-halftone` / `music-pulse` 律动） | **138.0** / **130.5** / **136.7** / **129.7 fps** | N/A | 100% 零拷贝 | 16 抽头斐波那契光晕 + 实时 180Hz 底鼓 GPU Uniform，0 错误 |
| `fx`（4K `3840×2160` 60f：0 抽头风格化 vs 27 抽头重型堆叠） | **47.6 fps** / **46.9 fps** | CPU 滤镜图 | 100% 零拷贝 | 受单会话 VT 编解码器限制（GPU 抽头增幅 `<1.5%`），0 错误 |
| `compose` GPU 转场（720p H.264+HEVC `iris` / `zoom` / `glitch-cut`） | **165.1** / **228.1** / **230.6 fps** | 复杂 `xfade` | 100% 零拷贝 | 双 IOSurface Metal + 等功率音频交叉淡入淡出，0 错误 |
| `banner`（CJK/EN 100% 零拷贝 CoreText + GPU 滑入：1080p30 / 4K30，M26） | **171.4 fps (564 ms)** / **54.3 fps (1.13 s)** | 复杂 `drawbox+text` | 100% 零拷贝 | 0 逐帧重光栅化，毛玻璃 CJK 铭牌，0 错误 |
| `fx --preset hollywood`（3 通道 FP16 13×13 `bloom-hq`：1080p 热缓存 / 4K） | **173.6 fps (547 ms)** / **50.0 fps (1.23 s)** | 多通道 CPU 模糊 | **100% 零拷贝** | 快于单通道 `promist`（`172.5 fps`），无星芒伪影，0 错误 |
| `captions`（CJK/EN 100% 零拷贝并行 CoreText：1080p30 / 4K30，M27） | **157.8 fps (606 ms)** / **50.4 fps (1.22 s)** | 复杂 ASS/libass | **相比 M26 提速 +59%** | GCD 并行字幕预烘焙，100% 零拷贝 Metal + AAC，0 错误 |
| `compare`（100% 零拷贝双 GPU + `MTLBinaryArchive`：1080p 热缓存 / 4K，M28） | **159.9 fps (567 ms)** / **44.3–49.7 fps** | 复杂 `filter_complex` | **相比 M27 提速 1.92×** | 双管线归档缓存每次节省 **519.9 ms**，100% 零拷贝 |
| `fx --preset arcane-cel`（2 通道全分辨率 `RGBA16F` `oil->cel`：1080p / 4K，M28） | **174.0 fps (551 ms)** / **48.8 fps (1.27 s)** | 多通道 CPU 滤镜 | 100% 零拷贝 | 单 CommandBuffer 内真 2 通道 `RGBA16F` 乒乓，0 错误 |
| `fx`（1080p30 90f M28：`arcade-crt` / `matrix-code` / `datamosh` / `stage-spot`） | **135.8** / **138.0** / **141.0** / **141.4 fps** | N/A | 100% 零拷贝 | 曲面 CRT、代码雨、数据故障与聚光灯，0 错误 |
| `layout`（100% 零拷贝双 GPU：1080p `dual-card` / 4K `streamer`，M28） | **158.1 fps (573 ms)** / **45.0 fps (1.34 s)** | 复杂 `filter_complex` | 100% 零拷贝 | SDF 圆角卡片 + 边框 + 零拷贝 AAC，0 错误 |
| `compare` 与 `layout` + CoreText CJK 标签（1080p 热缓存 / 4K SBS / 4K dual-card，M29） | **153.6 fps (592 ms)** / **47.6 fps** / **50.8 fps** | 复杂 `filter_complex` | **100% 零拷贝** | 原生 CJK 毛玻璃胶囊 + 强调边框，0 解码错误 |
| `visualizer`（100% 零拷贝 Metal GPU 程序化 + CJK HUD：1080p `bars`/`ring` / **4K `wave`**，M29） | **159.6** / **162.4** / **53.6 fps (1.68 s)** | N/A | **100% 零拷贝** | 0 CPU 像素操作，原生 4K 锐利 SDF + CJK HUD + AAC，0 错误 |
| `timelapse`（100% 零拷贝 Metal `RGBA16F` 拖尾：1080p 6×+3f+AAC / IDR / **4K 3×+3f**，M29） | **337.0 ms** / **228.4 ms** / **803.9 ms** | 复杂 `tblend+setpts` | **100% 零拷贝** | 1080p GPU 比旧版 720p CPU 快 `1.66×`，0 错误 |
| `fx`（1080p30 90f 热缓存 M29：`hypno-tunnel` / `predator-hud` / `watercolor-art` 2p / `blockbuster`） | **161.9** / **168.1** / **165.4** / **173.3 fps** | N/A | **100% 零拷贝** | 40 VFX / 30 预设，**40/40** GLSL+WGSL 对齐（0 桩） |
| `grid` 与 `layout --template triptych`（100% 零拷贝 Metal：4 机位 1080p / 4 机位 4K / 3 机位 4K CJK，M30） | **154.8 fps (585 ms)** / **52.9 fps** / **52.7 fps** | 复杂 `xstack` | **100% 零拷贝** | 模块化 `xum_metal_grid.m`（2–9 机位），SDF 边框 + CJK 标题 |
| `fx` N 通道 `RGBA16F` 乒乓（3 通道 `anime-action` 1080p/4K 与 4 通道自定义 1080p 热缓存，M30） | **167.9 fps (572 ms)** / **46.6 fps** / **165.9 fps** | 多通道 CPU | **100% 零拷贝** | 单 CommandBuffer 最多 4 个全分辨率 `RGBA16F` 通道，0 同步 |
| `fx`（1080p30 90f 热缓存 M30：`shuimo` 2p / `sketchbook` / `cinema-bokeh` / `night-glint` / `outrun`） | **170.6** / **167.8** / **167.0** / **166.9** / **168.9 fps** | N/A | **100% 零拷贝** | 46 VFX / 36 预设，**46/46** GLSL+WGSL 对齐（0 桩） |
| `visualizer`（sunset HUD）与 `timelapse`（`exp` / `max` 星轨 4f 热缓存，M30） | **143.9 fps (421 ms)** / **304.6 ms** / **304.8 ms** | 复杂滤镜 | **100% 零拷贝** | 主题同步 CJK HUD + 指数衰减与峰值保持拖尾 |
| `fps --mode flow`（100% 零拷贝 Metal 双向光流：1080p / **4K** 30→60，M31） | **175.4 fps (1.04 s)** / **52.5 fps (2.29 s)** | CPU `minterpolate` | **100% 零拷贝** | 摇摄奇数帧 PSNR **`27.18` vs `24.19 dB`**（对比 blend **`+2.99 dB`**） |
| `animate` 与 `stabilize` Pass 2（100% 零拷贝 Metal：1080p / **4K** `animate` 与 720p `stabilize`，M31） | **150.3 fps** / **46.8 fps** / **224.2 fps (409 ms)** | CPU `zoompan` | **100% 零拷贝** | `stabilize` 抖动 **`-98.4%`**（总耗时比 CPU P2 快 `1.40×`） |
| `grid --fit cover\|contain`（混合 16:9 + 9:16 100% 零拷贝 Metal 热缓存，M31） | **174.9 fps** / **184.1 fps** | 复杂 `scale+pad` | **100% 零拷贝** | 像素级验证宽高比保持（`pillarbox G=16`、`center G=194`） |
| `fx`（1080p30 90f 热缓存 M31：`cinestill800` / `sunbeams`(2p) / `rainy-window`(2p) / `stained-glass`(2p) / `holo-lidar` / `xpro-90s`） | **169.5** / **165.8** / **165.7** / **165.8** / **162.5** / **168.8 fps** | N/A | **100% 零拷贝** | 52 VFX / 42 预设，**52/52** GLSL+WGSL 对齐（0 桩） |
| `slate`（100% 零拷贝程序化 Metal + CoreText CJK + 2-pop：1080p 4s / **4K 3s** 热缓存，M32） | **174.8 fps (691 ms)** / **53.6 fps (1.68 s)** | N/A（自定义脚本） | **相比 CPU 提速 1.37×** | 原生矢量 CJK/数字 + 雷达 + SMPTE 彩条，0 错误 |
| `reverse` / `--boomerang`（100% 零拷贝 O(1-GOP) Metal NV12：1080p / boom / **4K**，M32） | **151.5 fps (598 ms)** / **175.9 fps** / **46.9 fps** | O(N) CPU 内存 | **100% 零拷贝** | 精确倒序（`luma 255->0`），O(1-GOP) 显存，0 错误 |
| `timeline`（100% 零拷贝流式 Metal NLE：1080p+4K 混合 3 片段+BGM / **4K `spin`**，M32） | **162.1 fps (708 ms)** / **51.1 fps (1.47 s)** | 复杂 `filter_complex` | **100% 零拷贝** | O(transition) 显存尾部，**8 种 GPU 转场**，`-14 LUFS` |
| `fx`（1080p30 90f 热缓存 M32：`frozen-ice` / `glitch-sort` / `bronze-relief` / `aerochrome` / `nvg-ops` / `led-wall`(3p)） | **168.8** / **168.0** / **172.4** / **167.8** / **170.7** / **166.6 fps** | N/A | **100% 零拷贝** | 58 VFX / 48 预设，**58/58** GLSL+WGSL 对齐（0 桩） |
| `reverse`（300 帧、1 个 IDR `-g 600` 无上限 burst-mode 零拷贝 Metal，M33） | **280.6 fps (1.07 s)** | O(N) CPU 内存 | **0 死锁** | 安全突破 256-GOP 上限，`100%` 零拷贝，亮度 `255→0` |
| `fps --mode flow`（真 4× 高斯金字塔 `8×8` 光流：32 px/f 甩镜 / 1080p / **4K**，M33） | **+6.19 dB** / **177.2 fps** / **52.5 fps** | 12–18 fps（`minterpolate`） | **10–14×** | `29.19 vs 23.00 dB`（32px/f）与 `27.18 vs 24.19 dB`（12px/f） |
| `stabilize`（全 GPU 异步 Pass 1+2：720p / 1080p / **4K**，M33） | **222.4** / **139.2** / **44.6 fps** | N/A（无 `libvidstab`） | **100% 零拷贝** | 4K CPU 内存流量减少 `576×`，抖动 `-98.4%`（720p），音频零拷贝 |
| `timeline`（PTS 区间直达音频：30s 源 → `24-28s` GPU `burn`，M33） | **234.5 fps (453 ms)** | 全文件解码 | **O(clip) 音频** | 跳过 >85% 无关音频包，`100%` 视频零拷贝 |
| `timelapse --trails 3`（10-bit HDR10 `P010` BT.2020/PQ HEVC Main10，M33） | **93.9 fps (325 ms)** | 复杂 `tmix+x265` | **100% 零拷贝** | `ffprobe` 验证 `yuv420p10le`、`bt2020`、`smpte2084` |
| `fx`（1080p30 75f 热缓存 M33：`jj-optics`(2p) / `video-synth` / `spider-comic`(2p) / `star-holo`(3p) / `luxury-gold`(2p) / `saving-silver`） | **158.3** / **156.2** / **155.0** / **161.1** / **161.8** / **157.9 fps** | N/A | **100% 零拷贝** | **64 VFX / 54 预设**，**64/64** GLSL+WGSL 对齐（0 桩） |
| `stabilize`（全 GPU 3-DoF X/Y + Roll：720p 热缓存 / 1080p HDR10 `P010`，M34） | **213.8 fps (427 ms)** / **131.7 fps** | N/A（无 `libvidstab`） | **100% 零拷贝** | X/Y **`-97.0%`**（`19.6→0.58px`），Roll **`-97.6%`**（`1.76→0.04°`），HDR10 正常 |
| `fps flow` 与 `animate`（10-bit HDR10 `P010` BT.2020/PQ 1080p，M34） | **163.4–165.8 fps** / **133.7–137.2 fps** | CPU 10-bit 滤镜 | **100% 零拷贝** | `ffprobe` 验证 `yuv420p10le`、`bt2020`、`smpte2084` |
| `reverse` 与 `timeline burn`（10-bit HDR10 `P010` BT.2020/PQ 1080p 热缓存，M34） | **127.4 fps (475 ms)** / **146.4 fps (537 ms)** | 复杂 `x265` 10-bit | **100% 零拷贝** | `ffprobe` 验证 `yuv420p10le`、`bt2020`、`smpte2084`，0 错误 |
| `fx`（1080p30 75f 热缓存 M34：`rainbow-glass`(2p) / `mosaic-gold`(2p) / `terminal-80s` / `mercury-t1000`(3p) / `desert-mirage` / `gameboy-dmg`） | **161.8** / **159.7** / **158.8** / **158.5** / **158.9** / **159.5 fps** | N/A | **100% 零拷贝** | **70 VFX / 60 预设**，**70/70** GLSL+WGSL 对齐（0 桩） |
| `compose`/`compare`/`layout`（10-bit HDR10 `P010` 双 GPU 1080p 热缓存，M35） | **160.3–178.2** / **140.8–154.7** / **149.8–177.0 fps** | 复杂 10-bit 滤镜 | **100% 零拷贝** | `ffprobe` 验证 `yuv420p10le`、`bt2020`、`smpte2084` + CJK 徽章 |
| `grid`（4 机位）与 `triptych`（3 机位）（10-bit HDR10 `P010` 1080p 热缓存，M35） | **133.9–140.3 fps** / **140.7–151.4 fps** | 多输入 10-bit | **100% 零拷贝** | **100% 全引擎 HDR10 大满贯**（`yuv420p10le/bt2020/PQ`） |
| `stabilize`（12 分块 RANSAC 3-DoF 含 `340×340` 横穿前景遮挡，M35） | **189.8–190.6 fps (478 ms)** | N/A（无 `libvidstab`） | **100% 零拷贝** | X/Y **`-89.7%`**（`17.4→1.8px`），Roll **`-91.0%`**（`2.10→0.19°`） |
| `fx`（1080p30 75f 热缓存 M35：`hex-crystal` / `vhs-damaged` / `van-gogh`(2p) / `synthwave-84`(3p) / `teal-gold` / `cyber-outline`(2p)） | **174.4** / **184.1** / **175.5** / **181.8** / **176.2** / **182.5 fps** | N/A | **100% 零拷贝** | **76 VFX / 66 预设**，**76/76** GLSL+WGSL 对齐（0 桩） |
| `ocr` 与 `smart-thumb`（720p EN+CJK OCR + SRT / 10 采样 AI 封面 PNG，M36） | **1,222.9 ms** 热缓存 / **757.3 ms** | N/A（FFmpeg 无此功能） | **Apple ANE** | 精确识别 `"XUM AI ENGINE 2026"` + `"智能零拷贝"` + SRT；`hero=70.9` |
| `auto-reframe`（16:9→9:16 `1080×1920` SDR / **10-bit HDR10 `P010`**，M36） | **61.2 fps (1.25 s)** / **58.8 fps (1.03 s)** | N/A（多模型） | **100% 零拷贝** | ANE 人脸/显著性 + 高斯运镜，`yuv420p10le/bt2020/PQ`，零拷贝 AAC |
| `auto-redact`（1080p 动态显著目标马赛克，75/75 框，M36） | **60.8 fps (1.24 s)** | N/A（FFmpeg 无此功能） | **100% 零拷贝** | 全 75 帧稳定追踪并脱敏非人脸移动主体 |
| `bg-matte`（1080p 逐帧 ANE 人像抠图：`bokeh` / `remove` / `noir-bg`，M36） | **50.9** / **57.0** / **57.4 fps** | N/A（Python/ONNX） | **100% 零拷贝** | 60/60 ANE 帧，零拷贝 `R8Unorm` 遮罩 → Metal NV12 |
| `audio-events`（4.0s 48kHz 立体声 WAV，ANE `SoundAnalysis` 300 类，M36） | **240.8 ms**（约 16.6× 实时） | N/A（FFmpeg 无此功能） | **Apple ANE** | Top 标签 `[music, keyboard_musical, synthesizer]`，合并时间戳 |
| `digest`（多模态 AI 上下文数据包 + 3×2 接触表 PNG，M36） | **1,003.7 ms**（**`994 B`** JSON） | 多工具串联 | **单次调用** | 探测+HDR+LUFS+场景+OCR+SoundAI+封面 `< 1 KiB` + `64 KiB` 接触表 |
| `serve --mcp --profile core` vs `full`（MCP 2.0 双档位 Schema，M36） | **28 工具（`9.4 KiB`）** vs **140（`58.3 KiB`）** | — | **`-83.8%` Token** | `core` 档下 `tools/call` 仍可路由全部 140 个工具 |
| `coreml`（自定义 3×3 CNN `.mlmodelc`：720p SDR / **1080p HDR10 `P010`**，M37） | **116.2 fps (521 ms)** / **142.4 fps (430 ms)** | N/A（Python/PyTorch） | **100% 零拷贝** | `frame15_MAD=10.21`（RGB 均值守恒），`yuv420p10le/bt2020/PQ` |
| `ocr --langs`（720p 仅 EN / `zh,en` 热缓存对比 M36 4 语加速，M37） | **559.0 ms** / **631.4 ms** | N/A | **相比 M36 提速 `~2×`** | 精确识别 `"XUM AI ENGINE 2026"` + `"智能零拷贝"` |
| `transcribe`（4.63s 语音离线 Whisper `tiny` + SRT/VTT/JSON + `--burn`，M37） | **5.05 s** | 多工具串联 | **单命令完成** | 11/11 词精确匹配 + 1280×720 零拷贝卡拉 OK MP4 |
| `text-edit`（文稿驱动 `--remove-words` `--accurate` GPU+音频剪辑，M37） | **621.7 ms** | 手动 NLE | **Descript 风格** | 干净移除 `"mistake"`（`4.66s → 4.06s`，`-0.60s`），0 解码错误 |
| `verify-edit`（闭环 AI 校验器：PASS vs 损坏片段 RETRY，M37） | **152.8 ms** / **124.4 ms** | 多工具串联 | **AI 闭环就绪** | PASS `100/100` vs RETRY `17/100` + 4 条可执行 `repair_hints` |
| `serve --mcp --profile core` vs `full`（MCP 2.0 v3.8.0 Schema，M37） | **32 工具（`11.2 KiB`）** vs **145（`61.1 KiB`）** | — | **`-81.6%` Token** | `tools/call` 路由全部 145 个工具；`coreml_ane=True` |
| `platform --test-portable` 与 `--inspect-onnx`（Portable C11 桥接，M38） | **3.3 ms**（`MAD=0.842`）/ **4.3 ms** | N/A | **macOS+Linux+Win** | BT.709 `RGB24<->NV12` + 64-bit ONNX `ModelProto`（`ir=8, opset=17`） |
| **Linux ARM64 ELF64 实时 Docker（`ubuntu:24.04`，27 条实时命令，M38）** | **853 ms（27 条命令）**（`4,397 KB` ELF） | N/A | **原生 Linux** | `doctor`/`platform`/`probe`/容器(FFmpeg 0 错误)/11 项 DSP/MCP `33/147` |
| **Windows x64 PE32+ 交叉构建（MinGW-w64 编译 `xum.exe` + 3 `.dll`，M38）** | **6,100 ms** EXE / **1,241 ms** 3 DLL | N/A | **PE32+ AMD64** | `xum.exe` `6,974 KB`；`portable` `111KB/7` + `onnx` `115KB/4` + `audio` `103KB/12` |
| `serve --mcp --profile core` vs `full`（MCP 2.0 v3.9.0 Schema，M38） | **33 工具（`11,523 B`）** vs **147（`61,846 B`）** | — | **`-81.4%` Token** | `tools/call` 路由全部 147 个工具；`xum_platform` + `xum_v39_summary` |
| `onnx`（`ORT v1.26.0` 探测 / 320×180 图像 / 45f HEVC+AAC 视频，M39） | **179.4 ms** / **379.0 ms** / **307.3 ms** | N/A | **实时 ORT 会话** | 图像与 Python ORT 误差 **`0.001`**；视频 `MAD=8.70`，`0` 错误，零拷贝音频 |
| **Linux ARM64 `.so`（`aarch64-gcc`）+ `ubuntu:24.04` 实时 `dlopen()`（M39）** | **783 ms** 3 `.so` / **549 ms** 实机 | N/A | **原生 Linux `.so`** | `portable_bridge=True`、`onnx_bridge_loaded=True`、`imgfx max_diff(mac vs linux)=0` |
| **Windows PE32+ + Wine 10.0 实时探测（`xum.exe` + 3 `.dll`，M39）** | **6,538 ms** EXE / **1,660 ms** DLL / **12.28 s** Wine | N/A | **Wine 10.0 实机** | `xum.exe` `7,086 KB`，DLL 导出 `10/9/12`，Wine `--test-portable` `MAD=0.842` PASS |
| `imgfx`（`crop+noir` C11）与 `ocr --backend tesseract`（`800×240`，M39） | **13.5 ms** / **199.0 ms** | N/A | **macOS+Linux+Win** | `MAD=73.82`（200×150）；Tesseract 5.5.2 精确输出 `"XUM ENGINE 2026"` + SRT |
| `serve --mcp --profile core` vs `full`（MCP 2.0 v4.0.0 Schema，M39） | **35 工具（`12,310 B`）** vs **150（`63,226 B`）** | — | **`-80.5%` Token** | `tools/call` 路由全部 150 个工具含 `xum_onnx`、`xum_imgfx`、`xum_v40_summary` |
| `verify-all`（M16–M41 跨里程碑 26 套件回归） | **363.41 s (26/26 PASS)** | N/A | **三系统实机验证** | **26/26 套件通过**，`299 files / 6,645 decls OK`，**0 警告**，**153 个 MCP 工具** |
| **Portable 视频 1080p 120f（`grade+720p` / `fx noir` / `pass`，M41）** | **181.6 fps** / **152.0 fps** / **176.4 fps** | 202.5 fps（`grade`） | **相比 v4.1 提速 3.42× / 5.31× / 1.68×** | `portable-yuv-direct` 直通、`noir \|R-G\|=0.00`、Linux **`MAD=0.0000`** |
| **Linux ARM64 实时多 GOP 视频与 C11 4K 内核（M41）** | **93.8 fps**（Docker）/ **22.31 ms**（4K 内核） | N/A | **实时 Linux `.so`（`36` 导出）** | 120f `workers=4`、`fx noir` **95.5 fps**、`4K->1080p` CLI **`577.2 ms`** |
| `onnx` 60f 视频、`bg-matte bokeh`（`fast`/`balanced`）与 `loudness`（M41） | **163.9 fps** / **148.8 与 73.2 fps** / **`\|Δ\|=0.03 LU`** | N/A | **零抖动 + 2×2 散景** | ORT 误差 **`0.00012`**，100% 零拷贝 ANE/Metal，`quality PSNR=100.00 dB` |
| **Windows PE32+（`36` 导出）+ MCP `core 36 / 153`（M41）** | **7,294 ms** EXE / **3,515 ms** DLL / **`12,723 B`** MCP | N/A | **`-80.3%` MCP Token** | `xum.exe` `7,284 KB`，`xum_portable_media.dll` `192 KB / 36 exp`，`36 vs 153` |
| **原生 C11 4K 图像编解码（`imgfx` PNG / JPG→PNG / JPEG，M42）** | **149.4 ms** / **93.3 ms** / **118.2 ms** | N/A | **相比 v4.2 提速 6.62× / 9.23×** | `caps=0x7`（`libz`+`turbojpeg`+`mjpeg`），`max_diff=0`，`\|R-G\|=0.000` |
| **NEON 视频与 Direct-YUV `noir`（`grade+720p` / `fx noir` / `run noir`，M42）** | **215.0 fps** / **145.0 fps** / **133.9 fps** | 166.9 fps（`grade+720p`） | **相比 FFmpeg CPU 提速 1.29×** | `filter='portable-yuv-grade'`，`|R-G|=0.00`，ctypes NV12 `MAD=0.931` |
| **Linux ARM64 Docker 4K ImgFX 与视频 + `onnx`/`smart-thumb`/`frames`（M42）** | **189.7 ms**（4K PNG）/ **113.6 ms**（4K JPG）/ **108.5 fps**（`720p`） | N/A | **实时 Linux `.so`（`44` 导出）** | `onnx` img `222.8 ms`（`0.00012`），`smart-thumb` `592.1 ms`，`xum.exe` `44` PE 导出，MCP `36/154` |
| **三系统 Portable 硬件卸载与智能 Worker（`--hw-enc`，M43）** | **177.5 fps**（H.264 HW `noir`）/ **231.6 fps**（HEVC HW `720p`） | 166.9 fps（`grade+720p` CPU） | **相比 FFmpeg CPU 提速 1.39×** | `libavcodec-h264_videotoolbox` / `hevc_videotoolbox`，SW `noir` **134.6 fps**，Linux Docker **`139.5 fps`**（`720p`）/ **`91.2 fps`**（`noir`） |
| **100% 全量通用 C11 PNG（`i64rgba` 零拷贝，M43）** | **17.6–146.4 ms**（`bitrate` **17.6ms**、`spec` **47.9ms**、`wave` **63.2ms**、`scopes` **126.2ms**） | N/A | **13/13 PNG 模块全原生** | `max_diff=0`（`libz`），三端 `.dylib`/`.so`/`.dll` 均含 `46` Portable 导出 |
| **多后端离线 ASR 与 `xum_whisper_bridge`（M43）** | **`faster-whisper`（`small`，16 个单调词）** | 外部 `whisper` CLI | **离线 CTranslate2 INT8** | 三系统 `14` 个 `audio_bridge` 导出，`12/12` C11 `-Werror`，MCP **`36/155`** |
| **紧凑 `image.RGBA8`（`[]u8`）图表与 `@repr("C")` 视频（M44）** | **261.8 fps**（HEVC 720p）/ **9.5–128.3 ms**（8 张 PNG 图表） | N/A | **-8× 内存 / 图表提速高达 2.46×** | `waveform` **25.7ms**、`spectrogram` **26.9ms**、`bitrate` **9.5ms**，Linux **`190.6 fps`**（`720p`）/ **`135.2 fps`**（`noir`），MCP **`36/156`** |
| **纯 Xu `#simd` vs C11 与原生 `f32` 内核（1080p，M45）** | **0.134–0.600 ms**（**108.32 GB/s** RGB→RGBA，**20.74 GB/s** `ssd_u8`） | `quality` Δ=0.05 dB / `-21.78` LUFS | **相比 C11 标量/循环提速高达 2.56×** | `sad_u8` **0.297ms**、`dot_f32` **0.461ms**、`scenes` **102ms**，Linux Docker **`#simd` PASS**，MCP **`36/157`** |
| **无头 `#gpu` 单通道 1080p 计算（`33³` 3D LUT+FX，M46 `v0.1.0`）** | **0.729 ms/f（`1,372.4 fps` 派发）** / **36.6 fps** E2E MP4 | `max_luma_delta = 1` (<=2) | **纯 Xu `#gpu` + 3D LUT + 4 目标着色器** | `test.u11` 实测 Metal 3D LUT + `IOSurface` 通过；Linux ELF64 + Win64 PE32+（`0` 警告）；MCP **`36/158`**（`xum_v50_summary`） |
| **深度 `--ffmpeg` / `--ffprobe` 与 `fc_dag` 桥接（M47 `v0.1.0`）** | **`0.59 ms` DAG 规划** + 42 个 E2E 兼容组 | 传统 CLI 参数 | **直接兼容 + 工作流** | 嵌套 `-filter_complex` DAG、`--ffprobe` JSON/CSV/Flat、FLV/WebP/APNG/AVI/Ogg/fMP4、MP3/FLAC/ALAC/AC3/Vorbis |
| **智能体原生运行时与 3 档位 MCP 2.0（M48 `v0.1.0`）** | **`19` agent（`7.1 KiB`）/ `36` core（`11.9 KiB`）/ `158` full（`63.1 KiB`）** | 原始 CLI / 手写胶水 | **`-88.8%` Schema 字节数** | `deliver`（`--max-size` 求解器）、`workflow` DAG（`0.89 ms` 预演）、`watch`/`find`、`job`、`verify-edit --auto-fix`、`--mcp-http` |


## 已知限制与诚实优化待办

- **M46–M48（`v0.1.0`，`xu-dev` `v0.16.1`）跨平台 `#gpu` 计算、无头回退与硬件边界**：
  - **M46–M48 已落地能力**：无头 `#gpu` 计算（`HeadlessOptions` / `open_headless`）、硬件 `Texture3D`（`33×33×33`）、`ExternalSurfaceDesc`（`EXT_IOSURFACE`/`EXT_DMABUF`/`EXT_D3D12_RESOURCE`）、4 目标统一着色器代码生成（`MSL`、`Vulkan GLSL 450`、`D3D12 HLSL CS 6.0`、`WebGPU WGSL` + `#gpu`）、通用 `--ffmpeg` `fc_dag` + `--ffprobe` + 多格式编解码（`mp3`/`flac`/`alac`/`ac3`/`vorbis`、`webp`/`apng`/`flv`/`avi`/`ogg`/`rtsp`/`udp`）、CoreAudio XPC 不可用时的无头 macOS `libavcodec` AAC 解码/编码回退，以及完整 7 模块 `agent/` 运行时 + 3 档位 MCP（`agent` 19 / `core` 36 / `full` 158），已通过三系统 `xu check`（`362 files / 9,904 decls`）。
  - **诚实的硬件与驱动边界**：
    1. **`#gpu/video` 中的分段外部导入**：`import_external_video_plane` 目前锁定 `IOSurface`（macOS）或映射 `DMA-BUF`（Linux 上 `mmap`）并执行直接指针暂存上传；Windows D3D12 / Linux VA-API / NVIDIA GPU 的实际硬件执行尚无法在这台 Apple Silicon 宿主机上直接运行物理硬件测试。
    2. **进程内 `libwhisper` 与 Wine Rosetta 特性**：当前宿主机未安装 `libwhisper.dylib` / `whisper-cli` / `ggml-*.bin`（`whisper_native=False`），因此实时 ASR 通过离线 `faster-whisper`（`small`）和 `whisper` CLI（`tiny`）执行；Rosetta 下的 Wine 10.0 在模拟执行时仍偶发 GDT 异常。
    3. **上游 `xu v0.16.1` 调用图诊断误报**：`xu check` 在三端目标上均成功退出（`exit 0`），但目前会对 `xu/src/gpu/mod.xu` 中同名包装方法（`Device.backend -> driver.backend`）打印 `unbounded call cycle` 提示。
- **M37 CoreML、ASR 与文稿剪辑边界**：
  - `xum coreml` 当前以零拷贝方式绑定 **图像到图像（`MLFeatureTypeImage` → `MLFeatureTypeImage`）** 的 CoreML 模型（`116–142 fps`）；原始 NCHW/NHWC 浮点张量模型（`MLMultiArray`）则可通过 `xum onnx`（`ORT v1.26.0`，支持 NCHW/NHWC 动态形状）跨平台运行。
  - `xum transcribe` 目前通过子进程调用本地 `whisper` CLI（`~/.cache/whisper/*.pt`，使用可移植 `platform.temp_dir()` 与直接 `os/exec`）离线运行；未来通过 `dlopen` 直接集成原生 C/Metal `whisper.cpp` 或 CoreML Whisper 编码器将消除 Python 启动开销（约 `2–3s`）并将转录速度推升至 `10×+` 实时速度。
  - `xum text-edit` 的剪辑精度受限于 Whisper 词级时间戳对齐精度（`±40–80 ms`），因此在语速极快的连续语音上若不加 `--pad 0.06..0.10`，紧密裁剪偶有擦伤相邻辅音瞬态的可能；`xum verify-edit` 校验的是技术与 OCR 不变量而非语义视觉美感（后者仍需将 `xum digest` 生成的接触表交由 VLM 审阅）。
- **冷启动 ANE OCR 编译耗时与合成测试覆盖范围（M36）**：
  - 首次执行任意新的 `VNRequestTextRecognitionLevelAccurate` 语言组合时会触发一次性的 macOS Vision ANE/Espresso 冷编译（`en` 约 `16.6s`，4 语组合约 `30.8s`），此后所有热运行均稳定降至 **`559–631 ms`**；使用 `--fast` 可跳过此冷启动编译开销。
  - `xum bg-matte`（`VNGeneratePersonSegmentationRequest`）已在合成测试视频上验证 100% 零拷贝端到端运行（1080p `50.9–57.4 fps`），**但**真实人像素材上的发丝边缘光晕保真度以及 `balanced`/`accurate` 质量档在真人视频上的吞吐仍需专门的实拍视觉 QA；此外，`auto-reframe` 与 `auto-redact` 目前仍会两次解码视频（Pass 1 ANE 分析 + Pass 2 零拷贝 Metal 编码），尚未融合为单遍前瞻管线。
- **SDR + HDR10 混合合成色调映射与程序化 HDR10 输出**：当前所有视频到视频 GPU 引擎（`run`、`fx`、`timelapse`、`fps`、`animate`、`stabilize`、`reverse`、`timeline`、`compose`、`compare`、`layout`、`grid`、`auto-reframe`、`auto-redact`、`bg-matte`、`coreml`）在输入 HDR10 源时均端到端保留 10-bit HDR10 `P010` BT.2020/PQ，**但**在 `grid`/`compose`/`timeline` 中将 SDR BT.709 片段与 HDR10 PQ 片段混编时，仅转换 YCbCr 矩阵而未将 SDR 漫反射白逆色调映射至 PQ 尼特（导致 SDR 画面在 PQ 容器中显得过亮）；同时纯程序化生成器（`slate`/`visualizer`/`generate`）默认仍输出 8-bit SDR BT.709。
- **卷帘快门果冻效应与极端前景占优场景的 `xum stabilize`**：带 2D 孔径守卫的 12 分块（`4×3`）RANSAC 可抵御 `340×340` 横穿前景遮挡（`190 fps` 下 X/Y `-89.7%`、Roll `-91.0%`），**但**其建模的是每帧单个全局刚体 `(tx, ty, roll)`，而非逐扫描行 CMOS 卷帘快门畸变（网格/逐行剪切），且当移动前景占据 >60% 的有纹理分块时，RANSAC 仍可能锁定前景。
- **超大单 GOP 显存占用与解析光流 vs 神经光流**：`xum reverse` 的 `burst_mode` 消除了 256 帧死锁，**但**极端的超长单 GOP 4K 流（1 个 IDR 包含 >1,000 帧）显存仍随 GOP 长度线性增长（`O(1-GOP)`，约 12–24 MB/帧）；同理，解析型 4× 金字塔 `8×8` 光流（1080p `177–203 fps` 下 `+6.19 dB`）在极端遮挡消隐和细线视差场景下仍弱于 RIFE/PWC-Net 等神经网络光流。
- **原生 Metal 模块化拆分（`10` 个模块，共 `11,669 LOC`）**：`native/videotoolbox/` 已拆分为 **10 个模块**（`xum_apple_media.m` `1,831`、`xum_metal_vision.m` `1,825`、`xum_metal_coreml.m` `1,555`、`xum_metal_nle.m` `1,201`、`xum_metal_motion.m` `1,158`、`xum_metal_proc.m` `957`、`xum_metal_decode.m` `886`、`xum_metal_grid.m` `886`、`xum_metal_dual.m` `829`、`xum_metal_abr.m` `541` LOC），主转码管线与延时累加器目前仍保留在 `xum_apple_media.m` 内。


## Makefile 里程碑验证目标

```sh
make build         # 构建 6 个宿主机桥接库（Apple Media + Apple AI + Portable + ONNX + AV1 + Audio）与 xum v0.1.0 二进制
make build-linux   # 交叉编译 ELF64 AArch64 xum 与 3 个 Linux .so 桥接库（--target linux-arm64）
make build-windows # 交叉编译 PE32+ x64 xum.exe 与 3 个 MinGW-w64 Windows .dll 桥接库
make check         # 跨 362 个文件 / 9,904 个声明执行 Xu 静态类型 / 借用 / 安全检查
make test          # 运行单元测试 + 畸形容器模糊测试 + M2..M48（compat + agent）测试套件
make verify-all    # 运行 check + build + test + M16..M46 + compat + agent 共 33 套件全量回归
make bench         # M0 FFmpeg 互操作 + framemd5 + probe/remux 基准测试
make bench-m1      # M1 4K60 10-bit HDR10 零拷贝 GPU 融合基准测试
make bench-m2      # M2 M:N GOP 并行、--resume、quality、.xun DSL 与插件基准测试
make bench-m3      # M3 SVT-AV1+dav1d、3D LUT+PNG、ABR CMAF/HLS、--ffmpeg 与 MCP 基准测试
make bench-m4      # M4 BS.1770-4、Opus+loudnorm、GPU 字幕、silence/thumb/diff 基准测试
make bench-m5      # M5 MPEG-TS、ProRes 422、旋转/模糊/时间码、scenes/concat、HTTP/HLS 拉流、QC 与 13 工具 MCP
make bench-m6      # M6 AAC-LC、自动闪避 mix、静音跳剪 trim、GPU 竖屏重构图、GIF89a、RTMP 与 17 工具 MCP
make bench-m7      # M7 双 GPU compose、M:N batch、Vulkan/WebGPU 着色器、waveform 与 20 工具 MCP
make bench-m8      # M8 WSOLA speed、零拷贝 MP4 tag/章节/封面/tx3g、extract、M:N frames 与 24 工具 MCP
make bench-m9      # M9 v1.0.0 音频修复 FFT、GPU slideshow/encode-seq、fingerprint/dedup、DASH MPD、doctor 与 28 工具 MCP
make bench-m10     # M10 v1.1.0 自动裁剪、M:N spectrogram、O(1-GOP) reverse/boomerang、WebVTT sprites 与 32 工具 MCP
make bench-m11     # M11 v1.2.0 GPU 色度抠像、2 阶段 stabilize、保时移调、智能 highlights 与 36 工具 MCP
make bench-m12     # M12 v1.3.0 GPU 隐私脱敏、空间/混响音频、广播测试信号 generate、码率分析器与 40 工具 MCP
make bench-m13     # M13 v1.4.0 GPU 双边降噪/颗粒/白平衡、字幕工坊、广播 scopes、四宫格与 44 工具 MCP
make bench-m14     # M14 v1.5.0 专业母带、3D LUT .cube 工坊生成、零拷贝 split、容器修复与 48 工具 MCP
make bench-m15     # M15 v1.6.0 BPM/节拍、零拷贝 loop、GPU animate+淡入淡出、M:N 库审计+HTML 与 52 工具 MCP
make bench-m16     # M16 v1.7.0 音频分轨（HPSS+人声）、广播倒计时片头、35mm 胶片条/条形码、GPU fps 与 56 工具 MCP
make bench-m17     # M17 v1.8.0 音乐调性/Camelot、黑帧/静帧/闪烁异常检测、音频可视化、零拷贝 mux 与 60 工具 MCP
make bench-m18     # M18 v1.9.0 GCC-PHAT 自动同步、GPU compare、自动章节、零拷贝 box/GOP inspect 与 64 工具 MCP
make bench-m19     # M19 v2.0.0 GPU 时间线 NLE、人声去齿音、Web 媒体工作台、selftest 与 68 工具 MCP
make bench-m20     # M20 v2.1.0 多语言轨道、动态下三分之一横幅、audio-qc、Studio v2.1 SVG 与 72 工具 MCP
make bench-m21     # M21 v2.2.0 播客交叉门限、多机位演播室布局、零拷贝 SHA-256 哈希与 76 工具 MCP
make bench-m22     # M22 v2.3.0 双语字幕合并、电影延时摄影/拖尾、Beatcut 自动剪辑与 80 工具 MCP
make bench-m23     # M23 v2.4.0 自动色彩匹配 3D-LUT、爆款卡拉 OK 字幕、HLS/CMAF 流健康检查与 84 工具 MCP
make bench-m24     # M24 v2.5.0 18 项零拷贝 GPU VFX、12 个预设、Iris/Zoom/Glitch-Cut 转场与 88 工具 MCP
make bench-m25     # M25 v2.6.0 24 项 GPU VFX、音频律动 Beat-Pulse、MTLBinaryArchive 缓存、极速 ColorMatch 与 92 工具 MCP
make bench-m26     # M26 v2.7.0 100% 零拷贝 CoreText CJK 字幕/横幅、3 通道 FP16 泛光、LRU 缓存与 96 工具 MCP
make bench-m27     # M27 v2.8.0 并行 CoreText 预烘焙、零拷贝双 GPU Compare、30 VFX / 7 转场与 100 工具 MCP
make bench-m28     # M28 v2.9.0 双管线缓存、2 通道 RGBA16F 乒乓、36 VFX / 26 预设、零拷贝 Layout 与 104 工具 MCP
make bench-m29     # M29 v3.0.0 双路 CJK 标签、零拷贝 GPU Visualizer 与 Timelapse、40 VFX / 30 预设与 108 工具 MCP
make bench-m30     # M30 v3.1.0 模块化零拷贝 9 机位 Grid/Triptych、N 通道 RGBA16F 乒乓、46 VFX / 36 预设与 112 工具 MCP
make bench-m31     # M31 v3.2.0 GPU 光流 FPS、零拷贝 Animate/Stabilize-P2、Grid 比例适配、52 VFX / 42 预设与 116 工具 MCP
make bench-m32     # M32 v3.3.0 100% 零拷贝大满贯（Slate/Reverse/流式 NLE）、模块化 CLI、58 VFX / 48 预设与 120 工具 MCP
make bench-m33     # M33 v3.4.0 无上限 GOP 倒放、4x 金字塔 8x8 光流、全 GPU 防抖、区间音频、HDR10 延时摄影、64 VFX 与 124 工具 MCP
make bench-m34     # M34 v3.5.0 3-DoF 横滚防抖、10-bit HDR10 运动/NLE、6 模块桥接、模块化 MCP、70 VFX 与 128 工具 MCP
make bench-m35     # M35 v3.6.0 100% HDR10 P010 大满贯（Dual/Grid）、7 模块桥接、12 分块 RANSAC 3-DoF、76 VFX 与 132 工具 MCP
make bench-m36     # M36 v3.7.0 AI 原生 ANE 视觉（OCR/Reframe/Redact/BgMatte）、SoundAnalysis 300 类、Digest 与 MCP 2.0（core 28 / full 140）
make bench-m37     # M37 v3.8.0 AI 闭环剪辑（CoreML 自定义神经视频、离线 ASR、Text-Edit、Verify-Edit、OCR --langs 与 MCP 32/145）
make bench-m38     # M38 v3.9.0 三系统跨平台（macOS+Linux+Windows、Portable Media+ONNX 桥接、Linux Docker 实机、Win PE32+、MCP 33/147）
make bench-m39     # M39 v4.0.0 实时 ONNX 推理、ubuntu:24.04 Docker Linux .so、Wine 10.0 PE32+、Portable C11 ImgFX、Tesseract OCR、10 模块 Metal、MCP 35/150
make bench-m40     # M40 v4.1.0 跨三系统实时视频转码/VFX/OCR 与动态 libavcodec 视频+AAC（Linux Docker + macOS 一致性 MAD=0.000 + Wine 10.0），MCP 36/152
make bench-m41     # M41 v4.2.0 跨平台运行时效率（181.6 fps portable 调色 / 152.0 fps noir / 100-149 fps bg-matte / 163.9 fps ORT），MCP 36/153
make bench-m42     # M42 v4.3.0 原生 C11 PNG/JPEG 编解码（4K 149ms）、Direct-YUV 调色、NEON/SSE2 视频（215 fps 720p）、44 导出与 MCP 36/154
make bench-m43     # M43 v4.4.0 三系统硬件视频卸载（--hw-enc）、全量 C11 PNG（13/13）、离线 ASR/Whisper 桥接、46+14 导出与 MCP 36/155
make bench-m44     # M44 v4.5.0 协同设计 xu-dev RGBA8（[]u8）、@repr("C") 零偏移 FFI、#ffi/dl、三系统 #sync/pool 与 MCP 36/156
make bench-m45     # M45 v4.6.0 协同设计 xu-dev 原生 NEON/SSE2 #simd、#bytes/span、原生 f32 MIR 与 MCP 36/157
make bench-m46     # M46 (v0.1.0) 协同设计 xu-dev U11 无头 #gpu 计算、33^3 Texture3D LUT、外部表面与 MCP 36/158
make bench-compat  # M47 端到端 FFmpeg/FFprobe CLI 兼容（xum --ffmpeg / --ffprobe，第 1..42 组与 fc_dag）
make bench-agent   # M48 智能体原生媒体运行时（deliver、workflow、watch、find、job、cache、MCP agent 19）
make bench-ffmpeg  # 可复现版本化 xum vs FFmpeg 基准测试与多版本 Markdown 对比报告
make bench-linux   # 交叉编译 Linux ARM64 Docker 端到端兼容与工作流验证
```
