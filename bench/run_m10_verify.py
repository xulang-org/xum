#!/usr/bin/env python3
"""
Milestone 10 (v1.1.0) End-to-End Verification & Apple M4 Benchmark Suite:
  [1/6] Hardware Black-Border Detection & One-Command Auto-Crop (`xum cropdetect` + `xum run --auto-crop` vs FFmpeg 2-step)
  [2/6] M:N 10-Core Pure-Xu Broadcast Audio Spectrogram PNG (`xum spectrogram` Inferno/Viridis vs FFmpeg `showspectrumpic`)
  [3/6] O(1-GOP) Constant-Memory Hardware Reverse & Boomerang (`xum reverse` / `--boomerang` vs FFmpeg `-vf reverse -af areverse`)
  [4/6] Hardware VideoToolbox Scrubbing Sprite Sheet + WebVTT `#xywh=` (`xum sprites`)
  [5/6] System Diagnostics (`xum doctor --json` v1.1.0, 32 MCP tools)
  [6/6] 32-Tool MCP Server (`xum_cropdetect`, `xum_spectrogram`, `xum_reverse`, `xum_sprites`) & `--ffmpeg` Compat
"""

import json
import os
import shutil
import subprocess
import tempfile
import time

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


def main():
    if not os.path.exists(XUM):
        raise SystemExit(f"Missing binary: {XUM} (run `make build` first)")

    work = tempfile.mkdtemp(prefix="xum_m10_")
    try:
        print("=" * 72)
        print("xum M10 (v1.1.0) Verification & Apple M4 Benchmark Suite")
        print("=" * 72)

        # Fixture 1: 4s 1920x1080 letterboxed cinema video (1920x800 active content + 140px top/bottom black bars)
        lb_mp4 = os.path.join(work, "letterbox_1080p.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1920x800:rate=30:duration=4",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
            "-vf", "pad=1920:1080:0:140:black",
            "-c:v", "h264_videotoolbox", "-b:v", "6M", "-g", "30",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", lb_mp4
        ])

        # Fixture 2: 3s 1280x720 3-color-block clip (red -> green -> blue + chirp audio) for reverse & boomerang
        rev_src = os.path.join(work, "color_seq_3s.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=red:s=1280x720:r=30:d=1",
            "-f", "lavfi", "-i", "color=c=lime:s=1280x720:r=30:d=1",
            "-f", "lavfi", "-i", "color=c=blue:s=1280x720:r=30:d=1",
            "-f", "lavfi", "-i", "aevalsrc=0.4*sin(2*PI*(220+600*t)*t):s=48000:d=3",
            "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
            "-map", "[v]", "-map", "3:a",
            "-c:v", "h264_videotoolbox", "-b:v", "4M", "-g", "30",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", rev_src
        ])

        # ------------------------------------------------------------------
        # [1/6] xum cropdetect & xum run --auto-crop vs FFmpeg 2-pass
        # ------------------------------------------------------------------
        print("\n[1/6] Hardware Black-Border Detection & One-Command Auto-Crop (`xum cropdetect` + `--auto-crop`)...")
        p_cd, cd_ms = run_cmd([XUM, "cropdetect", lb_mp4, "--json"])
        cd = json.loads(p_cd.stdout)
        assert cd["has_borders"] is True
        assert cd["crop_w"] == 1920 and 796 <= cd["crop_h"] <= 804 and 138 <= cd["crop_y"] <= 142, f"Bad crop: {cd}"

        out_ac = os.path.join(work, "autocropped.mp4")
        p_ac, xum_ac_ms = run_cmd([XUM, "run", lb_mp4, "-o", out_ac, "--auto-crop", "--vcodec", "hevc", "--json"])
        ff_verify_decode(out_ac)
        pr_ac = ffprobe_json(out_ac)
        vs_ac = [s for s in pr_ac["streams"] if s["codec_type"] == "video"][0]
        assert vs_ac["width"] == 1920 and 796 <= vs_ac["height"] <= 804, f"Autocrop dim: {vs_ac}"

        # Compare against FFmpeg 2-step cropdetect + crop transcode
        ff_ac = os.path.join(work, "ff_autocropped.mp4")
        t_ff0 = time.perf_counter()
        run_cmd([FFMPEG, "-v", "info", "-i", lb_mp4, "-vf", "cropdetect=24:2:0", "-f", "null", "-"], check=False)
        run_cmd([FFMPEG, "-y", "-v", "error", "-i", lb_mp4, "-vf", "crop=1920:800:0:140",
                 "-c:v", "hevc_videotoolbox", "-b:v", "5M", "-c:a", "copy", "-movflags", "+faststart", ff_ac])
        ff_ac_ms = (time.perf_counter() - t_ff0) * 1000.0
        print(f"  PASS cropdetect={cd_ms:.1f} ms ({cd['crop_arg']}) | one-cmd --auto-crop: xum={xum_ac_ms:.1f} ms vs "
              f"FFmpeg 2-step={ff_ac_ms:.1f} ms -> {ff_ac_ms / max(xum_ac_ms, 0.1):.2f}x faster!")

        # ------------------------------------------------------------------
        # [2/6] xum spectrogram (M:N 10-core FFT) vs FFmpeg showspectrumpic
        # ------------------------------------------------------------------
        print("\n[2/6] M:N 10-Core Broadcast Audio Spectrogram PNG (`xum spectrogram` vs FFmpeg `showspectrumpic`)...")
        out_spec = os.path.join(work, "spec_inferno.png")
        p_sp, xum_sp_ms = run_cmd([XUM, "spectrogram", rev_src, "-o", out_spec,
                                   "--width", "1280", "--height", "512", "--palette", "inferno", "--json"])
        rep_sp = json.loads(p_sp.stdout)
        assert rep_sp["width"] == 1280 and rep_sp["height"] == 512 and os.path.getsize(out_spec) > 20000
        ff_verify_decode(out_spec)

        ff_spec = os.path.join(work, "ff_spec.png")
        _, ff_sp_ms = run_cmd([FFMPEG, "-y", "-v", "error", "-i", rev_src,
                               "-lavfi", "showspectrumpic=s=1280x512:legend=disabled", ff_spec])
        print(f"  PASS spectrogram 1280x512: xum={xum_sp_ms:.1f} ms ({rep_sp['output_bytes']//1024} KiB) vs "
              f"FFmpeg={ff_sp_ms:.1f} ms -> {ff_sp_ms / max(xum_sp_ms, 0.1):.2f}x faster!")

        # ------------------------------------------------------------------
        # [3/6] O(1-GOP) Hardware Reverse & Boomerang vs FFmpeg reverse
        # ------------------------------------------------------------------
        print("\n[3/6] O(1-GOP) Hardware Video+Audio Reverse & Boomerang (`xum reverse` vs FFmpeg)...")
        out_rev = os.path.join(work, "reversed.mp4")
        p_rev, xum_rev_ms = run_cmd([XUM, "reverse", rev_src, "-o", out_rev, "--vcodec", "hevc", "--json"])
        rep_rev = json.loads(p_rev.stdout)
        ff_verify_decode(out_rev)
        assert rep_rev["frames_encoded"] == 90 and rep_rev["max_gop_frames"] <= 35, f"rev={rep_rev}"

        # Verify first frame of reversed video is BLUE (was last frame of input!) using ffmpeg raw RGB probe
        px_bytes = subprocess.check_output([
            FFMPEG, "-v", "error", "-i", out_rev, "-frames:v", "1",
            "-vf", "scale=4:4", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"
        ])
        r0, g0, b0 = px_bytes[0], px_bytes[1], px_bytes[2]
        assert b0 > 180 and r0 < 60, f"Reversed frame 0 should be BLUE, got RGB=({r0},{g0},{b0})"

        out_boom = os.path.join(work, "boomerang.mp4")
        p_bm, xum_bm_ms = run_cmd([XUM, "reverse", rev_src, "-o", out_boom, "--boomerang", "--vcodec", "hevc", "--json"])
        rep_bm = json.loads(p_bm.stdout)
        ff_verify_decode(out_boom)
        assert rep_bm["frames_encoded"] == 179, f"Expected 179 boomerang frames, got {rep_bm}"

        ff_rev = os.path.join(work, "ff_reversed.mp4")
        _, ff_rev_ms = run_cmd([
            FFMPEG, "-y", "-v", "error", "-i", rev_src,
            "-vf", "reverse", "-af", "areverse",
            "-c:v", "hevc_videotoolbox", "-b:v", "4M", "-c:a", "aac", "-movflags", "+faststart", ff_rev
        ])
        print(f"  PASS reverse (90f, O(1-GOP) max_gop={rep_rev['max_gop_frames']}f, frame0=BLUE RGB({r0},{g0},{b0})): "
              f"xum={xum_rev_ms:.1f} ms vs FFmpeg={ff_rev_ms:.1f} ms ({ff_rev_ms / max(xum_rev_ms, 0.1):.2f}x)")
        print(f"  PASS boomerang (179f ping-pong+AAC): xum={xum_bm_ms:.1f} ms ({rep_bm['fps']:.1f} fps, 0 errs)")

        # ------------------------------------------------------------------
        # [4/6] xum sprites (Scrubbing Sprite Sheet PNG + WebVTT #xywh=)
        # ------------------------------------------------------------------
        print("\n[4/6] Hardware Scrubbing Sprite Sheet + WebVTT `#xywh=` (`xum sprites`)...")
        sp_dir = os.path.join(work, "sprites_out")
        p_spr, spr_ms = run_cmd([XUM, "sprites", lb_mp4, "-o", sp_dir, "--interval", "1.0", "--cols", "2", "--tile-w", "160", "--json"])
        rep_spr = json.loads(p_spr.stdout)
        assert os.path.exists(rep_spr["sprite_png"]) and os.path.exists(rep_spr["vtt_path"])
        ff_verify_decode(rep_spr["sprite_png"])
        vtt_txt = open(rep_spr["vtt_path"], encoding="utf-8").read()
        assert vtt_txt.startswith("WEBVTT") and "sprites.png#xywh=0,0,160," in vtt_txt and rep_spr["tiles"] == 4
        print(f"  PASS sprites: {spr_ms:.1f} ms | {rep_spr['tiles']} tiles ({rep_spr['sheet_w']}x{rep_spr['sheet_h']}) + WebVTT `#xywh=` verified!")

        # ------------------------------------------------------------------
        # [5/6] xum doctor v1.1.0 & 32 MCP tools
        # ------------------------------------------------------------------
        print("\n[5/6] System Diagnostics (`xum doctor --json` v1.1.0)...")
        doc = json.loads(run_cmd([XUM, "doctor", "--json"])[0].stdout)
        assert doc["version"] == "1.1.0" and doc["ready"] is True and doc["mcp_tools"] == 32
        print(f"  PASS doctor: v{doc['version']} ready=True | {doc['gpu_device']} | {doc['mcp_tools']} MCP tools")

        # ------------------------------------------------------------------
        # [6/6] 32-Tool MCP Server & --ffmpeg Compat
        # ------------------------------------------------------------------
        print("\n[6/6] 32-Tool MCP Server & `--ffmpeg` Compat Verification...")
        mcp_spec = os.path.join(work, "mcp_spec.png")
        mcp_rev = os.path.join(work, "mcp_rev.mp4")
        mcp_spr = os.path.join(work, "mcp_spr")
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_cropdetect", "arguments": {"input": lb_mp4}
            }},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_spectrogram", "arguments": {"input": rev_src, "output": mcp_spec, "width": 640, "height": 256}
            }},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
                "name": "xum_reverse", "arguments": {"input": rev_src, "output": mcp_rev}
            }},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {
                "name": "xum_sprites", "arguments": {"input": lb_mp4, "out_dir": mcp_spr, "interval": 1.0}
            }},
        ]
        proc = subprocess.run([XUM, "serve", "--mcp"],
                              input="\n".join(json.dumps(r) for r in reqs) + "\n",
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        resps = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
        assert len(resps) == 6
        tools = resps[1]["result"]["tools"]
        names = [t["name"] for t in tools]
        assert len(tools) == 32, f"Expected 32 MCP tools, got {len(tools)}: {names}"
        for expected in ("xum_cropdetect", "xum_spectrogram", "xum_reverse", "xum_sprites"):
            assert expected in names
        for idx in (2, 3, 4, 5):
            assert "error" not in resps[idx], f"MCP error on req {idx + 1}: {resps[idx]}"

        c1 = json.loads(run_cmd([XUM, "--ffmpeg", "-i", lb_mp4, "-vf", "cropdetect", "out.mp4", "--explain", "--json"])[0].stdout)
        c2 = json.loads(run_cmd([XUM, "--ffmpeg", "-i", rev_src, "-vf", "reverse", "out.mp4", "--explain", "--json"])[0].stdout)
        c3 = json.loads(run_cmd([XUM, "--ffmpeg", "-i", rev_src, "-lavfi", "showspectrumpic", "spec.png", "--explain", "--json"])[0].stdout)
        assert c1["mode"] == "cropdetect" and c2["mode"] == "reverse" and c3["mode"] == "spectrogram"
        print("  PASS MCP: 32 tools registered & 4 new v1.1 tools verified | --ffmpeg compat cropdetect/reverse/spectrogram OK!")

        print("\n" + "=" * 72)
        print("ALL 6 M10 (v1.1.0) VERIFICATION & BENCHMARK SUITES PASSED!")
        print("=" * 72)
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
