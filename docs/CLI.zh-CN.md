# `xum` CLI 帮助与用户指南（`v0.3.4`）

`xum` 是使用 [Xu](https://xulang.org) 编写的 GPU 优先、零 GC、AOT 编译多媒体与 AI 引擎，为 **macOS**（`arm64` / `x64`）、**Linux**（`x64` / `arm64`）与 **Windows**（`x64`）提供原生跨平台桥接库。

---

## 1. 安装与首次运行

### macOS 与 Linux（一键安装脚本）

```sh
curl -fsSL https://github.com/xulang-org/xum/releases/latest/download/install.sh | sh
```

安装指定版本或自定义安装目录：

```sh
curl -fsSL https://github.com/xulang-org/xum/releases/download/v0.3.4/install.sh | \
  XUM_VERSION=v0.3.4 XUM_BIN_DIR="$HOME/.local/bin" sh
```

### Windows（`x64`，PowerShell 一键安装）

```powershell
irm https://github.com/xulang-org/xum/releases/latest/download/install.ps1 | iex
```

或安装指定版本：

```powershell
$env:XUM_VERSION='v0.3.4'; irm https://github.com/xulang-org/xum/releases/download/v0.3.4/install.ps1 | iex
```

或手动安装：

1. 从 [GitHub Releases](https://github.com/xulang-org/xum/releases) 下载 `xum-v0.3.4-windows-x64.zip`。
2. 解压压缩包，保持 `xum.exe` 与 `native\` 目录处于同一目录。
3. 将解压后的目录加入系统 `PATH`，然后运行 `xum.exe --version`。

### 验证安装与硬件就绪状态

```sh
xum --version --verbose     # 查看版本、GPU/Portable 后端、CPU 核心数与插件
xum doctor                  # 输出完整硬件、原生桥接与编解码器就绪报告
xum selftest                # 7 大子系统进程内自检（< 200 ms）
xum --help                  # 分类命令索引与快速上手示例
xum help <command>          # 查看任意命令的详细参数与示例
xum <command> --help        # 同上，查看单个命令帮助
```

> **关于原生桥接库的说明**：`xum` 会优先自动从 `<exe_dir>/native/` 加载共享库（`libxum_*.dylib` / `libxum_*.so` / `xum_*.dll`）。请确保 `native/` 文件夹与 `xum` 可执行文件位于同级目录（`install.sh` 安装脚本会自动完成此配置）。

---

## 2. 常见工作流与示例

### A. 探测、画质与完整性校验

```sh
# 极速零拷贝容器、流信息、HDR10 与 GOP 探测（人类可读或 JSON）
xum probe input.mp4
xum probe input.mp4 --json --boxes --packets 5

# 深度解析 ISOBMFF Box 树与 GOP 帧序
xum inspect input.mp4

# 码率分析器（可选生成 PNG 码率趋势图）
xum bitrate input.mp4 --chart bitrate.png --json

# 文件与裸流零拷贝 FIPS 180-4 SHA-256 哈希
xum hash input.mp4 --json
xum hash a.mp4 --compare b.mp4

# 多核 PSNR + 8x8 SSIM 视频画质评测
xum quality reference.mp4 encoded.mp4 --json

# 广播级自动质检（QC）评分卡
xum qc deliverable.mp4 --ref master.mp4 --target-lufs -14 --max-tp -1.0 --min-psnr 35
```

### B. 零拷贝容器重封装与无损剪辑

```sh
# 瞬时零拷贝容器转换与 faststart moov 前移
xum remux input.mp4 faststart.mp4
xum remux input.mp4 output.mkv
xum remux input.mp4 output.ts

# 零拷贝多片段拼接（无需编写 list.txt）
xum concat clip1.mp4 clip2.mp4 clip3.mp4 -o merged.mp4

# 零拷贝分段切分与无缝循环
xum split input.mp4 -o ./clips --every 10
xum split input.mp4 -o ./scenes --by-scenes
xum loop clip.mp4 -o looped.mp4 --count 4

# 零拷贝写入元数据标签、封面图、章节与软字幕
xum tag input.mp4 -o tagged.mp4 \
  --title "Episode 01" --artist "Studio" \
  --cover poster.png --chapters "0:Intro,30:Main" --sub subs.srt

# 零拷贝 faststart 修复与 BT.709 CICP 色彩标记修复
xum fix broken.mp4 -o fixed.mp4
```

### C. GPU 视频转码、滤镜融合、VFX 与 ABR 流媒体打包

```sh
# 单通道零拷贝 4K60 10-bit HDR10 -> 1080p SDR 色调映射 HEVC 转码
xum run hdr4k.mp4 -o sdr1080.mp4 \
  --resize 1080p --hdr sdr --tonemap bt2390 \
  --contrast 1.05 --saturation 1.1 --sharpen 0.3 --vignette 0.2 \
  --vcodec hevc --bitrate 8M

# 单通道 GPU 竖屏旋转 + 高斯模糊 + SMPTE 时间码 HUD
xum run input.mp4 -o portrait.mp4 --rotate 90 --blur 1.5 --timecode --vcodec hevc

# Apple ProRes 422 硬件 ASIC 编码
xum run input.mp4 -o master.mov --vcodec prores

# 3D LUT (.cube) + PNG 水印 + UTF-8/CJK 硬字幕烧录（单次 GPU 通道完成）
xum run input.mp4 -o graded.mp4 --lut film.cube --overlay logo.png --burn-sub subs.srt

# 跨平台 Portable CPU/SIMD 后端（macOS / Linux / Windows）
# 说明：run/fx/slideshow/compare/colormatch/stabilize/visualizer/scenes/gif/quality 均可跨平台运行于 macOS、Linux 与 Windows！
xum run input.mp4 -o out.mp4 --backend portable --resize 1280x720 --contrast 1.15 --vcodec h264

# 76 项 GPU VFX 与 66 个创意预设
xum fx --list
xum fx input.mp4 -o noir.mp4 --preset noir
xum fx input.mp4 -o cyber.mp4 --preset cyberpunk

# 双视频合成与转场
xum compose bg.mp4 fg.mp4 -o pip.mp4 --mode pip --pip-scale 0.30 --pip-pos br
xum compose bg.mp4 green.mp4 -o keyed.mp4 --mode chromakey
xum compose a.mp4 b.mp4 -o xfade.mp4 --mode xfade --trans-sec 1.0

# 单解码多档位 ABR CMAF / HLS（含可选 DASH MPD）
xum package 4k.mp4 -o ./abr --ladder 1080p:6M,720p:3M,480p:1.2M --seg-sec 2.0 --dash
```

### D. 广播级音频 DSP 与母带处理

```sh
# ITU-R BS.1770-4 / EBU R128 响度测量与 RMS 静音检测
xum loudness audio.wav --json
xum silence audio.wav --threshold -35 --min-sec 0.5 --json

# STFT 频谱降噪 + EQ + 压缩器 + 响度归一化（视频流零拷贝直通）
xum enhance talk.mp4 -o clean.mp4 --preset podcast

# 广播级母带处理（5 段均衡器 + 响度归一化 + 真峰值砖墙限幅器）
xum master audio.mp4 -o mastered.mp4 --lufs -14 --ceiling -1.0

# WSOLA 保调 2 倍速（视频流零拷贝直通）
xum speed lecture.mp4 -o fast.mp4 --rate 2.0

# 侧链自动闪避背景音乐混音器
xum mix voice.mp4 --bgm music.wav -o mixed.mp4 --bgm-db -8 --duck-db -12 --loudnorm -14

# 音乐 BPM 节拍、Camelot 调性、HPSS 分轨与 GCC-PHAT 自动音画同步
xum beats track.mp4 --json
xum key track.mp4 --json
xum stems track.wav -o ./stems --mode hpss
xum sync ref.mp4 cam2.mp4 -o synced.mp4
```

### E. 可视化分析与预览生成

```sh
xum waveform audio.wav -o wave.png --width 1280 --height 360
xum spectrogram audio.wav -o spec.png --width 1280 --height 512 --palette inferno
xum scopes video.mp4 -o scopes.png
xum scenes video.mp4 --export-thumbs ./covers --json
xum gif clip.mp4 -o preview.gif --width 480 --fps 12
xum sprites video.mp4 -o ./sprites --interval 2.0
```

---

## 3. 开箱即用的 `--ffmpeg` 与 `--ffprobe` 兼容层

`xum` 可将 FFmpeg / FFprobe 命令行调用（包括多输入 `-filter_complex` DAG）直接翻译为原生 `xum` 处理管线：

```sh
# 重封装为 FLV、AVI、MKV、MP4、TS 或 fMP4
xum --ffmpeg -y -i input.mp4 -c copy out.flv
xum --ffmpeg -y -i input.mp4 -c copy out.avi

# 仅检查执行计划而不实际运行（--explain / --dry-run）
xum --ffmpeg -i a.mp4 -i b.mp4 \
  -filter_complex "[0:v][1:v]hstack[top];[top]scale=1280:360[out]" \
  -map "[out]" out.mp4 --explain --json

# 将 FFmpeg 命令导出为声明式 xum 工作流 JSON DAG 并直接执行
xum --ffmpeg -i in.mp4 -vf scale=1280:-2 -c:v libx264 out.mp4 --emit-workflow | xum workflow -

# 直接兼容 FFprobe JSON / CSV / Flat 输出
xum --ffprobe -v quiet -print_format json -show_format -show_streams input.mp4
xum --ffprobe -select_streams v:0 -show_entries stream=codec_name,width,height -of csv=p=0 input.mp4
```

---

## 4. 智能体原生媒体运行时与 MCP 2.0 服务

`xum` 专为 AI 智能体设计，提供结构化 JSON 响应封装、安全护栏（`--sandbox-dir`、`--no-clobber`、`--no-network`）、带缓存的视频抽帧读取，以及 3 档 Token 预算控制的 MCP 工具配置档：

```sh
# 面向平台交付的自动码率/分辨率求解编码器（支持 --max-size）
xum deliver raw.mp4 -o douyin.mp4 --target douyin --max-size 15MB --json

# 带时间戳接触表的缓存视频读取器（热缓存命中约 3 ms）
xum watch video.mp4 -o sheet.png --smart --cache-dir .xum-cache --json

# 跨模态时间线检索与 EDL 导出
xum find video.mp4 --event scene --export-edl cuts.json --json

# 导出 OpenAI / Anthropic / Gemini / MCP 工具 Schema
xum schema deliver --format openai
xum catalog --category video --format mcp
xum skill --profile agent

# 启动 MCP 2.0 服务（stdio 或 HTTP）
xum serve --mcp --profile agent           # 19 个高频高层工具（约 7.1 KiB Schema）
xum serve --mcp --profile core            # 36 个核心工具（约 11.9 KiB Schema）
xum serve --mcp --profile full            # 全部 173 个完整工具
xum serve --mcp-http 127.0.0.1:8788 --profile agent
```

---

## 5. 完整命令参考

所有 `xum` 命令均支持 `xum help <command>` 与 `xum <command> --help`（`--ffmpeg` / `--ffprobe` 遵循 FFmpeg/FFprobe 习惯，可使用 `xum help --ffmpeg` 和 `xum help --ffprobe` 查看帮助）。

### 5.1 探测、指标与诊断

- **`probe`** — 极速零拷贝容器、流信息、HDR10、GOP 与元数据探测器。
  - 用法：`xum probe <input> [--json] [--boxes] [--packets N] [--no-color]`
  - 示例：`xum probe input.mp4 --json --boxes --packets 5`
- **`inspect`** — 深度 ISOBMFF Box/Atom 结构树与 GOP `I/P/B` 帧序分析器。
  - 用法：`xum inspect <input> [--max-gops 16] [--json]`
  - 示例：`xum inspect input.mp4 --max-gops 32 --json`
- **`bitrate`** — 滑动窗口视频/音频码率分析器（可选输出 PNG 图表）。
  - 用法：`xum bitrate <input> [--stream video|audio] [--window 1.0] [--chart bitrate.png] [--json]`
  - 示例：`xum bitrate input.mp4 --chart bitrate.png --json`
- **`hash`** — 文件与媒体基本流的零拷贝 FIPS 180-4 SHA-256 哈希计算器。
  - 用法：`xum hash <input> [--compare|-c <other>] [--json]`
  - 示例：`xum hash a.mp4 --compare b.mp4 --json`
- **`quality`** — M:N 多核 PSNR 与 8×8 SSIM 视频画质评测器。
  - 用法：`xum quality <ref> <dist> [--threads N] [--max-frames N] [--json]`
  - 示例：`xum quality reference.mp4 encoded.mp4 --json`
- **`scenes`** — 硬件加速场景切换检测器（可选导出封面缩略图）。
  - 用法：`xum scenes <input> [--threshold 0.28] [--min-sec 0.5] [--threads|-t N] [--export-thumbs dir] [--json]`
  - 示例：`xum scenes video.mp4 --export-thumbs ./covers --json`
- **`qc`** — 广播级自动质检评分卡（faststart、CICP/HDR、LUFS、静音、PSNR/SSIM）。
  - 用法：`xum qc <input> [--ref <orig>] [--target-lufs -14] [--max-tp -1.0] [--min-psnr 32] [--json]`
  - 示例：`xum qc deliverable.mp4 --ref master.mp4 --target-lufs -14 --min-psnr 35 --json`
- **`audio-qc`** — 音频技术缺陷检测器（BS.1770-4 LUFS、真峰值、直流偏置、削波、相位相关性）。
  - 用法：`xum audio-qc <input> [--json]`
  - 示例：`xum audio-qc master.wav --json`
- **`anomalies`** *（别名：`blackdetect`、`freeze`）* — 单通道黑帧、静帧与 ITU-R BT.1702 光敏闪烁（PSE）检测器。
  - 用法：`xum anomalies <input> [--black-thresh 20] [--freeze-thresh 1.2] [--flash-thresh 50] [--json]`
  - 示例：`xum anomalies broadcast.mp4 --json`
- **`cropdetect`** — 硬件采样黑边（Letterbox / Pillarbox）裁剪框自动检测器。
  - 用法：`xum cropdetect <input> [--limit 24] [--samples 8] [--json]`
  - 示例：`xum cropdetect letterboxed.mp4 --json`
- **`audit`** — M:N 并行目录媒体健康审计（可选生成 HTML 交互看板）。
  - 用法：`xum audit <dir> [--html report.html] [--json]`
  - 示例：`xum audit ./media --html audit_report.html --json`
- **`fingerprint`** — 感知 2D-DCT 视频指纹提取与跨编码子片段匹配。
  - 用法：`xum fingerprint <input> [--compare|-c <other>] [--interval 0.5] [--threshold 0.85] [--json]`
  - 示例：`xum fingerprint clip.mp4 --compare full.mp4 --json`
- **`dedup`** — 基于感知哈希的目录重复及近似重复视频查重器。
  - 用法：`xum dedup <dir> [--threshold 0.85] [--interval 0.5] [--json]`
  - 示例：`xum dedup ./library --threshold 0.85 --json`
- **`stream-check`** — 实时 HTTP/HLS/CMAF 流健康度、RFC 8216 合规性与吞吐量检测器。
  - 用法：`xum stream-check <http_url|master.m3u8> [--max-variants 8] [--max-segments 4] [--timeout-ms 5000] [--json]`
  - 示例：`xum stream-check http://127.0.0.1:8080/master.m3u8 --json`
- **`doctor`** — 系统、GPU、AI 运行时、原生桥接库与编解码器就绪诊断报告。
  - 用法：`xum doctor [--json]`
  - 示例：`xum doctor --json`
- **`selftest`** — 7 大子系统进程内引擎自检（GPU、插件、DSP、LUT、字幕）。
  - 用法：`xum selftest [--json]`
  - 示例：`xum selftest`
- **`platform`** — 跨平台 Portable C11/SIMD 自检与 ONNX 模型结构检查器。
  - 用法：`xum platform [--inspect-onnx <model.onnx>] [--test-portable] [--json]`
  - 示例：`xum platform --test-portable --json`
- **`plugins`** — 列出动态加载的原生编解码与加速插件。
  - 用法：`xum plugins [--json]`
  - 示例：`xum plugins --json`

### 5.2 零拷贝容器与无损编辑

- **`remux`** — MP4、fMP4、MOV、MKV、WebM、TS、M2TS、FLV、AVI 与 Ogg 之间的零拷贝容器重封装。
  - 用法：`xum remux <input> <output> [--format mp4|fmp4|mov|mkv|webm|ts|m2ts|flv|avi|ogg] [--no-video] [--no-audio] [--track ID] [--start TIME] [--duration TIME] [--json]`
  - 示例：`xum remux input.mp4 faststart.mp4`
- **`concat`** — 零拷贝多片段合并输出为 Faststart MP4。
  - 用法：`xum concat <in1> <in2> [...] -o <output.mp4> [--json]`
  - 示例：`xum concat clip1.mp4 clip2.mp4 clip3.mp4 -o merged.mp4`
- **`split`** — 按固定时长、场景或章节对 MP4 进行零拷贝 IDR 关键帧对齐切分。
  - 用法：`xum split <input> -o <out_dir> [--every 10 | --by-scenes | --by-chapters] [--prefix part] [--json]`
  - 示例：`xum split input.mp4 -o ./clips --every 10`
- **`loop`** — 零拷贝无缝音视频循环拼接为标准 Faststart MP4。
  - 用法：`xum loop <input> -o <looped.mp4> [--count 3 | --duration 30] [--no-audio] [--json]`
  - 示例：`xum loop clip.mp4 -o looped.mp4 --count 4`
- **`tag`** — 零拷贝写入 MP4 元数据标签、PNG/JPEG 封面、章节与 `tx3g` 软字幕。
  - 用法：`xum tag <input> -o <out.mp4> [--title T] [--artist A] [--album B] [--year|--date D] [--genre G] [--comment C] [--encoder E] [--cover poster.png|jpg] [--chapters 0:Intro,3:Main] [--auto-chapters] [--scene-threshold F] [--scene-min-sec S] [--sub|--subtitle subs.srt|vtt] [--sub-lang eng] [--clear-tags] [--json]`
  - 示例：`xum tag in.mp4 -o tagged.mp4 --title "Ep 1" --cover cover.png --chapters "0:Intro,30:Main"`
- **`tracks`** — 查看、添加、替换、移除或重标多语言音轨与字幕轨。
  - 用法：`xum tracks <in.mp4> [--list|-l | -o <out.mp4> --add-audio lang:file --replace-audio lang:file --add-sub lang:srt --set-lang ID:lang --keep IDs --drop-sub IDs --acodec aac|opus --abitrate 192k] [--json]`
  - 示例：`xum tracks movie.mp4 -o multi.mp4 --add-audio jpn:jpn.m4a --add-sub zho:zh.srt`
- **`mux`** — 支持音画延迟控制的零拷贝单通道视频 + 音频 + 字幕混流器。
  - 用法：`xum mux <video> -o <out.mp4> [--audio <a.mp4|wav>] [--sub <s.srt|vtt>] [--audio-delay MS] [--shortest] [--json]`
  - 示例：`xum mux video.mp4 -o muxed.mp4 --audio audio.wav --sub subs.srt --shortest`
- **`extract`** — 提取音轨（WAV/M4A/AAC）、`tx3g` 软字幕（SRT/VTT）或内嵌封面图。
  - 用法：`xum extract <input> -o <out.wav|m4a|aac|srt|vtt|png|jpg> [--what audio|sub|cover] [--acodec aac|opus|wav] [--abitrate 192k] [--loudnorm -14] [--json]`
  - 示例：`xum extract movie.mp4 -o audio.wav --loudnorm -14`
- **`fix`** — 零拷贝 MP4 `moov` 前移（faststart）、时间线修复与 BT.709 CICP 标记修复。
  - 用法：`xum fix <input> -o <fixed.mp4> [--tag-bt709|--no-tag-bt709] [--strip-sub] [--json]`
  - 示例：`xum fix broken.mp4 -o fixed.mp4`
- **`chapterize`** — 从场景切换、静音间隙或等分间隔自动生成章节（含 YouTube 时间戳导出）。
  - 用法：`xum chapterize <input> [--mode auto|scenes|silence|even] [--interval S] [--max-chapters N] [--min-sec S] [--threshold F] [--silence-db F] [--silence-min S] [--prefix P] [-o <out.mp4>] [--youtube <yt.txt>] [--json]`
  - 示例：`xum chapterize talk.mp4 --mode auto -o chaptered.mp4 --youtube chapters.txt`
- **`sub`** — SRT / WebVTT / ASS / JSON 字幕格式互转、时间平移、帧率缩放、间隙合并与重叠钳制。
  - 用法：`xum sub <in.srt|vtt|ass> [-o <out.srt|vtt|ass|json>] [--format|-f srt|vtt|ass|json] [--shift S] [--scale F] [--clamp-overlap] [--merge-gap S] [--stats] [--json]`
  - 示例：`xum sub in.srt -o out.ass --shift 0.25 --clamp-overlap`
- **`sub-merge`** — 将主字幕轨与副字幕轨按时间对齐并合并为双语 ASS、SRT 或 VTT 字幕。
  - 用法：`xum sub-merge <primary.srt|vtt|ass> <secondary.srt|vtt|ass> -o <out.ass|srt|vtt> [--format|-f ass|srt|vtt] [--tolerance-ms 250] [--max-chars 42] [--json]`
  - 示例：`xum sub-merge en.srt zh.srt -o bilingual.ass --max-chars 42`

### 5.3 GPU 视频转码、VFX 特效、合成与流媒体分发

- **`run`** — 单通道 GPU / Portable 转码、HDR 色调映射、3D LUT、图片叠加、硬字幕烧录与 VFX 滤镜融合。
  - 用法：`xum run <input|pipeline.xun> [-o <output>] [--vcodec hevc|h264|av1|prores] [--resize 1080p|720p|4k|WxH] [--hdr auto|sdr|preserve] [--tonemap bt2390|aces|hable|reinhard] [--crop X:Y:W:H] [--rotate 90|180|270] [--flip-h] [--flip-v] [--reframe WxH] [--bg-blur F] [--pad WxH] [--lut file.cube] [--overlay logo.png] [--burn-sub subs.srt] [--timecode] [--fx preset] [--redact spec] [--acodec copy|aac|opus|none] [--abitrate 128k] [--loudnorm -14] [--backend auto|metal|portable] [--hw-enc auto|on|off|--no-hw-enc] [--jobs N|auto] [--resume] [--json]`
  - 示例：`xum run 4k_hdr.mp4 -o 1080p.mp4 --resize 1080p --hdr sdr --tonemap bt2390 --vcodec hevc`
- **`plan`** — 编译并检视滤镜图及生成的 Metal / Vulkan / WebGPU 着色器源码。
  - 用法：`xum plan <input|pipeline.xun> [filter & encode flags] [--backend metal|vulkan|webgpu] [--show-shader] [--json]`
  - 示例：`xum plan in.mp4 --resize 1080p --contrast 1.1 --backend metal --show-shader`
- **`fx`** — 叠加 76 项 GPU/Portable 视觉特效与 66 个预设（支持音频律动特效）。
  - 用法：`xum fx <in.mp4> -o|--out <out.mp4> [--fx "dream-glow:0.7,light-leak:0.4" | --preset noir|cinema|promist|music-pulse] [--start S] [--end E] [--fade F] [--resize WxH] [--vcodec hevc|h264|prores] [--bitrate 8M] [--no-audio] [--backend auto|metal|portable] [--hw-enc auto|on|off|--no-hw-enc] [--jobs N|auto] [--audio-reactive|--reactive] [--audio-src|--music a.wav] [--list|-l] [--json]`
  - 示例：`xum fx in.mp4 -o cyber.mp4 --preset cyberpunk --audio-reactive`
- **`compose`** — 双视频画中画（PiP）、分屏（`hstack`/`vstack`）、转场及 GPU 色度抠像。
  - 用法：`xum compose <a.mp4> <b.mp4> -o <out.mp4> [--mode|-m pip|hstack|vstack|xfade|wipe|iris|zoom|glitch-cut|spin|burn|chromakey] [--trans-sec 1.0] [--pip-scale 0.30] [--pip-pos br|bl|tr|tl] [--pip-margin 16] [--pip-radius 12] [--pip-opacity 1.0] [--key-color #00ff00] [--similarity 0.18] [--smoothness 0.08] [--spill 0.5] [--vcodec hevc|h264|prores] [--acodec aac|opus] [--bitrate 8M] [--quality 0..1] [--json]`
  - 示例：`xum compose bg.mp4 fg.mp4 -o pip.mp4 --mode pip --pip-scale 0.30 --pip-pos br`
- **`compare`** — 双视频 A/B 对比视频生成器（支持动态擦除、固定分屏或并排对比）。
  - 用法：`xum compare <vid_a> <vid_b> -o <out.mp4> [--mode wipe|split|sbs] [--split 0.5] [--cycles 1.5] [--label-a A] [--label-b B] [--resize WxH] [--vcodec hevc|h264|prores] [--bitrate 8M] [--no-audio] [--json]`
  - 示例：`xum compare orig.mp4 graded.mp4 -o ab.mp4 --mode wipe --label-a Before --label-b After`
- **`layout`** — 多机位演播室布局合成器（`dual-card`、`streamer`、`triptych`）。
  - 用法：`xum layout <v1> <v2> [v3] -o <out.mp4> [--template|-t dual-card|streamer|triptych] [--title T] [--radius 18] [--resize 1920x1080] [--vcodec hevc|h264|prores] [--bitrate 8M] [--no-audio] [--json]`
  - 示例：`xum layout host.mp4 guest.mp4 -o podcast.mp4 --template dual-card --title "Episode 12"`
- **`grid`** — 2 至 9 路同步视频墙网格合成器，支持 `cover`/`contain` 比例适配。
  - 用法：`xum grid <v1> <v2> [v3..] -o <quad.mp4> [--cols 2] [--resize 1920x1080] [--gap 4] [--fit cover|contain] [--vcodec hevc|h264|prores] [--bitrate 8M] [--no-audio] [--json]`
  - 示例：`xum grid c1.mp4 c2.mp4 c3.mp4 c4.mp4 -o quad.mp4 --cols 2 --resize 1920x1080`
- **`timeline`** — 支持声明式 JSON EDL 或命令行片段范围的 GPU 非线性时间线剪辑引擎（带 BGM 自动闪避）。
  - 用法：`xum timeline <edit.json | c1.mp4:0-2 c2.mp4:1-3 ...> -o <out.mp4> [--trans|--transition xfade|fade|cut|wipe|iris|zoom|glitch-cut|spin|burn] [--trans-sec 0.5] [--bgm m.wav] [--bgm-db -12] [--loudnorm -14] [--resize WxH] [--fps 30] [--vcodec hevc|h264|prores] [--acodec aac|opus] [--bitrate 8M] [--json]`
  - 示例：`xum timeline a.mp4:0-3 b.mp4:1-4 -o edit.mp4 --trans xfade --bgm music.wav --loudnorm -14`
- **`stabilize`** — 2 阶段光流 + 12 分块 RANSAC 3-DoF 视频防抖稳定器。
  - 用法：`xum stabilize <input> -o <out.mp4> [--smooth 12] [--zoom 1.08] [--vcodec hevc|h264|prores] [--bitrate 8M] [--json]`
  - 示例：`xum stabilize shaky.mp4 -o smooth.mp4 --smooth 12 --zoom 1.08`
- **`fps`** — GPU 光流插帧、时间混合或最近邻帧率转换（如 30→60fps）。
  - 用法：`xum fps <input> -o <out.mp4> [--fps|-r 60] [--mode flow|blend|nearest] [--vcodec hevc|h264|prores] [--bitrate 8M] [--no-audio] [--json]`
  - 示例：`xum fps clip30.mp4 -o clip60.mp4 --fps 60 --mode flow`
- **`reverse`** — `O(1-GOP)` 恒定内存音视频倒放与往复（Boomerang）生成器。
  - 用法：`xum reverse <input> -o <out.mp4> [--boomerang] [--vcodec hevc|h264|prores] [--bitrate 8M] [--acodec aac|opus|none] [--abitrate 192k] [--json]`
  - 示例：`xum reverse clip.mp4 -o boom.mp4 --boomerang`
- **`timelapse`** — 支持 FP16 运动拖尾与 IDR `--keyframe-fast` 极速模式的 GPU 延时摄影引擎。
  - 用法：`xum timelapse <input> -o <out.mp4> [--speed 10 | --target-sec S] [--trails 1..8] [--trail-mode avg|exp|max] [--keyframe-fast] [--fps 30] [--hdr|--hdr10] [--vcodec hevc|h264|prores] [--bitrate 8M] [--audio m.wav] [--json]`
  - 示例：`xum timelapse walk.mp4 -o tl.mp4 --speed 10 --trails 3 --trail-mode exp`
- **`animate`** — 带黑场视频与音频淡入淡出的 GPU Ken Burns 运镜预设生成器。
  - 用法：`xum animate <input> -o <out.mp4> [--preset zoom-in|zoom-out|pan-left|pan-right|pulse|kenburns] [--zoom 1.22] [--fade-in 0.8] [--fade-out 0.8] [--vcodec hevc|h264|prores] [--bitrate 8M] [--acodec aac|opus] [--json]`
  - 示例：`xum animate shot.mp4 -o kb.mp4 --preset kenburns --fade-in 0.5 --fade-out 0.5`
- **`banner`** — 支持 UTF-8/CJK 渲染的动态毛玻璃下三分之一（Lower-Third）演讲者铭牌横幅。
  - 用法：`xum banner <in.mp4> -o <out.mp4> --title T [--subtitle S] [--start 0.3] [--end 3.5] [--pos bl|br|tl|tr|bottom] [--theme cyber|news|gold|minimal] [--anim slide|fade] [--vcodec hevc|h264|prores] [--bitrate 8M] [--no-audio] [--json]`
  - 示例：`xum banner talk.mp4 -o titled.mp4 --title "Jane Doe" --subtitle "Host" --theme cyber`
- **`captions`** — 基于 CoreText UTF-8/CJK 渲染的逐词卡拉 OK 爆款动态字幕烧录器。
  - 用法：`xum captions <in.mp4> -s|--sub <s.srt|vtt> -o|--out <out.mp4> [--theme viral|cyber|cinema|minimal] [--words-per-line 4] [--pos bottom|center|top] [--scale 1.0] [--preserve-case] [--vcodec hevc|h264|prores] [--no-audio] [--json]`
  - 示例：`xum captions talk.mp4 --sub subs.srt -o viral.mp4 --theme viral --words-per-line 4`
- **`colormatch`** — 根据参考视频或静帧图像自动完成 Ruderman 色彩匹配（支持导出 `.cube` LUT）。
  - 用法：`xum colormatch <src.mp4> --ref <ref.mp4|png> [-o|--out <out.mp4>] [--export-lut m.cube] [--lut-size 33] [--samples 8] [--strength 1.0] [--vcodec hevc|h264|prores] [--no-audio] [--json]`
  - 示例：`xum colormatch cam2.mp4 --ref cam1.mp4 -o matched.mp4 --export-lut match.cube`
- **`beatcut`** — 自动卡点混剪引擎：根据音乐节拍自动完成多片段 GPU 剪辑。
  - 用法：`xum beatcut <c1> [c2...] -m|--music <audio> -o <out.mp4> [--beats-per-cut 2] [--trans cut|xfade] [--trans-sec 0.25] [--max-sec S] [--resize WxH] [--fps 30] [--vcodec hevc|h264|prores] [--json]`
  - 示例：`xum beatcut c1.mp4 c2.mp4 --music song.wav -o mv.mp4 --beats-per-cut 2 --trans xfade`
- **`slideshow`** *（别名：`encode-seq`）* — GPU Ken Burns 图片幻灯片与图像序列视频编码器。
  - 用法：`xum slideshow <img1 img2...|dir> -o <out.mp4> [--seq] [--slide-sec 2] [--trans-sec 0.5] [--ken-burns|--no-ken-burns] [--resize 1920x1080] [--fps 30] [--vcodec hevc|h264|prores] [--bitrate 8M] [--acodec aac|opus] [--audio bgm] [--json]`
  - 示例：`xum slideshow a.png b.png c.png -o show.mp4 --slide-sec 2.5 --audio bgm.wav`
- **`slate`** — 广播级 SMPTE 倒计时片头（Countdown Leader）生成器，含雷达扫描与 1 kHz 2-pop。
  - 用法：`xum slate -o <slate.mp4> [--title T] [--client C] [--seconds|--duration 5] [--resize 1920x1080] [--fps 30] [--vcodec hevc|h264|prores] [--bitrate 8M] [--acodec aac|opus] [--json]`
  - 示例：`xum slate -o leader.mp4 --title "Spot A" --client "Studio" --seconds 5`
- **`generate`** — 合成 SMPTE 彩条、网格、渐变或棋盘格测试画面与标准测试音频信号生成器。
  - 用法：`xum generate -o <out.mp4|wav> [--pattern bars|grid|gradient|checker] [--resize 1920x1080] [--fps 30] [--duration 5] [--tone 1000] [--tone-db -12] [--chirp|--sync|--sync-beeps] [--vcodec hevc|h264|prores] [--bitrate 8M] [--acodec aac|opus] [--no-audio] [--json]`
  - 示例：`xum generate -o bars.mp4 --pattern bars --duration 5 --tone 1000`
- **`visualizer`** — 音频驱动 GPU 频谱柱、圆环或波形音乐可视化视频渲染器。
  - 用法：`xum visualizer <input> -o <out.mp4> [--style bars|ring|wave] [--theme cyber|sunset|emerald|studio] [--title T] [--artist A] [--resize 1280x720] [--fps 30] [--duration|--max-sec S] [--vcodec hevc|h264|prores] [--bitrate 8M] [--acodec aac|opus] [--json]`
  - 示例：`xum visualizer song.wav -o viz.mp4 --style ring --theme cyber --title "Track 1"`
- **`gif`** — 自适应调色板 + Bayer 抖动动态 GIF89a 编码器。
  - 用法：`xum gif <input> -o <out.gif> [--width 480] [--fps 12] [--start 0] [--duration S] [--no-dither] [--json]`
  - 示例：`xum gif clip.mp4 -o preview.gif --width 480 --fps 12`
- **`trim`** — 零拷贝或帧精确时间范围裁剪与静音自动跳剪器。
  - 用法：`xum trim <input> -o <out.mp4> [--remove-silence] [--threshold -35] [--min-sec 0.5] [--pad 0.10] [--start S] [--end E] [--accurate] [--acodec aac|opus] [--json]`
  - 示例：`xum trim talk.mp4 -o clean.mp4 --remove-silence --accurate`
- **`highlights`** — 将手动时间戳区间或高能音频片段自动汇编为高光集锦。
  - 用法：`xum highlights <input> -o <out.mp4> [--ranges 0.5-2,4-6 | --auto-top 3 --clip-sec 2] [--accurate] [--acodec aac|opus] [--json]`
  - 示例：`xum highlights stream.mp4 -o best.mp4 --auto-top 3 --clip-sec 4`
- **`package`** — 单解码多档位 ABR CMAF + HLS（含可选 DASH MPD）流媒体打包器。
  - 用法：`xum package <input> -o <out_dir> [--ladder 1080p:5M,720p:2.5M,480p:1M] [--seg-sec 2.0] [--dash|--no-dash] [--vcodec hevc|h264] [--hdr auto|sdr|preserve] [--tonemap bt2390|aces|hable|reinhard] [--no-audio] [--json]`
  - 示例：`xum package 4k.mp4 -o ./abr --ladder 1080p:6M,720p:3M,480p:1.2M --seg-sec 2.0 --dash`
- **`live`** — 低延迟实时直播推流、屏幕/摄像头采集、循环文件播控、多协议中继与 ABR LL-HLS 打包器。
  - 用法：`xum live [--in|-i <lavfi:...|capture:...|file|url>] [--out|-o <target> ...] [--abr <dir> --ladder name:WxH:kbps,...] [--size|-s WxH] [--fps N] [--vb kbps] [--gop N] [--codec h264|hevc] [--duration|-t S] [--realtime|-re] [--loop] [--ll-hls] [--hls-dvr] [--audio] [--audio-file wav] [--osd text] [--timecode] [--ticker text] [--logo png]`
  - 示例：`xum live --in lavfi:testsrc2 --size 1280x720 --fps 30 --vb 2000 --audio --ll-hls --out ./live/index.m3u8`
- **`live ctl`** *（帮助主题：`live-ctl`）* — 远程主控室（MCR）CLI 客户端，用于实时遥测、无缝切台、质检、排期与 EPG 管理。
  - 用法：`xum live ctl [--server|-s host:port] [--token|-t tok] <stats|switch|report|qc|audio-qc|gop|schedule|schedules|epg|scene-run|policy|sign> [args...]`
  - 示例：`xum live ctl --server 127.0.0.1:8080 switch pgm camA camB`
- **`pull`** — 将 HTTP/HLS/CMAF、HTTP-FLV、RTMP(S)、SRT、RTSP(S)、RTP/SDP 或 UDP 直播流拉取并保存为 MP4 或 MPEG-TS。
  - 用法：`xum pull <stream_url|m3u8|sdp> -o <output.mp4|ts> [--duration|-t S] [--timeout-ms MS] [--json]`
  - 示例：`xum pull http://127.0.0.1:8080/master.m3u8 -o saved.mp4 --duration 5`
- **`push`** — 通过 RTMP(S)、SRT、RTSP(S)、RTP（+SDP）或 UDP 推送本地媒体文件，支持 `--realtime` 恒速推流。
  - 用法：`xum push <input> <stream_url> [--realtime|-re] [--sdp-file out.sdp] [--json]`
  - 示例：`xum push input.mp4 rtmp://127.0.0.1:1935/live/stream --realtime`
- **`batch`** — 支持断点跳过与续传的 M:N 并行目录批量转码/管线处理器。
  - 用法：`xum batch <in_dir> -o <out_dir> [--pipeline job.xun] [--workers|-w N] [--skip-existing] [--suffix S] [--ext .mp4] [--out-ext .mp4] [run flags] [--json]`
  - 示例：`xum batch ./raw -o ./out --workers 4 --skip-existing --resize 1080p --vcodec hevc`
- **`gpu-compute`** — 无头 `#gpu` 计算能力检测、基准测试与 3D LUT 管线执行。
  - 用法：`xum gpu-compute [--caps|--bench|--lut-preset P] [<in.mp4> -o <out.mp4>] [--width W] [--height H] [--frames N] [--sharpen F] [--vignette F] [--json]`
  - 示例：`xum gpu-compute --bench --width 1920 --height 1080 --frames 60`
- **`shader`** — 导出为 Metal、Vulkan、D3D12、WebGPU 或 `#gpu` 生成的计算着色器源码。
  - 用法：`xum shader [--backend metal|vulkan|d3d12|webgpu|gpu-msl|gpu-glsl|gpu-hlsl] [--json]`
  - 示例：`xum shader --backend webgpu`

### 5.4 广播级音频 DSP 与母带处理

- **`loudness`** — 纯 Xu ITU-R BS.1770-4 / EBU R128 积分响度与真峰值测量仪。
  - 用法：`xum loudness <input> [--json]`
  - 示例：`xum loudness audio.wav --json`
- **`silence`** — 纯 Xu RMS 静音区间检测器。
  - 用法：`xum silence <input> [--threshold -35] [--min-sec 0.5] [--json]`
  - 示例：`xum silence audio.wav --threshold -35 --min-sec 0.5 --json`
- **`enhance`** — STFT 频谱降噪、EQ、压缩器、噪声门与 EBU R128 响度归一化。
  - 用法：`xum enhance <input> -o <out.mp4|wav> [--preset podcast|broadcast|music|clean] [--denoise 0..1] [--hpf 80] [--presence 2] [--air 1.5] [--gate -45] [--loudnorm -16] [--acodec aac|opus|wav] [--abitrate 192k] [--json]`
  - 示例：`xum enhance talk.mp4 -o clean.mp4 --preset podcast`
- **`master`** — 5 段参量均衡器、BS.1770-4 响度归一化与前瞻砖墙限幅器。
  - 用法：`xum master <input> -o <out.mp4|wav> [--preset streaming|broadcast|club|vocal|warm|flat] [--eq 80:+2,10k:+1.5] [--lufs -14] [--ceiling -1.0] [--acodec aac|opus|wav] [--json]`
  - 示例：`xum master mix.wav -o master.wav --preset streaming --lufs -14 --ceiling -1.0`
- **`voice`** — 5 级广播级人声处理链（85 Hz 高通、EQ、6.5 kHz 去齿音、压缩、LUFS 归一化）。
  - 用法：`xum voice <input> -o <out.mp4|wav> [--preset podcast|narration|broadcast|bright] [--hpf 85] [--deess 0.7] [--lufs|--loudnorm -16] [--acodec aac|opus|wav] [--abitrate 192k] [--json]`
  - 示例：`xum voice mic.mp4 -o polished.mp4 --preset podcast --deess 0.7 --lufs -16`
- **`mix`** — 侧链自动闪避背景音乐混音器，支持循环、升余弦淡入淡出与响度归一化。
  - 用法：`xum mix <input> [--bgm music.wav] -o <out.mp4|wav> [--main-db 0] [--bgm-db -8] [--duck-db -12] [--duck-threshold -28] [--fade-in 0.5] [--fade-out 1.0] [--no-loop] [--loudnorm -14] [--acodec aac|opus|wav] [--abitrate 192k] [--json]`
  - 示例：`xum mix voice.mp4 --bgm music.wav -o mixed.mp4 --bgm-db -8 --duck-db -12 --loudnorm -14`
- **`podcast`** — 多人播客 Dugan 自动交叉门限混音器，内置 BGM 闪避与 LUFS 母带处理。
  - 用法：`xum podcast <spk1> [spk2...] -o <out.m4a|wav> [--bgm m.wav] [--bgm-db -14] [--gate -16] [--spread 0.18] [--lufs|--loudnorm -16] [--acodec aac|opus|wav] [--abitrate 192k] [--json]`
  - 示例：`xum podcast host.wav guest.wav -o episode.m4a --bgm intro.wav --lufs -16`
- **`speed`** — 零拷贝视频变速与 WSOLA 保调音频时间拉伸。
  - 用法：`xum speed <input> -o <out.mp4|wav> [--rate 2.0] [--no-keep-pitch] [--acodec aac|opus|wav|none] [--json]`
  - 示例：`xum speed lecture.mp4 -o fast.mp4 --rate 2.0`
- **`pitch`** — 时长不变的半音移调器（`-12..+12`），视频流零拷贝直通。
  - 用法：`xum pitch <input> -o <out.mp4|wav> [--semitones -12..12] [--acodec aac|opus|wav] [--json]`
  - 示例：`xum pitch vocal.mp4 -o shifted.mp4 --semitones -2`
- **`spatial`** — 立体声 M/S 声场展宽、双耳声像定位、Freeverb 房间混响与人声消音卡拉 OK 模式。
  - 用法：`xum spatial <input> -o <out.mp4|wav> [--width 1.4] [--pan -1..1] [--reverb 0.3] [--karaoke] [--mono] [--json]`
  - 示例：`xum spatial song.wav -o wide.wav --width 1.4 --reverb 0.25`
- **`beats`** — STFT 起振通量 BPM 曲速与节拍/小节强拍网格检测器。
  - 用法：`xum beats <input> [--min-bpm 60] [--max-bpm 200] [--export-chapters bars.txt] [--json]`
  - 示例：`xum beats track.mp4 --export-chapters bars.txt --json`
- **`key`** — STFT 音高类色度特征提取与 Camelot / Open Key 调性分析器。
  - 用法：`xum key <input> [--tuning 440] [--max-sec 90] [--json]`
  - 示例：`xum key track.mp4 --json`
- **`stems`** — 纯 Xu STFT 音轨分离器（`vocals` / `bass` / `instruments` 或 `hpss`）。
  - 用法：`xum stems <input> -o|--out-dir <out_dir> [--mode vocals|hpss] [--json]`
  - 示例：`xum stems song.wav -o ./stems --mode hpss`
- **`sync`** — GCC-PHAT 亚毫秒级音画偏移检测与采样精确 MP4 对齐。
  - 用法：`xum sync <ref> <target> [-o <synced.mp4>] [--max-sec 15] [--no-shortest] [--json]`
  - 示例：`xum sync cam1.mp4 cam2.mp4 -o cam2_synced.mp4`
- **`audio-events`** — Apple ANE SoundAnalysis 300 类环境音与音乐事件检测器。
  - 用法：`xum audio-events <input> [--min-conf 0.35] [--window 1.5] [--json]`
  - 示例：`xum audio-events clip.mp4 --min-conf 0.35 --json`

### 5.5 视觉预览与图像特效

- **`waveform`** — 广播级立体声 Peak + RMS 音频波形 PNG 生成器。
  - 用法：`xum waveform <input> -o <wave.png> [--width|-w 1280] [--height 360] [--json]`
  - 示例：`xum waveform audio.wav -o wave.png --width 1280 --height 360`
- **`spectrogram`** — M:N 多核 STFT 音频频谱图 PNG 生成器（支持 Inferno / Viridis / Magma 配色）。
  - 用法：`xum spectrogram <input> -o <spec.png> [--width|-w 1280] [--height 512] [--max-hz 20000] [--palette inferno|viridis|magma] [--json]`
  - 示例：`xum spectrogram audio.wav -o spec.png --palette inferno`
- **`scopes`** — 1800×600 广播级调色示波器 PNG（亮度波形图、RGB 分量图、矢量示波器）。
  - 用法：`xum scopes <input> -o <scopes.png> [--time 0.5 | --frame N] [--json]`
  - 示例：`xum scopes input.mp4 -o scopes.png --time 1.0`
- **`thumb`** — 硬件 IDR 关键帧接触表缩略图网格 PNG 生成器。
  - 用法：`xum thumb <input> -o <sheet.png> [--cols 4] [--rows 3] [--tile-w 320] [--json]`
  - 示例：`xum thumb input.mp4 -o sheet.png --cols 4 --rows 3`
- **`diff`** — 双视频三联对比放大误差热力图 PNG 生成器。
  - 用法：`xum diff <ref> <dist> -o <diff.png> [--frame N] [--amp 6.0] [--json]`
  - 示例：`xum diff ref.mp4 dist.mp4 -o diff.png --amp 6.0`
- **`frames`** — M:N 多核 PNG 帧序列导出器（按固定 FPS 或 IDR 关键帧导出）。
  - 用法：`xum frames <input> -o|--out-dir <out_dir> [--fps 2.0 | --keyframes|-k] [--width|-w W] [--max-frames N] [--json]`
  - 示例：`xum frames input.mp4 -o ./frames --fps 2`
- **`filmstrip`** — 35mm 齿孔胶片条或整片色彩 DNA 条形码 PNG 生成器。
  - 用法：`xum filmstrip <input> -o <out.png> [--mode strip|barcode] [--frames N] [--tile-w 240] [--json]`
  - 示例：`xum filmstrip input.mp4 -o barcode.png --mode barcode`
- **`sprites`** — 网页播放器进度条预览雪碧图 PNG 与 WebVTT `#xywh=` 定位文件生成器。
  - 用法：`xum sprites <input> -o|--out-dir <out_dir> [--interval 1.0] [--cols 5] [--tile-w 160] [--max-tiles N] [--json]`
  - 示例：`xum sprites input.mp4 -o ./sprites --interval 2.0 --cols 5`
- **`lutgen`** — 基于电影级风格生成 Adobe `.cube` 3D LUT 文件（`17³` / `33³` / `65³`）。
  - 用法：`xum lutgen -o <look.cube> [--style teal-orange|kodak2383|fuji3513|bleach-bypass|noir|cyberpunk|vintage] [--size 33] [--strength 1.0] [--exposure F] [--contrast F] [--saturation F] [--gamma F] [--lift F] [--temp F] [--tint F] [--title T] [--json]`
  - 示例：`xum lutgen -o kodak.cube --style kodak2383 --size 33`
- **`imgfx`** — 跨平台 C11 PNG/JPEG 裁剪、缩放、调色与创意滤镜预设。
  - 用法：`xum imgfx <input.png|jpg> -o <out.png|jpg> [--preset cinema|noir|vintage|vivid|cyber|warm|cool] [--crop X:Y:W:H] [--resize WxH] [--exposure F] [--contrast F] [--saturation F] [--gamma F] [--sharpen F] [--blur F] [--vignette F] [--sepia F] [--invert] [--posterize N] [--json]`
  - 示例：`xum imgfx photo.jpg -o graded.png --preset cinema --resize 1920x1080`

### 5.6 AI 视觉、神经网络桥接与智能体运行时

- **`ocr`** — 视频/图像 OCR 文字识别（Apple ANE Vision 或 Tesseract），支持导出 SRT。
  - 用法：`xum ocr <in.mp4|img> [--fps 1.0] [--langs zh,en] [--backend auto|ane|tesseract] [--fast] [--srt out.srt] [-o out.txt] [--json]`
  - 示例：`xum ocr slides.mp4 --fps 1.0 --langs zh,en --srt ocr.srt --json`
- **`smart-thumb`** — AI 显著性评分最优封面帧筛选与 PNG 导出器。
  - 用法：`xum smart-thumb <in.mp4> -o <cover.png> [--samples 16] [--width 1280] [--json]`
  - 示例：`xum smart-thumb video.mp4 -o hero.png --samples 16`
- **`auto-reframe`** — 主体追踪 16:9 → 9:16 动态竖屏构图重构编码器。
  - 用法：`xum auto-reframe <in.mp4> -o <out.mp4> [--aspect 9:16 | --resize 1080x1920] [--smooth 15] [--zoom 1.0] [--sample-step 5] [--vcodec hevc] [--bitrate 8M] [--json]`
  - 示例：`xum auto-reframe wide.mp4 -o vertical.mp4 --aspect 9:16`
- **`auto-redact`** — 动态人脸与显著目标追踪隐私脱敏（马赛克、模糊或纯色遮罩）。
  - 用法：`xum auto-redact <in.mp4> -o <out.mp4> [--target faces|saliency|both] [--style mosaic|blur|solid] [--strength 18] [--pad 0.03] [--sample-step 3] [--vcodec hevc|h264] [--bitrate 8M] [--json]`
  - 示例：`xum auto-redact street.mp4 -o blurred.mp4 --target faces --style blur`
- **`bg-matte`** *（别名：`portrait-bokeh`、`bg-remove`）* — 逐帧人像分割抠图（背景虚化、去背景或风格化背景替换）。
  - 用法：`xum bg-matte <in.mp4> -o <out.mp4> [--mode|-m bokeh|remove|color|noir-bg|cyber-bg|warm-bg] [--strength 1.0] [--bg-color #0f172a] [--quality fast|balanced|accurate] [--vcodec hevc|h264] [--bitrate 8M] [--json]`
  - 示例：`xum bg-matte talk.mp4 -o bokeh.mp4 --mode bokeh`
- **`coreml`** — 运行自定义 CoreML（`.mlmodelc` / `.mlmodel`）图像到图像神经视频滤镜。
  - 用法：`xum coreml <in.mp4> -m|--model <net.mlmodelc|mlmodel> -o <out.mp4> [--units all|ane|gpu|cpu] [--blend 1.0] [--resize WxH] [--vcodec hevc] [--bitrate 8M] [--inspect <model>] [--json]`
  - 示例：`xum coreml in.mp4 --model filter.mlmodelc -o styled.mp4 --units ane`
- **`onnx`** — 检查或运行 ONNX Runtime 模型处理 PNG/JPEG 图像或 MP4 视频。
  - 用法：`xum onnx [-m|--model] <model.onnx> [<input.png|jpg|mp4> -o <output.png|mp4>] [--provider auto|coreml|cpu] [--blend 1.0] [--scale|--input-scale F] [--vcodec hevc|h264] [--bitrate 8M] [--inspect] [--json]`
  - 示例：`xum onnx model.onnx input.png -o out.png --provider auto`
- **`transcribe`** — 离线 ASR 语音转文字（导出 SRT、VTT、词级时间戳 JSON，并可选一步烧录卡拉 OK 字幕）。
  - 用法：`xum transcribe <input> [--model tiny|base|small] [--engine auto|faster-whisper|whisper-cli|whisper|mlx] [--lang|--language en|zh] [--srt out.srt] [--vtt out.vtt] [--json-out out.json] [--burn out.mp4] [--theme viral|cyber|cinema|minimal] [--json]`
  - 示例：`xum transcribe talk.mp4 --model small --srt subs.srt --burn captioned.mp4`
- **`text-edit`** — 文稿驱动视频剪辑器（删除指定词、语气填充词或仅保留选中词句）。
  - 用法：`xum text-edit <in.mp4> -o <out.mp4> [--transcript file.json|srt] [--model tiny|base|small] [--lang|--language en|zh] [--fast] [--remove-words w1,w2] [--remove-fillers] [--keep-words k1,k2] [--pad 0.06] [--accurate|--zero-copy] [--acodec aac|opus] [--json]`
  - 示例：`xum text-edit talk.mp4 -o tight.mp4 --remove-fillers --accurate`
- **`digest`** — 紧凑型（`<1 KiB`）多模态 AI 视频上下文数据包与接触表 PNG 生成器。
  - 用法：`xum digest <in.mp4> [--contact-sheet sheet.png] [--max-ocr 12] [--ocr-fps 0.5] [--min-sound-conf 0.30] [--json]`
  - 示例：`xum digest video.mp4 --contact-sheet sheet.png --json`
- **`verify-edit`** — 闭环技术/质检剪辑校验器，支持画幅/LUFS/OCR 校验与 `--auto-fix` 自动修复。
  - 用法：`xum verify-edit --after <out.mp4> [--before <orig.mp4>] [--expect-aspect 9:16] [--expect-min-dur S] [--expect-max-dur S] [--expect-lufs -14] [--lufs-tol 2.0] [--expect-hdr10] [--expect-no-black] [--expect-no-freeze] [--expect-no-silence] [--expect-ocr kw] [--auto-fix] [--max-rounds N] [--out fixed.mp4] [--json]`
  - 示例：`xum verify-edit --after out.mp4 --before raw.mp4 --expect-aspect 9:16 --expect-lufs -14 --auto-fix --json`
- **`deliver`** — 目标导向的平台交付编码器，内置 `--max-size` 码率与分辨率自动求解器。
  - 用法：`xum deliver <input> -o <out> [-t|--target|--preset douyin|tiktok|shorts|reels|wechat|slack|youtube|podcast|web] [--max-size|--max-bytes 10MB] [--vcodec hevc|h264] [--list|--profiles] [--dry-run] [--sandbox|--sandbox-dir D] [--no-clobber] [--no-network] [--max-duration S] [--max-output-bytes B] [--progress ndjson] [--json]`
  - 示例：`xum deliver raw.mp4 -o out.mp4 --target douyin --max-size 15MB --json`
- **`workflow`** — 支持预演、断点续跑与沙箱限制的声明式 JSON DAG 工作流执行器。
  - 用法：`xum workflow <spec.json|-> [--dry-run] [--checkpoint P] [--workdir D] [--keep-intermediates] [--sandbox|--sandbox-dir D] [--no-clobber] [--no-network] [--max-duration S] [--max-output-bytes B] [--progress ndjson] [--json]`
  - 示例：`xum workflow pipeline.json --dry-run --json`
- **`watch`** *（别名：`peek`）* — 面向智能体 Token 优化的带缓存视频读取器，输出带时间戳的接触表。
  - 用法：`xum watch <input> [-o|--sheet sheet.png] [--range S..E] [--start S] [--end E] [--cols 4] [--rows 3] [--tile-w 320] [--max-tiles N] [--smart] [--cache-dir D] [--no-cache] [--sub s.srt] [--base64] [--sandbox|--sandbox-dir D] [--no-network] [--json]`
  - 示例：`xum watch video.mp4 -o sheet.png --smart --cache-dir .xum-cache --json`
- **`find`** — 跨模态时间线检索（文本、音视频事件、参考图）并支持导出 EDL。
  - 用法：`xum find <input> [-q|--query Q] [-e|--event scene|silence|speech|black|freeze|loud] [--ref-image png] [--sub s.srt] [--threshold F] [--max-hits N] [--export-edl edl.json] [--sandbox|--sandbox-dir D] [--no-clobber] [--no-network] [--json]`
  - 示例：`xum find video.mp4 --event scene --export-edl cuts.json --json`
- **`job`** — 管理持久化异步后台任务（`submit`、`status`、`list`、`logs`、`wait`、`cancel`）。
  - 用法：`xum job <submit|status|list|logs|wait|cancel> [args...] [--jobs-dir D] [--timeout S] [--max-bytes B] [--json]`
  - 示例：`xum job submit -- xum run raw.mp4 -o out.mp4 --resize 1080p`
- **`cache`** — 查看或清理内容寻址的智能体媒体缓存。
  - 用法：`xum cache [stats|clear] [--dir D] [--json]`
  - 示例：`xum cache stats --json`
- **`schema`** — 导出适用于 MCP、OpenAI、Anthropic 或 Gemini 函数调用的 JSON 工具 Schema。
  - 用法：`xum schema [--cmd <name>|<name>] [-f|--format mcp|openai|anthropic|gemini] [--json]`
  - 示例：`xum schema deliver --format openai`
- **`catalog`** — 列出按类别组织的智能体工具定义，用于发现与 Schema 导出。
  - 用法：`xum catalog [-c|--category C] [-f|--format mcp|openai|anthropic|gemini] [--json]`
  - 示例：`xum catalog --category video --format mcp`
- **`skill`** — 输出指定 MCP 工具档位的紧凑智能体 Skill 提示词说明。
  - 用法：`xum skill [--profile agent|core|full] [--json]`
  - 示例：`xum skill --profile agent`
- **`serve`** — 运行 MCP 2.0 服务（`stdio` 或 HTTP）、Byte-Range HTTP 服务器或多协议直播网关与播控中心（`RTMP`/`RTMPS`/`SRT`/`RTSP`/`UDP`/`HTTP-FLV`/`LL-HLS`/`DASH`）。
  - 用法：`xum serve [--mcp [--profile agent|core|full] | --mcp-http 127.0.0.1:8788 | --http <dir> --addr 127.0.0.1:8080 | --rtmp <addr> [--rtmps <addr>] [--srt <addr>] [--rtsp <addr>] [--udp <addr>] [--http-flv <addr>] [--out-dir <dir>] [--ll-hls] [--hls-dvr] [--dash] [--record [out.mp4]] [--transcode specs] [--forward url] [--pull key=url] [--slate spec] [--playout spec]]`
  - 示例：`xum serve --rtmp 127.0.0.1:1935 --srt 127.0.0.1:9000 --http-flv 127.0.0.1:8080 --ll-hls --dash --out-dir ./live`
- **`studio`** — 启动零依赖的交互式本地 Web 媒体工作台与 REST API。
  - 用法：`xum studio [dir] [--dir D] [--addr 127.0.0.1:8787] [--port 8787] [--max-requests N]`
  - 示例：`xum studio ./media --port 8787`

### 5.7 FFmpeg / FFprobe 兼容层与实用命令

- **`--ffmpeg`** *（帮助主题：`ffmpeg`）* — 支持 `-filter_complex` DAG 与 `--explain` 的开箱即用 FFmpeg CLI 兼容层。
  - 用法：`xum --ffmpeg <ffmpeg args...> [--explain] [--emit-workflow] [--dry-run] [--strict] [--json]`
  - 示例：`xum --ffmpeg -i in.mp4 -vf scale=1280:-2 -c:v libx264 out.mp4`
- **`--ffprobe`** *（别名：`ffprobe`）* — 支持 JSON、CSV、Flat 与默认格式的 FFprobe CLI 兼容层。
  - 用法：`xum --ffprobe [options] [-i] <input> [-show_streams] [-show_format] [-select_streams S] [-show_entries E] [-of json|default|csv|flat]`
  - 示例：`xum --ffprobe -v quiet -print_format json -show_format -show_streams input.mp4`
- **`version`** *（别名：`--version`、`-v`）* — 输出 `xum` 版本、操作系统、CPU 核心数与硬件/桥接摘要。
  - 用法：`xum version [--verbose|-V]`
  - 示例：`xum --version --verbose`
- **`help`** *（别名：`--help`、`-h`）* — 输出分类命令总览或指定命令的详细帮助。
  - 用法：`xum help [<command>]`
  - 示例：`xum help run`

---

## 6. 从源码构建与运行基准测试

需要 **Xu SDK `v0.18.4`**（在 `xu.xun` 中固定版本）以及宿主机 C/ObjC 编译器（macOS 使用 `clang`，Linux 使用 `gcc`/`clang`，Windows 使用 MinGW-w64 `gcc`）。

```sh
# 构建宿主机原生桥接库与 xum 二进制文件
make build

# 静态安全检查与单元/回归测试
make check
make test

# 可复现的 xum vs FFmpeg 基准测试与多版本对比报告
make bench-ffmpeg

# 从 macOS 交叉编译 Linux ARM64 与 Windows x64
make build-linux
make build-windows
```

另请参阅：
- [与 FFmpeg 9.0.1 的性能对比报告](../bench/reports/ffmpeg_comparison.md)
- [工程日志与里程碑](MILESTONES.zh-CN.md)
- [变更日志](../CHANGELOG.md)
- [README](../README.zh-CN.md)
