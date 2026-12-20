#!/usr/bin/env python3
"""
Milestone 6 Verification & Benchmark Suite (`xum v0.7.0-m6` vs `ffmpeg` on Apple Silicon):
  [1/6] AudioToolbox AAC-LC Encoder (`--acodec aac`) + Pure-Xu Sidechain Auto-Ducking Mixer (`xum mix`)
  [2/6] Smart Silence Auto-Jumpcut (`xum trim --remove-silence`, Zero-Copy + `--accurate` GPU Crossfade)
  [3/6] Single-Pass GPU 16:9 -> 9:16 Vertical Reframe w/ 13-Tap Bokeh Blur (`--reframe 1080x1920 --bg-blur`)
  [4/6] 100% Pure-Xu Hardware-Decoded Animated GIF89a (`xum gif` vs FFmpeg 2-pass palettegen+paletteuse)
  [5/6] 100% Pure-Xu RTMP 1.0 Server & Pusher (`xum serve --rtmp` + `xum push` + FFmpeg `-f flv` Interop!)
  [6/6] 17-Tool MCP Server (`xum_mix`, `xum_trim`, `xum_gif`, `xum_push`) + `--ffmpeg` Compat
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
XUM = str(ROOT / "xum")
OUT = ROOT / "bench" / "out_m6"


def run_cmd(cmd, check=True, capture=True, input_text=None, timeout=120):
    t0 = time.perf_counter()
    p = subprocess.run(
        cmd,
        input=input_text,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
        text=True,
        timeout=timeout,
    )
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if check and p.returncode != 0:
        raise RuntimeError(
            f"Command failed (rc={p.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
        )
    return p, dt_ms


def ffmpeg_verify_decode(path):
    p, _ = run_cmd(["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"], check=False)
    errs = (p.stderr or "").strip()
    if p.returncode != 0 or errs:
        raise RuntimeError(f"FFmpeg decode verification failed for {path}:\n{errs}")


def ffprobe_json(path):
    p, _ = run_cmd([
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path)
    ])
    return json.loads(p.stdout)


def pick_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ensure_fixtures():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True, exist_ok=True)

    # 1. Talking-head 9s 1080p60 H.264 + AAC with 3 speech bursts & two 1.5s dead-air silence gaps
    #    Speech: [0..2s], [3.5..5.5s], [7.0..9.0s]; Silence: [2.0..3.5s], [5.5..7.0s]
    talk_mp4 = OUT / "talk_9s.mp4"
    run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=60:duration=9",
        "-f", "lavfi", "-i",
        "aevalsrc='0.35*sin(2*PI*440*t)*(lt(t,2)+between(t,3.5,5.5)+gt(t,7))':s=48000:c=stereo:d=9",
        "-c:v", "h264_videotoolbox", "-b:v", "4M", "-g", "30",
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart", str(talk_mp4)
    ])

    # 2. Continuous musical BGM WAV (4s stereo chord -> tests automatic looping across 9s talk!)
    bgm_wav = OUT / "bgm_4s.wav"
    run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i",
        "aevalsrc='0.22*sin(2*PI*220*t)+0.16*sin(2*PI*330*t)':s=48000:c=stereo:d=4",
        "-c:a", "pcm_s16le", str(bgm_wav)
    ])

    # 3. 6s 1080p60 rich colorful moving video (HEVC+AAC) for Reframe, GIF, and RTMP tests
    clip_hevc = OUT / "clip_1080p_hevc.mp4"
    run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=60:duration=6",
        "-f", "lavfi", "-i", "sine=frequency=523:sample_rate=48000:duration=6",
        "-c:v", "hevc_videotoolbox", "-b:v", "6M", "-g", "60", "-tag:v", "hvc1",
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart", str(clip_hevc)
    ])

    # 4. 4s 720p30 H.264+AAC clip for fast RTMP push & FFmpeg RTMP interop
    clip_rtmp = OUT / "clip_rtmp_h264.mp4"
    run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=4",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
        "-c:v", "h264_videotoolbox", "-b:v", "2.5M", "-g", "30",
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart", str(clip_rtmp)
    ])

    return talk_mp4, bgm_wav, clip_hevc, clip_rtmp


def suite_1_aac_and_ducking_mix(talk_mp4, bgm_wav):
    print("\n[1/6] AudioToolbox AAC-LC (`--acodec aac`) & Sidechain Auto-Ducking Mixer (`xum mix`)")
    out_xum = OUT / "mixed_xum.mp4"
    out_ff = OUT / "mixed_ff.mp4"

    p, xum_ms = run_cmd([
        XUM, "mix", str(talk_mp4), "--bgm", str(bgm_wav), "-o", str(out_xum),
        "--bgm-db", "-6", "--duck-db", "-14", "--fade-in", "0.5", "--fade-out", "0.8",
        "--loudnorm", "-14", "--acodec", "aac", "--json"
    ])
    rep = json.loads(p.stdout)
    ffmpeg_verify_decode(out_xum)
    fp = ffprobe_json(out_xum)
    codecs = [s["codec_name"] for s in fp["streams"]]
    assert "h264" in codecs and "aac" in codecs, f"Unexpected codecs: {codecs}"
    assert rep["video_copied"] is True
    assert rep["audio_codec"] == "aac"
    assert rep["duck_active_pct"] > 35.0, f"Expected ducking during speech, got {rep['duck_active_pct']}%"
    assert rep["min_bgm_duck_db"] < -8.0, f"Expected strong duck attenuation, got {rep['min_bgm_duck_db']} dB"

    # Verify broadcast loudness on output via xum loudness
    lp, _ = run_cmd([XUM, "loudness", str(out_xum), "--json"])
    lrep = json.loads(lp.stdout)
    assert abs(lrep["integrated_lufs"] - (-14.0)) < 1.0, f"Output loudness {lrep['integrated_lufs']} far from -14 LUFS"
    assert lrep["true_peak_dbtp"] <= -0.5, f"True peak exceeded: {lrep['true_peak_dbtp']}"

    # Benchmark vs FFmpeg equivalent filter_complex (loop + fade + sidechaincompress + amix + loudnorm + aac)
    _, ff_ms = run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(talk_mp4), "-stream_loop", "-1", "-i", str(bgm_wav),
        "-filter_complex",
        "[0:a]asplit=2[sc][v];"
        "[1:a]atrim=0:9,volume=-6dB,afade=t=in:d=0.5,afade=t=out:st=8.2:d=0.8[bgm];"
        "[bgm][sc]sidechaincompress=threshold=0.04:ratio=6:attack=25:release=250[ducked];"
        "[v][ducked]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1[aout]",
        "-map", "0:v:0", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart", str(out_ff)
    ])
    speedup = ff_ms / max(xum_ms, 1.0)
    print(f"  xum mix (AAC + Ducking + Loudnorm + 0-copy Video): {xum_ms:.1f} ms vs FFmpeg {ff_ms:.1f} ms ({speedup:.2f}x faster)")
    print(f"  Verified: codecs={codecs}, duck_active={rep['duck_active_pct']}%, peak_duck={rep['min_bgm_duck_db']} dB, out={lrep['integrated_lufs']} LUFS / {lrep['true_peak_dbtp']} dBTP")


def suite_2_silence_jumpcut_trim(talk_mp4):
    print("\n[2/6] Smart Silence Auto-Jumpcut (`xum trim --remove-silence`: Zero-Copy & Frame-Accurate GPU)")
    out_zc = OUT / "jumpcut_zc.mp4"
    out_acc = OUT / "jumpcut_acc.mp4"
    out_ff = OUT / "jumpcut_ff.mp4"

    # Mode A: Zero-Copy Keyframe-Snapped Jumpcut
    p_zc, zc_ms = run_cmd([
        XUM, "trim", str(talk_mp4), "-o", str(out_zc),
        "--remove-silence", "--threshold", "-35", "--min-sec", "0.5", "--pad", "0.10", "--json"
    ])
    r_zc = json.loads(p_zc.stdout)
    ffmpeg_verify_decode(out_zc)
    fp_zc = ffprobe_json(out_zc)
    dur_zc = float(fp_zc["format"]["duration"])
    assert r_zc["mode"] == "zero-copy"
    assert r_zc["silent_spans_removed"] == 2, f"Expected 2 silence spans, got {r_zc['silent_spans_removed']}"
    assert dur_zc < 8.0 and dur_zc > 5.0, f"Unexpected zero-copy jumpcut duration: {dur_zc:.2f}s"

    # Mode B: Frame-Accurate GPU + 10ms Audio Crossfade Jumpcut
    p_acc, acc_ms = run_cmd([
        XUM, "trim", str(talk_mp4), "-o", str(out_acc),
        "--remove-silence", "--threshold", "-35", "--min-sec", "0.5", "--pad", "0.10",
        "--accurate", "--acodec", "aac", "--json"
    ])
    r_acc = json.loads(p_acc.stdout)
    ffmpeg_verify_decode(out_acc)
    fp_acc = ffprobe_json(out_acc)
    dur_acc = float(fp_acc["format"]["duration"])
    assert r_acc["mode"] == "frame-accurate-gpu"
    assert r_acc["kept_segments"] == 3, f"Expected 3 speech segments, got {r_acc['kept_segments']}"
    assert 6.0 <= dur_acc <= 6.8, f"Expected frame-accurate ~6.4s duration, got {dur_acc:.2f}s"

    # Benchmark vs FFmpeg equivalent 2-step silence detect + filter_complex concat jumpcut
    t0 = time.perf_counter()
    run_cmd(["ffmpeg", "-hide_banner", "-i", str(talk_mp4), "-af", "silencedetect=n=-35dB:d=0.5", "-f", "null", "-"])
    run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(talk_mp4),
        "-filter_complex",
        "[0:v]trim=0:2.1,setpts=PTS-STARTPTS[v0];[0:a]atrim=0:2.1,asetpts=PTS-STARTPTS[a0];"
        "[0:v]trim=3.4:5.6,setpts=PTS-STARTPTS[v1];[0:a]atrim=3.4:5.6,asetpts=PTS-STARTPTS[a1];"
        "[0:v]trim=6.9:9.0,setpts=PTS-STARTPTS[v2];[0:a]atrim=6.9:9.0,asetpts=PTS-STARTPTS[a2];"
        "[v0][a0][v1][a1][v2][a2]concat=n=3:v=1:a=1[v][a]",
        "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac",
        "-movflags", "+faststart", str(out_ff)
    ])
    ff_ms = (time.perf_counter() - t0) * 1000.0

    print(f"  Zero-Copy Jumpcut   : {zc_ms:.1f} ms (9.00s -> {dur_zc:.2f}s, {ff_ms/max(zc_ms,1):.1f}x faster than FFmpeg)")
    print(f"  Accurate GPU Jumpcut: {acc_ms:.1f} ms (9.00s -> {dur_acc:.2f}s, {ff_ms/max(acc_ms,1):.2f}x faster than FFmpeg {ff_ms:.1f} ms)")


def suite_3_gpu_vertical_reframe(clip_hevc):
    print("\n[3/6] Single-Pass GPU 16:9 -> 9:16 Vertical Reframe w/ 13-Tap Bokeh Blur (`--reframe 1080x1920 --bg-blur`)")
    out_xum = OUT / "vertical_xum.mp4"
    out_ff = OUT / "vertical_ff.mp4"

    p, xum_ms = run_cmd([
        XUM, "run", str(clip_hevc), "-o", str(out_xum),
        "--reframe", "1080x1920", "--bg-blur", "20",
        "--vcodec", "hevc", "--acodec", "aac", "--json"
    ])
    rep = json.loads(p.stdout)
    ffmpeg_verify_decode(out_xum)
    fp = ffprobe_json(out_xum)
    vstream = [s for s in fp["streams"] if s["codec_type"] == "video"][0]
    assert vstream["width"] == 1080 and vstream["height"] == 1920
    assert rep["fused_passes"] == 1 and rep["zero_copy_pct"] >= 99.9

    # Sample top blurred-background region (y=150) to prove it is actual blurred video, NOT black bars!
    p_bg, _ = run_cmd([
        "ffmpeg", "-v", "error", "-i", str(out_xum), "-vframes", "1",
        "-vf", "crop=400:200:340:100,format=gray", "-f", "rawvideo", "-"
    ], capture=False) if False else (None, 0)
    raw = subprocess.run([
        "ffmpeg", "-v", "error", "-i", str(out_xum), "-vframes", "1",
        "-vf", "crop=400:200:340:100,format=gray", "-f", "rawvideo", "-"
    ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout
    mean_bg_luma = sum(raw) / max(len(raw), 1)
    assert mean_bg_luma > 25.0, f"Blurred background region looks black (mean luma={mean_bg_luma:.1f})"

    # Benchmark vs FFmpeg multi-pass vertical blur filtergraph
    _, ff_ms = run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(clip_hevc),
        "-filter_complex",
        "[0:v]split=2[bg][fg];"
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,gblur=sigma=20[bg2];"
        "[fg]scale=1080:-2[fg2];"
        "[bg2][fg2]overlay=(W-w)/2:(H-h)/2[outv]",
        "-map", "[outv]", "-map", "0:a:0",
        "-c:v", "hevc_videotoolbox", "-b:v", "6M", "-tag:v", "hvc1",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(out_ff)
    ])
    speedup = ff_ms / max(xum_ms, 1.0)
    print(f"  xum 1-Pass GPU Reframe: {xum_ms:.1f} ms ({rep['fps']} fps, 100% zero-copy) vs FFmpeg {ff_ms:.1f} ms ({speedup:.2f}x faster)")
    print(f"  Verified: 1080x1920 HEVC+AAC, 0 decode errors, blurred-bg mean luma={mean_bg_luma:.1f}")


def suite_4_pure_xu_gif(clip_hevc):
    print("\n[4/6] 100% Pure-Xu Hardware-Decoded Animated GIF89a (`xum gif` vs FFmpeg 2-Pass palettegen+paletteuse)")
    out_xum = OUT / "clip_xum.gif"
    out_ff = OUT / "clip_ff.gif"

    p, xum_ms = run_cmd([
        XUM, "gif", str(clip_hevc), "-o", str(out_xum),
        "--width", "480", "--fps", "12", "--duration", "4", "--json"
    ])
    rep = json.loads(p.stdout)
    ffmpeg_verify_decode(out_xum)
    fp = ffprobe_json(out_xum)
    vs = fp["streams"][0]
    assert vs["codec_name"] == "gif"
    assert vs["width"] == 480 and vs["height"] == 270
    assert rep["frames"] >= 45, f"Expected ~48 GIF frames, got {rep['frames']}"

    # Benchmark vs FFmpeg 2-pass palettegen + paletteuse
    _, ff_ms = run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-t", "4", "-i", str(clip_hevc),
        "-filter_complex", "fps=12,scale=480:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse=dither=bayer",
        str(out_ff)
    ])
    speedup = ff_ms / max(xum_ms, 1.0)
    print(f"  xum gif (HW Decode + Pure-Xu Median-Cut/LZW): {xum_ms:.1f} ms ({rep['frames']}f, {rep['output_bytes']/1024:.1f} KiB) vs FFmpeg {ff_ms:.1f} ms ({speedup:.2f}x faster)")


def suite_5_pure_xu_rtmp(clip_rtmp):
    print("\n[5/6] 100% Pure-Xu RTMP 1.0 Server & Pusher (`xum serve --rtmp` + `xum push` + FFmpeg `-f flv` Interop!)")
    port = pick_free_port()
    rtmp_dir = OUT / "rtmp_ingest"
    rtmp_dir.mkdir(parents=True, exist_ok=True)

    srv = subprocess.Popen(
        [XUM, "serve", "--rtmp", f"127.0.0.1:{port}", "--out-dir", str(rtmp_dir), "--hls", "--max-sessions", "2"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    time.sleep(0.35)

    try:
        # Session 1: Pure-Xu `xum push` -> Pure-Xu `xum serve --rtmp`
        p1, push_ms = run_cmd([
            XUM, "push", str(clip_rtmp), f"rtmp://127.0.0.1:{port}/live/xum_stream", "--json"
        ])
        r1 = json.loads(p1.stdout)
        assert r1["video_frames"] >= 115 and r1["audio_frames"] >= 180

        # Wait briefly for server to finalize session 1 before session 2
        time.sleep(0.25)

        # Session 2: Real FFmpeg `-f flv rtmp://` pushing straight INTO Pure-Xu `xum serve --rtmp`!
        _, ff_push_ms = run_cmd([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(clip_rtmp), "-c", "copy", "-f", "flv",
            f"rtmp://127.0.0.1:{port}/live/ff_stream"
        ])

        out_s, err_s = srv.communicate(timeout=15)
        if srv.returncode != 0:
            raise RuntimeError(f"RTMP server exited with rc={srv.returncode}\nSTDOUT:\n{out_s}\nSTDERR:\n{err_s}")
    finally:
        if srv.poll() is None:
            srv.kill()

    # Verify BOTH recorded MP4s and BOTH live CMAF/HLS outputs with FFmpeg!
    for key in ("xum_stream", "ff_stream"):
        rec = rtmp_dir / f"{key}.mp4"
        hls_m3u8 = rtmp_dir / f"{key}_hls" / "live.m3u8"
        assert rec.exists(), f"Missing RTMP recorded MP4: {rec}"
        assert hls_m3u8.exists(), f"Missing RTMP live CMAF HLS playlist: {hls_m3u8}"
        ffmpeg_verify_decode(rec)
        ffmpeg_verify_decode(hls_m3u8)
        fp = ffprobe_json(rec)
        kinds = sorted(s["codec_type"] for s in fp["streams"])
        assert kinds == ["audio", "video"], f"Expected audio+video in {rec}, got {kinds}"

    print(f"  Session 1 (xum push -> xum RTMP server)   : {push_ms:.1f} ms ({r1['video_frames']}v/{r1['audio_frames']}a @ {r1['mbps']} Mbps -> MP4 + CMAF HLS 0 errs)")
    print(f"  Session 2 (ffmpeg -f flv -> xum RTMP srv) : {ff_push_ms:.1f} ms (100% FFmpeg RTMP interop -> MP4 + CMAF HLS 0 errs)")


def suite_6_mcp_17_and_compat(talk_mp4, bgm_wav, clip_hevc):
    print("\n[6/6] 17-Tool MCP Server (`xum_mix`, `xum_trim`, `xum_gif`, `xum_push`) & `--ffmpeg` Compat")
    mcp_mix_out = OUT / "mcp_mix.mp4"
    mcp_trim_out = OUT / "mcp_trim.mp4"
    mcp_gif_out = OUT / "mcp_out.gif"

    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "xum_mix", "arguments": {"input": str(talk_mp4), "bgm": str(bgm_wav), "output": str(mcp_mix_out), "loudnorm": -14.0, "acodec": "aac"}
        }},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
            "name": "xum_trim", "arguments": {"input": str(talk_mp4), "output": str(mcp_trim_out), "remove_silence": True}
        }},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
            "name": "xum_gif", "arguments": {"input": str(clip_hevc), "output": str(mcp_gif_out), "width": 320, "fps": 10, "duration": 2.0}
        }},
    ]
    payload = "\n".join(json.dumps(r) for r in reqs) + "\n"
    p, mcp_ms = run_cmd([XUM, "serve", "--mcp"], input_text=payload)
    resps = [json.loads(ln) for ln in p.stdout.strip().splitlines() if ln.strip()]
    assert len(resps) == 5, f"Expected 5 MCP responses, got {len(resps)}"
    tools = [t["name"] for t in resps[1]["result"]["tools"]]
    assert len(tools) == 17, f"Expected 17 MCP tools, got {len(tools)}: {tools}"
    for req_t in ("xum_mix", "xum_trim", "xum_gif", "xum_push"):
        assert req_t in tools, f"Missing MCP tool {req_t}"
    for r in resps[2:]:
        assert "error" not in r, f"MCP tool call failed: {r}"
    assert mcp_mix_out.exists() and mcp_trim_out.exists() and mcp_gif_out.exists()

    # Check --ffmpeg compat translation for -c:a aac + pad=1080:1920
    pc, _ = run_cmd([
        XUM, "--ffmpeg", "-i", str(clip_hevc), "-vf", "pad=1080:1920",
        "-c:v", "hevc", "-c:a", "aac", "-b:a", "128k", str(OUT / "compat.mp4"), "--explain", "--json"
    ])
    crep = json.loads(pc.stdout)
    assert "--acodec aac" in crep["xum_command"] and "--pad 1080x1920" in crep["xum_command"], f"Unexpected compat cmd: {crep}"
    print(f"  MCP Server: {len(tools)} tools exposed, xum_mix + xum_trim + xum_gif executed in {mcp_ms:.1f} ms")
    print(f"  --ffmpeg compat: '{crep['xum_command']}'")


def main():
    print("Generating M6 test fixtures via Apple Silicon VideoToolbox...")
    talk_mp4, bgm_wav, clip_hevc, clip_rtmp = ensure_fixtures()
    suite_1_aac_and_ducking_mix(talk_mp4, bgm_wav)
    suite_2_silence_jumpcut_trim(talk_mp4)
    suite_3_gpu_vertical_reframe(clip_hevc)
    suite_4_pure_xu_gif(clip_hevc)
    suite_5_pure_xu_rtmp(clip_rtmp)
    suite_6_mcp_17_and_compat(talk_mp4, bgm_wav, clip_hevc)
    print("\nALL 6 MILESTONE 6 VERIFICATION & BENCHMARK SUITES PASSED!")


if __name__ == "__main__":
    main()
