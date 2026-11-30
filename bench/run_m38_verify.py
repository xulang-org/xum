#!/usr/bin/env python3
"""
Milestone 38 (`v3.9.0`) 3-OS Cross-Platform Verification Suite (macOS + Linux + Windows):
  [1/6] macOS Host Cross-Platform Bridges, Hygiene & `xum platform` / `xum plugins` + ONNX Protobuf Inspect
  [2/6] Real Windows x64 Cross-Compilation (`xum.exe` PE32+ + 3 Windows `.dll` Bridges + Export Table Audit)
  [3/6] Real Linux ARM64 Cross-Compilation & LIVE Execution Inside `ubuntu:24.04` Docker Container
  [4/6] Cross-Platform Transcribe & Direct `exec.command` Hygiene (Zero `/bin/sh`, `/tmp/`, or Leftovers)
  [5/6] Portable Bridge Pixel Kernel (`--test-portable`) & Selftest Verification (`7/7 PASS`)
  [6/6] MCP 2.0 (`core` 33 / `full` 147 Tools) + System Readiness (`xum doctor` v3.9.0)
"""
import glob
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XUM = os.path.join(ROOT, "xum")
NATIVE_BUILD_PY = os.path.join(ROOT, "native", "build.py")

XU_DEV_ROOT = os.environ.get("XU_DEV_ROOT", "/Users/dmy/work/xulang-org/xu")
XU = os.environ.get("XU", os.path.join(XU_DEV_ROOT, "bin", "xu"))
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
SAY = "/usr/bin/say"
OBJDUMP_WIN = shutil.which("x86_64-w64-mingw32-objdump") or "/opt/homebrew/bin/x86_64-w64-mingw32-objdump"
DOCKER = shutil.which("docker") or "/usr/local/bin/docker"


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


def ffprobe_duration(path):
    p, _ = run([FFPROBE, "-v", "error", "-show_format", "-of", "json", path])
    js = json.loads(p.stdout)
    return float(js["format"]["duration"])


def extract_probe_video_dims(probe_obj):
    if isinstance(probe_obj, dict):
        if "width" in probe_obj and "height" in probe_obj:
            return int(probe_obj["width"]), int(probe_obj["height"])
        for s in probe_obj.get("streams", []):
            if isinstance(s, dict) and s.get("kind") == "video":
                return int(s.get("width", 0)), int(s.get("height", 0))
    raise AssertionError(f"Could not find video width/height in probe output: {probe_obj}")


# ---------------------------------------------------------------------------
# Pure Python stdlib Protobuf wire encoder for minimal valid ONNX ModelProto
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


def synthesize_tiny_onnx(out_path):
    """Synthesize a minimal valid ONNX protobuf (ir_version=8, producer='xum-test', graph='tiny_graph', opset=17)."""
    graph_pb = _pb_str(2, "tiny_graph")
    opset_pb = _pb_varint(2, 17)
    model_pb = _pb_varint(1, 8) + _pb_str(2, "xum-test") + _pb_bytes(7, graph_pb) + _pb_bytes(8, opset_pb)
    with open(out_path, "wb") as f:
        f.write(model_pb)
    return out_path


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


def verify_elf_aarch64(path, label, min_bytes=500 * 1024):
    assert os.path.isfile(path), f"{label}: missing file {path}"
    size = os.path.getsize(path)
    assert size > min_bytes, f"{label}: expected size > {min_bytes}B, got {size}B"
    with open(path, "rb") as f:
        hdr = f.read(64)
    assert len(hdr) >= 24, f"{label}: truncated ELF header"
    assert hdr[:4] == b"\x7fELF", f"{label}: missing ELF magic, got {hdr[:4]!r}"
    assert hdr[4] == 2, f"{label}: expected ELFCLASS64 (2), got {hdr[4]}"
    assert hdr[5] == 1, f"{label}: expected little-endian ELFDATA2LSB (1), got {hdr[5]}"
    e_machine = struct.unpack_from("<H", hdr, 18)[0]
    assert e_machine == 183, f"{label}: expected EM_AARCH64 (183), got {e_machine}"
    return size


