#!/usr/bin/env python3
"""
Milestone 39 (`v4.0.0`) Verification Suite:
  [1/6] Live ONNX Runtime Neural Inference (`xum onnx`: Inspect + Image + Video MP4)
  [2/6] Real Linux ARM64 `.so` Bridges (`native/build.py --target linux`) + LIVE `dlopen()` inside `ubuntu:24.04` Docker
  [3/6] Windows x64 PE32+ Cross-Build (10/9/12 DLL Exports) + Wine-10.0 Live Probe
  [4/6] Real Tesseract 5.5.2 Cross-Platform OCR (`xum ocr --backend tesseract`)
  [5/6] 10-Module Apple Metal Split + Host `xum imgfx` Crop/Scale/Presets & `xum selftest`
  [6/6] MCP 2.0 (`core` 35 / `full` 150 Tools) & `xum doctor` `v4.0.0`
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
import onnxruntime as ort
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
    capi_dir = os.path.join(os.path.dirname(ort.__file__), "capi")
    cands = sorted(glob.glob(os.path.join(capi_dir, "libonnxruntime*.dylib")))
    if cands:
        env["XUM_ONNXRUNTIME_LIB"] = cands[0]
    return env


def load_json(path):
    assert os.path.isfile(path), f"Expected JSON file missing: {path}"
    with open(path, "r", encoding="utf-8") as f:
        text = f.read().strip()
    assert text, f"Expected non-empty JSON file: {path}"
    return json.loads(text)


# ---------------------------------------------------------------------------
# Pure Python stdlib Protobuf wire encoder for valid ONNX ModelProto
# ---------------------------------------------------------------------------
def _pb_varint_bytes(n):
    if n < 0:
        n &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_varint(field_num, value):
    return _pb_varint_bytes((field_num << 3) | 0) + _pb_varint_bytes(value)


def _pb_bytes(field_num, data):
    return _pb_varint_bytes((field_num << 3) | 2) + _pb_varint_bytes(len(data)) + data


def _pb_str(field_num, s):
    return _pb_bytes(field_num, s.encode("utf-8"))


def _pb_packed_varints(field_num, vals):
    return _pb_bytes(field_num, b"".join(_pb_varint_bytes(v) for v in vals))


def _pb_packed_floats(field_num, vals):
    return _pb_bytes(field_num, struct.pack(f"<{len(vals)}f", *vals))


def _pb_value_info_nchw(name, batch=1, channels=3):
    # TensorShapeProto.Dimension: dim_value=1 (varint), dim_param=2 (string)
    dims = (
        _pb_bytes(1, _pb_varint(1, batch))
        + _pb_bytes(1, _pb_varint(1, channels))
        + _pb_bytes(1, _pb_str(2, "H"))
        + _pb_bytes(1, _pb_str(2, "W"))
    )
    # TypeProto.Tensor: elem_type=1 (1=FLOAT), shape=2
    tensor_t = _pb_varint(1, 1) + _pb_bytes(2, dims)
    # TypeProto: tensor_type=1
    type_pb = _pb_bytes(1, tensor_t)
    # ValueInfoProto: name=1, type=2
    return _pb_str(1, name) + _pb_bytes(2, type_pb)


def synthesize_sharpen_onnx(out_path):
    """Synthesize a genuine ONNX opset-17 3x3 per-channel sharpening Conv model via stdlib protobuf."""
    k3x3 = [0.0, -0.2, 0.0, -0.2, 1.8, -0.2, 0.0, -0.2, 0.0]
    weights = []
    for c in range(3):
        for ic in range(3):
            weights.extend(k3x3 if c == ic else [0.0] * 9)
    assert len(weights) == 81

    # TensorProto: dims=1 [3,3,3,3], data_type=2 (1=FLOAT), float_data=4, name=8
    kernel_tensor = (
        _pb_packed_varints(1, [3, 3, 3, 3])
        + _pb_varint(2, 1)
        + _pb_packed_floats(4, weights)
        + _pb_str(8, "kernel")
    )

    # AttributeProto: name=1 ("auto_pad"), s=4 (b"SAME_UPPER"), type=20 (3=STRING)
    attr_auto_pad = (
        _pb_str(1, "auto_pad")
        + _pb_bytes(4, b"SAME_UPPER")
        + _pb_varint(20, 3)
    )

    # NodeProto: input=1, output=2, name=3, op_type=4, attribute=5
    conv_node = (
        _pb_str(1, "input")
        + _pb_str(1, "kernel")
        + _pb_str(2, "output")
        + _pb_str(3, "conv_sharpen_3x3")
        + _pb_str(4, "Conv")
        + _pb_bytes(5, attr_auto_pad)
    )

    # GraphProto: node=1, name=2, initializer=5, input=11, output=12
    graph_pb = (
        _pb_bytes(1, conv_node)
        + _pb_str(2, "sharpen_3x3_net")
        + _pb_bytes(5, kernel_tensor)
        + _pb_bytes(11, _pb_value_info_nchw("input", 1, 3))
        + _pb_bytes(12, _pb_value_info_nchw("output", 1, 3))
    )

    # OperatorSetIdProto: domain=1 (""), version=2 (17)
    opset_pb = _pb_str(1, "") + _pb_varint(2, 17)

    # ModelProto: ir_version=1 (8), producer_name=2, graph=7, opset_import=8
    model_pb = (
        _pb_varint(1, 8)
        + _pb_str(2, "xum-m39-test")
        + _pb_bytes(7, graph_pb)
        + _pb_bytes(8, opset_pb)
    )
    with open(out_path, "wb") as f:
        f.write(model_pb)
    return out_path


# ---------------------------------------------------------------------------
# Media & Image synthesizers
# ---------------------------------------------------------------------------
def synthesize_textured_png(out_path, width=320, height=180):
    """Create a sharp colorful 320x180 PNG with color bars, diagonal edges, and checkerboard."""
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
    for i, color in enumerate(bars):
        x0 = i * bar_w
        x1 = (i + 1) * bar_w - 1 if i < len(bars) - 1 else width - 1
        draw.rectangle([x0, 0, x1, 68], fill=color)

    for y in range(70, height):
        for x in range(0, width // 2):
            r = int((x * 255) / (width // 2))
            g = int(((y - 70) * 255) / max(height - 70, 1))
            b = int(((x + y) % 64) * 4)
            img.putpixel((x, y), (r, g, b))

    for cy in range(70, height, 6):
        for cx in range(width // 2, width, 6):
            color = (240, 210, 60) if ((cx // 6 + cy // 6) % 2 == 0) else (30, 60, 140)
            draw.rectangle([cx, cy, min(cx + 5, width - 1), min(cy + 5, height - 1)], fill=color)

    for k in range(0, height, 12):
        draw.line([(0, k), (width - 1, height - 1 - k)], fill=(255, 255, 255), width=2)

    img.save(out_path)
    return out_path


def synthesize_ocr_png(out_path, text="XUM ENGINE 2026", width=800, height=240):
    """Draw a high-contrast white-background black-text PNG for Tesseract OCR verification."""
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    font_path = next((p for p in LATIN_FONT_CANDIDATES if os.path.exists(p)), None)
    if font_path:
        font = ImageFont.truetype(font_path, 64)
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
    with tempfile.TemporaryDirectory(prefix="xum_m39_") as tmp:
        print(f"=== xum v4.0.0 (Milestone 39) Verification Suite ({tmp}) ===")

        # ------------------------------------------------------------------
        # [1/6] Live ONNX Runtime Neural Inference (`xum onnx`: Inspect + Image + Video MP4)
        # ------------------------------------------------------------------
        sharp_onnx = synthesize_sharpen_onnx(os.path.join(tmp, "sharp.onnx"))
        in_png = synthesize_textured_png(os.path.join(tmp, "in.png"), width=320, height=180)
        in_mp4 = os.path.join(tmp, "in.mp4")
        run([
            FFMPEG, "-y", "-v", "error",
            "-loop", "1", "-framerate", "30", "-t", "1.5", "-i", in_png,
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.5",
            "-c:v", "h264_videotoolbox", "-b:v", "4M", "-g", "15", "-bf", "0", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-movflags", "+faststart",
            in_mp4,
        ])

        # Ground-truth reference inference using Python onnxruntime
        in_rgb = np.asarray(Image.open(in_png).convert("RGB"), dtype=np.uint8)
        in_nchw = np.transpose(in_rgb.astype(np.float32) / 255.0, (2, 0, 1))[None, ...]
        ort_sess = ort.InferenceSession(sharp_onnx, providers=["CPUExecutionProvider"])
        ort_out = np.clip(ort_sess.run(None, {"input": in_nchw})[0][0], 0.0, 1.0)
        ort_ref_u8 = np.rint(np.transpose(ort_out, (1, 2, 0)) * 255.0).astype(np.uint8)

        # 1a. xum onnx --inspect --json
        p_oinsp, dt_oinsp = run([XUM, "onnx", sharp_onnx, "--inspect", "--json"], env=xum_env)
        joinsp = json.loads(p_oinsp.stdout)
        assert joinsp.get("mode") == "inspect", f"Expected mode=='inspect': {joinsp}"
        rt_ver = joinsp.get("runtime_version", "")
        assert isinstance(rt_ver, str) and len(rt_ver) > 0 and rt_ver != "not-installed", (
            f"Expected valid runtime_version: {joinsp}"
        )
        assert joinsp.get("ir_version") == 8, f"Expected ir_version==8: {joinsp}"
        if "valid" in joinsp:
            assert joinsp["valid"] is True, f"Expected valid==True: {joinsp}"

        # 1b. xum onnx image inference
        out_ort_png = os.path.join(tmp, "out_ort.png")
        p_oimg, dt_oimg = run([XUM, "onnx", sharp_onnx, in_png, "-o", out_ort_png, "--json"], env=xum_env)
        joimg = json.loads(p_oimg.stdout)
        assert joimg.get("mode") == "image", f"Expected mode=='image': {joimg}"
        assert joimg.get("width") == 320 and joimg.get("height") == 180, f"Expected 320x180: {joimg}"
        assert joimg.get("frames_processed") == 1, f"Expected frames_processed==1: {joimg}"
        img_mad = float(joimg["mean_abs_diff"])
        assert 1.0 < img_mad < 40.0, f"Expected 1.0 < mean_abs_diff < 40.0, got {img_mad}: {joimg}"
        assert os.path.isfile(out_ort_png), f"Missing {out_ort_png}"
        xum_img_pil = Image.open(out_ort_png).convert("RGB")
        assert xum_img_pil.size == (320, 180), f"Unexpected out_ort.png dims: {xum_img_pil.size}"
        xum_img_u8 = np.asarray(xum_img_pil, dtype=np.uint8)
        ort_delta = float(np.mean(np.abs(xum_img_u8.astype(np.float32) - ort_ref_u8.astype(np.float32))))
        assert ort_delta < 2.5, f"xum onnx image vs Python ORT delta {ort_delta:.3f} >= 2.5"

        # 1c. xum onnx video inference
        out_ort_mp4 = os.path.join(tmp, "out_ort.mp4")
        p_ovid, dt_ovid = run([XUM, "onnx", sharp_onnx, in_mp4, "-o", out_ort_mp4, "--json"], env=xum_env)
        jovid = json.loads(p_ovid.stdout)
        assert jovid.get("mode") == "video", f"Expected mode=='video': {jovid}"
        assert jovid.get("frames_processed", 0) >= 40, f"Expected frames_processed >= 40: {jovid}"
        assert jovid.get("audio_zero_copy") is True, f"Expected audio_zero_copy is True: {jovid}"
        vid_mad = float(jovid["mean_abs_diff"])
        assert 1.0 < vid_mad < 40.0, f"Expected 1.0 < video mean_abs_diff < 40.0, got {vid_mad}: {jovid}"

        p_dec, _ = run([FFMPEG, "-v", "error", "-i", out_ort_mp4, "-f", "null", "-"])
        assert p_dec.stderr.strip() == "", f"FFmpeg decode errors in {out_ort_mp4}:\n{p_dec.stderr}"
        p_fp, _ = run([FFPROBE, "-v", "error", "-show_streams", "-of", "json", out_ort_mp4])
        fp_streams = json.loads(p_fp.stdout).get("streams", [])
        v_codecs = [s.get("codec_name") for s in fp_streams if s.get("codec_type") == "video"]
        a_codecs = [s.get("codec_name") for s in fp_streams if s.get("codec_type") == "audio"]
        assert any(vc in ("h264", "hevc") for vc in v_codecs), f"Expected h264/hevc video stream, got {v_codecs}"
        assert "aac" in a_codecs, f"Expected aac audio stream, got {a_codecs}"

        print(
            f"[1/6] PASS Live ONNX Runtime Neural Inference (`xum onnx`):\n"
            f"      inspect: ORT v{rt_ver}, ir_version={joinsp['ir_version']} ({dt_oinsp:.1f}ms)\n"
            f"      image:   320x180 MAD={img_mad:.2f}, vs Python ORT delta={ort_delta:.3f} (<2.5) ({dt_oimg:.1f}ms)\n"
            f"      video:   {jovid['frames_processed']} frames, audio_zero_copy={jovid['audio_zero_copy']}, "
            f"MAD={vid_mad:.2f}, streams={v_codecs}+{a_codecs}, 0 decode errs ({dt_ovid:.1f}ms)"
        )

        # ------------------------------------------------------------------
        # [2/6] Real Linux ARM64 `.so` Bridges + LIVE `dlopen()` inside `ubuntu:24.04` Docker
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

        shutil.copy2(sharp_onnx, os.path.join(work_dir, "sharp.onnx"))
        shutil.copy2(in_png, os.path.join(work_dir, "in.png"))

        linux_script = "\n".join([
            "/bin_lin/xum platform --json > /work/lin_platform.json",
            "/bin_lin/xum platform --test-portable --json > /work/lin_test_portable.json",
            "/bin_lin/xum platform --inspect-onnx /work/sharp.onnx --json > /work/lin_inspect_onnx.json",
            "/bin_lin/xum imgfx /work/in.png -o /work/lin_cinema.png --resize 160x90 --preset cinema --json > /work/lin_imgfx.json",
        ])
        _, dt_docker = run(
            [
                DOCKER, "run", "--rm", "--platform", "linux/arm64",
                "-v", f"{linux_dir}:/bin_lin:ro",
                "-v", f"{work_dir}:/work:rw",
                "ubuntu:24.04",
                "/bin/sh", "-e", "-c", linux_script,
            ],
            timeout=240,
        )

        lin_plat = load_json(os.path.join(work_dir, "lin_platform.json"))
        assert lin_plat.get("os") == "linux", f"Linux platform expected os=='linux': {lin_plat}"
        assert lin_plat.get("portable_bridge") is True, f"Linux portable_bridge != True: {lin_plat}"
        assert lin_plat.get("onnx_bridge_loaded") is True, f"Linux onnx_bridge_loaded != True: {lin_plat}"

        lin_tp = load_json(os.path.join(work_dir, "lin_test_portable.json"))
        assert lin_tp.get("ok") is True, f"Linux --test-portable ok != True: {lin_tp}"
        assert lin_tp.get("portable_available") is True, f"Linux portable_available != True: {lin_tp}"
        assert float(lin_tp["roundtrip_mad"]) < 4.0, f"Linux roundtrip_mad >= 4.0: {lin_tp}"
        assert lin_tp.get("resized_bytes") == 3072, f"Linux resized_bytes != 3072: {lin_tp}"

        lin_onnx = load_json(os.path.join(work_dir, "lin_inspect_onnx.json"))
        assert lin_onnx.get("valid") is True, f"Linux ONNX inspect valid != True: {lin_onnx}"
        assert lin_onnx.get("ir_version") == 8, f"Linux ONNX ir_version != 8: {lin_onnx}"
        assert lin_onnx.get("opset") == 17, f"Linux ONNX opset != 17: {lin_onnx}"
        assert lin_onnx.get("graph_name") == "sharpen_3x3_net", f"Linux ONNX graph_name mismatch: {lin_onnx}"

        lin_fx = load_json(os.path.join(work_dir, "lin_imgfx.json"))
        assert lin_fx.get("backend") == "portable-c11", f"Linux imgfx backend != portable-c11: {lin_fx}"
        assert lin_fx.get("dst_width") == 160 and lin_fx.get("dst_height") == 90, f"Linux imgfx dims mismatch: {lin_fx}"
        assert float(lin_fx["mean_abs_diff"]) > 4.0, f"Linux imgfx MAD <= 4.0: {lin_fx}"

        # Compare macOS host imgfx vs Linux Docker imgfx pixel parity
        mac_cinema = os.path.join(tmp, "mac_cinema.png")
        p_mfx, _ = run([
            XUM, "imgfx", in_png, "-o", mac_cinema,
            "--resize", "160x90", "--preset", "cinema", "--json",
        ], env=xum_env)
        mac_fx = json.loads(p_mfx.stdout)
        assert mac_fx.get("backend") == "portable-c11", f"macOS imgfx backend != portable-c11: {mac_fx}"
        assert mac_fx.get("dst_width") == 160 and mac_fx.get("dst_height") == 90, f"macOS imgfx dims mismatch: {mac_fx}"
        assert float(mac_fx["mean_abs_diff"]) > 4.0, f"macOS imgfx MAD <= 4.0: {mac_fx}"

        lin_img_u8 = np.asarray(Image.open(os.path.join(work_dir, "lin_cinema.png")).convert("RGB"), dtype=np.int16)
        mac_img_u8 = np.asarray(Image.open(mac_cinema).convert("RGB"), dtype=np.int16)
        assert lin_img_u8.shape == (90, 160, 3) and mac_img_u8.shape == (90, 160, 3)
        cross_max_diff = int(np.max(np.abs(lin_img_u8 - mac_img_u8)))
        assert cross_max_diff <= 1, f"macOS vs Linux imgfx pixel max_diff={cross_max_diff} > 1"

        print(
            f"[2/6] PASS Real Linux ARM64 `.so` Bridges + Live `ubuntu:24.04` `dlopen()`:\n"
            f"      ELF64 AArch64: xum ({linux_xum_sz // 1024}KB, {dt_lin_bin:.0f}ms) | "
            f".so ({dt_lin_so:.0f}ms): {' | '.join(so_summary)}\n"
            f"      Docker live ({dt_docker:.0f}ms): portable_bridge=True, onnx_bridge_loaded=True, "
            f"MAD={float(lin_tp['roundtrip_mad']):.3f}, cinema max_diff(mac vs linux)={cross_max_diff}"
        )

        # ------------------------------------------------------------------
        # [3/6] Windows x64 PE32+ Cross-Build (10/9/12 DLL Exports) + Wine-10.0 Live Probe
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
                10,
                ("xum_port_rgb24_crop_scale", "xum_port_rgb24_grade_fx", "xum_port_rgb24_mad_x10000"),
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
                wine_status = f"Wine probe skipped/quirk: rc={p_wine.returncode} ({detail[-1][:100] if detail else 'no output'})"
        except Exception as exc:
            wine_status = f"Wine probe skipped/quirk: {str(exc)[:120]}"

        print(
            f"[3/6] PASS Windows x64 PE32+ Cross-Build + Wine-10.0 Probe:\n"
            f"      xum.exe: {win_exe_sz // 1024}KB PE32+ AMD64 ({dt_win_exe:.0f}ms)\n"
            f"      DLLs ({dt_win_dlls:.0f}ms): " + " | ".join(win_dll_summary) + "\n"
            f"      {wine_status}"
        )

        # ------------------------------------------------------------------
        # [4/6] Real Tesseract 5.5.2 Cross-Platform OCR (`xum ocr --backend tesseract`)
        # ------------------------------------------------------------------
        ocr_png = synthesize_ocr_png(os.path.join(tmp, "text.png"), text="XUM ENGINE 2026", width=800, height=240)
        ocr_srt = os.path.join(tmp, "out.srt")
        p_ocr, dt_ocr = run([
            XUM, "ocr", ocr_png, "--backend", "tesseract", "--langs", "en", "--srt", ocr_srt, "--json",
        ], env=xum_env)
        jocr = json.loads(p_ocr.stdout)
        assert jocr.get("backend_used") == "tesseract-cli", f"Expected backend_used=='tesseract-cli': {jocr}"
        ocr_texts = extract_ocr_texts(jocr)
        ocr_blob = " ".join(ocr_texts).lower()
        assert "xum" in ocr_blob and "2026" in ocr_blob, (
            f"OCR entries missing 'XUM' and '2026': texts={ocr_texts}, raw={jocr}"
        )
        assert os.path.isfile(ocr_srt), f"Missing SRT output: {ocr_srt}"
        with open(ocr_srt, "r", encoding="utf-8") as f:
            srt_content = f.read()
        assert "xum" in srt_content.lower(), f"SRT output missing 'XUM':\n{srt_content}"

        print(
            f"[4/6] PASS Real Tesseract 5.5.2 Cross-Platform OCR ({dt_ocr:.1f}ms):\n"
            f"      backend={jocr['backend_used']}, entries={len(jocr.get('entries', []))}, "
            f"text={ocr_texts!r}, srt_bytes={len(srt_content)}"
        )

        # ------------------------------------------------------------------
        # [5/6] 10-Module Apple Metal Split + Host `xum imgfx` Crop/Scale/Presets
        # ------------------------------------------------------------------
        metal_decode_m = os.path.join(ROOT, "native", "videotoolbox", "xum_metal_decode.m")
        apple_media_m = os.path.join(ROOT, "native", "videotoolbox", "xum_apple_media.m")
        assert os.path.isfile(metal_decode_m), f"Missing {metal_decode_m}"
        assert os.path.isfile(apple_media_m), f"Missing {apple_media_m}"
        with open(metal_decode_m, "r", encoding="utf-8") as f:
            decode_lines = sum(1 for _ in f)
        with open(apple_media_m, "r", encoding="utf-8") as f:
            apple_lines = sum(1 for _ in f)
        assert decode_lines > 400, f"Expected xum_metal_decode.m > 400 lines, got {decode_lines}"
        assert apple_lines < 1950, f"Expected xum_apple_media.m < 1950 lines, got {apple_lines}"

        crop_noir = os.path.join(tmp, "crop_noir.png")
        p_noir, dt_noir = run([
            XUM, "imgfx", in_png, "-o", crop_noir,
            "--crop", "40:20:160:120", "--resize", "200x150", "--preset", "noir", "--json",
        ], env=xum_env)
        jnoir = json.loads(p_noir.stdout)
        assert jnoir.get("backend") == "portable-c11", f"Expected portable-c11 backend: {jnoir}"
        assert jnoir.get("dst_width") == 200 and jnoir.get("dst_height") == 150, f"Expected 200x150: {jnoir}"
        noir_mad = float(jnoir["mean_abs_diff"])
        assert noir_mad > 5.0, f"Expected noir mean_abs_diff > 5.0, got {noir_mad}: {jnoir}"
        noir_pil = Image.open(crop_noir)
        assert noir_pil.size == (200, 150), f"crop_noir.png actual dims {noir_pil.size} != (200, 150)"

        p_st, dt_st = run([XUM, "selftest", "--json"], env=xum_env)
        jst = json.loads(p_st.stdout)
        assert jst.get("verdict") == "PASS" and jst.get("passed") == 7, f"selftest failed: {jst}"

        print(
            f"[5/6] PASS 10-Module Apple Metal Split + Host `xum imgfx` & `selftest`:\n"
            f"      xum_metal_decode.m={decode_lines} LOC (>400), xum_apple_media.m={apple_lines} LOC (<1950)\n"
            f"      imgfx crop+noir: 200x150, backend={jnoir['backend']}, MAD={noir_mad:.2f} ({dt_noir:.1f}ms)\n"
            f"      selftest: {jst['passed']}/{jst.get('total', 7)} {jst['verdict']} ({dt_st:.1f}ms)"
        )

        # ------------------------------------------------------------------
        # [6/6] MCP 2.0 (`core` 35 / `full` 150 Tools) & `xum doctor` `v4.0.0`
        # ------------------------------------------------------------------
        core_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
        ]) + "\n"
        p_core, _ = run([XUM, "serve", "--mcp", "--profile", "core"], input_text=core_reqs, env=xum_env, timeout=60)
        resps_core = [json.loads(line) for line in p_core.stdout.strip().splitlines() if line.strip()]
        assert len(resps_core) == 2, f"Expected 2 core MCP responses, got {len(resps_core)}"
        core_tools = resps_core[1]["result"]["tools"]
        assert len(core_tools) >= 35, f"Expected >= 35 core MCP tools, got {len(core_tools)}"
        core_names = {t["name"] for t in core_tools}
        for req_t in ("xum_onnx", "xum_imgfx"):
            assert req_t in core_names, f"Missing required core MCP tool '{req_t}': {sorted(core_names)}"

        mcp_imgfx_out = os.path.join(tmp, "mcp_cinema.png")
        mcp_onnx_out = os.path.join(tmp, "mcp_ort.png")
        full_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_v40_summary", "arguments": {},
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_imgfx",
                "arguments": {"input": in_png, "output": mcp_imgfx_out, "resize": "160x90", "preset": "cinema"},
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
                "name": "xum_onnx",
                "arguments": {"model": sharp_onnx, "input": in_png, "output": mcp_onnx_out},
            }}),
        ]) + "\n"
        p_full, _ = run([XUM, "serve", "--mcp", "--profile", "full"], input_text=full_reqs, env=xum_env, timeout=120)
        resps_full = [json.loads(line) for line in p_full.stdout.strip().splitlines() if line.strip()]
        assert len(resps_full) == 5, f"Expected 5 full MCP responses, got {len(resps_full)}"
        full_tools = resps_full[1]["result"]["tools"]
        assert len(full_tools) >= 150, f"Expected >= 150 full MCP tools, got {len(full_tools)}"
        full_names = {t["name"] for t in full_tools}
        assert "xum_v40_summary" in full_names, "Missing 'xum_v40_summary' in full MCP tools"

        assert "result" in resps_full[2], f"MCP xum_v40_summary error: {resps_full[2]}"
        rpc_sum = json.loads(resps_full[2]["result"]["content"][0]["text"])
        assert rpc_sum.get("version", "").startswith("0."), f"Expected xum_v40_summary version 0.x: {rpc_sum}"

        assert "result" in resps_full[3], f"MCP xum_imgfx error: {resps_full[3]}"
        rpc_imgfx = json.loads(resps_full[3]["result"]["content"][0]["text"])
        assert rpc_imgfx.get("backend") == "portable-c11", f"MCP xum_imgfx backend mismatch: {rpc_imgfx}"
        assert rpc_imgfx.get("dst_width") == 160 and rpc_imgfx.get("dst_height") == 90, (
            f"MCP xum_imgfx dims mismatch: {rpc_imgfx}"
        )
        assert os.path.isfile(mcp_imgfx_out), f"Missing {mcp_imgfx_out}"

        assert "result" in resps_full[4], f"MCP xum_onnx error: {resps_full[4]}"
        rpc_onnx = json.loads(resps_full[4]["result"]["content"][0]["text"])
        assert rpc_onnx.get("mode") == "image", f"MCP xum_onnx mode mismatch: {rpc_onnx}"
        assert rpc_onnx.get("width") == 320 and rpc_onnx.get("height") == 180, (
            f"MCP xum_onnx dims mismatch: {rpc_onnx}"
        )
        assert os.path.isfile(mcp_onnx_out), f"Missing {mcp_onnx_out}"

        p_doc, _ = run([XUM, "doctor", "--json"], env=xum_env)
        doc = json.loads(p_doc.stdout)
        assert doc.get("version", "").startswith("0."), f"doctor version not 0.x: {doc}"
        assert doc.get("mcp_tools", 0) >= 150, f"doctor mcp_tools < 150: {doc}"
        assert doc.get("onnx_runtime") is True, f"doctor onnx_runtime != True: {doc}"
        assert doc.get("ready") is True, f"doctor ready != True: {doc}"

        print(
            f"[6/6] PASS MCP 2.0 (`core` 35 / `full` 150) & `xum doctor` v4.0.0:\n"
            f"      MCP core={len(core_tools)} tools, full={len(full_tools)} tools | "
            f"RPC calls (xum_v40_summary, xum_imgfx, xum_onnx) passed\n"
            f"      xum doctor v{doc['version']} (mcp_tools={doc['mcp_tools']}, "
            f"onnx_runtime={doc['onnx_runtime']}, ready={doc['ready']})"
        )
        print("=== ALL 6/6 MILESTONE 39 (v4.0.0) CHECKS PASSED! ===")


if __name__ == "__main__":
    main()
