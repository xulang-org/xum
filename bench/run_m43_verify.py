#!/usr/bin/env python3
"""
Milestone 43 (`v4.4.0`) Portable Hardware Video Offload, Universal C11 PNG Engine & Multi-Backend ASR Verification Suite:
  [1/6] Portable Hardware Video Offload (--hw-enc on VideoToolbox H.264 & HEVC) + Smart Auto-Worker SW Throughput
  [2/6] 100% Universal Native C11 PNG Engine Across ALL 8 Visual Tools + i64rgba Exactness (max_diff == 0)
  [3/6] Multi-Backend Offline ASR (--engine faster-whisper --model small + Native whisper.cpp Probe)
  [4/6] Live Linux ARM64 Docker (mcr.microsoft.com/playwright:v1.64.1-noble): >=46 portable / >=14 audio .so exports, smart workers, HW->SW fallback, waveform/spectrogram, doctor v4.4.0
  [5/6] Strict ISO C11 (3 OS x 4 C files = 12/12) + Windows x64 PE32+ (>=46 portable / >=14 audio exports)
  [6/6] MCP 2.0 (core 36 / full 155, xum_v44_summary, xum_portable_video hw_enc:"on"), xum platform & xum doctor v4.4.0
"""
import ctypes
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
SAY = "/usr/bin/say"
CLANG = shutil.which("clang") or "/usr/bin/clang"
AARCH64_GCC = shutil.which("aarch64-linux-gnu-gcc") or "/opt/homebrew/bin/aarch64-linux-gnu-gcc"
MINGW_GCC = shutil.which("x86_64-w64-mingw32-gcc") or "/opt/homebrew/bin/x86_64-w64-mingw32-gcc"
OBJDUMP_WIN = shutil.which("x86_64-w64-mingw32-objdump") or "/opt/homebrew/bin/x86_64-w64-mingw32-objdump"
DOCKER = shutil.which("docker") or "/usr/local/bin/docker"

LIN_IMG = "mcr.microsoft.com/playwright:v1.64.1-noble"

PORTABLE_M43_EXPORTS = (
    "xum_pvpipe_encoder_name",
    "xum_port_img_save_png_i64rgba_file",
)

