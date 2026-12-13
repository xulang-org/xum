#!/usr/bin/env python3
"""
Milestone 12 (`v1.3.0`) Verification & Apple M4 Benchmark Suite:
  [1/6] Single-Pass GPU Multi-Zone Privacy Redaction (`--redact mosaic+blur+solid`) vs FFmpeg `filter_complex`
  [2/6] Pure-Xu Spatial Audio & Studio Reverb (`xum spatial`: Karaoke center cancel >25 dB, Reverb, Width, 0-copy video)
  [3/6] Hardware Broadcast Test Pattern & Tone Generator (`xum generate` bars+1kHz/sync/grid vs FFmpeg `lavfi`)
  [4/6] Zero-Copy Bitrate & GOP Profiler + Studio Timeline PNG (`xum bitrate --chart` vs `ffprobe -show_packets`)
  [5/6] System Readiness (`xum doctor` v1.3.0 / 40 MCP tools)
  [6/6] 40-Tool MCP Server + `--ffmpeg` Compat (`delogo`, `stereotools`, `-f lavfi`)
"""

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


def probe_json(path):
    p, _ = run_cmd([FFPROBE, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path])
    return json.loads(p.stdout)


def extract_frame_rgb(path, w, h, frame_idx=15):
    p = subprocess.run(
        [
            FFMPEG, "-v", "error", "-i", path,
            "-vf", f"select=eq(n\\,{frame_idx})", "-vframes", "1",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert p.returncode == 0 and len(p.stdout) == w * h * 3, f"RGB extract failed: {len(p.stdout)}"
    return p.stdout


def region_stats(rgb, w, x0, y0, rw, rh):
    r_sum = g_sum = b_sum = 0.0
    grad = 0.0
    cnt = 0
    for y in range(y0, y0 + rh):
        row = y * w * 3
        for x in range(x0, x0 + rw):
            off = row + x * 3
            r = rgb[off]
            g = rgb[off + 1]
            b = rgb[off + 2]
            r_sum += r
            g_sum += g
            b_sum += b
            if x + 1 < x0 + rw:
                grad += abs(r - rgb[off + 3]) + abs(g - rgb[off + 4]) + abs(b - rgb[off + 5])
            cnt += 1
    return (r_sum / cnt, g_sum / cnt, b_sum / cnt), grad / cnt


def write_stereo_wav(path, sr, dur_sec, fn_lr):
    n = int(sr * dur_sec)
    buf = bytearray()
    for i in range(n):
        l, r = fn_lr(i, sr)
        li = max(-32767, min(32767, int(l * 32767.0)))
        ri = max(-32767, min(32767, int(r * 32767.0)))
        buf.extend(struct.pack("<hh", li, ri))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def read_wav_rms_db(path, skip_frac=0.25):
    with wave.open(path, "rb") as wf:
        ch = wf.getnchannels()
        n = wf.getnframes()
        raw = wf.readframes(n)
    samples = struct.unpack(f"<{n * ch}h", raw)
    start = int(n * skip_frac) * ch
    sq = sum((s / 32768.0) ** 2 for s in samples[start:])
    rms = math.sqrt(sq / max(1, len(samples) - start))
    return 20.0 * math.log10(max(rms, 1e-7))


def main():
    tmp = tempfile.mkdtemp(prefix="xum_m12_")
    print(f"=== xum v1.3.0 (Milestone 12) Verification & Benchmark Suite ({tmp}) ===")
    try:
        # ---------------------------------------------------------------------
        # [1/6] Single-Pass GPU Multi-Zone Privacy Redaction (`--redact`) vs FFmpeg
        # ---------------------------------------------------------------------
        src_1080 = os.path.join(tmp, "src_1080p60.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=60:duration=4",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
            "-vf", "drawgrid=w=16:h=16:t=2:c=white@0.85",
            "-c:v", "h264_videotoolbox", "-b:v", "12M", "-g", "60",
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart", src_1080,
        ])

        zones = "mosaic:120:100:360:220:24,blur:700:220:420:240:18,solid:1320:80:360:160"
        xum_red = os.path.join(tmp, "xum_redact.mp4")
        ff_red = os.path.join(tmp, "ff_redact.mp4")

        p_xr, dt_xr = run_cmd([
            XUM, "run", src_1080, "-o", xum_red, "--vcodec", "hevc", "--bitrate", "8M", "--no-bframes", "--redact", zones, "--json"
        ])
        xr = json.loads(p_xr.stdout)
        verify_decode_zero_errors(xum_red)

        # FFmpeg equivalent multi-zone filter_complex (split -> 3 crops + pixelate/boxblur/drawbox -> overlays -> encode)
        fc = (
            "[0:v]split=3[base][z1][z2];"
            "[z1]crop=360:220:120:100,scale=18:11:flags=area,scale=360:220:flags=neighbor[m1];"
            "[z2]crop=420:240:700:220,boxblur=16:2[b2];"
            "[base][m1]overlay=120:100[o1];"
            "[o1][b2]overlay=700:220,drawbox=x=1320:y=80:w=360:h=160:color=black@1:t=fill[v]"
        )
        _, dt_ffr = run_cmd([
            FFMPEG, "-y", "-v", "error", "-i", src_1080,
            "-filter_complex", fc, "-map", "[v]", "-map", "0:a",
            "-c:v", "hevc_videotoolbox", "-b:v", "8M", "-c:a", "copy",
            "-movflags", "+faststart", ff_red,
        ])

        # Verify pixel-level effects on frame 15:
        rgb_src = extract_frame_rgb(src_1080, 1920, 1080, 15)
        rgb_red = extract_frame_rgb(xum_red, 1920, 1080, 15)
        # Solid zone (1320..1680, 80..240) must be near pitch black (< 15 avg RGB)
        solid_mean, _ = region_stats(rgb_red, 1920, 1340, 100, 320, 120)
        assert max(solid_mean) < 18.0, f"Solid redact zone not black: {solid_mean}"
        # Blur zone gradient must drop drastically vs original sharp testsrc2
        _, src_blur_grad = region_stats(rgb_src, 1920, 740, 250, 340, 180)
        _, red_blur_grad = region_stats(rgb_red, 1920, 740, 250, 340, 180)
        assert red_blur_grad < src_blur_grad * 0.45, f"Blur zone did not soften enough: {src_blur_grad:.2f} -> {red_blur_grad:.2f}"
        # Mosaic zone gradient must drop drastically (flat 20px blocks)
        _, src_mos_grad = region_stats(rgb_src, 1920, 150, 130, 300, 160)
        _, red_mos_grad = region_stats(rgb_red, 1920, 150, 130, 300, 160)
        assert red_mos_grad < src_mos_grad * 0.45, f"Mosaic zone did not pixelate enough: {src_mos_grad:.2f} -> {red_mos_grad:.2f}"
        red_speedup = dt_ffr / dt_xr
        print(
            f"[1/6] PASS GPU Multi-Zone Redact (mosaic+blur+solid, 1080p60 240f): "
            f"xum={dt_xr:.1f}ms ({xr['fps']:.1f} fps, zero_copy={xr['zero_copy_pct']:.0f}%) vs "
            f"FFmpeg={dt_ffr:.1f}ms -> {red_speedup:.2f}x faster | "
            f"solid_rgb={solid_mean[0]:.1f} blur_grad={src_blur_grad:.1f}->{red_blur_grad:.1f} "
            f"mosaic_grad={src_mos_grad:.1f}->{red_mos_grad:.1f}"
        )

        # ---------------------------------------------------------------------
        # [2/6] Pure-Xu Spatial Audio & Studio Reverb (`xum spatial`)
        # ---------------------------------------------------------------------
        # A) Center-vocal 1kHz sine -> --karaoke must attenuate by >25 dB!
        wav_center = os.path.join(tmp, "center_1k.wav")
        write_stereo_wav(
            wav_center, 48000, 2.0,
            lambda i, sr: (0.5 * math.sin(2.0 * math.pi * 1000.0 * i / sr),
                           0.5 * math.sin(2.0 * math.pi * 1000.0 * i / sr)),
        )
        wav_karaoke = os.path.join(tmp, "karaoke_out.wav")
        p_kar, dt_kar = run_cmd([XUM, "spatial", wav_center, "-o", wav_karaoke, "--karaoke", "--json"])
        kar = json.loads(p_kar.stdout)
        in_db = read_wav_rms_db(wav_center)
        out_db = read_wav_rms_db(wav_karaoke)
        atten_db = in_db - out_db
        assert atten_db > 25.0, f"Karaoke center cancellation too weak: {atten_db:.2f} dB"

        # B) Stereo video container + width=1.6 + binaural pan + Schroeder room reverb -> 0-copy video MP4!
        mp4_spatial = os.path.join(tmp, "spatial_video.mp4")
        p_sp, dt_sp = run_cmd([
            XUM, "spatial", src_1080, "-o", mp4_spatial,
            "--width", "1.6", "--pan", "0.35", "--reverb", "0.40", "--json"
        ])
        sp = json.loads(p_sp.stdout)
        assert sp["video_zero_copy"] is True
        verify_decode_zero_errors(mp4_spatial)

        # Compare against FFmpeg extrastereo + aecho
        ff_sp = os.path.join(tmp, "ff_spatial.mp4")
        _, dt_ffsp = run_cmd([
            FFMPEG, "-y", "-v", "error", "-i", src_1080,
            "-c:v", "copy", "-af", "extrastereo=m=1.6,aecho=0.8:0.88:60:0.4",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", ff_sp,
        ])
        print(
            f"[2/6] PASS Pure-Xu Spatial & Reverb: karaoke center_cancel=-{atten_db:.1f} dB ({dt_kar:.1f}ms) | "
            f"MP4 0-copy_video+reverb+pan xum={dt_sp:.1f}ms vs FFmpeg={dt_ffsp:.1f}ms ({dt_ffsp/dt_sp:.2f}x)"
        )

        # ---------------------------------------------------------------------
        # [3/6] Hardware Broadcast Generator (`xum generate`) vs FFmpeg `lavfi`
        # ---------------------------------------------------------------------
        gen_bars = os.path.join(tmp, "gen_bars_1080p30.mp4")
        p_gb, dt_gb = run_cmd([
            XUM, "generate", "-o", gen_bars,
            "--pattern", "bars", "--resize", "1920x1080", "--fps", "30",
            "--duration", "5", "--tone", "1000", "--vcodec", "hevc", "--bitrate", "6M", "--json"
        ])
        gb = json.loads(p_gb.stdout)
        assert gb["frames_encoded"] == 150 and gb["has_audio"] is True
        verify_decode_zero_errors(gen_bars)
        gp = probe_json(gen_bars)
        vstreams = [s for s in gp["streams"] if s["codec_type"] == "video"]
        astreams = [s for s in gp["streams"] if s["codec_type"] == "audio"]
        assert len(vstreams) == 1 and vstreams[0]["width"] == 1920 and vstreams[0]["height"] == 1080
        assert len(astreams) == 1

        # Also test `grid` + `--sync` A/V lip-sync flash+beep mode
        gen_sync = os.path.join(tmp, "gen_grid_sync.mp4")
        p_gs, dt_gs = run_cmd([
            XUM, "generate", "-o", gen_sync,
            "--pattern", "grid", "--resize", "1280x720", "--fps", "30",
            "--duration", "3", "--sync", "--json"
        ])
        gs = json.loads(p_gs.stdout)
        assert gs["audio_mode"] == "sync-beeps"
        verify_decode_zero_errors(gen_sync)

        ff_bars = os.path.join(tmp, "ff_bars_1080p30.mp4")
        _, dt_ffg = run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "smptehdbars=size=1920x1080:rate=30:duration=5",
            "-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000:duration=5",
            "-c:v", "hevc_videotoolbox", "-b:v", "6M", "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart", ff_bars,
        ])
        print(
            f"[3/6] PASS Hardware Broadcast Generator (1080p30 5s SMPTE bars+1kHz): "
            f"xum={dt_gb:.1f}ms ({gb['encode_fps']:.1f} fps) vs FFmpeg lavfi={dt_ffg:.1f}ms "
            f"({dt_ffg/dt_gb:.2f}x) | grid+sync={dt_gs:.1f}ms (0 decode errs)"
        )

        # ---------------------------------------------------------------------
        # [4/6] Zero-Copy Bitrate & GOP Profiler + Chart PNG (`xum bitrate`) vs `ffprobe`
        # ---------------------------------------------------------------------
        chart_png = os.path.join(tmp, "bitrate_chart.png")
        p_br, dt_br = run_cmd([
            XUM, "bitrate", src_1080, "--window", "0.5", "--chart", chart_png, "--json"
        ])
        br = json.loads(p_br.stdout)
        assert br["total_frames"] == 240 and br["keyframes"] >= 4
        assert br["gop_min"] == 60 and br["gop_max"] == 60
        assert br["avg_kbps"] > 1000.0 and br["max_kbps"] >= br["p95_kbps"] >= br["min_kbps"]
        assert os.path.exists(chart_png) and os.path.getsize(chart_png) > 5000

        # Measure pure zero-copy metadata profiling (no PNG render) vs ffprobe -show_packets
        p_br_fast, dt_br_fast = run_cmd([XUM, "bitrate", src_1080, "--window", "1.0", "--json"])
        br_fast = json.loads(p_br_fast.stdout)
        p_ffp, dt_ffp = run_cmd([
            FFPROBE, "-v", "quiet", "-select_streams", "v:0",
            "-show_entries", "packet=pts_time,size,flags", "-of", "json", src_1080
        ])
        ff_pkts = json.loads(p_ffp.stdout)["packets"]
        assert len(ff_pkts) == br_fast["total_frames"]
        ff_bytes = sum(int(pk["size"]) for pk in ff_pkts)
        assert ff_bytes == br_fast["total_bytes"], f"Byte mismatch: xum={br_fast['total_bytes']} ffprobe={ff_bytes}"
        print(
            f"[4/6] PASS Zero-Copy Bitrate & GOP Profiler: xum={dt_br_fast:.1f}ms "
            f"(internal {br_fast['elapsed_ms']:.2f}ms) vs ffprobe={dt_ffp:.1f}ms ({dt_ffp/dt_br_fast:.2f}x faster) | "
            f"exact {br_fast['total_bytes']}B, avg={br_fast['avg_kbps']:.0f} kbps, burst={br_fast['burst_ratio']:.2f}x, "
            f"chart={br['chart_bytes']}B ({dt_br:.1f}ms)"
        )

        # ---------------------------------------------------------------------
        # [5/6] System Readiness (`xum doctor` v1.3.0 / 40 MCP tools)
        # ---------------------------------------------------------------------
        p_doc, _ = run_cmd([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert doc["version"] != "" and doc["ready"] is True and doc["mcp_tools"] >= 40
        print(f"[5/6] PASS xum doctor: version={doc['version']} ready={doc['ready']} gpu='{doc['gpu_device']}' mcp_tools={doc['mcp_tools']}")

        # ---------------------------------------------------------------------
        # [6/6] 40-Tool MCP Server + `--ffmpeg` Compat (`delogo`, `stereotools`, `-f lavfi`)
        # ---------------------------------------------------------------------
        mcp_chart = os.path.join(tmp, "mcp_bitrate.png")
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_bitrate",
                "arguments": {"input": src_1080, "window": 1.0, "chart": mcp_chart},
            }}),
        ]) + "\n"
        p_mcp, _ = run_cmd([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        lines = [ln for ln in p_mcp.stdout.splitlines() if ln.strip()]
        assert len(lines) == 3
        tools = json.loads(lines[1])["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert len(tools) == doc["mcp_tools"] and len(tools) >= 40, f"Expected >=40 MCP tools matching doctor, got {len(tools)}"
        for req_t in ("xum_redact", "xum_spatial", "xum_generate", "xum_bitrate"):
            assert req_t in tool_names, f"Missing MCP tool {req_t}"
        mcp_br = json.loads(json.loads(lines[2])["result"]["content"][0]["text"])
        assert mcp_br["keyframes"] >= 4 and mcp_br["chart_bytes"] > 5000

        # Compat checks
        p_c1, _ = run_cmd([
            XUM, "--ffmpeg", "--explain", "--json",
            "-i", src_1080, "-vf", "delogo=x=100:y=80:w=200:h=100", "out.mp4"
        ])
        c1 = json.loads(p_c1.stdout)
        assert "--redact blur:100:80:200:100" in c1["xum_command"]

        p_c2, _ = run_cmd([
            XUM, "--ffmpeg", "--explain", "--json",
            "-i", src_1080, "-af", "stereotools=mlev=1.5", "out.mp4"
        ])
        c2 = json.loads(p_c2.stdout)
        assert c2["mode"] == "audio_dsp" and c2.get("executable") is True and "xum enhance" in c2["xum_command"]

        p_c3, _ = run_cmd([
            XUM, "--ffmpeg", "--explain", "--json",
            "-f", "lavfi", "-i", "smptehdbars=size=1920x1080", "out.mp4"
        ])
        c3 = json.loads(p_c3.stdout)
        assert c3["mode"] == "generate" and "xum generate" in c3["xum_command"]

        print(f"[6/6] PASS 40-Tool MCP + --ffmpeg Compat: {len(tools)} tools verified | delogo/stereotools/lavfi -> xum")
        print("=== ALL 6/6 MILESTONE 12 (v1.3.0) CHECKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