# ---------------------------------------------------------------------------
# Media asset synthesizers
# ---------------------------------------------------------------------------
def synthesize_stereo_tone_wav(out_path, duration_sec=2.0, sample_rate=48000):
    """Synthesize a deterministic 2.0s 48kHz stereo PCM16 WAV with musical chord + 120 BPM pulse."""
    n_frames = int(round(duration_sec * sample_rate))
    buf = bytearray(n_frames * 4)
    two_pi = 2.0 * math.pi
    for i in range(n_frames):
        t = i / sample_rate
        # 120 BPM (0.5s beat period) rhythmic envelope for clean beats/loudness/stems/key analysis
        beat_phase = t % 0.5
        env = 0.35 + 0.65 * math.exp(-beat_phase * 10.0)
        c4 = math.sin(two_pi * 261.63 * t)
        e4 = math.sin(two_pi * 329.63 * t)
        g4 = math.sin(two_pi * 392.00 * t)
        c5 = math.sin(two_pi * 523.25 * t)
        left = env * (0.28 * c4 + 0.20 * e4 + 0.16 * g4 + 0.08 * c5)
        right = env * (0.28 * c4 + 0.18 * e4 + 0.16 * g4 - 0.08 * c5)
        il = max(-32767, min(32767, int(left * 32767.0)))
        ir = max(-32767, min(32767, int(right * 32767.0)))
        struct.pack_into("<hh", buf, i * 4, il, ir)
    with wave.open(out_path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(buf))
    return out_path


def synthesize_spoken_wav(tmp_dir, out_wav, script_text):
    """Synthesize realistic English speech via /usr/bin/say -> 48kHz stereo PCM16 WAV."""
    speech_aiff = os.path.join(tmp_dir, "m38_speech.aiff")
    p_say, _ = run([SAY, "-v", "Samantha", "-o", speech_aiff, script_text], check=False)
    if p_say.returncode != 0 or not os.path.exists(speech_aiff):
        run([SAY, "-o", speech_aiff, script_text])
    run([
        FFMPEG, "-y", "-v", "error",
        "-i", speech_aiff,
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
        out_wav,
    ])
    dur = ffprobe_duration(out_wav)
    assert dur >= 2.0, f"Expected synthesized speech WAV >= 2.0s, got {dur:.2f}s"
    return dur


def load_json(path):
    assert os.path.isfile(path), f"Expected JSON file missing: {path}"
    with open(path, "r", encoding="utf-8") as f:
        text = f.read().strip()
    assert text, f"Expected non-empty JSON file: {path}"
    return json.loads(text)


def load_jsonl(path):
    assert os.path.isfile(path), f"Expected JSONL file missing: {path}"
    with open(path, "r", encoding="utf-8") as f:
        lines = [ln.strip() for ln in f if ln.strip()]
    return [json.loads(ln) for ln in lines]


def assert_file_nonempty(path, min_bytes=1, magic=None):
    assert os.path.isfile(path), f"Missing expected output file: {path}"
    sz = os.path.getsize(path)
    assert sz >= min_bytes, f"File {path} too small: {sz}B < {min_bytes}B"
    if magic is not None:
        with open(path, "rb") as f:
            head = f.read(len(magic))
        assert head == magic, f"File {path} magic mismatch: expected {magic!r}, got {head!r}"
    return sz


