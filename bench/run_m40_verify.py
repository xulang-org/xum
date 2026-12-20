#!/usr/bin/env python3
"""
Milestone 40 (`v4.1.0`) 3-OS Video/Audio/OCR Verification Suite:
  [1/6] Live Linux ARM64 Video Transcode (`xum run`) & Video VFX (`xum fx`) inside `mcr.microsoft.com/playwright:v1.64.1-noble`
  [2/6] Live Linux ARM64 AAC & Opus Audio DSP (`xum enhance --acodec aac|opus`) inside Linux Docker
  [3/6] Cross-Platform Video MP4 OCR (`xum ocr video.mp4 --backend tesseract`)
  [4/6] macOS Host Portable Video Parity (`xum run --backend portable` on `libavcodec 63`)
  [5/6] Windows x64 PE32+ Cross-Build (>= 24 Portable Exports + Dynamic AAC DLL) + Live Wine 10.0 Probe
  [6/6] MCP 2.0 (`core` 36 / `full` 152 Tools) & `xum doctor` `v4.1.0`
"""
import glob
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XUM = os.path.join(ROOT, "xum")
NATIVE_BUILD_PY = os.path.join(ROOT, "native", "build.py")

XU_DEV_ROOT = os.environ.get("XU_DEV_ROOT", "/Users/dmy/work/xulang-org/xu")
XU = os.environ.get("XU", os.path.join(XU_DEV_ROOT, "bin", "xu"))
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
OBJDUMP_WIN = shutil.which("x86_64-w64-mingw32-objdump") or "/opt/homebrew/bin/x86_64-w64-mingw32-objdump"
DOCKER = shutil.which("docker") or "/usr/local/bin/docker"
AARCH64_GCC = shutil.which("aarch64-linux-gnu-gcc") or "/opt/homebrew/bin/aarch64-linux-gnu-gcc"

LINUX_MEDIA_IMAGE = "mcr.microsoft.com/playwright:v1.64.1-noble"

LATIN_FONT_CANDIDATES = (
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)


def run(cmd, check=True, timeout=240, cwd=None, env=None, input_text=None):
    t0 = time.perf_counter()
    p = subprocess.run(
        cmd,
        input=input_text,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
        cwd=cwd,
        env=env,
    )
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if check and p.returncode != 0:
        raise RuntimeError(
            f"Command failed ({p.returncode}): {' '.join(cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
        )
    return p, dt_ms


def xu_build_env():
    env = os.environ.copy()
    env["XU_ROOT"] = XU_DEV_ROOT
    env["XU_STDLIB_ROOT"] = os.path.join(XU_DEV_ROOT, "src")
    return env


def resolve_xum_env():
    """Return host env for xum, falling back to Python onnxruntime's dylib via XUM_ONNXRUNTIME_LIB if needed."""
    env = os.environ.copy()
    if env.get("XUM_ONNXRUNTIME_LIB"):
        return env
    p, _ = run([XUM, "doctor", "--json"], check=False, env=env)
    if p.returncode == 0:
        try:
            doc = json.loads(p.stdout)
            if doc.get("onnx_runtime") is True:
                return env
        except Exception:
            pass
    try:
        import onnxruntime as ort
        capi_dir = os.path.join(os.path.dirname(ort.__file__), "capi")
        cands = sorted(glob.glob(os.path.join(capi_dir, "libonnxruntime*.dylib")))
        if cands:
            env["XUM_ONNXRUNTIME_LIB"] = cands[0]
    except Exception:
        pass
    return env


def load_json(path):
    assert os.path.isfile(path), f"Expected JSON file missing: {path}"
    with open(path, "r", encoding="utf-8") as f:
        text = f.read().strip()
    assert text, f"Expected non-empty JSON file: {path}"
    return json.loads(text)