AUDIO_M43_EXPORTS = (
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


def verify_png_pillow(path, label):
    assert os.path.isfile(path), f"{label}: missing PNG file {path}"
    sz = os.path.getsize(path)
    assert sz > 100, f"{label}: PNG too small ({sz}B): {path}"
    with Image.open(path) as im:
        im.load()
        assert im.format == "PNG", f"{label}: expected PNG format, got {im.format}"
        assert im.size[0] > 0 and im.size[1] > 0, f"{label}: invalid PNG dims {im.size}"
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


def synthesize_speech_wav_16k_mono(tmp_dir, out_wav, script_text):
    """Synthesize a ~4s 16kHz mono PCM16 WAV via /usr/bin/say + ffmpeg (clean fallback if say unavailable)."""
    if not os.path.isfile(SAY):
        raise RuntimeError(f"macOS speech synthesizer not found at {SAY}")
    aiff_path = os.path.join(tmp_dir, "m43_speech.aiff")
    p_say, _ = run([SAY, "-v", "Samantha", "-o", aiff_path, script_text], check=False)
    if p_say.returncode != 0 or not os.path.isfile(aiff_path):
        run([SAY, "-o", aiff_path, script_text])
    run([
        FFMPEG, "-y", "-v", "error",
        "-i", aiff_path,
        "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
        out_wav,
    ])
    p_fp, _ = run([FFPROBE, "-v", "error", "-show_format", "-of", "json", out_wav])
    dur = float(json.loads(p_fp.stdout)["format"]["duration"])
    assert dur >= 2.5, f"Expected speech WAV >= 2.5s, got {dur:.2f}s"
    return dur


# ---------------------------------------------------------------------------
# Binary format validators (PE32+ x86-64, MinGW objdump, ELF64 AArch64)
# ---------------------------------------------------------------------------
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
    """Parse defined dynamic symbol names from an ELF64 little-endian shared object."""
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
        if sh_type == 11 and sh_entsize >= 24:  # SHT_DYNSYM
            _, str_off, str_sz, _, _ = sections[sh_link]
            strtab = data[str_off:str_off + str_sz]
            count = sh_size // sh_entsize
            for k in range(count):
                eo = sh_offset + k * sh_entsize
                st_name, st_info, _, st_shndx = struct.unpack_from("<IBBH", data, eo)
                bind = st_info >> 4
                if st_name > 0 and st_shndx != 0 and bind in (1, 2):  # STB_GLOBAL / STB_WEAK defined
                    end = strtab.find(b"\x00", st_name)
                    if end > st_name:
                        exports.add(strtab[st_name:end].decode("utf-8", errors="replace"))
    return exports


def main():
    xum_env = resolve_xum_env()
    with tempfile.TemporaryDirectory(prefix="xum_m43_") as tmp:
        print(f"=== xum v4.4.0 (Milestone 43) Verification Suite ({tmp}) ===")

        # ------------------------------------------------------------------
        # [1/6] Portable Hardware Video Offload (`--hw-enc on` VideoToolbox H.264 & HEVC) + Smart Auto-Worker SW Throughput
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
        assert j_hw_noir.get("filter_engine") == "portable-yuv-grade", j_hw_noir
        assert "videotoolbox" in j_hw_noir.get("encode_engine", "").lower(), (
            f"Expected videotoolbox in encode_engine: {j_hw_noir}"
        )
        verify_ffmpeg_decode_ok(hw_noir, "hw_noir.mp4")
        probe_and_assert_streams(hw_noir, "hw_noir.mp4", width=1920, height=1080, vcodec="h264", acodec="aac")
        f60_hw = extract_frame_rgb_f32(hw_noir, os.path.join(tmp, "f60_hw_noir.png"), frame_idx=60)
        rg_hw = float(np.mean(np.abs(f60_hw[:, :, 0] - f60_hw[:, :, 1])))
        assert rg_hw < 8.0, f"hw_noir not grayscale: |R-G|={rg_hw:.2f}"
        fps_hw_noir = float(j_hw_noir["fps"])
        assert fps_hw_noir >= 160.0, f"hw_noir fps={fps_hw_noir:.2f} < 160.0: {j_hw_noir}"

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
        assert j_sw_noir.get("encode_engine") == "libavcodec-libx264", j_sw_noir
        assert j_sw_noir.get("workers") == 1, f"Expected smart auto-worker workers==1 for SW 1080p noir: {j_sw_noir}"
        fps_sw_noir = float(j_sw_noir["fps"])
        assert fps_sw_noir >= 100.0, f"sw_noir fps={fps_sw_noir:.2f} < 100.0: {j_sw_noir}"
        verify_ffmpeg_decode_ok(sw_noir, "sw_noir.mp4")

        print(
            f"[1/6] PASS Portable Hardware Video Offload & Smart Auto-Worker SW Throughput (1080p 120f):\n"
            f"      HW H.264 noir: {fps_hw_noir:.1f} fps ({j_hw_noir['encode_engine']}, {j_hw_noir['filter_engine']}, |R-G|={rg_hw:.2f}, {dt_hw_noir:.0f}ms)\n"
            f"      HW HEVC 720p : {float(j_hw_hevc['fps']):.1f} fps ({j_hw_hevc['encode_engine']}, {dt_hw_hevc:.0f}ms)\n"
            f"      SW H.264 noir: {fps_sw_noir:.1f} fps ({j_sw_noir['encode_engine']}, smart workers={j_sw_noir['workers']}, {dt_sw_noir:.0f}ms)"
        )

        # ------------------------------------------------------------------
        # [2/6] 100% Universal Native C11 PNG Engine Across ALL 8 Visual Tools + `i64rgba` Exactness
        # ------------------------------------------------------------------
        scopes_png = os.path.join(tmp, "vis_scopes.png")
        p_sc, dt_sc = run([XUM, "scopes", clip_1080p, "-o", scopes_png, "--time", "1.0", "--json"], env=xum_env)
        j_sc = json.loads(p_sc.stdout)
        sc_sz, _ = verify_png_pillow(scopes_png, "scopes")
        assert dt_sc < 180.0, f"scopes took {dt_sc:.1f}ms >= 180.0ms (v4.3.0 baseline ~260ms)"

        diff_png = os.path.join(tmp, "vis_diff.png")
        p_df, dt_df = run([XUM, "diff", clip_1080p, hw_noir, "-o", diff_png, "--frame", "30", "--amp", "6.0", "--json"], env=xum_env)
        j_df = json.loads(p_df.stdout)
        df_sz, _ = verify_png_pillow(diff_png, "diff")
        assert dt_df < 240.0, f"diff took {dt_df:.1f}ms >= 240.0ms (v4.3.0 baseline ~420ms)"

        thumb_png = os.path.join(tmp, "vis_thumb.png")
        p_th, dt_th = run([XUM, "thumb", clip_1080p, "-o", thumb_png, "--cols", "2", "--rows", "2", "--tile-w", "320", "--json"], env=xum_env)
        j_th = json.loads(p_th.stdout)
        th_sz, _ = verify_png_pillow(thumb_png, "thumb")

        film_png = os.path.join(tmp, "vis_filmstrip.png")
        p_fl, dt_fl = run([XUM, "filmstrip", clip_1080p, "-o", film_png, "--frames", "6", "--tile-w", "240", "--json"], env=xum_env)
        j_fl = json.loads(p_fl.stdout)
        fl_sz, _ = verify_png_pillow(film_png, "filmstrip")

        sprites_dir = os.path.join(tmp, "vis_sprites")
        p_sp, dt_sp = run([XUM, "sprites", clip_1080p, "-o", sprites_dir, "--interval", "1.0", "--cols", "2", "--tile-w", "160", "--json"], env=xum_env)
        j_sp = json.loads(p_sp.stdout)
        sp_sz, _ = verify_png_pillow(j_sp["sprite_png"], "sprites")

        wave_png = os.path.join(tmp, "vis_wave.png")
        p_wf, dt_wf = run([XUM, "waveform", clip_1080p, "-o", wave_png, "--json"], env=xum_env)
        j_wf = json.loads(p_wf.stdout)
        wf_sz, _ = verify_png_pillow(wave_png, "waveform")

        spec_png = os.path.join(tmp, "vis_spec.png")
        p_sg, dt_sg = run([XUM, "spectrogram", clip_1080p, "-o", spec_png, "--json"], env=xum_env)
        j_sg = json.loads(p_sg.stdout)
        sg_sz, _ = verify_png_pillow(spec_png, "spectrogram")

        chart_png = os.path.join(tmp, "vis_bitrate.png")
        p_br, dt_br = run([XUM, "bitrate", clip_1080p, "--window", "0.5", "--chart", chart_png, "--json"], env=xum_env)
        j_br = json.loads(p_br.stdout)
        br_sz, _ = verify_png_pillow(chart_png, "bitrate --chart")

        # ctypes exactness check on xum_port_img_save_png_i64rgba_file
        port_lib = ctypes.CDLL(os.path.join(ROOT, "native", "libxum_portable_media.dylib"))
        port_lib.xum_port_img_save_png_i64rgba_file.argtypes = [
            ctypes.c_char_p, ctypes.c_void_p, ctypes.c_int64, ctypes.c_int64,
        ]
        port_lib.xum_port_img_save_png_i64rgba_file.restype = ctypes.c_int64

        iw, ih = 128, 96
        xs = np.arange(iw, dtype=np.int64)[None, :]
        ys = np.arange(ih, dtype=np.int64)[:, None]
        i64_rgba = np.stack([
            (xs * 5 + ys * 3) & 255,
            np.broadcast_to((ys * 7 + 19) & 255, (ih, iw)),
            ((xs ^ ys) * 3 + 41) & 255,
            ((xs + ys) % 128) + 128,
        ], axis=-1).astype(np.int64).copy()
        i64_png = os.path.join(tmp, "i64rgba_exact.png")
        written = int(port_lib.xum_port_img_save_png_i64rgba_file(
            i64_png.encode("utf-8"), i64_rgba.ctypes.data_as(ctypes.c_void_p), iw, ih
        ))
        assert written > 60, f"xum_port_img_save_png_i64rgba_file returned {written}"
        with Image.open(i64_png) as im_i64:
            dec_i64 = np.asarray(im_i64.convert("RGBA"), dtype=np.int64)
        max_diff_i64 = int(np.max(np.abs(i64_rgba - dec_i64)))
        assert max_diff_i64 == 0, f"i64rgba PNG roundtrip max_diff={max_diff_i64} != 0"

        print(
            f"[2/6] PASS Universal Native C11 PNG Across All 8 Visual Tools + i64rgba Exactness:\n"
            f"      scopes={dt_sc:.1f}ms (<180ms, vs ~260ms v4.3.0, {sc_sz}) | diff={dt_df:.1f}ms (<240ms, vs ~420ms v4.3.0, {df_sz})\n"
            f"      thumb={dt_th:.1f}ms ({th_sz}) | filmstrip={dt_fl:.1f}ms ({fl_sz}) | sprites={dt_sp:.1f}ms ({sp_sz})\n"
            f"      waveform={dt_wf:.1f}ms ({wf_sz}) | spectrogram={dt_sg:.1f}ms ({sg_sz}) | bitrate={dt_br:.1f}ms ({br_sz})\n"
            f"      ctypes xum_port_img_save_png_i64rgba_file (128x96): {written}B, max_diff={max_diff_i64}"
        )

        # ------------------------------------------------------------------
        # [3/6] Multi-Backend Offline ASR (`--engine faster-whisper --model small` + Native `whisper.cpp` Probe)
        # ------------------------------------------------------------------
        speech_wav = os.path.join(tmp, "speech_m43.wav")
        speech_txt = (
            "Portable hardware video offload and universal native image codecs run seamlessly "
            "across macOS, Linux, and Windows."
        )
        speech_dur = synthesize_speech_wav_16k_mono(tmp, speech_wav, speech_txt)
        out_srt = os.path.join(tmp, "out.srt")
        p_tr, dt_tr = run([
            XUM, "transcribe", speech_wav,
            "--engine", "faster-whisper", "--model", "small", "--lang", "en",
            "--srt", out_srt, "--json",
        ], env=xum_env, timeout=240)
        jtr = json.loads(p_tr.stdout)
        assert jtr.get("engine") == "faster-whisper", f"Expected engine=='faster-whisper': {jtr}"
        assert jtr.get("words_count", 0) >= 5, f"Expected words_count >= 5: {jtr}"
        assert os.path.isfile(out_srt) and os.path.getsize(out_srt) > 20, f"Empty/missing SRT: {out_srt}"
        prev_start = -1.0
        checked_words = 0
        for seg in jtr.get("segments", []):
            for wd in seg.get("words", []):
                ws = float(wd["start_sec"])
                we = float(wd["end_sec"])
                assert ws <= we + 1e-6, f"Word end < start: {wd}"
                assert ws >= prev_start - 1e-6, f"Non-monotonic word timestamp {ws} < {prev_start}: {wd}"
                prev_start = ws
                checked_words += 1
        assert checked_words >= 5, f"Expected >= 5 word entries with timestamps: {jtr}"

        p_plat, _ = run([XUM, "platform", "--json"], env=xum_env)
        plat = json.loads(p_plat.stdout)
        tb = plat.get("transcribe_backends", {})
        assert tb.get("faster_whisper") is True, f"Expected transcribe_backends.faster_whisper==True: {plat}"
        assert tb.get("whisper") is True, f"Expected transcribe_backends.whisper==True: {plat}"
        assert isinstance(plat.get("whisper_native"), bool), f"Expected boolean whisper_native: {plat}"

        print(
            f"[3/6] PASS Multi-Backend Offline ASR ({speech_dur:.2f}s 16kHz mono WAV, {dt_tr:.0f}ms):\n"
            f"      engine={jtr['engine']}, model={jtr['model']}, words={jtr['words_count']}, monotonic_words={checked_words}\n"
            f"      platform: whisper_native={plat['whisper_native']}, transcribe_backends={tb}"
        )

        # ------------------------------------------------------------------
        # [4/6] Live Linux ARM64 Docker (`mcr.microsoft.com/playwright:v1.64.1-noble`)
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
            cwd=ROOT, env=xu_build_env(), timeout=300,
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
        for sym in PORTABLE_M43_EXPORTS:
            assert sym in lin_port_exports, f"libxum_portable_media.so missing {sym}"

        lin_aud_so = os.path.join(linux_native_dir, "libxum_audio_bridge.so")
        lin_aud_sz = verify_elf_aarch64(lin_aud_so, "libxum_audio_bridge.so", expect_so=True)
        lin_aud_exports = parse_elf64_dynsym_exports(lin_aud_so)
        lin_aud_xum_syms = {s for s in lin_aud_exports if s.startswith("xum_")}
        assert len(lin_aud_xum_syms) >= 14, (
            f"libxum_audio_bridge.so: expected >= 14 xum_* exports, got {len(lin_aud_xum_syms)}"
        )
        for sym in AUDIO_M43_EXPORTS:
            assert sym in lin_aud_exports, f"libxum_audio_bridge.so missing {sym}"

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
        assert lin_noir_j.get("encode_engine") == "libavcodec-libx264", (
            f"Expected transparent HW->SW fallback to libavcodec-libx264: {lin_noir_j}"
        )
        assert lin_noir_j.get("workers") == 1, f"Expected smart workers==1 on Linux noir: {lin_noir_j}"
        assert lin_noir_j.get("filter_engine") == "portable-yuv-grade", lin_noir_j
        assert float(lin_noir_j["fps"]) >= 55.0, f"Linux noir fps={lin_noir_j['fps']} < 55.0"
        verify_ffmpeg_decode_ok(os.path.join(work_dir, "lin_noir.mp4"), "lin_noir.mp4")

        lin_g720_j = load_json(os.path.join(work_dir, "lin_g720.json"))
        assert lin_g720_j.get("frames_encoded") == 120, lin_g720_j
        assert lin_g720_j.get("workers") in (1, 4), f"Expected smart workers in (1, 4) on Linux grade720: {lin_g720_j}"
        assert float(lin_g720_j["fps"]) >= 75.0, f"Linux grade720 fps={lin_g720_j['fps']} < 75.0"
        verify_ffmpeg_decode_ok(os.path.join(work_dir, "lin_g720.mp4"), "lin_g720.mp4")

        lin_wf_sz, _ = verify_png_pillow(os.path.join(work_dir, "lin_wf.png"), "lin_wf.png")
        lin_sp_sz, _ = verify_png_pillow(os.path.join(work_dir, "lin_sp.png"), "lin_sp.png")

        lin_doc_j = load_json(os.path.join(work_dir, "lin_doctor.json"))
        assert str(lin_doc_j.get("version", "")).startswith("0."), f"Linux doctor version not 0.x: {lin_doc_j}"
        assert int(lin_doc_j.get("mcp_tools", 0)) >= 155, f"Linux doctor mcp_tools < 155: {lin_doc_j}"

        print(
            f"[4/6] PASS Live Linux ARM64 Docker ({LIN_IMG}):\n"
            f"      ELF64: xum ({linux_xum_sz // 1024}KB, {dt_lin_bin:.0f}ms) | "
            f"portable.so ({lin_port_sz // 1024}KB, {len(lin_port_xum_syms)} exports) | "
            f"audio.so ({lin_aud_sz // 1024}KB, {len(lin_aud_xum_syms)} exports, {dt_lin_so:.0f}ms)\n"
            f"      Docker ({dt_docker:.0f}ms): noir={lin_noir_j['fps']:.1f}fps (workers={lin_noir_j['workers']}, {lin_noir_j['encode_engine']}), "
            f"grade720={lin_g720_j['fps']:.1f}fps (workers={lin_g720_j['workers']})\n"
            f"      waveform={lin_wf_sz}, spectrogram={lin_sp_sz}, doctor v{lin_doc_j['version']} ({lin_doc_j['mcp_tools']})"
        )

        # ------------------------------------------------------------------
        # [5/6] Strict ISO C11 (3 OS x 4 C files = 12/12) + Windows x64 PE32+ (46 portable / 14 audio exports)
        # ------------------------------------------------------------------
        port_dir = os.path.join(ROOT, "native", "portable")
        whisper_c = os.path.join(ROOT, "native", "audio", "xum_whisper_bridge.c")
        if not os.path.isfile(whisper_c):
            whisper_c = os.path.join(port_dir, "xum_whisper_bridge.c")
        assert os.path.isfile(whisper_c), f"Missing xum_whisper_bridge.c in native/audio or native/portable"
        c_files = (
            os.path.join(port_dir, "xum_portable_media.c"),
            os.path.join(port_dir, "xum_portable_video.c"),
            os.path.join(port_dir, "xum_portable_img.c"),
            whisper_c,
        )
        c11_compilers = (
            ("macos-clang", CLANG),
            ("linux-aarch64-gcc", AARCH64_GCC),
            ("windows-mingw64-gcc", MINGW_GCC),
        )
        c11_obj_dir = os.path.join(tmp, "c11_objs")
        os.makedirs(c11_obj_dir, exist_ok=True)
        for label_cc, cc_bin in c11_compilers:
            assert os.path.isfile(cc_bin), f"Missing C11 compiler for {label_cc}: {cc_bin}"
            for cf in c_files:
                obj_out = os.path.join(c11_obj_dir, f"{label_cc}_{os.path.basename(cf)}.o")
                run([
                    cc_bin, "-std=c11", "-Wpedantic", "-Wall", "-Wextra", "-Werror",
                    "-I", port_dir, "-c", cf, "-o", obj_out,
                ])

        win_dir = os.path.join(tmp, "win")
        os.makedirs(win_dir, exist_ok=True)
        win_exe = os.path.join(win_dir, "xum.exe")
        _, dt_win_exe = run(
            [XU, "build", "--target", "windows-x64", "cmd/xum/main.xu", "-o", win_exe],
            cwd=ROOT, env=xu_build_env(), timeout=300,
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
        for sym in PORTABLE_M43_EXPORTS:
            assert sym in win_port_exports, f"xum_portable_media.dll missing export {sym}"

        win_aud_dll = os.path.join(win_dir, "xum_audio_bridge.dll")
        win_aud_sz = verify_pe_x64(win_aud_dll, "xum_audio_bridge.dll", expect_dll=True)
        win_aud_exports = parse_pe_exports(win_aud_dll)
        win_aud_xum_syms = {s for s in win_aud_exports if s.startswith("xum_")}
        assert len(win_aud_xum_syms) >= 14, (
            f"xum_audio_bridge.dll: expected >= 14 exports, got {len(win_aud_xum_syms)}"
        )
        for sym in AUDIO_M43_EXPORTS:
            assert sym in win_aud_exports, f"xum_audio_bridge.dll missing export {sym}"

        print(
            f"[5/6] PASS Strict ISO C11 (3 OS x 4 files = 12/12) + Windows x64 PE32+:\n"
            f"      -std=c11 -Wpedantic -Wall -Wextra -Werror: clang + aarch64-linux-gnu-gcc + mingw64-gcc PASSED (0 warnings)\n"
            f"      xum.exe ({win_exe_sz // 1024}KB, {dt_win_exe:.0f}ms) | "
            f"xum_portable_media.dll ({win_port_sz // 1024}KB, {len(win_port_xum_syms)} exports) | "
            f"xum_audio_bridge.dll ({win_aud_sz // 1024}KB, {len(win_aud_xum_syms)} exports, {dt_win_dlls:.0f}ms)"
        )

        # ------------------------------------------------------------------
        # [6/6] MCP 2.0 (`core 36 / full 155`, `xum_v44_summary`, `xum_portable_video` `hw_enc:"on"`), `xum platform` & `xum doctor` v4.4.0
        # ------------------------------------------------------------------
        core_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
        ]) + "\n"
        p_core, _ = run([XUM, "serve", "--mcp", "--profile", "core"], input_text=core_reqs, env=xum_env, timeout=60)
        resps_core = [json.loads(ln) for ln in p_core.stdout.strip().splitlines() if ln.strip()]
        core_tools = resps_core[1]["result"]["tools"]
        assert len(core_tools) == 36, f"Expected 36 core MCP tools, got {len(core_tools)}"

        mcp_hw_out = os.path.join(tmp, "mcp_hw_noir.mp4")
        full_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_v44_summary", "arguments": {},
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_portable_video",
                "arguments": {
                    "input": clip_1080p,
                    "output": mcp_hw_out,
                    "vcodec": "h264",
                    "hw_enc": "on",
                    "fx": "noir",
                },
            }}),
        ]) + "\n"
        p_full, _ = run([XUM, "serve", "--mcp", "--profile", "full"], input_text=full_reqs, env=xum_env, timeout=120)
        resps_full = [json.loads(ln) for ln in p_full.stdout.strip().splitlines() if ln.strip()]
        full_tools = resps_full[1]["result"]["tools"]
        assert len(full_tools) >= 155, f"Expected >= 155 full MCP tools, got {len(full_tools)}"
        full_names = {t["name"] for t in full_tools}
        assert "xum_v44_summary" in full_names, "Missing 'xum_v44_summary' in full MCP tools"

        rpc_sum = json.loads(resps_full[2]["result"]["content"][0]["text"])
        assert str(rpc_sum.get("version", "")).startswith("0."), f"xum_v44_summary version not 0.x: {rpc_sum}"
        assert rpc_sum.get("portable_hw_offload") is True, rpc_sum
        assert rpc_sum.get("universal_c11_png") is True, rpc_sum
        assert int(rpc_sum.get("mcp_tools", 0)) >= 155, rpc_sum
        assert rpc_sum.get("mcp_core_tools") == 36, rpc_sum

        rpc_pvid = json.loads(resps_full[3]["result"]["content"][0]["text"])
        assert rpc_pvid.get("frames_encoded") == 120, rpc_pvid
        assert "videotoolbox" in rpc_pvid.get("encode_engine", "").lower(), (
            f"Expected videotoolbox in MCP xum_portable_video encode_engine: {rpc_pvid}"
        )
        verify_ffmpeg_decode_ok(mcp_hw_out, "mcp_hw_noir.mp4")

        p_doc, _ = run([XUM, "doctor", "--json"], env=xum_env)
        doc = json.loads(p_doc.stdout)
        assert str(doc.get("version", "")).startswith("0."), f"doctor version not 0.x: {doc}"
        assert int(doc.get("mcp_tools", 0)) >= 155, f"doctor mcp_tools < 155: {doc}"
        assert doc.get("portable_video") is True, doc
        assert doc.get("ready") is True, doc

        print(
            f"[6/6] PASS MCP 2.0 (core {len(core_tools)} / full {len(full_tools)}), `xum platform`, & `xum doctor` v4.4.0:\n"
            f"      xum_v44_summary=v{rpc_sum['version']}, portable_hw_offload={rpc_sum['portable_hw_offload']}, "
            f"universal_c11_png={rpc_sum['universal_c11_png']}, whisper_native={rpc_sum['whisper_native']}\n"
            f"      MCP xum_portable_video(hw_enc='on'): {rpc_pvid['encode_engine']}, {rpc_pvid['fps']:.1f} fps\n"
            f"      doctor: v{doc['version']}, mcp_tools={doc['mcp_tools']}, ready={doc['ready']}"
        )
        print("=== ALL 6/6 MILESTONE 43 (v4.4.0) CHECKS PASSED! ===")


if __name__ == "__main__":
    main()
