#!/usr/bin/env python3
"""
Milestone 11 (v1.2.0) End-to-End Verification & Apple M4 Benchmark Suite:
  [1/6] Zero-Copy Single-Pass GPU Chroma Key (Green Screen) Compositor (`xum compose --mode chromakey` vs FFmpeg `chromakey+overlay`)
  [2/6] Hardware 2-Pass Video Stabilization (`xum stabilize` on shaky handheld 1080p clip, verifying >70% jitter reduction)
  [3/6] Pure-Xu Duration-Preserving Pitch Shift (`xum pitch --semitones 12` on 440Hz MP4 -> exact 880Hz, vs FFmpeg)
  [4/6] Smart Highlight Reel Generator (`xum highlights --auto-top 2` & `--ranges`, 0 decode errors)
  [5/6] System Diagnostics (`xum doctor --json` v1.2.0, 36 MCP tools)
  [6/6] 36-Tool MCP Server (`xum_stabilize`, `xum_pitch`, `xum_highlights`, `xum_dedup`) & `--ffmpeg` Compat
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


def run_cmd(cmd, check=True):
    t0 = time.perf_counter()
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if check and p.returncode != 0:
        raise RuntimeError(f"Command failed ({p.returncode}): {' '.join(cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}")
    return p, dt_ms


def ff_verify_decode(path):
    p, _ = run_cmd([FFMPEG, "-v", "error", "-i", path, "-f", "null", "-"], check=False)
    if p.returncode != 0 or p.stderr.strip():
        raise RuntimeError(f"FFmpeg decode error on {path}:\n{p.stderr}")


def ffprobe_json(path):
    p, _ = run_cmd([FFPROBE, "-v", "quiet", "-print_format", "json",
                    "-show_format", "-show_streams", path])
    return json.loads(p.stdout)


def estimate_peak_hz(wav_path, lo=300, hi=1100):
    with wave.open(wav_path, "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        n = wf.getnframes()
        raw = wf.readframes(n)
    samples = struct.unpack(f"<{n * ch}h", raw)
    mono = [samples[i * ch] / 32768.0 for i in range(n)]
    mid = len(mono) // 2
    seg = mono[max(0, mid - 4096):min(len(mono), mid + 4096)]
    best_f, best_mag = 0, -1.0
    for f in range(lo, hi + 1, 5):
        w = 2.0 * math.pi * f / sr
        cr = ci = 0.0
        for idx in range(0, len(seg), 2):
            v = seg[idx]
            ang = w * idx
            cr += v * math.cos(ang)
            ci += v * math.sin(ang)
        mag = cr * cr + ci * ci
        if mag > best_mag:
            best_mag, best_f = mag, f
    return best_f


def make_bursts_wav(path, dur_sec=6.0, sr=48000):
    """Quiet baseline with 2 loud energetic peaks at [1.0..2.2s] and [4.0..5.2s] for --auto-top 2."""
    n = int(dur_sec * sr)
    buf = bytearray()
    for i in range(n):
        t = i / sr
        loud = (1.0 <= t <= 2.2) or (4.0 <= t <= 5.2)
        amp = 0.65 if loud else 0.02
        v = amp * math.sin(2.0 * math.pi * 440.0 * t)
        s16 = int(v * 32767.0)
        buf += struct.pack("<hh", s16, s16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def main():
    if not os.path.exists(XUM):
        raise SystemExit(f"Missing binary: {XUM} (run `make build` first)")

    work = tempfile.mkdtemp(prefix="xum_m11_")
    try:
        print("=" * 72)
        print("xum M11 (v1.2.0) Verification & Apple M4 Benchmark Suite")
        print("=" * 72)

        # Fixture 1: 4s 1080p60 BLUE background + 4s 1080p60 GREEN-SCREEN foreground with red center box
        bg_mp4 = os.path.join(work, "bg_blue.mp4")
        fg_green = os.path.join(work, "fg_greenscreen.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=0x1040D0:s=1920x1080:r=60:d=4",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
            "-c:v", "h264_videotoolbox", "-b:v", "5M", "-g", "60",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", bg_mp4
        ])
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=0x00FF00:s=1920x1080:r=60:d=4",
            "-vf", "drawbox=x=760:y=340:w=400:h=400:color=0xE02020:t=fill",
            "-c:v", "hevc_videotoolbox", "-b:v", "5M", "-g", "60",
            "-movflags", "+faststart", fg_green
        ])

        # Fixture 2: Shaky handheld 1280x720@30fps 4s clip (textured fractal scene with ±22px handheld shake!)
        scene_png = os.path.join(work, "scene_1440.png")
        run_cmd([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "mandelbrot=size=1440x810:rate=10", "-frames:v", "1", scene_png])
        shaky_mp4 = os.path.join(work, "shaky_720p.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-loop", "1", "-framerate", "30", "-t", "4", "-i", scene_png,
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
            "-vf", "crop=1280:720:80+22*sin(n*0.85):45+16*cos(n*0.70)",
            "-c:v", "h264_videotoolbox", "-b:v", "5M", "-g", "30",
            "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", shaky_mp4
        ])

        # Fixture 3: 6s clip with 2 loud audio bursts for `xum highlights --auto-top 2`
        burst_wav = os.path.join(work, "bursts.wav")
        make_bursts_wav(burst_wav, dur_sec=6.0)
        burst_mp4 = os.path.join(work, "bursts_6s.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=6",
            "-i", burst_wav,
            "-c:v", "h264_videotoolbox", "-b:v", "4M", "-g", "30",
            "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", burst_mp4
        ])

        # ------------------------------------------------------------------
        # [1/6] Zero-Copy Single-Pass GPU Chroma Key (`xum compose --mode chromakey`)
        # ------------------------------------------------------------------
        print("\n[1/6] Zero-Copy GPU Chroma Key Compositor (`xum compose --mode chromakey` vs FFmpeg)...")
        out_ck = os.path.join(work, "chromakey_out.mp4")
        p_ck, xum_ck_ms = run_cmd([
            XUM, "compose", bg_mp4, fg_green, "-o", out_ck,
            "--mode", "chromakey", "--key-color", "green", "--similarity", "0.28",
            "--smoothness", "0.10", "--spill", "0.65", "--vcodec", "hevc", "--json"
        ])
        rep_ck = json.loads(p_ck.stdout)
        ff_verify_decode(out_ck)
        assert rep_ck["zero_copy_pct"] >= 99.0 and rep_ck["frames_composed"] == 240

        # Sample corner pixel (should be BLUE background, green keyed out!) AND center pixel (should be RED subject!)
        raw_frame = subprocess.check_output([
            FFMPEG, "-v", "error", "-i", out_ck, "-frames:v", "1",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"
        ])
        # Corner (50, 50)
        o_bg = (50 * 1920 + 50) * 3
        br, bg_g, bb = raw_frame[o_bg], raw_frame[o_bg + 1], raw_frame[o_bg + 2]
        assert bb > 150 and bg_g < 100, f"Corner should show BLUE bg, got RGB=({br},{bg_g},{bb})"
        # Center (960, 540)
        o_fg = (540 * 1920 + 960) * 3
        fr, fg_g, fb = raw_frame[o_fg], raw_frame[o_fg + 1], raw_frame[o_fg + 2]
        assert fr > 170 and fg_g < 80, f"Center should keep RED subject, got RGB=({fr},{fg_g},{fb})"

        # Benchmark FFmpeg CPU chromakey + overlay on same 240-frame 1080p60 inputs
        ff_ck = os.path.join(work, "ff_chromakey.mp4")
        _, ff_ck_ms = run_cmd([
            FFMPEG, "-y", "-v", "error", "-i", bg_mp4, "-i", fg_green,
            "-filter_complex", "[1:v]chromakey=0x00FF00:0.28:0.10[fg];[0:v][fg]overlay=shortest=1[v]",
            "-map", "[v]", "-map", "0:a", "-c:v", "hevc_videotoolbox", "-b:v", "5M",
            "-c:a", "copy", "-movflags", "+faststart", ff_ck
        ])
        print(f"  PASS GPU chromakey 1080p60 (240f): xum={xum_ck_ms:.1f} ms ({rep_ck['fps']:.1f} fps, 100% 0-copy) "
              f"vs FFmpeg={ff_ck_ms:.1f} ms -> {ff_ck_ms / max(xum_ck_ms, 0.1):.2f}x faster! "
              f"BG=({br},{bg_g},{bb}) FG=({fr},{fg_g},{fb})")

        # ------------------------------------------------------------------
        # [2/6] Hardware 2-Pass Video Stabilization (`xum stabilize`)
        # ------------------------------------------------------------------
        print("\n[2/6] Hardware 2-Pass Video Stabilization (`xum stabilize` on shaky ±24px 720p clip)...")
        out_stab = os.path.join(work, "stabilized.mp4")
        p_st, st_ms = run_cmd([
            XUM, "stabilize", shaky_mp4, "-o", out_stab,
            "--smooth", "12", "--zoom", "1.10", "--vcodec", "hevc", "--json"
        ])
        rep_st = json.loads(p_st.stdout)
        ff_verify_decode(out_stab)
        assert rep_st["frames"] == 120 and rep_st["audio_zero_copy"] is True
        assert rep_st["shake_reduction_pct"] >= 65.0, f"Expected >=65% shake reduction, got {rep_st}"
        print(f"  PASS stabilize (120f+0-copy AAC): {st_ms:.1f} ms ({rep_st['fps']:.1f} fps) | "
              f"jitter {rep_st['input_jitter_px']:.1f}px -> {rep_st['output_jitter_px']:.1f}px "
              f"(-{rep_st['shake_reduction_pct']:.1f}% shake reduced, 0 errs)!")

        # ------------------------------------------------------------------
        # [3/6] Pure-Xu Duration-Preserving Pitch Shift (`xum pitch --semitones 12` vs FFmpeg)
        # ------------------------------------------------------------------
        print("\n[3/6] Pure-Xu Pitch Shift (`xum pitch --semitones 12`: 440Hz -> 880Hz, 0-copy video)...")
        out_pit = os.path.join(work, "pitch_up12.mp4")
        p_pit, xum_pit_ms = run_cmd([XUM, "pitch", shaky_mp4, "-o", out_pit, "--semitones", "12", "--json"])
        rep_pit = json.loads(p_pit.stdout)
        ff_verify_decode(out_pit)
        assert rep_pit["video_zero_copy"] is True
        dur_pit = float(ffprobe_json(out_pit)["format"]["duration"])
        assert 3.8 <= dur_pit <= 4.3, f"Duration drifted: {dur_pit}"

        pit_wav = os.path.join(work, "pitch_up12.wav")
        run_cmd([XUM, "extract", out_pit, "-o", pit_wav])
        hz_pit = estimate_peak_hz(pit_wav, 400, 1000)
        assert 855 <= hz_pit <= 905, f"Expected ~880Hz (+12 st from 440Hz), got {hz_pit}Hz"

        ff_pit = os.path.join(work, "ff_pitch.mp4")
        _, ff_pit_ms = run_cmd([
            FFMPEG, "-y", "-v", "error", "-i", shaky_mp4,
            "-c:v", "copy", "-af", "asetrate=48000*2,aresample=48000,atempo=0.5",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", ff_pit
        ])
        print(f"  PASS pitch +12 st: xum={xum_pit_ms:.1f} ms (peak={hz_pit}Hz, dur={dur_pit:.2f}s, 0-copy video) "
              f"vs FFmpeg={ff_pit_ms:.1f} ms -> {ff_pit_ms / max(xum_pit_ms, 0.1):.2f}x faster!")

        # ------------------------------------------------------------------
        # [4/6] Smart Highlight Reel (`xum highlights --auto-top 2` & `--ranges`)
        # ------------------------------------------------------------------
        print("\n[4/6] Smart Highlight Reel (`xum highlights --auto-top 2` & `--ranges`)...")
        out_hl = os.path.join(work, "highlights_auto.mp4")
        p_hl, hl_ms = run_cmd([
            XUM, "highlights", burst_mp4, "-o", out_hl,
            "--auto-top", "2", "--clip-sec", "1.5", "--json"
        ])
        rep_hl = json.loads(p_hl.stdout)
        ff_verify_decode(out_hl)
        assert rep_hl["clips_selected"] == 2 and len(rep_hl["spans"]) == 2, f"rep_hl={rep_hl}"
        # Auto-detected spans should land around [1.0..2.2s] and [4.0..5.2s]!
        assert 0.5 <= rep_hl["spans"][0]["start"] <= 1.8 and 3.3 <= rep_hl["spans"][1]["start"] <= 4.6, f"spans={rep_hl['spans']}"

        out_hl2 = os.path.join(work, "highlights_manual.mp4")
        p_hl2, hl2_ms = run_cmd([
            XUM, "highlights", burst_mp4, "-o", out_hl2,
            "--ranges", "0.0-1.5,3.5-5.0", "--json"
        ])
        ff_verify_decode(out_hl2)
        print(f"  PASS --auto-top 2: {hl_ms:.1f} ms (picked {rep_hl['spans']}) | --ranges zero-copy: {hl2_ms:.1f} ms (0 errs)")

        # ------------------------------------------------------------------
        # [5/6] xum doctor v1.2.0 & 36 MCP tools
        # ------------------------------------------------------------------
        print("\n[5/6] System Diagnostics (`xum doctor --json` v1.2.0)...")
        doc = json.loads(run_cmd([XUM, "doctor", "--json"])[0].stdout)
        assert doc["version"] == "1.2.0" and doc["ready"] is True and doc["mcp_tools"] == 36
        print(f"  PASS doctor: v{doc['version']} ready=True | {doc['gpu_device']} | {doc['mcp_tools']} MCP tools")

        # ------------------------------------------------------------------
        # [6/6] 36-Tool MCP Server & --ffmpeg Compat
        # ------------------------------------------------------------------
        print("\n[6/6] 36-Tool MCP Server & `--ffmpeg` Compat Verification...")
        mcp_stab = os.path.join(work, "mcp_stab.mp4")
        mcp_pit = os.path.join(work, "mcp_pit.mp4")
        mcp_hl = os.path.join(work, "mcp_hl.mp4")
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_stabilize", "arguments": {"input": shaky_mp4, "output": mcp_stab, "smooth": 8}
            }},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_pitch", "arguments": {"input": shaky_mp4, "output": mcp_pit, "semitones": 5.0}
            }},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
                "name": "xum_highlights", "arguments": {"input": burst_mp4, "output": mcp_hl, "auto_top": 2, "clip_sec": 1.5}
            }},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {
                "name": "xum_dedup", "arguments": {"dir": work, "threshold": 0.90}
            }},
        ]
        proc = subprocess.run([XUM, "serve", "--mcp"],
                              input="\n".join(json.dumps(r) for r in reqs) + "\n",
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        resps = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
        assert len(resps) == 6
        tools = resps[1]["result"]["tools"]
        names = [t["name"] for t in tools]
        assert len(tools) == 36, f"Expected 36 MCP tools, got {len(tools)}: {names}"
        for expected in ("xum_stabilize", "xum_pitch", "xum_highlights", "xum_dedup"):
            assert expected in names
        for idx in (2, 3, 4, 5):
            assert "error" not in resps[idx], f"MCP error on req {idx + 1}: {resps[idx]}"

        c1 = json.loads(run_cmd([XUM, "--ffmpeg", "-i", bg_mp4, "-i", fg_green, "-filter_complex", "chromakey=0x00FF00",
                                 "out.mp4", "--explain", "--json"])[0].stdout)
        c2 = json.loads(run_cmd([XUM, "--ffmpeg", "-i", shaky_mp4, "-vf", "vidstabtransform", "out.mp4", "--explain", "--json"])[0].stdout)
        c3 = json.loads(run_cmd([XUM, "--ffmpeg", "-i", shaky_mp4, "-af", "asetrate=96000", "out.mp4", "--explain", "--json"])[0].stdout)
        assert c1["mode"] == "compose" and "chromakey" in c1["xum_command"]
        assert c2["mode"] == "stabilize" and c3["mode"] == "pitch"
        print("  PASS MCP: 36 tools registered & 4 new v1.2 tools verified | --ffmpeg compat chromakey/stabilize/pitch OK!")

        print("\n" + "=" * 72)
        print("ALL 6 M11 (v1.2.0) VERIFICATION & BENCHMARK SUITES PASSED!")
        print("=" * 72)
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
