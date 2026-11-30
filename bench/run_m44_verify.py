#!/usr/bin/env python3
"""
Milestone 44 (`v4.5.0`) xu-dev U5-U7 Native Runtime Alignment Verification Suite:
  [1/6] @repr("C") zero-offset NativePvPipeConfig portable video live transcode (macOS HW H.264 noir, HW HEVC 720p, SW H.264 noir)
  [2/6] Compact image.RGBA8 ([]u8) visual/chart suite (scopes, diff, thumb, filmstrip, sprites, waveform, spectrogram, bitrate) + Pure-Xu png.encode_rgba8/decode_rgba8 roundtrip (max_diff == 0)
  [3/6] xu-dev U5-U7 gate integration (test.u5_u7_phase_a.xu pass + xum_portable_media 46 exports / xum_audio_bridge 14 exports)
  [4/6] Linux ARM64 cross-compile (--target linux-arm64) & live Docker run (noir, grade720, waveform, spectrogram, doctor v4.5.0, mcp_tools=156)
  [5/6] Windows x64 PE32+ cross-build (xum.exe, 3 DLLs) + 3-OS xu check cmd/xum/main.xu (0 warnings)
  [6/6] MCP 2.0 (core 36 / full 156, xum_v45_summary) & xum doctor --json (v4.5.0, ready=True)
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
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XUM = os.path.join(ROOT, "xum")
NATIVE_BUILD_PY = os.path.join(ROOT, "native", "build.py")

XU_DEV_ROOT = os.environ.get("XU_DEV_ROOT", "/Users/dmy/work/xulang-org/xu")
XU = os.environ.get("XU", os.path.join(XU_DEV_ROOT, "bin", "xu"))
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
NM = shutil.which("nm") or "/usr/bin/nm"
OBJDUMP_WIN = shutil.which("x86_64-w64-mingw32-objdump") or "/opt/homebrew/bin/x86_64-w64-mingw32-objdump"
DOCKER = shutil.which("docker") or "/usr/local/bin/docker"

LIN_IMG = "mcr.microsoft.com/playwright:v1.64.1-noble"

PORTABLE_M44_EXPORTS = (
    "xum_pvpipe_create",
    "xum_pvpipe_encoder_name",
    "xum_port_img_save_png_file",
    "xum_port_img_save_png_i64rgba_file",
)

AUDIO_M44_EXPORTS = (
    "xum_whisper_native_available",
    "xum_whisper_system_info",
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


def verify_png_pillow(path, label, min_w=1, min_h=1):
    assert os.path.isfile(path), f"{label}: missing PNG file {path}"
    sz = os.path.getsize(path)
    assert sz > 100, f"{label}: PNG too small ({sz}B): {path}"
    with Image.open(path) as im:
        im.load()
        assert im.format == "PNG", f"{label}: expected PNG format, got {im.format}"
        assert im.size[0] >= min_w and im.size[1] >= min_h, f"{label}: invalid PNG dims {im.size}"
        return im.size, sz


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


def extract_frame_rgb_f32(mp4_path, out_png, frame_idx=60):
    run([
        FFMPEG, "-y", "-v", "error",
        "-i", mp4_path,
        "-vf", f"select=eq(n\\,{frame_idx})",
        "-frames:v", "1",
        out_png,
    ])
    assert os.path.isfile(out_png), f"Failed to extract frame {frame_idx} from {mp4_path}"
    return np.asarray(Image.open(out_png).convert("RGB"), dtype=np.float32)


def parse_macho_exports(dylib_path):
    assert os.path.isfile(dylib_path), f"Missing dylib: {dylib_path}"
    p, _ = run([NM, "-gU", dylib_path])
    syms = set()
    for line in p.stdout.splitlines():
        parts = line.strip().split()
        if not parts:
            continue
        sym = parts[-1]
        if sym.startswith("_"):
            sym = sym[1:]
        syms.add(sym)
    return syms


def verify_pe_x64(path, label, expect_dll=False, min_bytes=4096):
    assert os.path.isfile(path), f"{label}: missing file {path}"
    size = os.path.getsize(path)
    assert size > min_bytes, f"{label}: expected size > {min_bytes}B, got {size}B"
    with open(path, "rb") as f:
        data = f.read()
    assert data[:2] == b"MZ", f"{label}: missing DOS MZ magic"
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    assert pe_off + 26 <= len(data) and data[pe_off:pe_off + 4] == b"PE\x00\x00", f"{label}: invalid PE header"
    machine = struct.unpack_from("<H", data, pe_off + 4)[0]
    assert machine == 0x8664, f"{label}: expected x86-64 0x8664, got {machine:#06x}"
    characteristics = struct.unpack_from("<H", data, pe_off + 22)[0]
    opt_magic = struct.unpack_from("<H", data, pe_off + 24)[0]
    assert opt_magic == 0x20B, f"{label}: expected PE32+ 0x20B, got {opt_magic:#06x}"
    is_dll = (characteristics & 0x2000) != 0
    if expect_dll:
        assert is_dll, f"{label}: expected IMAGE_FILE_DLL bit set"
    else:
        assert not is_dll, f"{label}: expected non-DLL executable"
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
    assert len(hdr) >= 24 and hdr[:4] == b"\x7fELF", f"{label}: missing ELF magic"
    assert hdr[4] == 2 and hdr[5] == 1, f"{label}: expected ELFCLASS64 little-endian"
    e_type = struct.unpack_from("<H", hdr, 16)[0]
    if expect_so:
        assert e_type == 3, f"{label}: expected ET_DYN (3), got {e_type}"
    else:
        assert e_type in (2, 3), f"{label}: expected ET_EXEC/ET_DYN, got {e_type}"
    e_machine = struct.unpack_from("<H", hdr, 18)[0]
    assert e_machine == 183, f"{label}: expected EM_AARCH64 (183), got {e_machine}"
    return size


def parse_elf64_dynsym_exports(so_path):
    with open(so_path, "rb") as f:
        data = f.read()
    e_shoff = struct.unpack_from("<Q", data, 40)[0]
    e_shentsize, e_shnum = struct.unpack_from("<HH", data, 58)
    sections = []
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        sh_type = struct.unpack_from("<I", data, off + 4)[0]
        sh_offset, sh_size = struct.unpack_from("<QQ", data, off + 24)
        sh_link = struct.unpack_from("<I", data, off + 40)[0]
        sh_entsize = struct.unpack_from("<Q", data, off + 56)[0]
        sections.append((sh_type, sh_offset, sh_size, sh_link, sh_entsize))
    exports = set()
    for sh_type, sh_offset, sh_size, sh_link, sh_entsize in sections:
        if sh_type == 11 and sh_entsize >= 24:
            _, str_off, str_sz, _, _ = sections[sh_link]
            strtab = data[str_off:str_off + str_sz]
            count = sh_size // sh_entsize
            for k in range(count):
                eo = sh_offset + k * sh_entsize
                st_name, st_info, _, st_shndx = struct.unpack_from("<IBBH", data, eo)
                bind = st_info >> 4
                if st_name > 0 and st_shndx != 0 and bind in (1, 2):
                    end = strtab.find(b"\x00", st_name)
                    if end > st_name:
                        exports.add(strtab[st_name:end].decode("utf-8", errors="replace"))
    return exports


def main():
    xum_env = resolve_xum_env()
    xu_env = xu_build_env()
    with tempfile.TemporaryDirectory(prefix="xum_m44_") as tmp:
        print(f"=== xum v4.5.0 (Milestone 44) Verification Suite ({tmp}) ===")

        # ------------------------------------------------------------------
        # [1/6] @repr("C") Zero-Offset NativePvPipeConfig Portable Video Live Transcode
        # ------------------------------------------------------------------
        clip_1080p = os.path.join(tmp, "in_1080p_120f.mp4")
        run([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=4.0",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4.0",
            "-c:v", "h264_videotoolbox", "-b:v", "8M", "-g", "30", "-bf", "0", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-movflags", "+faststart",
            clip_1080p,
        ])

        hw_noir = os.path.join(tmp, "hw_noir.mp4")
        p_hw_noir, dt_hw_noir = run([
            XUM, "run", clip_1080p, "-o", hw_noir,
            "--backend", "portable", "--hw-enc", "on", "--fx", "noir", "--vcodec", "h264", "--json",
        ], env=xum_env)
        j_hw_noir = json.loads(p_hw_noir.stdout)
        assert j_hw_noir.get("frames_encoded") == 120, j_hw_noir
        assert "videotoolbox" in j_hw_noir.get("encode_engine", "").lower(), (
            f"Expected videotoolbox in encode_engine: {j_hw_noir}"
        )
        verify_ffmpeg_decode_ok(hw_noir, "hw_noir.mp4")
        probe_and_assert_streams(hw_noir, "hw_noir.mp4", width=1920, height=1080, vcodec="h264", acodec="aac")
        f60_hw = extract_frame_rgb_f32(hw_noir, os.path.join(tmp, "f60_hw_noir.png"), frame_idx=60)
        rg_hw = float(np.mean(np.abs(f60_hw[:, :, 0] - f60_hw[:, :, 1])))
        assert rg_hw < 1.0, f"hw_noir not monochrome: |R-G|={rg_hw:.3f} >= 1.0"

        hw_hevc_720 = os.path.join(tmp, "hw_hevc_720.mp4")
        p_hw_hevc, dt_hw_hevc = run([
            XUM, "run", clip_1080p, "-o", hw_hevc_720,
            "--backend", "portable", "--hw-enc", "on",
            "--resize", "1280x720", "--contrast", "1.2", "--gamma", "0.9", "--vignette", "0.4",
            "--vcodec", "hevc", "--json",
        ], env=xum_env)
        j_hw_hevc = json.loads(p_hw_hevc.stdout)
        assert j_hw_hevc.get("frames_encoded") == 120, j_hw_hevc
        assert "hevc_videotoolbox" in j_hw_hevc.get("encode_engine", "").lower(), (
            f"Expected hevc_videotoolbox in encode_engine: {j_hw_hevc}"
        )
        probe_and_assert_streams(hw_hevc_720, "hw_hevc_720.mp4", width=1280, height=720, vcodec="hevc", acodec="aac")
        verify_ffmpeg_decode_ok(hw_hevc_720, "hw_hevc_720.mp4")

        sw_noir = os.path.join(tmp, "sw_noir.mp4")
        p_sw_noir, dt_sw_noir = run([
            XUM, "run", clip_1080p, "-o", sw_noir,
            "--backend", "portable", "--hw-enc", "off", "--fx", "noir", "--vcodec", "h264", "--json",
        ], env=xum_env)
        j_sw_noir = json.loads(p_sw_noir.stdout)
        assert j_sw_noir.get("frames_encoded") == 120, j_sw_noir
        assert j_sw_noir.get("encode_engine") == "libavcodec-libx264", j_sw_noir
        probe_and_assert_streams(sw_noir, "sw_noir.mp4", width=1920, height=1080, vcodec="h264", acodec="aac")
        verify_ffmpeg_decode_ok(sw_noir, "sw_noir.mp4")
        f60_sw = extract_frame_rgb_f32(sw_noir, os.path.join(tmp, "f60_sw_noir.png"), frame_idx=60)
        rg_sw = float(np.mean(np.abs(f60_sw[:, :, 0] - f60_sw[:, :, 1])))
        assert rg_sw < 1.0, f"sw_noir not monochrome: |R-G|={rg_sw:.3f} >= 1.0"

        print(
            f"[1/6] PASS @repr(\"C\") NativePvPipeConfig Portable Video Live Transcode (120f):\n"
            f"      HW H.264 noir: {float(j_hw_noir['fps']):.1f} fps ({j_hw_noir['encode_engine']}, |R-G|={rg_hw:.3f}, {dt_hw_noir:.0f}ms)\n"
            f"      HW HEVC 720p : {float(j_hw_hevc['fps']):.1f} fps ({j_hw_hevc['encode_engine']}, {dt_hw_hevc:.0f}ms)\n"
            f"      SW H.264 noir: {float(j_sw_noir['fps']):.1f} fps ({j_sw_noir['encode_engine']}, |R-G|={rg_sw:.3f}, {dt_sw_noir:.0f}ms)"
        )

        # ------------------------------------------------------------------
        # [2/6] Compact image.RGBA8 ([]u8) Visual/Chart Suite + Pure-Xu PNG Roundtrip
        # ------------------------------------------------------------------
        scopes_png = os.path.join(tmp, "vis_scopes.png")
        _, dt_sc = run([XUM, "scopes", clip_1080p, "-o", scopes_png, "--time", "1.0", "--json"], env=xum_env)
        sc_sz, _ = verify_png_pillow(scopes_png, "scopes", min_w=640, min_h=300)

        diff_png = os.path.join(tmp, "vis_diff.png")
        _, dt_df = run([XUM, "diff", clip_1080p, hw_noir, "-o", diff_png, "--frame", "30", "--amp", "6.0", "--json"], env=xum_env)
        df_sz, _ = verify_png_pillow(diff_png, "diff", min_w=640, min_h=200)

        thumb_png = os.path.join(tmp, "vis_thumb.png")
        _, dt_th = run([XUM, "thumb", clip_1080p, "-o", thumb_png, "--cols", "2", "--rows", "2", "--tile-w", "320", "--json"], env=xum_env)
        th_sz, _ = verify_png_pillow(thumb_png, "thumb", min_w=640, min_h=300)

        film_png = os.path.join(tmp, "vis_filmstrip.png")
        _, dt_fl = run([XUM, "filmstrip", clip_1080p, "-o", film_png, "--frames", "6", "--tile-w", "240", "--json"], env=xum_env)
        fl_sz, _ = verify_png_pillow(film_png, "filmstrip", min_w=480, min_h=120)

        sprites_dir = os.path.join(tmp, "vis_sprites")
        p_sp, dt_sp = run([XUM, "sprites", clip_1080p, "-o", sprites_dir, "--interval", "1.0", "--cols", "2", "--tile-w", "160", "--json"], env=xum_env)
        j_sp = json.loads(p_sp.stdout)
        sp_sz, _ = verify_png_pillow(j_sp["sprite_png"], "sprites", min_w=320, min_h=160)

        wave_png = os.path.join(tmp, "vis_wave.png")
        _, dt_wf = run([XUM, "waveform", clip_1080p, "-o", wave_png, "--json"], env=xum_env)
        wf_sz, _ = verify_png_pillow(wave_png, "waveform", min_w=640, min_h=200)

        spec_png = os.path.join(tmp, "vis_spec.png")
        _, dt_sg = run([XUM, "spectrogram", clip_1080p, "-o", spec_png, "--json"], env=xum_env)
        sg_sz, _ = verify_png_pillow(spec_png, "spectrogram", min_w=640, min_h=200)

        chart_png = os.path.join(tmp, "vis_bitrate.png")
        _, dt_br = run([XUM, "bitrate", clip_1080p, "--window", "0.5", "--chart", chart_png, "--json"], env=xum_env)
        br_sz, _ = verify_png_pillow(chart_png, "bitrate --chart", min_w=640, min_h=200)

        # Pure-Xu png.encode_rgba8 / png.decode_rgba8 roundtrip (max_diff == 0) via bin/xu
        rgba8_xu = os.path.join(tmp, "rgba8_roundtrip.xu")
        rgba8_out = os.path.join(tmp, "rgba8_roundtrip.png")
        with open(rgba8_xu, "w", encoding="utf-8") as f:
            f.write(
                "@main\n#image\n#image/png\n#os\nfn main() int {\n"
                "  w := 64\n  h := 48\n"
                "  $img := image.new_rgba8(image.rect(0, 0, w, h))\n"
                "  for y in 0:h {\n"
                "    for x in 0:w {\n"
                "      img.set_rgba_u8(x, y, u8((x * 7 + y * 3) & 255), u8((y * 11 + 19) & 255), u8(((x ^ y) * 5 + 31) & 255), u8(180 + ((x + y) % 76)))\n"
                "    }\n"
                "  }\n"
                "  enc := png.encode_rgba8(&img) >>> (err) { << 1 }\n"
                "  dec := png.decode_rgba8(&enc) >>> (err) { << 1 }\n"
                "  assert(dec.rect.dx() == w && dec.rect.dy() == h)\n"
                "  $max_diff := 0\n"
                "  for y in 0:h {\n"
                "    for x in 0:w {\n"
                "      a := img.at_rgba(x, y)\n"
                "      b := dec.at_rgba(x, y)\n"
                "      $dr := a.r - b.r\n      if dr < 0 { dr = -dr }\n"
                "      $dg := a.g - b.g\n      if dg < 0 { dg = -dg }\n"
                "      $db := a.b - b.b\n      if db < 0 { db = -db }\n"
                "      $da := a.a - b.a\n      if da < 0 { da = -da }\n"
                "      if dr > max_diff { max_diff = dr }\n"
                "      if dg > max_diff { max_diff = dg }\n"
                "      if db > max_diff { max_diff = db }\n"
                "      if da > max_diff { max_diff = da }\n"
                "    }\n"
                "  }\n"
                "  assert(max_diff == 0)\n"
                "  enc_s := png.encode_rgba8_string(&img) >>> (err) { << 1 }\n"
                f"  _ := os.write(\"{rgba8_out}\", enc_s + \"\") >>> (err) {{ << 1 }}\n"
                "  println(\"max_diff=0\")\n"
                "  << 0\n"
                "}\n"
            )
        p_rt, dt_rt = run([XU, "run", rgba8_xu], env=xu_env)
        assert "max_diff=0" in p_rt.stdout, f"Unexpected Pure-Xu RGBA8 roundtrip output: {p_rt.stdout}"
        rt_sz, _ = verify_png_pillow(rgba8_out, "rgba8_roundtrip.png", min_w=64, min_h=48)

        print(
            f"[2/6] PASS Compact image.RGBA8 ([]u8) Visual/Chart Suite (8/8) + Pure-Xu PNG Roundtrip:\n"
            f"      scopes={dt_sc:.1f}ms ({sc_sz}) | diff={dt_df:.1f}ms ({df_sz}) | thumb={dt_th:.1f}ms ({th_sz}) | filmstrip={dt_fl:.1f}ms ({fl_sz})\n"
            f"      sprites={dt_sp:.1f}ms ({sp_sz}) | waveform={dt_wf:.1f}ms ({wf_sz}) | spectrogram={dt_sg:.1f}ms ({sg_sz}) | bitrate={dt_br:.1f}ms ({br_sz})\n"
            f"      Pure-Xu png.encode_rgba8/decode_rgba8 ({rt_sz}, {dt_rt:.1f}ms): max_diff=0"
        )

        # ------------------------------------------------------------------
        # [3/6] xu U5-U7 Gate Integration & Native Library Export Counts
        # ------------------------------------------------------------------
        u5_u7_test = os.path.join(XU_DEV_ROOT, "tests", "test.u5_u7_phase_a.xu")
        if os.path.isfile(u5_u7_test):
            _, dt_gate = run([XU, "test", u5_u7_test], cwd=XU_DEV_ROOT, env=xu_env, timeout=120)
            gate_label = f"test.u5_u7_phase_a.xu PASSED ({dt_gate:.0f}ms)"
        else:
            import importlib.util
            u3_u11_py = os.path.join(XU_DEV_ROOT, "scripts", "test_media_simd_gpu_u3_u11.py")
            assert os.path.isfile(u3_u11_py), f"Missing xu U3-U11 gate script: {u3_u11_py}"
            spec_m = importlib.util.spec_from_file_location("xu_u3_u11", u3_u11_py)
            mod_u = importlib.util.module_from_spec(spec_m)
            spec_m.loader.exec_module(mod_u)
            gate_xu = os.path.join(tmp, "u5_u7_gate.xu")
            with open(gate_xu, "w", encoding="utf-8") as gf:
                gf.write(mod_u.CORE_AND_SIMD_XU)
            gate_bin = os.path.join(tmp, "u5_u7_gate_bin")
            _, dt_b = run([XU, "build", "--release", gate_xu, "-o", gate_bin], cwd=XU_DEV_ROOT, env=xu_env, timeout=120)
            _, dt_r = run([gate_bin], cwd=tmp, env=xu_env, timeout=120)
            gate_label = f"CORE_AND_SIMD_XU (--release) PASSED ({dt_b + dt_r:.0f}ms)"

        port_dylib = os.path.join(ROOT, "native", "libxum_portable_media.dylib")
        port_exports = parse_macho_exports(port_dylib)
        port_xum_syms = {s for s in port_exports if s.startswith("xum_")}
        assert len(port_xum_syms) >= 46, (
            f"libxum_portable_media.dylib: expected >= 46 xum_* exports, got {len(port_xum_syms)}"
        )
        for sym in PORTABLE_M44_EXPORTS:
            assert sym in port_exports, f"libxum_portable_media.dylib missing {sym}"

        aud_dylib = os.path.join(ROOT, "native", "libxum_audio_bridge.dylib")
        aud_exports = parse_macho_exports(aud_dylib)
        aud_xum_syms = {s for s in aud_exports if s.startswith("xum_")}
        assert len(aud_xum_syms) >= 14, (
            f"libxum_audio_bridge.dylib: expected >= 14 xum_* exports, got {len(aud_xum_syms)}"
        )
        for sym in AUDIO_M44_EXPORTS:
            assert sym in aud_exports, f"libxum_audio_bridge.dylib missing {sym}"

        print(
            f"[3/6] PASS xu U5-U7 Gate & Native Exports:\n"
            f"      {gate_label}\n"
            f"      libxum_portable_media.dylib: {len(port_xum_syms)} xum_* exports | "
            f"libxum_audio_bridge.dylib: {len(aud_xum_syms)} xum_* exports"
        )

        # ------------------------------------------------------------------
        # [4/6] Linux ARM64 Cross-Compile (--target linux-arm64) & Live Docker Run
        # ------------------------------------------------------------------
        run([DOCKER, "info"], timeout=30)
        linux_dir = os.path.join(tmp, "linux")
        linux_native_dir = os.path.join(linux_dir, "native")
        work_dir = os.path.join(tmp, "work")
        os.makedirs(linux_native_dir, exist_ok=True)
        os.makedirs(work_dir, exist_ok=True)

        linux_xum = os.path.join(linux_dir, "xum")
        _, dt_lin_bin = run(
            [XU, "build", "--target", "linux-arm64", "cmd/xum/main.xu", "-o", linux_xum],
            cwd=ROOT, env=xu_env, timeout=300,
        )
        os.chmod(linux_xum, 0o755)
        linux_xum_sz = verify_elf_aarch64(linux_xum, "xum-linux-arm64", expect_so=False, min_bytes=500 * 1024)

        _, dt_lin_so = run(
            [sys.executable, NATIVE_BUILD_PY, "--target", "linux", "--out-dir", linux_native_dir],
            cwd=ROOT, timeout=180,
        )
        lin_port_so = os.path.join(linux_native_dir, "libxum_portable_media.so")
        lin_port_sz = verify_elf_aarch64(lin_port_so, "libxum_portable_media.so", expect_so=True)
        lin_port_exports = parse_elf64_dynsym_exports(lin_port_so)
        lin_port_xum_syms = {s for s in lin_port_exports if s.startswith("xum_")}
        assert len(lin_port_xum_syms) >= 46, (
            f"libxum_portable_media.so: expected >= 46 xum_* exports, got {len(lin_port_xum_syms)}"
        )

        lin_aud_so = os.path.join(linux_native_dir, "libxum_audio_bridge.so")
        lin_aud_sz = verify_elf_aarch64(lin_aud_so, "libxum_audio_bridge.so", expect_so=True)
        lin_aud_exports = parse_elf64_dynsym_exports(lin_aud_so)
        lin_aud_xum_syms = {s for s in lin_aud_exports if s.startswith("xum_")}
        assert len(lin_aud_xum_syms) >= 14, (
            f"libxum_audio_bridge.so: expected >= 14 xum_* exports, got {len(lin_aud_xum_syms)}"
        )

        shutil.copy2(clip_1080p, os.path.join(work_dir, "in_120f.mp4"))
        linux_script = "\n".join([
            "/bin_lin/xum run /work/in_120f.mp4 -o /work/lin_noir.mp4 --backend portable --fx noir --vcodec h264 --json > /work/lin_noir.json",
            "/bin_lin/xum run /work/in_120f.mp4 -o /work/lin_g720.mp4 --backend portable --resize 1280x720 --contrast 1.2 --gamma 0.9 --vignette 0.4 --vcodec h264 --json > /work/lin_g720.json",
            "/bin_lin/xum waveform /work/in_120f.mp4 -o /work/lin_wf.png --json > /work/lin_wf.json",
            "/bin_lin/xum spectrogram /work/in_120f.mp4 -o /work/lin_sp.png --json > /work/lin_sp.json",
            "/bin_lin/xum doctor --json > /work/lin_doctor.json",
        ])
        _, dt_docker = run([
            DOCKER, "run", "--rm", "--platform", "linux/arm64",
            "-v", f"{linux_dir}:/bin_lin:ro",
            "-v", f"{work_dir}:/work:rw",
            LIN_IMG, "/bin/sh", "-e", "-c", linux_script,
        ], timeout=300)

        lin_noir_j = load_json(os.path.join(work_dir, "lin_noir.json"))
        assert lin_noir_j.get("frames_encoded") == 120, lin_noir_j
        assert lin_noir_j.get("encode_engine") == "libavcodec-libx264", lin_noir_j
        verify_ffmpeg_decode_ok(os.path.join(work_dir, "lin_noir.mp4"), "lin_noir.mp4")

        lin_g720_j = load_json(os.path.join(work_dir, "lin_g720.json"))
        assert lin_g720_j.get("frames_encoded") == 120, lin_g720_j
        verify_ffmpeg_decode_ok(os.path.join(work_dir, "lin_g720.mp4"), "lin_g720.mp4")

        lin_wf_sz, _ = verify_png_pillow(os.path.join(work_dir, "lin_wf.png"), "lin_wf.png", min_w=640, min_h=200)
        lin_sp_sz, _ = verify_png_pillow(os.path.join(work_dir, "lin_sp.png"), "lin_sp.png", min_w=640, min_h=200)

        lin_doc_j = load_json(os.path.join(work_dir, "lin_doctor.json"))
        assert str(lin_doc_j.get("version", "")).startswith("0."), f"Linux doctor version not 0.x: {lin_doc_j}"
        assert int(lin_doc_j.get("mcp_tools", 0)) >= 156, f"Linux doctor mcp_tools < 156: {lin_doc_j}"

        print(
            f"[4/6] PASS Live Linux ARM64 Docker ({LIN_IMG}):\n"
            f"      ELF64: xum ({linux_xum_sz // 1024}KB, {dt_lin_bin:.0f}ms) | "
            f"portable.so ({lin_port_sz // 1024}KB, {len(lin_port_xum_syms)} exports) | "
            f"audio.so ({lin_aud_sz // 1024}KB, {len(lin_aud_xum_syms)} exports, {dt_lin_so:.0f}ms)\n"
            f"      Docker ({dt_docker:.0f}ms): noir={lin_noir_j['fps']:.1f}fps, grade720={lin_g720_j['fps']:.1f}fps\n"
            f"      waveform={lin_wf_sz}, spectrogram={lin_sp_sz}, doctor v{lin_doc_j['version']} (mcp_tools={lin_doc_j['mcp_tools']})"
        )

        # ------------------------------------------------------------------
        # [5/6] Windows x64 PE32+ Cross-Build (xum.exe, 3 DLLs) + 3-OS xu check
        # ------------------------------------------------------------------
        for tgt in ("macos-arm64", "linux-arm64", "windows-x64"):
            p_chk, _ = run([XU, "check", "--target", tgt, "cmd/xum/main.xu"], cwd=ROOT, env=xu_env, timeout=180)
            assert "warning:" not in p_chk.stdout.lower() and "warning:" not in p_chk.stderr.lower(), (
                f"Unexpected warning during xu check --target {tgt}:\n{p_chk.stdout}\n{p_chk.stderr}"
            )

        win_dir = os.path.join(tmp, "win")
        os.makedirs(win_dir, exist_ok=True)
        win_exe = os.path.join(win_dir, "xum.exe")
        _, dt_win_exe = run(
            [XU, "build", "--target", "windows-x64", "cmd/xum/main.xu", "-o", win_exe],
            cwd=ROOT, env=xu_env, timeout=300,
        )
        win_exe_sz = verify_pe_x64(win_exe, "xum.exe", expect_dll=False, min_bytes=500 * 1024)

        _, dt_win_dlls = run(
            [sys.executable, NATIVE_BUILD_PY, "--target", "windows", "--out-dir", win_dir],
            cwd=ROOT, timeout=180,
        )
        win_port_dll = os.path.join(win_dir, "xum_portable_media.dll")
        win_port_sz = verify_pe_x64(win_port_dll, "xum_portable_media.dll", expect_dll=True)
        win_port_exports = parse_pe_exports(win_port_dll)
        win_port_xum_syms = {s for s in win_port_exports if s.startswith("xum_")}
        assert len(win_port_xum_syms) >= 46, (
            f"xum_portable_media.dll: expected >= 46 exports, got {len(win_port_xum_syms)}"
        )

        win_aud_dll = os.path.join(win_dir, "xum_audio_bridge.dll")
        win_aud_sz = verify_pe_x64(win_aud_dll, "xum_audio_bridge.dll", expect_dll=True)
        win_aud_exports = parse_pe_exports(win_aud_dll)
        win_aud_xum_syms = {s for s in win_aud_exports if s.startswith("xum_")}
        assert len(win_aud_xum_syms) >= 14, (
            f"xum_audio_bridge.dll: expected >= 14 exports, got {len(win_aud_xum_syms)}"
        )

        win_onnx_dll = os.path.join(win_dir, "xum_onnx_bridge.dll")
        win_onnx_sz = verify_pe_x64(win_onnx_dll, "xum_onnx_bridge.dll", expect_dll=True)

        print(
            f"[5/6] PASS Windows x64 PE32+ Cross-Build + 3-OS xu check (0 warnings):\n"
            f"      xu check --target macos-arm64 / linux-arm64 / windows-x64 PASSED (0 warnings)\n"
            f"      xum.exe ({win_exe_sz // 1024}KB, {dt_win_exe:.0f}ms) | "
            f"portable.dll ({win_port_sz // 1024}KB, {len(win_port_xum_syms)} exports) | "
            f"audio.dll ({win_aud_sz // 1024}KB, {len(win_aud_xum_syms)} exports) | "
            f"onnx.dll ({win_onnx_sz // 1024}KB, {dt_win_dlls:.0f}ms)"
        )

        # ------------------------------------------------------------------
        # [6/6] MCP 2.0 (core 36 / full 156, xum_v45_summary) & xum doctor --json
        # ------------------------------------------------------------------
        core_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
        ]) + "\n"
        p_core, _ = run([XUM, "serve", "--mcp", "--profile", "core"], input_text=core_reqs, env=xum_env, timeout=60)
        resps_core = [json.loads(ln) for ln in p_core.stdout.strip().splitlines() if ln.strip()]
        core_tools = resps_core[1]["result"]["tools"]
        assert len(core_tools) == 36, f"Expected 36 core MCP tools, got {len(core_tools)}"

        full_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_v45_summary", "arguments": {},
            }}),
        ]) + "\n"
        p_full, _ = run([XUM, "serve", "--mcp", "--profile", "full"], input_text=full_reqs, env=xum_env, timeout=60)
        resps_full = [json.loads(ln) for ln in p_full.stdout.strip().splitlines() if ln.strip()]
        full_tools = resps_full[1]["result"]["tools"]
        assert len(full_tools) >= 156, f"Expected >= 156 full MCP tools, got {len(full_tools)}"
        full_names = {t["name"] for t in full_tools}
        assert "xum_v45_summary" in full_names, "Missing 'xum_v45_summary' in full MCP tools"

        rpc_sum = json.loads(resps_full[2]["result"]["content"][0]["text"])
        assert str(rpc_sum.get("version", "")).startswith("0."), f"xum_v45_summary version not 0.x: {rpc_sum}"
        assert rpc_sum.get("xu_u5_rgba8") is True, rpc_sum
        assert rpc_sum.get("xu_u6_repr_c_ffi") is True, rpc_sum
        assert rpc_sum.get("xu_u7_3os_pool") is True, rpc_sum
        assert rpc_sum.get("portable_exports") == 46, rpc_sum
        assert rpc_sum.get("audio_exports") == 14, rpc_sum
        assert rpc_sum.get("visual_rgba8_modules") == 8, rpc_sum
        assert rpc_sum.get("mcp_core") == 36, rpc_sum
        assert int(rpc_sum.get("mcp_full", 0)) >= 156, rpc_sum

        p_doc, _ = run([XUM, "doctor", "--json"], env=xum_env)
        doc = json.loads(p_doc.stdout)
        assert str(doc.get("version", "")).startswith("0."), f"doctor version not 0.x: {doc}"
        assert int(doc.get("mcp_tools", 0)) >= 156, f"doctor mcp_tools < 156: {doc}"
        assert doc.get("ready") is True, doc

        print(
            f"[6/6] PASS MCP 2.0 (core {len(core_tools)} / full {len(full_tools)}) & `xum doctor` v4.5.0:\n"
            f"      xum_v45_summary=v{rpc_sum['version']}, xu_u5_rgba8={rpc_sum['xu_u5_rgba8']}, "
            f"xu_u6_repr_c_ffi={rpc_sum['xu_u6_repr_c_ffi']}, xu_u7_3os_pool={rpc_sum['xu_u7_3os_pool']}\n"
            f"      doctor: v{doc['version']}, mcp_tools={doc['mcp_tools']}, ready={doc['ready']}"
        )
        print("=== ALL 6/6 MILESTONE 44 (v4.5.0) CHECKS PASSED! ===")


if __name__ == "__main__":
    main()
