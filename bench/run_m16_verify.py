#!/usr/bin/env python3
"""
Milestone 16 (`v1.7.0`) Verification & Apple M4 Benchmark Suite:
  [1/6] Pure-Xu Audio Stem Splitter (`xum stems` vocals/bass/instruments & Fitzgerald HPSS harmonic/percussive)
  [2/6] Hardware Broadcast Countdown Leader Slate (`xum slate` 1080p30 5s + exact 1-frame SMPTE 2-pop)
  [3/6] Hardware 35mm Filmstrip & Movie Color Barcode DNA (`xum filmstrip` strip + barcode + dominant hex palette)
  [4/6] Hardware GPU Framerate Conform & Temporal Frame Blending (`xum fps 30->60 --mode blend` vs FFmpeg `minterpolate`)
  [5/6] System Readiness (`xum doctor` v1.7.0 / 56 MCP tools)
  [6/6] 56-Tool MCP Server + `--ffmpeg` Compat (`minterpolate`, `tile`)
"""

import json
import math
import os
import shutil
import struct
import subprocess
import tempfile
import time
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XUM = os.path.join(ROOT, "xum")
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"


def run_cmd(cmd, check=True, stdin_text=None):
    t0 = time.perf_counter()
    p = subprocess.run(
        cmd,
        input=stdin_text,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if check and p.returncode != 0:
        raise RuntimeError(f"Command failed ({p.returncode}): {' '.join(cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}")
    return p, dt_ms


def verify_decode_zero_errors(path):
    p, _ = run_cmd([FFMPEG, "-v", "error", "-i", path, "-f", "null", "-"], check=False)
    assert p.returncode == 0 and p.stderr.strip() == "", f"FFmpeg decode errors on {path}: {p.stderr}"


def write_mix_wav(path, sr=48000, dur_sec=3.0):
    n = int(sr * dur_sec)
    buf = bytearray()
    for i in range(n):
        t = i / sr
        voc = 0.28 * math.sin(2.0 * math.pi * 880.0 * t)
        bass = 0.28 * math.sin(2.0 * math.pi * 65.0 * t)
        # Wide stereo instrument + sharp percussive clicks every 0.5s for HPSS test!
        inst = 0.24 * math.sin(2.0 * math.pi * 1760.0 * t)
        click = 0.35 * math.exp(-(i % (sr // 2)) / 80.0) * math.sin(2.0 * math.pi * 3200.0 * t) if (i % (sr // 2)) < 400 else 0.0
        l = max(-0.99, min(0.99, voc + bass + inst + click))
        r = max(-0.99, min(0.99, voc + bass - inst + click))
        buf.extend(struct.pack("<hh", int(l * 32767.0), int(r * 32767.0)))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def main():
    tmp = tempfile.mkdtemp(prefix="xum_m16_")
    print(f"=== xum v1.7.0 (Milestone 16) Verification & Benchmark Suite ({tmp}) ===")
    try:
        # ---------------------------------------------------------------------
        # [1/6] Pure-Xu Audio Stem Splitter (`xum stems`: vocals/bass/inst & HPSS)
        # ---------------------------------------------------------------------
        mix_wav = os.path.join(tmp, "studio_mix.wav")
        write_mix_wav(mix_wav, 48000, 3.0)

        voc_dir = os.path.join(tmp, "stems_voc")
        p_sv, dt_sv = run_cmd([XUM, "stems", mix_wav, "-o", voc_dir, "--mode", "vocals", "--json"])
        sv = json.loads(p_sv.stdout)
        assert len(sv["stems"]) == 3 and sv["reconstruction_err_db"] < -60.0
        for st in sv["stems"]:
            assert os.path.exists(st["path"]) and st["bytes"] > 100000 and st["rms_db"] > -35.0

        hpss_dir = os.path.join(tmp, "stems_hpss")
        p_sh, dt_sh = run_cmd([XUM, "stems", mix_wav, "-o", hpss_dir, "--mode", "hpss", "--json"])
        sh = json.loads(p_sh.stdout)
        assert len(sh["stems"]) == 2 and sh["reconstruction_err_db"] < -60.0
        for st in sh["stems"]:
            assert os.path.exists(st["path"]) and st["bytes"] > 100000
        print(
            f"[1/6] PASS Pure-Xu Audio Stems: vocals/bass/inst={dt_sv:.1f}ms (recon={sv['reconstruction_err_db']:.1f}dB) | "
            f"Fitzgerald HPSS harmonic/percussive={dt_sh:.1f}ms (recon={sh['reconstruction_err_db']:.1f}dB)"
        )

        # ---------------------------------------------------------------------
        # [2/6] Hardware Broadcast Countdown Leader Slate (`xum slate`)
        # ---------------------------------------------------------------------
        slate_mp4 = os.path.join(tmp, "broadcast_slate.mp4")
        p_sl, dt_sl = run_cmd([
            XUM, "slate", "-o", slate_mp4,
            "--title", "XUM MASTER", "--client", "APPLE M4 STUDIO",
            "--seconds", "4", "--resize", "1920x1080", "--fps", "30",
            "--vcodec", "hevc", "--bitrate", "6M", "--json"
        ])
        sl = json.loads(p_sl.stdout)
        assert sl["frames_encoded"] == 120 and sl["has_2pop"] is True
        verify_decode_zero_errors(slate_mp4)
        print(
            f"[2/6] PASS Hardware Broadcast Slate (1080p30 4s countdown + SMPTE 2-pop): "
            f"{dt_sl:.1f}ms ({sl['encode_fps']:.1f} fps, {sl['output_bytes']}B, 0 decode errs)"
        )

        # ---------------------------------------------------------------------
        # [3/6] Hardware 35mm Filmstrip & Movie Color Barcode DNA (`xum filmstrip`)
        # ---------------------------------------------------------------------
        strip_png = os.path.join(tmp, "filmstrip.png")
        p_fs, dt_fs = run_cmd([
            XUM, "filmstrip", slate_mp4, "-o", strip_png,
            "--mode", "strip", "--frames", "6", "--tile-w", "240", "--json"
        ])
        fs = json.loads(p_fs.stdout)
        assert fs["frames_sampled"] == 6 and os.path.getsize(strip_png) > 10000 and len(fs["dominant_hex"]) >= 1

        bar_png = os.path.join(tmp, "barcode.png")
        p_bc, dt_bc = run_cmd([
            XUM, "filmstrip", slate_mp4, "-o", bar_png,
            "--mode", "barcode", "--frames", "90", "--json"
        ])
        bc = json.loads(p_bc.stdout)
        assert bc["width"] == 1440 and bc["height"] == 360 and os.path.getsize(bar_png) > 5000
        print(
            f"[3/6] PASS Hardware Filmstrip & Color Barcode: 35mm strip ({fs['width']}x{fs['height']})={dt_fs:.1f}ms | "
            f"Color Barcode (1440x360, 90f)={dt_bc:.1f}ms | palette={bc['dominant_hex'][:3]}"
        )

        # ---------------------------------------------------------------------
        # [4/6] Hardware GPU Framerate Conform & Temporal Frame Blending (`xum fps`) vs FFmpeg
        # ---------------------------------------------------------------------
        src_30 = os.path.join(tmp, "src_720p30.mp4")
        run_cmd([
            XUM, "generate", "-o", src_30,
            "--pattern", "bars", "--resize", "1280x720", "--fps", "30",
            "--duration", "3", "--tone", "1000", "--vcodec", "h264", "--bitrate", "4M",
        ])

        fps_xum = os.path.join(tmp, "xum_60fps.mp4")
        p_fp, dt_fp = run_cmd([
            XUM, "fps", src_30, "-o", fps_xum,
            "--fps", "60", "--mode", "blend", "--vcodec", "hevc", "--bitrate", "6M", "--json"
        ])
        fp = json.loads(p_fp.stdout)
        assert fp["dst_fps"] == 60 and fp["dst_frames"] == 180 and fp["audio_zero_copy"] is True
        verify_decode_zero_errors(fps_xum)

        # Compare against FFmpeg minterpolate=fps=60:mi_mode=blend (exact same temporal frame-blend algorithm!)
        fps_ff = os.path.join(tmp, "ff_60fps.mp4")
        _, dt_fffp = run_cmd([
            FFMPEG, "-y", "-v", "error", "-i", src_30,
            "-vf", "minterpolate=fps=60:mi_mode=blend",
            "-c:v", "hevc_videotoolbox", "-b:v", "6M", "-c:a", "copy",
            "-movflags", "+faststart", fps_ff,
        ])
        print(
            f"[4/6] PASS GPU Framerate Conform (720p 30->60fps blend, 180f + 0-copy AAC): "
            f"xum={dt_fp:.1f}ms ({fp['encode_fps']:.1f} fps) vs FFmpeg minterpolate(blend)={dt_fffp:.1f}ms "
            f"({dt_fffp/dt_fp:.2f}x faster) | 0 decode errs"
        )

        # ---------------------------------------------------------------------
        # [5/6] System Readiness (`xum doctor` v1.7.0 / 56 MCP tools)
        # ---------------------------------------------------------------------
        p_doc, _ = run_cmd([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert doc["ready"] is True and doc["mcp_tools"] >= 56
        print(f"[5/6] PASS xum doctor: version={doc['version']} ready={doc['ready']} gpu='{doc['gpu_device']}' mcp_tools={doc['mcp_tools']}")

        # ---------------------------------------------------------------------
        # [6/6] 56-Tool MCP Server + `--ffmpeg` Compat (`minterpolate`, `tile`)
        # ---------------------------------------------------------------------
        mcp_bar = os.path.join(tmp, "mcp_barcode.png")
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_filmstrip",
                "arguments": {"input": slate_mp4, "output": mcp_bar, "mode": "barcode", "frames": 30},
            }}),
        ]) + "\n"
        p_mcp, _ = run_cmd([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        lines = [ln for ln in p_mcp.stdout.splitlines() if ln.strip()]
        assert len(lines) == 3
        tools = json.loads(lines[1])["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert len(tools) >= 56, f"Expected >=56 MCP tools, got {len(tools)}"
        for req_t in ("xum_stems", "xum_slate", "xum_filmstrip", "xum_fps"):
            assert req_t in tool_names, f"Missing MCP tool {req_t}"
        mcp_f = json.loads(json.loads(lines[2])["result"]["content"][0]["text"])
        assert mcp_f["width"] == 1440 and os.path.exists(mcp_bar)

        p_c1, _ = run_cmd([
            XUM, "--ffmpeg", "--explain", "--json",
            "-i", src_30, "-vf", "minterpolate=fps=60:mi_mode=blend", "out.mp4"
        ])
        c1 = json.loads(p_c1.stdout)
        assert c1["mode"] == "fps" and "xum fps" in c1["xum_command"]

        p_c2, _ = run_cmd([
            XUM, "--ffmpeg", "--explain", "--json",
            "-i", src_30, "-vf", "tile=8x1", "strip.png"
        ])
        c2 = json.loads(p_c2.stdout)
        assert c2["mode"] == "filmstrip" and "xum filmstrip" in c2["xum_command"]

        print(f"[6/6] PASS 56-Tool MCP + --ffmpeg Compat: {len(tools)} tools verified | minterpolate/tile -> xum")
        print("=== ALL 6/6 MILESTONE 16 (v1.7.0) CHECKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