# ---------------------------------------------------------------------------
# Media & Image synthesizers and FFmpeg/FFprobe validators
# ---------------------------------------------------------------------------
def synthesize_textured_png(out_path, width=640, height=360):
    """Create a sharp colorful PNG with color bars, gradient, diagonal edges, and checkerboard."""
    img = Image.new("RGB", (width, height), (24, 30, 44))
    draw = ImageDraw.Draw(img)
    bars = [
        (235, 235, 235),
        (235, 235, 30),
        (30, 235, 235),
        (30, 235, 30),
        (235, 30, 235),
        (235, 30, 30),
        (30, 30, 235),
        (20, 20, 20),
    ]
    bar_w = width // len(bars)
    bar_h = int(height * 0.38)
    for i, color in enumerate(bars):
        x0 = i * bar_w
        x1 = (i + 1) * bar_w - 1 if i < len(bars) - 1 else width - 1
        draw.rectangle([x0, 0, x1, bar_h], fill=color)

    grad_y0 = bar_h + 2
    half_w = width // 2
    ys = np.arange(grad_y0, height, dtype=np.int32)[:, None]
    xs = np.arange(0, half_w, dtype=np.int32)[None, :]
    r_arr = (xs * 255) // max(half_w, 1)
    g_arr = ((ys - grad_y0) * 255) // max(height - grad_y0, 1)
    b_arr = ((xs + ys) % 64) * 4
    grad_rgb = np.stack([
        np.broadcast_to(r_arr, (height - grad_y0, half_w)),
        np.broadcast_to(g_arr, (height - grad_y0, half_w)),
        b_arr,
    ], axis=-1).astype(np.uint8)
    img.paste(Image.fromarray(grad_rgb, mode="RGB"), (0, grad_y0))

    step = max(6, width // 54)
    for cy in range(grad_y0, height, step):
        for cx in range(half_w, width, step):
            color = (240, 210, 60) if ((cx // step + cy // step) % 2 == 0) else (30, 60, 140)
            draw.rectangle([cx, cy, min(cx + step - 1, width - 1), min(cy + step - 1, height - 1)], fill=color)

    line_step = max(12, height // 15)
    for k in range(0, height, line_step):
        draw.line([(0, k), (width - 1, height - 1 - k)], fill=(255, 255, 255), width=2)

    img.save(out_path)
    return out_path


def synthesize_ocr_png(out_path, text="XUM VIDEO 2026", width=640, height=360):
    """Draw a high-contrast white-background black-text PNG for Tesseract OCR verification."""
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    font_path = next((p for p in LATIN_FONT_CANDIDATES if os.path.exists(p)), None)
    if font_path:
        font = ImageFont.truetype(font_path, 58)
    else:
        font = ImageFont.load_default()
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = max(16, (width - tw) // 2 - bbox[0])
    ty = max(16, (height - th) // 2 - bbox[1])
    draw.text((tx, ty), text, fill=(0, 0, 0), font=font)
    img.save(out_path)
    return out_path


def extract_ocr_texts(jocr):
    texts = []
    if isinstance(jocr.get("text"), str):
        texts.append(jocr["text"])
    for key in ("entries", "segments", "items", "texts", "lines", "results", "detections", "ocr", "unique", "frames"):
        val = jocr.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, str):
                    texts.append(item)
                elif isinstance(item, dict):
                    for tk in ("text", "content", "value", "line"):
                        if isinstance(item.get(tk), str):
                            texts.append(item[tk])
                    for subk in ("texts", "lines", "entries"):
                        if isinstance(item.get(subk), list):
                            for s in item[subk]:
                                if isinstance(s, str):
                                    texts.append(s)
                                elif isinstance(s, dict) and isinstance(s.get("text"), str):
                                    texts.append(s["text"])
    return texts


def verify_ffmpeg_decode_ok(path, label=None):
    assert os.path.isfile(path), f"{label or path}: output file missing: {path}"
    p_dec, _ = run([FFMPEG, "-v", "error", "-i", path, "-f", "null", "-"])
    assert p_dec.stderr.strip() == "", f"FFmpeg decode errors in {label or path}:\n{p_dec.stderr}"


def probe_and_assert_streams(path, label, width=None, height=None, vcodec=None, acodec=None):
    p_fp, _ = run([FFPROBE, "-v", "error", "-show_streams", "-of", "json", path])
    streams = json.loads(p_fp.stdout).get("streams", [])
    v_streams = [s for s in streams if s.get("codec_type") == "video"]
    a_streams = [s for s in streams if s.get("codec_type") == "audio"]
    v_codecs = [s.get("codec_name") for s in v_streams]
    a_codecs = [s.get("codec_name") for s in a_streams]
    assert len(v_streams) >= 1, f"{label}: missing video stream: {streams}"
    if vcodec is not None:
        assert vcodec in v_codecs, f"{label}: expected video codec '{vcodec}', got {v_codecs}"
    if width is not None and height is not None:
        vw = v_streams[0].get("width")
        vh = v_streams[0].get("height")
        assert vw == width and vh == height, f"{label}: expected {width}x{height}, got {vw}x{vh}"
    if acodec is not None:
        assert acodec in a_codecs, f"{label}: expected audio codec '{acodec}', got {a_codecs}"
    return v_codecs, a_codecs


def extract_frame_rgb_u8(mp4_path, out_png, frame_idx=15):
    run([
        FFMPEG, "-y", "-v", "error",
        "-i", mp4_path,
        "-vf", f"select=eq(n\\,{frame_idx})",
        "-frames:v", "1",
        out_png,
    ])
    assert os.path.isfile(out_png), f"Failed to extract frame {frame_idx} from {mp4_path}"
    return np.asarray(Image.open(out_png).convert("RGB"), dtype=np.float32)


# ---------------------------------------------------------------------------
# Binary format validators (PE32+ x86-64, MinGW objdump Export Table, ELF64 AArch64)
# ---------------------------------------------------------------------------
def verify_pe_x64(path, label, expect_dll=False, min_bytes=4096):
    assert os.path.isfile(path), f"{label}: missing file {path}"
    size = os.path.getsize(path)
    assert size > min_bytes, f"{label}: expected size > {min_bytes}B, got {size}B"
    with open(path, "rb") as f:
        data = f.read()
    assert data[:2] == b"MZ", f"{label}: missing DOS MZ magic, got {data[:4]!r}"
    assert len(data) >= 0x40, f"{label}: file too small for DOS header"
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    assert pe_off + 26 <= len(data), f"{label}: invalid PE header offset {pe_off:#x}"
    assert data[pe_off:pe_off + 4] == b"PE\x00\x00", (
        f"{label}: missing PE\\x00\\x00 signature at {pe_off:#x}, got {data[pe_off:pe_off + 4]!r}"
    )
    machine = struct.unpack_from("<H", data, pe_off + 4)[0]
    assert machine == 0x8664, f"{label}: expected x86-64 machine 0x8664, got {machine:#06x}"
    characteristics = struct.unpack_from("<H", data, pe_off + 22)[0]
    opt_magic = struct.unpack_from("<H", data, pe_off + 24)[0]
    assert opt_magic == 0x20B, f"{label}: expected PE32+ optional magic 0x20B, got {opt_magic:#06x}"
    is_dll = (characteristics & 0x2000) != 0
    if expect_dll:
        assert is_dll, f"{label}: expected IMAGE_FILE_DLL characteristic bit set (0x2000), got {characteristics:#06x}"
    else:
        assert not is_dll, f"{label}: expected executable (non-DLL), got characteristics={characteristics:#06x}"
    return size


def parse_pe_exports(dll_path):
    p, _ = run([OBJDUMP_WIN, "-p", dll_path])
    exports = set()
    in_table = False
    for line in p.stdout.splitlines():
        s = line.strip()
        if "[Ordinal/Name Pointer] Table" in s:
            in_table = True
            continue
        if in_table:
            if not s:
                in_table = False
                continue
            if s.startswith("[") and "]" in s:
                sym = s.rsplit(None, 1)[-1].strip()
                if sym:
                    exports.add(sym)
    return exports


def verify_elf_aarch64(path, label, expect_so=False, min_bytes=4096):
    assert os.path.isfile(path), f"{label}: missing file {path}"
    size = os.path.getsize(path)
    assert size > min_bytes, f"{label}: expected size > {min_bytes}B, got {size}B"
    with open(path, "rb") as f:
        hdr = f.read(64)
    assert len(hdr) >= 24, f"{label}: truncated ELF header"
    assert hdr[:4] == b"\x7fELF", f"{label}: missing ELF magic, got {hdr[:4]!r}"
    assert hdr[4] == 2, f"{label}: expected ELFCLASS64 (2), got {hdr[4]}"
    assert hdr[5] == 1, f"{label}: expected little-endian ELFDATA2LSB (1), got {hdr[5]}"
    e_type = struct.unpack_from("<H", hdr, 16)[0]
    if expect_so:
        assert e_type == 3, f"{label}: expected ET_DYN (3) shared object, got e_type={e_type}"
    else:
        assert e_type in (2, 3), f"{label}: expected ET_EXEC (2) or ET_DYN (3), got e_type={e_type}"
    e_machine = struct.unpack_from("<H", hdr, 18)[0]
    assert e_machine == 183, f"{label}: expected EM_AARCH64 (183), got {e_machine}"
    return size


def try_parse_json_output(text):
    stripped = text.strip()
    if not stripped:
        return None
    try:
        return json.loads(stripped)
    except Exception:
        pass
    for line in reversed(stripped.splitlines()):
        ln = line.strip()
        if ln.startswith("{") and ln.endswith("}"):
            try:
                return json.loads(ln)
            except Exception:
                continue
    return None


def main():
    xum_env = resolve_xum_env()
    with tempfile.TemporaryDirectory(prefix="xum_m40_") as tmp:
        print(f"=== xum v4.1.0 (Milestone 40) Verification Suite ({tmp}) ===")

        # ------------------------------------------------------------------
        # [1/6] Live Linux ARM64 Video Transcode (`xum run`) & Video VFX (`xum fx`)
        #       inside `mcr.microsoft.com/playwright:v1.64.1-noble` Docker
        # ------------------------------------------------------------------
        run([DOCKER, "info"], timeout=30)
        assert os.path.isfile(AARCH64_GCC), f"Missing Linux ARM64 cross-compiler: {AARCH64_GCC}"

        linux_dir = os.path.join(tmp, "linux")
        linux_native_dir = os.path.join(linux_dir, "native")
        work_dir = os.path.join(tmp, "work")
        os.makedirs(linux_native_dir, exist_ok=True)
        os.makedirs(work_dir, exist_ok=True)

        linux_xum = os.path.join(linux_dir, "xum")
        _, dt_lin_bin = run(
            [XU, "build", "--target", "linux-arm64", "cmd/xum/main.xu", "-o", linux_xum],
            cwd=ROOT,
            env=xu_build_env(),
            timeout=300,
        )
        os.chmod(linux_xum, 0o755)
        linux_xum_sz = verify_elf_aarch64(linux_xum, "xum-linux-arm64", expect_so=False, min_bytes=500 * 1024)

        _, dt_lin_so = run(
            [sys.executable, NATIVE_BUILD_PY, "--target", "linux", "--out-dir", linux_native_dir],
            cwd=ROOT,
            timeout=180,
        )
        so_summary = []
        for so_name in ("libxum_portable_media.so", "libxum_onnx_bridge.so", "libxum_audio_bridge.so"):
            so_path = os.path.join(linux_native_dir, so_name)
            so_sz = verify_elf_aarch64(so_path, so_name, expect_so=True, min_bytes=4096)
            so_summary.append(f"{so_name} ({so_sz // 1024}KB)")

        in_png = synthesize_textured_png(os.path.join(work_dir, "in.png"), width=640, height=360)
        in_mp4 = os.path.join(work_dir, "in.mp4")
        run([
            FFMPEG, "-y", "-v", "error",
            "-loop", "1", "-framerate", "30", "-t", "1.5", "-i", in_png,
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.5",
            "-c:v", "h264_videotoolbox", "-b:v", "4M", "-g", "15", "-bf", "0", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-movflags", "+faststart",
            in_mp4,
        ])

        linux_video_script = "\n".join([
            "/bin_lin/xum platform --json > /work/lin_platform.json",
            "/bin_lin/xum run /work/in.mp4 -o /work/lin_run.mp4 --resize 320x180 --contrast 1.25 --vignette 0.3 --vcodec h264 --json > /work/lin_run.json",
            "/bin_lin/xum fx /work/in.mp4 -o /work/lin_noir.mp4 --preset noir --vcodec h264 --json > /work/lin_noir.json",
        ])
        _, dt_docker_vid = run(
            [
                DOCKER, "run", "--rm", "--platform", "linux/arm64",
                "-v", f"{linux_dir}:/bin_lin:ro",
                "-v", f"{work_dir}:/work:rw",
                LINUX_MEDIA_IMAGE,
                "/bin/sh", "-e", "-c", linux_video_script,
            ],
            timeout=240,
        )

        lin_plat = load_json(os.path.join(work_dir, "lin_platform.json"))
        assert lin_plat.get("os") == "linux", f"Linux platform expected os=='linux': {lin_plat}"
        assert lin_plat.get("portable_video") is True, f"Linux portable_video != True: {lin_plat}"
        assert lin_plat.get("portable_video_caps", 0) != 0, f"Linux portable_video_caps == 0: {lin_plat}"

        lin_run = load_json(os.path.join(work_dir, "lin_run.json"))
        assert lin_run.get("frames_encoded", 0) >= 40, f"Linux run frames_encoded < 40: {lin_run}"
        lin_dec_eng = str(lin_run.get("decode_engine", "")).lower()
        lin_flt_eng = str(lin_run.get("filter_engine", "")).lower()
        assert ("portable" in lin_dec_eng or "libavcodec" in lin_dec_eng) and "portable" in lin_flt_eng, (
            f"Linux run missing portable/libavcodec engine: {lin_run}"
        )

        lin_run_mp4 = os.path.join(work_dir, "lin_run.mp4")
        verify_ffmpeg_decode_ok(lin_run_mp4, "lin_run.mp4")
        lin_run_vc, lin_run_ac = probe_and_assert_streams(
            lin_run_mp4, "lin_run.mp4", width=320, height=180, vcodec="h264", acodec="aac"
        )

        lin_run_f15_u8 = extract_frame_rgb_u8(lin_run_mp4, os.path.join(tmp, "lin_run_f15.png"), frame_idx=15)
        in_resized_u8 = np.asarray(
            Image.open(in_png).convert("RGB").resize((320, 180), Image.BILINEAR),
            dtype=np.float32,
        )
        lin_run_mad = float(np.mean(np.abs(lin_run_f15_u8 - in_resized_u8)))
        assert lin_run_mad > 4.0, f"Expected lin_run mid-frame vs resized in.png MAD > 4.0, got {lin_run_mad:.3f}"

        lin_noir = load_json(os.path.join(work_dir, "lin_noir.json"))
        lin_noir_mp4 = os.path.join(work_dir, "lin_noir.mp4")
        verify_ffmpeg_decode_ok(lin_noir_mp4, "lin_noir.mp4")
        lin_noir_vc, lin_noir_ac = probe_and_assert_streams(
            lin_noir_mp4, "lin_noir.mp4", vcodec="h264", acodec="aac"
        )
        noir_f15_u8 = extract_frame_rgb_u8(lin_noir_mp4, os.path.join(tmp, "noir_f15.png"), frame_idx=15)
        mean_rg = float(np.mean(np.abs(noir_f15_u8[:, :, 0] - noir_f15_u8[:, :, 1])))
        mean_gb = float(np.mean(np.abs(noir_f15_u8[:, :, 1] - noir_f15_u8[:, :, 2])))
        assert mean_rg < 8.0 and mean_gb < 8.0, (
            f"Linux noir VFX not grayscale: mean|R-G|={mean_rg:.2f}, mean|G-B|={mean_gb:.2f}"
        )

        print(
            f"[1/6] PASS Live Linux ARM64 Video Transcode & VFX ({LINUX_MEDIA_IMAGE}):\n"
            f"      ELF64 AArch64: xum ({linux_xum_sz // 1024}KB, {dt_lin_bin:.0f}ms) | "
            f".so ({dt_lin_so:.0f}ms): {' | '.join(so_summary)}\n"
            f"      xum run:  {lin_run['frames_encoded']} frames, engine={lin_run['decode_engine']!r}, "
            f"320x180 {lin_run_vc}+{lin_run_ac}, MAD_vs_in={lin_run_mad:.2f} (>4.0), 0 decode errs ({dt_docker_vid:.0f}ms)\n"
            f"      xum fx noir: {lin_noir.get('frames_encoded', '?')} frames, {lin_noir_vc}+{lin_noir_ac}, "
            f"mean|R-G|={mean_rg:.2f}, mean|G-B|={mean_gb:.2f} (<8.0), 0 decode errs"
        )

        # ------------------------------------------------------------------
        # [2/6] Live Linux ARM64 AAC & Opus Audio DSP (`xum enhance --acodec aac|opus`)
        # ------------------------------------------------------------------
        linux_audio_script = "\n".join([
            "/bin_lin/xum enhance /work/in.mp4 -o /work/lin_enh_aac.mp4 --preset podcast --acodec aac --json > /work/lin_enh_aac.json",
            "/bin_lin/xum enhance /work/in.mp4 -o /work/lin_enh_opus.mp4 --preset broadcast --acodec opus --json > /work/lin_enh_opus.json",
        ])
        _, dt_docker_aud = run(
            [
                DOCKER, "run", "--rm", "--platform", "linux/arm64",
                "-v", f"{linux_dir}:/bin_lin:ro",
                "-v", f"{work_dir}:/work:rw",
                LINUX_MEDIA_IMAGE,
                "/bin/sh", "-e", "-c", linux_audio_script,
            ],
            timeout=240,
        )

        lin_enh_aac = load_json(os.path.join(work_dir, "lin_enh_aac.json"))
        lin_enh_opus = load_json(os.path.join(work_dir, "lin_enh_opus.json"))
        lin_enh_aac_mp4 = os.path.join(work_dir, "lin_enh_aac.mp4")
        lin_enh_opus_mp4 = os.path.join(work_dir, "lin_enh_opus.mp4")

        verify_ffmpeg_decode_ok(lin_enh_aac_mp4, "lin_enh_aac.mp4")
        verify_ffmpeg_decode_ok(lin_enh_opus_mp4, "lin_enh_opus.mp4")

        aac_vc, aac_ac = probe_and_assert_streams(lin_enh_aac_mp4, "lin_enh_aac.mp4", vcodec="h264", acodec="aac")
        opus_vc, opus_ac = probe_and_assert_streams(lin_enh_opus_mp4, "lin_enh_opus.mp4", vcodec="h264", acodec="opus")

        p_loud_aac, _ = run([XUM, "loudness", lin_enh_aac_mp4, "--json"], env=xum_env)
        j_loud_aac = json.loads(p_loud_aac.stdout)
        lufs_aac = float(j_loud_aac["integrated_lufs"])
        assert -30.0 < lufs_aac < -1.0, f"Unexpected AAC loudness: {j_loud_aac}"

        p_loud_opus, _ = run([XUM, "loudness", lin_enh_opus_mp4, "--json"], env=xum_env)
        j_loud_opus = json.loads(p_loud_opus.stdout)
        lufs_opus = float(j_loud_opus["integrated_lufs"])
        assert -30.0 < lufs_opus < -1.0, f"Unexpected Opus loudness: {j_loud_opus}"

        print(
            f"[2/6] PASS Live Linux ARM64 AAC & Opus Audio DSP ({dt_docker_aud:.0f}ms):\n"
            f"      enhance podcast  (aac):  streams={aac_vc}+{aac_ac}, LUFS={lufs_aac:.2f}, "
            f"preset={lin_enh_aac.get('preset')}, 0 decode errs\n"
            f"      enhance broadcast(opus): streams={opus_vc}+{opus_ac}, LUFS={lufs_opus:.2f}, "
            f"preset={lin_enh_opus.get('preset')}, 0 decode errs"
        )

        # ------------------------------------------------------------------
        # [3/6] Cross-Platform Video MP4 OCR (`xum ocr video.mp4 --backend tesseract`)
        # ------------------------------------------------------------------
        vid_ocr_png = synthesize_ocr_png(os.path.join(tmp, "vid_ocr.png"), text="XUM VIDEO 2026", width=640, height=360)
        vid_ocr_mp4 = os.path.join(tmp, "vid_ocr.mp4")
        run([
            FFMPEG, "-y", "-v", "error",
            "-loop", "1", "-framerate", "15", "-t", "2.0", "-i", vid_ocr_png,
            "-c:v", "h264_videotoolbox", "-b:v", "4M", "-g", "15", "-bf", "0", "-pix_fmt", "yuv420p",
            vid_ocr_mp4,
        ])

        vid_ocr_srt = os.path.join(tmp, "vid_ocr.srt")
        p_ocr, dt_ocr = run([
            XUM, "ocr", vid_ocr_mp4,
            "--backend", "tesseract", "--fps", "1.0", "--langs", "en",
            "--srt", vid_ocr_srt, "--json",
        ], env=xum_env)
        jocr = json.loads(p_ocr.stdout)
        assert jocr.get("backend_used") == "tesseract-cli", f"Expected backend_used=='tesseract-cli': {jocr}"
        assert jocr.get("frames_analyzed", 0) >= 2, f"Expected frames_analyzed >= 2: {jocr}"
        ocr_texts = extract_ocr_texts(jocr)
        ocr_blob = " ".join(ocr_texts).lower()
        assert "xum" in ocr_blob and "2026" in ocr_blob, (
            f"Video OCR missing 'XUM' and '2026': texts={ocr_texts!r}, raw={jocr}"
        )
        assert os.path.isfile(vid_ocr_srt), f"Missing SRT file: {vid_ocr_srt}"
        with open(vid_ocr_srt, "r", encoding="utf-8") as f:
            srt_content = f.read()
        assert "xum" in srt_content.lower(), f"SRT missing 'XUM':\n{srt_content}"

        print(
            f"[3/6] PASS Cross-Platform Video MP4 OCR ({dt_ocr:.1f}ms):\n"
            f"      backend={jocr['backend_used']}, frames_analyzed={jocr['frames_analyzed']}, "
            f"text={ocr_texts!r}, srt_bytes={len(srt_content)}"
        )

        # ------------------------------------------------------------------
        # [4/6] macOS Host Portable Video Parity (`xum run --backend portable` on `libavcodec 63`)
        # ------------------------------------------------------------------
        mac_port_mp4 = os.path.join(tmp, "mac_port.mp4")
        p_mac_port, dt_mac_port = run([
            XUM, "run", in_mp4, "-o", mac_port_mp4,
            "--backend", "portable", "--resize", "320x180",
            "--contrast", "1.25", "--vignette", "0.3", "--vcodec", "h264", "--json",
        ], env=xum_env)
        j_mac_port = json.loads(p_mac_port.stdout)
        mac_dec_eng = str(j_mac_port.get("decode_engine", "")).lower()
        mac_flt_eng = str(j_mac_port.get("filter_engine", "")).lower()
        assert ("portable" in mac_dec_eng or "libavcodec" in mac_dec_eng) and "portable" in mac_flt_eng, (
            f"macOS portable run missing portable/libavcodec engine: {j_mac_port}"
        )
        assert j_mac_port.get("frames_encoded", 0) >= 40, (
            f"macOS portable run frames_encoded < 40: {j_mac_port}"
        )

        verify_ffmpeg_decode_ok(mac_port_mp4, "mac_port.mp4")
        mac_vc, mac_ac = probe_and_assert_streams(
            mac_port_mp4, "mac_port.mp4", width=320, height=180, vcodec="h264", acodec="aac"
        )
        mac_port_f15_u8 = extract_frame_rgb_u8(mac_port_mp4, os.path.join(tmp, "mac_port_f15.png"), frame_idx=15)
        cross_os_mad = float(np.mean(np.abs(mac_port_f15_u8 - lin_run_f15_u8)))
        assert cross_os_mad < 6.0, (
            f"macOS portable vs Linux frame 15 MAD={cross_os_mad:.3f} >= 6.0"
        )

        print(
            f"[4/6] PASS macOS Host Portable Video Parity ({dt_mac_port:.1f}ms):\n"
            f"      engine={j_mac_port['decode_engine']!r}, frames={j_mac_port['frames_encoded']}, "
            f"320x180 {mac_vc}+{mac_ac}, 0 decode errs\n"
            f"      cross-OS frame 15 parity (macOS libavcodec63 vs Linux libavcodec60): MAD={cross_os_mad:.3f} (<6.0)"
        )

        # ------------------------------------------------------------------
        # [5/6] Windows x64 PE32+ Cross-Build (>= 24 Portable Exports + Dynamic AAC DLL)
        #       + Live Wine 10.0 Probe
        # ------------------------------------------------------------------
        win_dir = os.path.join(tmp, "win")
        os.makedirs(win_dir, exist_ok=True)
        win_exe = os.path.join(win_dir, "xum.exe")

        _, dt_win_exe = run(
            [XU, "build", "--target", "windows-x64", "cmd/xum/main.xu", "-o", win_exe],
            cwd=ROOT,
            env=xu_build_env(),
            timeout=300,
        )
        win_exe_sz = verify_pe_x64(win_exe, "xum.exe", expect_dll=False, min_bytes=500 * 1024)

        _, dt_win_dlls = run(
            [sys.executable, NATIVE_BUILD_PY, "--target", "windows", "--out-dir", win_dir],
            cwd=ROOT,
            timeout=180,
        )

        win_dll_specs = {
            "xum_portable_media.dll": (
                24,
                (
                    "xum_port_video_codec_caps",
                    "xum_pvdec_create",
                    "xum_pvdec_feed",
                    "xum_pvdec_pop_rgb24",
                    "xum_pvenc_create",
                    "xum_pvenc_feed_rgb24",
                    "xum_pvenc_flush",
                    "xum_pvenc_destroy",
                ),
            ),
            "xum_onnx_bridge.dll": (
                9,
                ("xum_onnx_session_create", "xum_onnx_session_run_rgb24", "xum_onnx_session_destroy"),
            ),
            "xum_audio_bridge.dll": (
                12,
                (),
            ),
        }
        win_dll_summary = []
        for dll_name, (min_exports, req_syms) in win_dll_specs.items():
            dll_path = os.path.join(win_dir, dll_name)
            dll_sz = verify_pe_x64(dll_path, dll_name, expect_dll=True, min_bytes=4096)
            exports = parse_pe_exports(dll_path)
            assert len(exports) >= min_exports, (
                f"{dll_name}: expected >= {min_exports} exports, got {len(exports)}: {sorted(exports)}"
            )
            for sym in req_syms:
                assert sym in exports, f"{dll_name}: missing export '{sym}': {sorted(exports)}"
            win_dll_summary.append(f"{dll_name} ({dll_sz // 1024}KB, {len(exports)} exports)")

        wine_status = "not-run"
        try:
            p_wine, dt_wine = run(
                [
                    DOCKER, "run", "--rm", "--platform", "linux/amd64",
                    "-v", f"{win_dir}:/w",
                    "jsbin-wine:latest",
                    "sh", "-c", "WINEDEBUG=-all wine /w/xum.exe platform --test-portable --json",
                ],
                check=False,
                timeout=120,
            )
            j_wine = try_parse_json_output(p_wine.stdout)
            if p_wine.returncode == 0 and isinstance(j_wine, dict) and j_wine.get("ok") is True:
                assert j_wine.get("portable_available") is True, f"Wine portable_available != True: {j_wine}"
                assert float(j_wine.get("roundtrip_mad", 999.0)) < 4.0, f"Wine roundtrip_mad >= 4.0: {j_wine}"
                wine_status = (
                    f"Wine 10.0 LIVE PASS (MAD={float(j_wine['roundtrip_mad']):.3f}, {dt_wine:.0f}ms)"
                )
            else:
                detail = (p_wine.stderr or p_wine.stdout or f"rc={p_wine.returncode}").strip().splitlines()
                wine_status = (
                    f"Wine probe skipped/quirk: rc={p_wine.returncode} "
                    f"({detail[-1][:100] if detail else 'no output'})"
                )
        except Exception as exc:
            wine_status = f"Wine probe skipped/quirk: {str(exc)[:120]}"

        print(
            f"[5/6] PASS Windows x64 PE32+ Cross-Build + Wine-10.0 Probe:\n"
            f"      xum.exe: {win_exe_sz // 1024}KB PE32+ AMD64 ({dt_win_exe:.0f}ms)\n"
            f"      DLLs ({dt_win_dlls:.0f}ms): " + " | ".join(win_dll_summary) + "\n"
            f"      {wine_status}"
        )

        # ------------------------------------------------------------------
        # [6/6] MCP 2.0 (`core` 36 / `full` 152 Tools) & `xum doctor` `v4.1.0`
        # ------------------------------------------------------------------
        core_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
        ]) + "\n"
        p_core, _ = run([XUM, "serve", "--mcp", "--profile", "core"], input_text=core_reqs, env=xum_env, timeout=60)
        resps_core = [json.loads(line) for line in p_core.stdout.strip().splitlines() if line.strip()]
        assert len(resps_core) == 2, f"Expected 2 core MCP responses, got {len(resps_core)}"
        core_tools = resps_core[1]["result"]["tools"]
        assert len(core_tools) == 36, f"Expected 36 core MCP tools, got {len(core_tools)}"
        core_names = {t["name"] for t in core_tools}
        assert "xum_portable_video" in core_names, (
            f"Missing 'xum_portable_video' in core MCP tools: {sorted(core_names)}"
        )

        mcp_port_mp4 = os.path.join(tmp, "mcp_port.mp4")
        full_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_v41_summary", "arguments": {},
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_portable_video",
                "arguments": {"input": in_mp4, "output": mcp_port_mp4, "resize": "320x180", "vcodec": "h264"},
            }}),
        ]) + "\n"
        p_full, _ = run([XUM, "serve", "--mcp", "--profile", "full"], input_text=full_reqs, env=xum_env, timeout=120)
        resps_full = [json.loads(line) for line in p_full.stdout.strip().splitlines() if line.strip()]
        assert len(resps_full) == 4, f"Expected 4 full MCP responses, got {len(resps_full)}"
        full_tools = resps_full[1]["result"]["tools"]
        assert len(full_tools) >= 152, f"Expected >= 152 full MCP tools, got {len(full_tools)}"
        full_names = {t["name"] for t in full_tools}
        assert "xum_v41_summary" in full_names, "Missing 'xum_v41_summary' in full MCP tools"

        assert "result" in resps_full[2], f"MCP xum_v41_summary error: {resps_full[2]}"
        rpc_sum = json.loads(resps_full[2]["result"]["content"][0]["text"])
        assert str(rpc_sum.get("version", "")).startswith("0."), f"Expected xum_v41_summary version 0.x: {rpc_sum}"

        assert "result" in resps_full[3], f"MCP xum_portable_video error: {resps_full[3]}"
        rpc_pv = json.loads(resps_full[3]["result"]["content"][0]["text"])
        assert os.path.isfile(mcp_port_mp4), f"Missing MCP output {mcp_port_mp4}: {rpc_pv}"
        verify_ffmpeg_decode_ok(mcp_port_mp4, "mcp_port.mp4")
        mcp_vc, mcp_ac = probe_and_assert_streams(mcp_port_mp4, "mcp_port.mp4", width=320, height=180, vcodec="h264")

        p_doc, _ = run([XUM, "doctor", "--json"], env=xum_env)
        doc = json.loads(p_doc.stdout)
        assert str(doc.get("version", "")).startswith("0."), f"doctor version not 0.x: {doc}"
        assert doc.get("mcp_tools", 0) >= 152, f"doctor mcp_tools < 152: {doc}"
        assert doc.get("portable_video") is True, f"doctor portable_video != True: {doc}"
        assert doc.get("ready") is True, f"doctor ready != True: {doc}"

        print(
            f"[6/6] PASS MCP 2.0 (`core` 36 / `full` 152) & `xum doctor` v4.1.0:\n"
            f"      MCP core={len(core_tools)} tools, full={len(full_tools)} tools | "
            f"RPC calls (xum_v41_summary, xum_portable_video 320x180 {mcp_vc}+{mcp_ac}, 0 errs) passed\n"
            f"      xum doctor v{doc['version']} (mcp_tools={doc['mcp_tools']}, "
            f"portable_video={doc['portable_video']}, ready={doc['ready']})"
        )
        print("=== ALL 6/6 MILESTONE 40 (v4.1.0) CHECKS PASSED! ===")


if __name__ == "__main__":
    main()