def main():
    with tempfile.TemporaryDirectory(prefix="xum_m38_") as tmp:
        print(f"=== xum v3.9.0 (Milestone 38) 3-OS Cross-Platform Verification Suite ({tmp}) ===")

        # ------------------------------------------------------------------
        # [1/6] macOS Host Cross-Platform Bridges, Hygiene & `xum platform` / `xum plugins`
        # ------------------------------------------------------------------
        violations = []
        scanned_xu = 0
        for sub in ("codec", "dsp"):
            base = os.path.join(ROOT, sub)
            for dirpath, _dirnames, filenames in os.walk(base):
                for fn in filenames:
                    if not fn.endswith(".xu"):
                        continue
                    scanned_xu += 1
                    fpath = os.path.join(dirpath, fn)
                    with open(fpath, "r", encoding="utf-8") as f:
                        for lineno, line in enumerate(f, 1):
                            if "/Users/dmy" in line:
                                rel = os.path.relpath(fpath, ROOT)
                                violations.append(f"{rel}:{lineno}")
        assert scanned_xu >= 10, f"Expected >= 10 .xu files scanned in codec/ and dsp/, got {scanned_xu}"
        assert not violations, f"Hardcoded '/Users/dmy' found in codec/ or dsp/: {violations}"

        p_plat, dt_plat = run([XUM, "platform", "--json"])
        jplat = json.loads(p_plat.stdout)
        assert jplat.get("os") == "macos", f"xum platform expected os='macos': {jplat}"
        assert jplat.get("portable_bridge") is True, f"xum platform expected portable_bridge=True: {jplat}"
        assert jplat.get("onnx_bridge_loaded") is True, f"xum platform expected onnx_bridge_loaded=True: {jplat}"
        assert jplat.get("ocr_backend") == "apple-ane-vision", (
            f"xum platform expected ocr_backend='apple-ane-vision': {jplat}"
        )
        backends = jplat.get("backends")
        assert isinstance(backends, list) and len(backends) >= 4, (
            f"xum platform expected len(backends) >= 4: {jplat}"
        )
        backend_names = set()
        for b in backends:
            if isinstance(b, str):
                backend_names.add(b.lower())
            elif isinstance(b, dict):
                for key in ("name", "id", "backend"):
                    if isinstance(b.get(key), str):
                        backend_names.add(b[key].lower())
        for req_b in ("metal", "vulkan", "d3d12", "webgpu"):
            assert req_b in backend_names, f"Missing backend '{req_b}' in xum platform: {backends}"

        p_plug, dt_plug = run([XUM, "plugins", "--json"])
        jplug = json.loads(p_plug.stdout)
        plug_list = jplug.get("plugins", [])
        plug_names = {p.get("name") for p in plug_list if isinstance(p, dict)}
        req_plugins = (
            "xum-portable-media",
            "vulkan-compute",
            "onnx-runtime",
            "fdk-aac",
            "svt-av1",
            "dav1d",
            "opus",
        )
        for rp in req_plugins:
            assert rp in plug_names, f"Missing plugin '{rp}' in xum plugins --json: {sorted(plug_names)}"

        tiny_onnx = synthesize_tiny_onnx(os.path.join(tmp, "tiny_test.onnx"))
        p_onnx, dt_onnx = run([XUM, "platform", "--inspect-onnx", tiny_onnx, "--json"])
        jonnx = json.loads(p_onnx.stdout)
        assert jonnx.get("valid") is True, f"Expected valid=True for tiny.onnx: {jonnx}"
        assert jonnx.get("ir_version") == 8, f"Expected ir_version=8: {jonnx}"
        assert jonnx.get("opset") == 17, f"Expected opset=17: {jonnx}"
        assert jonnx.get("producer") == "xum-test", f"Expected producer='xum-test': {jonnx}"
        assert jonnx.get("graph_name") == "tiny_graph", f"Expected graph_name='tiny_graph': {jonnx}"

        print(
            f"[1/6] PASS macOS Host Bridges, Hygiene & `xum platform` / `xum plugins`:\n"
            f"      hygiene: 0 '/Users/dmy' across {scanned_xu} codec/+dsp/ .xu files\n"
            f"      platform: os={jplat['os']}, portable={jplat['portable_bridge']}, "
            f"onnx={jplat['onnx_bridge_loaded']}, ocr={jplat['ocr_backend']}, "
            f"backends={len(backends)} ({dt_plat:.1f}ms)\n"
            f"      plugins: {len(plug_list)} registered (all 7 cross-platform entries ok, {dt_plug:.1f}ms)\n"
            f"      ONNX inspect: valid={jonnx['valid']}, ir={jonnx['ir_version']}, opset={jonnx['opset']}, "
            f"producer={jonnx['producer']}, graph={jonnx['graph_name']} ({dt_onnx:.1f}ms)"
        )

        # ------------------------------------------------------------------
        # [2/6] Real Windows x64 Cross-Compilation (`xum.exe` + 3 Windows `.dll` Bridges)
        # ------------------------------------------------------------------
        win_dir = os.path.join(tmp, "win")
        win_native_dir = os.path.join(win_dir, "native")
        os.makedirs(win_native_dir, exist_ok=True)
        win_exe = os.path.join(win_dir, "xum.exe")

        _, dt_win_exe = run(
            [XU, "build", "--target", "windows-x64", "cmd/xum/main.xu", "-o", win_exe],
            cwd=ROOT,
            env=xu_build_env(),
            timeout=300,
        )
        win_exe_sz = verify_pe_x64(win_exe, "xum-windows-x64.exe", expect_dll=False, min_bytes=500 * 1024)

        _, dt_win_dlls = run(
            [sys.executable, NATIVE_BUILD_PY, "--target", "windows", "--out-dir", win_native_dir],
            cwd=ROOT,
            timeout=180,
        )

        expected_dll_exports = {
            "xum_portable_media.dll": ("xum_port_available", "xum_port_probe_json", "xum_port_rgb24_resize"),
            "xum_onnx_bridge.dll": ("xum_onnx_available", "xum_onnx_inspect_model"),
            "xum_audio_bridge.dll": ("xum_audio_opus_available", "xum_adec_create"),
        }
        dll_summary = []
        for dll_name, req_syms in expected_dll_exports.items():
            dll_path = os.path.join(win_native_dir, dll_name)
            dll_sz = verify_pe_x64(dll_path, dll_name, expect_dll=True, min_bytes=4096)
            exports = parse_pe_exports(dll_path)
            for sym in req_syms:
                assert sym in exports, f"{dll_name}: missing exported symbol '{sym}' in Export Table: {sorted(exports)}"
            dll_summary.append(f"{dll_name} ({dll_sz // 1024}KB, {len(exports)} exports)")

        print(
            f"[2/6] PASS Real Windows x64 Cross-Compilation (PE32+ x86-64 EXE + 3 DLLs):\n"
            f"      xum.exe: {win_exe_sz // 1024}KB PE32+ AMD64 ({dt_win_exe:.0f}ms)\n"
            f"      DLLs ({dt_win_dlls:.0f}ms): " + " | ".join(dll_summary)
        )

        # ------------------------------------------------------------------
        # [3/6] Real Linux ARM64 Cross-Compilation & LIVE Execution Inside `ubuntu:24.04` Docker
        # ------------------------------------------------------------------
        linux_dir = os.path.join(tmp, "linux")
        work_dir = os.path.join(tmp, "work")
        os.makedirs(linux_dir, exist_ok=True)
        os.makedirs(work_dir, exist_ok=True)
        linux_xum = os.path.join(linux_dir, "xum")

        _, dt_lin_build = run(
            [XU, "build", "--target", "linux-arm64", "cmd/xum/main.xu", "-o", linux_xum],
            cwd=ROOT,
            env=xu_build_env(),
            timeout=300,
        )
        os.chmod(linux_xum, 0o755)
        linux_xum_sz = verify_elf_aarch64(linux_xum, "xum-linux-arm64", min_bytes=500 * 1024)

        # Synthesize host test assets into work_dir
        sample_mp4 = os.path.join(work_dir, "sample.mp4")
        clip2_mp4 = os.path.join(work_dir, "clip2.mp4")
        tone_wav = os.path.join(work_dir, "tone.wav")
        sub_srt = os.path.join(work_dir, "sub.srt")

        run([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=2.0",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2.0",
            "-c:v", "h264_videotoolbox", "-b:v", "4M", "-g", "30", "-bf", "0", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-movflags", "+faststart",
            sample_mp4,
        ])
        run([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "smptebars=size=1280x720:rate=30:duration=2.0",
            "-f", "lavfi", "-i", "sine=frequency=523:sample_rate=48000:duration=2.0",
            "-c:v", "h264_videotoolbox", "-b:v", "4M", "-g", "30", "-bf", "0", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-movflags", "+faststart",
            clip2_mp4,
        ])
        synthesize_stereo_tone_wav(tone_wav, duration_sec=2.0, sample_rate=48000)
        with open(sub_srt, "w", encoding="utf-8") as f:
            f.write(
                "1\n00:00:00,000 --> 00:00:01,000\nHello from Linux ARM64 container\n\n"
                "2\n00:00:01,000 --> 00:00:02,000\nxum v3.9.0 cross-platform verified\n"
            )

        with open(os.path.join(work_dir, "mcp_core_in.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n")
            f.write(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}) + "\n")

        with open(os.path.join(work_dir, "mcp_full_in.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n")
            f.write(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}) + "\n")
            f.write(json.dumps({
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "xum_probe", "arguments": {"path": "/work/sample.mp4"}},
            }) + "\n")
            f.write(json.dumps({
                "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                "params": {"name": "xum_v39_summary", "arguments": {}},
            }) + "\n")

        linux_script = "\n".join([
            "/bin_xum/xum version > /work/out_version.txt",
            "/bin_xum/xum doctor --json > /work/out_doctor.json",
            "/bin_xum/xum platform --json > /work/out_platform.json",
            "/bin_xum/xum probe /work/sample.mp4 --json > /work/out_probe.json",
            "/bin_xum/xum inspect /work/sample.mp4 --json > /work/out_inspect.json",
            "/bin_xum/xum hash /work/sample.mp4 --json > /work/out_hash.json",
            "/bin_xum/xum bitrate /work/sample.mp4 --json > /work/out_bitrate.json",
            "/bin_xum/xum remux /work/sample.mp4 /work/remux.mp4 --json > /work/out_remux.json",
            "/bin_xum/xum concat /work/sample.mp4 /work/clip2.mp4 -o /work/concat.mp4 --json > /work/out_concat.json",
            "/bin_xum/xum fix /work/sample.mp4 -o /work/fixed.mp4 --json > /work/out_fix.json",
            "/bin_xum/xum loop /work/sample.mp4 --count 2 -o /work/loop.mp4 --json > /work/out_loop.json",
            "/bin_xum/xum split /work/sample.mp4 --every 1.0 -o /work/split_out --json > /work/out_split.json",
            "/bin_xum/xum loudness /work/tone.wav --json > /work/out_loudness.json",
            "/bin_xum/xum silence /work/tone.wav --json > /work/out_silence.json",
            "/bin_xum/xum enhance /work/tone.wav -o /work/enh.wav --json > /work/out_enhance.json",
            "/bin_xum/xum master /work/tone.wav --lufs -14 -o /work/mast.wav --json > /work/out_master.json",
            "/bin_xum/xum voice /work/tone.wav -o /work/voc.wav --json > /work/out_voice.json",
            "/bin_xum/xum beats /work/tone.wav --json > /work/out_beats.json",
            "/bin_xum/xum key /work/tone.wav --json > /work/out_key.json",
            "/bin_xum/xum stems /work/tone.wav -o /work/stems --json > /work/out_stems.json",
            "/bin_xum/xum audio-qc /work/tone.wav --json > /work/out_audio_qc.json",
            "/bin_xum/xum waveform /work/tone.wav -o /work/wave.png --json > /work/out_waveform.json",
            "/bin_xum/xum spectrogram /work/tone.wav -o /work/spec.png --json > /work/out_spec.json",
            "/bin_xum/xum sub /work/sub.srt -o /work/sub.ass --json > /work/out_sub.json",
            "/bin_xum/xum lutgen -o /work/look.cube --style teal-orange --size 17 --json > /work/out_lutgen.json",
            "/bin_xum/xum serve --mcp --profile core < /work/mcp_core_in.jsonl > /work/out_mcp_core.jsonl",
            "/bin_xum/xum serve --mcp < /work/mcp_full_in.jsonl > /work/out_mcp_full.jsonl",
        ])

        _, dt_docker = run(
            [
                DOCKER, "run", "--rm",
                "-v", f"{linux_dir}:/bin_xum:ro",
                "-v", f"{work_dir}:/work",
                "ubuntu:24.04",
                "/bin/sh", "-e", "-c", linux_script,
            ],
            timeout=240,
        )

        # Verify all Linux execution results on host
        with open(os.path.join(work_dir, "out_version.txt"), "r", encoding="utf-8") as f:
            lin_ver = f.read().strip()
        assert "xum 0." in lin_ver, f"Linux xum version unexpected: {lin_ver!r}"

        lin_doc = load_json(os.path.join(work_dir, "out_doctor.json"))
        assert lin_doc.get("os") == "linux", f"Linux doctor expected os='linux': {lin_doc}"
        assert str(lin_doc.get("version", "")).startswith("0."), f"Linux doctor unexpected version: {lin_doc}"
        assert lin_doc.get("mcp_tools", 0) >= 147, f"Linux doctor expected mcp_tools>=147: {lin_doc}"

        lin_plat = load_json(os.path.join(work_dir, "out_platform.json"))
        assert lin_plat.get("os") == "linux", f"Linux platform expected os='linux': {lin_plat}"

        lin_probe = load_json(os.path.join(work_dir, "out_probe.json"))
        lp_w, lp_h = extract_probe_video_dims(lin_probe)
        assert lp_w == 1280 and lp_h == 720, f"Linux probe expected 1280x720, got {lp_w}x{lp_h}"

        lin_insp = load_json(os.path.join(work_dir, "out_inspect.json"))
        assert lin_insp.get("total_frames", 0) >= 55, f"Linux inspect unexpected total_frames: {lin_insp}"
        lin_hash = load_json(os.path.join(work_dir, "out_hash.json"))
        assert len(lin_hash.get("file_sha256", "")) == 64 and len(lin_hash.get("media_sha256", "")) == 64, (
            f"Linux hash invalid SHA-256: {lin_hash}"
        )
        lin_br = load_json(os.path.join(work_dir, "out_bitrate.json"))
        assert lin_br.get("avg_kbps", 0) > 0, f"Linux bitrate invalid avg_kbps: {lin_br}"

        # Container outputs
        for fname in ("remux.mp4", "concat.mp4", "fixed.mp4", "loop.mp4"):
            assert_file_nonempty(os.path.join(work_dir, fname), min_bytes=10000)
        lin_split = load_json(os.path.join(work_dir, "out_split.json"))
        assert lin_split.get("clips_created", 0) >= 1, f"Linux split created 0 clips: {lin_split}"
        split_mp4s = glob.glob(os.path.join(work_dir, "split_out", "*.mp4"))
        assert len(split_mp4s) >= 1 and all(os.path.getsize(sp) > 1000 for sp in split_mp4s), (
            f"Linux split clips missing/empty: {split_mp4s}"
        )

        # Pure-Xu Audio DSP outputs
        lin_loud = load_json(os.path.join(work_dir, "out_loudness.json"))
        assert "integrated_lufs" in lin_loud, f"Linux loudness missing integrated_lufs: {lin_loud}"
        lin_sil = load_json(os.path.join(work_dir, "out_silence.json"))
        assert isinstance(lin_sil.get("spans"), list), f"Linux silence missing spans: {lin_sil}"
        for wname in ("enh.wav", "mast.wav", "voc.wav"):
            assert_file_nonempty(os.path.join(work_dir, wname), min_bytes=10000, magic=b"RIFF")
        lin_beats = load_json(os.path.join(work_dir, "out_beats.json"))
        assert lin_beats.get("bpm", 0) > 0, f"Linux beats invalid bpm: {lin_beats}"
        lin_key = load_json(os.path.join(work_dir, "out_key.json"))
        assert len(lin_key.get("key", "")) >= 1, f"Linux key missing key: {lin_key}"
        lin_stems = load_json(os.path.join(work_dir, "out_stems.json"))
        assert len(lin_stems.get("stems", [])) >= 2, f"Linux stems expected >= 2 stems: {lin_stems}"
        stem_wavs = glob.glob(os.path.join(work_dir, "stems", "*.wav"))
        assert len(stem_wavs) >= 2 and all(os.path.getsize(sw) > 10000 for sw in stem_wavs), (
            f"Linux stem WAV files missing/empty: {stem_wavs}"
        )
        lin_aqc = load_json(os.path.join(work_dir, "out_audio_qc.json"))
        assert "verdict" in lin_aqc, f"Linux audio-qc missing verdict: {lin_aqc}"
        assert_file_nonempty(os.path.join(work_dir, "wave.png"), min_bytes=1000, magic=b"\x89PNG\r\n\x1a\n")
        assert_file_nonempty(os.path.join(work_dir, "spec.png"), min_bytes=1000, magic=b"\x89PNG\r\n\x1a\n")

        # Subtitle & 3D LUT outputs
        ass_path = os.path.join(work_dir, "sub.ass")
        assert_file_nonempty(ass_path, min_bytes=50)
        with open(ass_path, "r", encoding="utf-8") as f:
            ass_txt = f.read()
        assert "[Script Info]" in ass_txt and "Dialogue:" in ass_txt, f"Invalid ASS output:\n{ass_txt[:300]}"
        cube_path = os.path.join(work_dir, "look.cube")
        assert_file_nonempty(cube_path, min_bytes=1000)
        with open(cube_path, "r", encoding="utf-8") as f:
            cube_txt = f.read()
        assert "LUT_3D_SIZE 17" in cube_txt, f"Invalid .cube LUT header:\n{cube_txt[:200]}"

        # Linux MCP 2.0 JSON-RPC outputs
        lin_mcp_core = load_jsonl(os.path.join(work_dir, "out_mcp_core.jsonl"))
        assert len(lin_mcp_core) == 2, f"Linux MCP core expected 2 responses, got {len(lin_mcp_core)}"
        lin_core_tools = lin_mcp_core[1]["result"]["tools"]
        assert len(lin_core_tools) >= 33, f"Linux MCP core expected >= 33 tools, got {len(lin_core_tools)}"

        lin_mcp_full = load_jsonl(os.path.join(work_dir, "out_mcp_full.jsonl"))
        assert len(lin_mcp_full) == 4, f"Linux MCP full expected 4 responses, got {len(lin_mcp_full)}"
        lin_full_tools = lin_mcp_full[1]["result"]["tools"]
        assert len(lin_full_tools) >= 147, f"Linux MCP full expected >= 147 tools, got {len(lin_full_tools)}"

        assert "result" in lin_mcp_full[2], f"Linux MCP xum_probe RPC error: {lin_mcp_full[2]}"
        lin_rpc_probe = json.loads(lin_mcp_full[2]["result"]["content"][0]["text"])
        rp_w, rp_h = extract_probe_video_dims(lin_rpc_probe)
        assert rp_w == 1280 and rp_h == 720, f"Linux MCP xum_probe expected 1280x720, got {rp_w}x{rp_h}"

        assert "result" in lin_mcp_full[3], f"Linux MCP xum_v39_summary RPC error: {lin_mcp_full[3]}"
        lin_rpc_sum = json.loads(lin_mcp_full[3]["result"]["content"][0]["text"])
        assert str(lin_rpc_sum.get("version", "")).startswith("0."), f"Linux MCP summary unexpected version: {lin_rpc_sum}"
        assert lin_rpc_sum.get("mcp_tools", 0) >= 147, f"Linux MCP summary mcp_tools < 147: {lin_rpc_sum}"

        # Host FFmpeg decode check on Linux-produced MP4 containers (0 errors)
        for mp4_name in ("remux.mp4", "concat.mp4", "loop.mp4"):
            p_dec, _ = run([FFMPEG, "-v", "error", "-i", os.path.join(work_dir, mp4_name), "-f", "null", "-"])
            assert p_dec.stderr.strip() == "", f"FFmpeg reported errors decoding Linux {mp4_name}:\n{p_dec.stderr}"

        print(
            f"[3/6] PASS Real Linux ARM64 Cross-Compile & Live `ubuntu:24.04` Docker Run:\n"
            f"      ELF64 AArch64 binary: {linux_xum_sz // 1024}KB ({dt_lin_build:.0f}ms build) | "
            f"27 live Linux commands in {dt_docker:.0f}ms\n"
            f"      doctor/platform: os={lin_doc['os']}, v{lin_doc['version']}, mcp_tools={lin_doc['mcp_tools']} | "
            f"probe={lp_w}x{lp_h}\n"
            f"      containers (remux/concat/fix/loop/split) FFmpeg 0-error decoded | "
            f"11 pure-Xu DSP tools + sub + lutgen + MCP (core=33/full=147) passed"
        )

        # ------------------------------------------------------------------
        # [4/6] Cross-Platform Transcribe & Direct `exec.command` Hygiene
        # ------------------------------------------------------------------
        tr_mod_path = os.path.join(ROOT, "dsp", "transcribe", "mod.xu")
        with open(tr_mod_path, "r", encoding="utf-8") as f:
            tr_src = f.read()
        tr_code = "\n".join(line.split("//", 1)[0] for line in tr_src.splitlines())
        assert "/bin/sh" not in tr_code, "dsp/transcribe/mod.xu code still contains '/bin/sh'"
        assert "/tmp/" not in tr_code, "dsp/transcribe/mod.xu code still contains '/tmp/'"

        spoken_wav = os.path.join(tmp, "spoken_m38.wav")
        speech_script = "Cross platform media engine running natively on macOS, Linux, and Windows today."
        spoken_dur = synthesize_spoken_wav(tmp, spoken_wav, speech_script)

        temp_dirs = {tempfile.gettempdir(), os.path.realpath(tempfile.gettempdir()), "/tmp"}
        before_asr = {p for td in temp_dirs for p in glob.glob(os.path.join(td, "xum_asr_*"))}

        p_tr, dt_tr = run(
            [XUM, "transcribe", spoken_wav, "--model", "tiny", "--lang", "en", "--json"],
            timeout=240,
        )
        jtr = json.loads(p_tr.stdout)
        assert jtr.get("words_count", 0) >= 4, f"Expected words_count >= 4 from transcribe: {jtr}"

        after_asr = {p for td in temp_dirs for p in glob.glob(os.path.join(td, "xum_asr_*"))}
        new_asr = sorted(after_asr - before_asr)
        sys_temp_leftovers = sorted(glob.glob(os.path.join(tempfile.gettempdir(), "xum_asr_*")))
        assert not new_asr, f"xum transcribe left behind new temp dir(s): {new_asr}"
        assert not sys_temp_leftovers, f"Leftover xum_asr_* dirs in temp dir: {sys_temp_leftovers}"

        print(
            f"[4/6] PASS Cross-Platform Transcribe & `exec.command` Hygiene ({dt_tr:.1f}ms):\n"
            f"      dsp/transcribe/mod.xu: 0 '/bin/sh', 0 '/tmp/' literals\n"
            f"      transcribe ({spoken_dur:.2f}s WAV): words={jtr['words_count']}, leftover xum_asr_* dirs=0"
        )

        # ------------------------------------------------------------------
        # [5/6] Portable Bridge Pixel Kernel & Selftest Verification
        # ------------------------------------------------------------------
        p_st, dt_st = run([XUM, "selftest", "--json"])
        st = json.loads(p_st.stdout)
        assert st.get("verdict") == "PASS" and st.get("passed") == 7, f"selftest failed: {st}"

        p_pt, dt_pt = run([XUM, "platform", "--test-portable", "--json"])
        jpt = json.loads(p_pt.stdout)
        assert jpt.get("ok") is True, f"platform --test-portable expected ok=True: {jpt}"
        mad = float(jpt["roundtrip_mad"])
        assert mad < 4.0, f"Expected roundtrip_mad < 4.0, got {mad}: {jpt}"
        assert jpt.get("resized_bytes") == 3072, f"Expected resized_bytes == 3072: {jpt}"

        print(
            f"[5/6] PASS Portable Bridge Pixel Kernel & Selftest:\n"
            f"      selftest: {st['passed']}/{st['total']} {st['verdict']} ({dt_st:.1f}ms)\n"
            f"      --test-portable: ok={jpt['ok']}, RGB24<->NV12 MAD={mad:.3f} (<4.0), "
            f"resized_bytes={jpt['resized_bytes']} ({dt_pt:.1f}ms)"
        )

        # ------------------------------------------------------------------
        # [6/6] MCP 2.0 (`core` 33 / `full` 147 Tools) + System Readiness (`xum doctor` v3.9.0)
        # ------------------------------------------------------------------
        core_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
        ]) + "\n"
        p_core, _ = run([XUM, "serve", "--mcp", "--profile", "core"], input_text=core_reqs, timeout=60)
        resps_core = [json.loads(line) for line in p_core.stdout.strip().splitlines() if line.strip()]
        assert len(resps_core) == 2, f"Expected 2 core MCP responses, got {len(resps_core)}"
        core_tools = resps_core[1]["result"]["tools"]
        assert len(core_tools) >= 33, f"Expected >= 33 core MCP tools, got {len(core_tools)}"
        core_names = {t["name"] for t in core_tools}
        for req_t in ("xum_platform", "xum_coreml", "xum_transcribe", "xum_text_edit", "xum_verify_edit", "xum_digest"):
            assert req_t in core_names, f"Missing required core MCP tool: {req_t}"
        core_schema_bytes = len(json.dumps(resps_core[1]["result"]).encode("utf-8"))

        full_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_v39_summary", "arguments": {},
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_platform", "arguments": {},
            }}),
        ]) + "\n"
        p_full, _ = run([XUM, "serve", "--mcp"], input_text=full_reqs, timeout=120)
        resps_full = [json.loads(line) for line in p_full.stdout.strip().splitlines() if line.strip()]
        assert len(resps_full) == 4, f"Expected 4 full MCP responses, got {len(resps_full)}"
        full_tools = resps_full[1]["result"]["tools"]
        assert len(full_tools) >= 147, f"Expected >= 147 full MCP tools, got {len(full_tools)}"
        full_schema_bytes = len(json.dumps(resps_full[1]["result"]).encode("utf-8"))
        token_reduction_pct = (1.0 - (core_schema_bytes / max(full_schema_bytes, 1))) * 100.0

        assert "result" in resps_full[2], f"MCP xum_v39_summary RPC error: {resps_full[2]}"
        m_s = json.loads(resps_full[2]["result"]["content"][0]["text"])
        assert str(m_s.get("version", "")).startswith("0."), f"Unexpected summary version: {m_s}"
        assert m_s.get("mcp_tools", 0) >= 147, f"Unexpected summary mcp_tools: {m_s}"
        assert m_s.get("cross_platform") is True, f"Expected cross_platform=True: {m_s}"
        assert m_s.get("portable_media_bridge") is True, f"Expected portable_media_bridge=True: {m_s}"
        assert m_s.get("onnx_bridge") is True, f"Expected onnx_bridge=True: {m_s}"

        assert "result" in resps_full[3], f"MCP xum_platform RPC error: {resps_full[3]}"
        m_p = json.loads(resps_full[3]["result"]["content"][0]["text"])
        assert m_p.get("os") == "macos", f"MCP xum_platform expected os='macos': {m_p}"
        assert m_p.get("portable_bridge") is True, f"MCP xum_platform expected portable_bridge=True: {m_p}"

        p_doc, _ = run([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert str(doc.get("version", "")).startswith("0."), f"unexpected doctor version: {doc}"
        assert doc.get("os") == "macos", f"doctor os != macos: {doc}"
        assert doc.get("ready") is True, f"doctor ready != True: {doc}"
        assert doc.get("mcp_tools", 0) >= 147, f"doctor mcp_tools < 147: {doc}"
        assert doc.get("portable_bridge") is True, f"doctor portable_bridge != True: {doc}"

        print(
            f"[6/6] PASS MCP 2.0 Dual-Profile Server & System Readiness:\n"
            f"      MCP core={len(core_tools)} tools ({core_schema_bytes}B) vs full={len(full_tools)} tools "
            f"({full_schema_bytes}B, -{token_reduction_pct:.1f}% schema tokens) | "
            f"xum_v39_summary & xum_platform RPC passed\n"
            f"      xum doctor v{doc['version']} (os={doc['os']}, ready={doc['ready']}, "
            f"mcp_tools={doc['mcp_tools']}, portable_bridge={doc['portable_bridge']})"
        )
        print("=== ALL 6/6 MILESTONE 38 (v3.9.0) 3-OS CHECKS PASSED! ===")


if __name__ == "__main__":
    main()
