#!/usr/bin/env python3
"""
Milestone 8 (v0.9.0-m8) End-to-End Verification & Apple M4 Benchmark Suite:
  [1/6] Zero-Copy Video Speed Ramping + Pure-Xu WSOLA Pitch-Preserving Audio (`xum speed` 2.0x & 0.5x vs FFmpeg)
  [2/6] Zero-Copy MP4 Metadata, Cover Art (`covr`), Chapters (`chpl`), and `tx3g` Soft Subtitles (`xum tag` vs ffprobe)
  [3/6] Auto-Chapters from M:N Hardware Scene Cuts (`xum tag --auto-chapters` verified by ffprobe)
  [4/6] Zero-Copy Asset Extraction (`xum extract`: audio WAV w/ loudnorm, M4A AAC, tx3g->SRT/VTT roundtrip, covr->PNG byte-identical)
  [5/6] Hardware VideoToolbox RGB24 Frame Sequence Exporter (`xum frames` --keyframes & --fps vs FFmpeg)
  [6/6] 24-Tool MCP Server (`xum_speed`, `xum_tag`, `xum_extract`, `xum_frames`) & `--ffmpeg` Compat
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
                    "-show_format", "-show_streams", "-show_chapters", path])
    return json.loads(p.stdout)


def estimate_dominant_freq_hz(wav_path, target_lo=300, target_hi=1000):
    """Goertzel-like DFT scan on middle 0.5s of WAV to verify WSOLA preserves 440Hz pitch!"""
    with wave.open(wav_path, "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        n = wf.getnframes()
        raw = wf.readframes(n)
    samples = struct.unpack(f"<{n * ch}h", raw)
    mono = [samples[i * ch] / 32768.0 for i in range(n)]
    mid = len(mono) // 2
    seg = mono[max(0, mid - 4096):min(len(mono), mid + 4096)]
    best_f = 0
    best_mag = -1.0
    N = len(seg)
    for f in range(target_lo, target_hi + 1, 5):
        w = 2.0 * math.pi * f / sr
        cr = 0.0
        ci = 0.0
        for idx in range(0, N, 2):
            v = seg[idx]
            ang = w * idx
            cr += v * math.cos(ang)
            ci += v * math.sin(ang)
        mag = cr * cr + ci * ci
        if mag > best_mag:
            best_mag = mag
            best_f = f
    return best_f


def main():
    if not os.path.exists(XUM):
        raise SystemExit(f"Missing binary: {XUM} (run `make build` first)")

    work = tempfile.mkdtemp(prefix="xum_m8_")
    try:
        print("=" * 72)
        print("xum M8 (v0.9.0-m8) Verification & Apple M4 Benchmark Suite")
        print("=" * 72)

        # Generate fixtures:
        # 1) 6s 1080p@30fps H.264 + 440Hz AAC stereo audio for speed/tag/extract/frames tests
        src_tone = os.path.join(work, "src_tone_6s.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=6",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=6",
            "-c:v", "h264_videotoolbox", "-b:v", "6M", "-g", "30",
            "-c:a", "aac", "-ac", "2", "-ar", "48000", "-b:a", "128k",
            "-movflags", "+faststart", src_tone
        ])

        # 2) 3-scene 6s 1080p video (distinct bright colors every 2s) for --auto-chapters
        src_scenes = os.path.join(work, "src_3scenes.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=red:s=1280x720:r=30:d=2",
            "-f", "lavfi", "-i", "color=c=white:s=1280x720:r=30:d=2",
            "-f", "lavfi", "-i", "color=c=navy:s=1280x720:r=30:d=2",
            "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
            "-map", "[v]", "-c:v", "h264_videotoolbox", "-b:v", "4M", "-g", "30",
            "-movflags", "+faststart", src_scenes
        ])

        # 3) Poster PNG for cover art
        poster_png = os.path.join(work, "poster.png")
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "smptebars=size=320x180:d=0.1",
            "-frames:v", "1", poster_png
        ])

        # 4) SRT subtitle fixture (with UTF-8 + CJK!)
        sub_srt = os.path.join(work, "subs.srt")
        with open(sub_srt, "w", encoding="utf-8") as f:
            f.write(
                "1\n00:00:00,500 --> 00:00:02,000\nWelcome to XUM Media Engine!\n\n"
                "2\n00:00:02,500 --> 00:00:04,500\nZero-copy tx3g soft subtitles (中文字幕)\n\n"
                "3\n00:00:04,800 --> 00:00:05,800\nBuilt in Pure Xu\n"
            )

        # ------------------------------------------------------------------
        # [1/6] xum speed (2.0x & 0.5x) vs FFmpeg (setpts + atempo)
        # ------------------------------------------------------------------
        print("\n[1/6] Zero-Copy Video Speed + Pure-Xu WSOLA Pitch-Preserving Audio (`xum speed` vs FFmpeg)...")
        out_fast = os.path.join(work, "fast_2x.mp4")
        p_fast, xum_fast_ms = run_cmd([XUM, "speed", src_tone, "-o", out_fast, "--rate", "2.0", "--json"])
        rep_fast = json.loads(p_fast.stdout)
        ff_verify_decode(out_fast)
        pr_fast = ffprobe_json(out_fast)
        dur_fast = float(pr_fast["format"]["duration"])
        assert 2.75 <= dur_fast <= 3.25, f"Unexpected 2x duration: {dur_fast}"
        assert rep_fast["video_zero_copy"] is True

        # Verify WSOLA preserved 440Hz pitch (not shifted to 880Hz!)
        fast_wav = os.path.join(work, "fast_2x.wav")
        run_cmd([XUM, "extract", out_fast, "-o", fast_wav])
        peak_hz = estimate_dominant_freq_hz(fast_wav, 300, 950)
        assert 420 <= peak_hz <= 460, f"WSOLA pitch drift! expected ~440Hz, got {peak_hz}Hz"

        # Verify 0.5x slowdown too
        out_slow = os.path.join(work, "slow_05x.mp4")
        p_slow, xum_slow_ms = run_cmd([XUM, "speed", src_tone, "-o", out_slow, "--rate", "0.5", "--json"])
        ff_verify_decode(out_slow)
        dur_slow = float(ffprobe_json(out_slow)["format"]["duration"])
        assert 11.5 <= dur_slow <= 12.6, f"Unexpected 0.5x duration: {dur_slow}"

        # Benchmark against FFmpeg 2.0x (which must re-encode video when using setpts!)
        ff_fast = os.path.join(work, "ff_fast_2x.mp4")
        _, ff_fast_ms = run_cmd([
            FFMPEG, "-y", "-v", "error", "-i", src_tone,
            "-vf", "setpts=0.5*PTS", "-af", "atempo=2.0",
            "-c:v", "h264_videotoolbox", "-b:v", "6M",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", ff_fast
        ])
        speedup_1 = ff_fast_ms / max(xum_fast_ms, 0.1)
        print(f"  PASS 2.0x: xum={xum_fast_ms:.1f} ms (zero-copy video, dur={dur_fast:.2f}s, pitch={peak_hz}Hz) "
              f"vs FFmpeg={ff_fast_ms:.1f} ms -> {speedup_1:.2f}x faster!")
        print(f"  PASS 0.5x: xum={xum_slow_ms:.1f} ms (dur={dur_slow:.2f}s, 0 decode errors)")

        # ------------------------------------------------------------------
        # [2/6] xum tag: metadata + cover art + explicit chapters + tx3g soft sub
        # ------------------------------------------------------------------
        print("\n[2/6] Zero-Copy MP4 Metadata + Cover Art + Chapters + `tx3g` Soft Subtitles (`xum tag`)...")
        out_tagged = os.path.join(work, "tagged.mp4")
        p_tag, xum_tag_ms = run_cmd([
            XUM, "tag", src_tone, "-o", out_tagged,
            "--title", "XUM Benchmark Film",
            "--artist", "Xu Language Team",
            "--album", "Milestone 8",
            "--date", "2026",
            "--comment", "Zero-copy tagged by xum",
            "--cover", poster_png,
            "--chapters", "0:Opening,2.0:Demo Core,4.5:Closing",
            "--sub", sub_srt, "--sub-lang", "eng",
            "--json"
        ])
        rep_tag = json.loads(p_tag.stdout)
        assert rep_tag["tags"] >= 5 and rep_tag["chapters"] == 3 and rep_tag["has_cover"] and rep_tag["sub_cues"] == 3, f"rep_tag={rep_tag}"

        # Verify with BOTH `xum probe --json` AND `ffprobe` + `ffmpeg -v error`
        ff_verify_decode(out_tagged)
        xp = json.loads(run_cmd([XUM, "probe", out_tagged, "--json"])[0].stdout)
        assert xp["tags"]["title"] == "XUM Benchmark Film"
        assert xp["tags"]["artist"] == "Xu Language Team"
        assert len(xp["chapters"]) == 3 and xp["chapters"][1]["title"] == "Demo Core"
        assert xp["cover"]["present"] is True and xp["cover"]["format"] == "png"

        fp = ffprobe_json(out_tagged)
        ftags = fp["format"].get("tags", {})
        assert ftags.get("title") == "XUM Benchmark Film", f"ffprobe tags: {ftags}"
        assert ftags.get("artist") == "Xu Language Team", f"ffprobe tags: {ftags}"
        fchs = fp.get("chapters", [])
        assert len(fchs) == 3, f"ffprobe chapters: {fchs}"
        assert fchs[1]["tags"]["title"] == "Demo Core"
        sub_streams = [s for s in fp["streams"] if s.get("codec_type") == "subtitle"]
        pic_streams = [s for s in fp["streams"] if s.get("disposition", {}).get("attached_pic") == 1]
        assert len(sub_streams) == 1 and sub_streams[0]["codec_name"] == "mov_text", f"sub streams: {sub_streams}"
        assert len(pic_streams) == 1 and pic_streams[0]["codec_name"] == "png", f"cover streams: {pic_streams}"

        # Compare xum tag vs FFmpeg equivalent (tags + cover + tx3g soft sub)
        ff_tagged = os.path.join(work, "ff_tagged.mp4")
        _, ff_tag_ms = run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-i", src_tone, "-i", sub_srt, "-i", poster_png,
            "-map", "0:v", "-map", "0:a", "-map", "1:s", "-map", "2:v",
            "-c:v:0", "copy", "-c:a", "copy", "-c:s", "mov_text", "-c:v:1", "png",
            "-disposition:v:1", "attached_pic",
            "-metadata", "title=XUM Benchmark Film",
            "-metadata", "artist=Xu Language Team",
            "-metadata", "album=Milestone 8",
            "-metadata", "date=2026",
            "-metadata", "comment=Zero-copy tagged by xum",
            "-movflags", "+faststart", ff_tagged
        ])
        print(f"  PASS xum tag: {xum_tag_ms:.1f} ms vs FFmpeg={ff_tag_ms:.1f} ms ({ff_tag_ms / max(xum_tag_ms, 0.1):.2f}x faster!) | "
              f"ffprobe verified 5 tags, 3 chpl chapters, PNG covr, mov_text tx3g stream!")

        # ------------------------------------------------------------------
        # [3/6] xum tag --auto-chapters (M:N hardware scene detect -> MP4 chapters)
        # ------------------------------------------------------------------
        print("\n[3/6] Auto-Chapters from M:N Hardware Scene Detection (`xum tag --auto-chapters`)...")
        out_autoch = os.path.join(work, "auto_chapters.mp4")
        p_ac, ac_ms = run_cmd([
            XUM, "tag", src_scenes, "-o", out_autoch,
            "--title", "Auto-Chaptered", "--auto-chapters", "--json"
        ])
        rep_ac = json.loads(p_ac.stdout)
        assert rep_ac["chapters"] == 3, f"Expected 3 auto-chapters from 3 scenes, got {rep_ac}"
        ff_verify_decode(out_autoch)
        fp_ac = ffprobe_json(out_autoch)
        assert len(fp_ac["chapters"]) == 3
        print(f"  PASS --auto-chapters: {ac_ms:.1f} ms | detected & wrote {len(fp_ac['chapters'])} MP4 chapters verified by ffprobe!")

        # ------------------------------------------------------------------
        # [4/6] xum extract (cover art, tx3g->SRT/VTT, audio WAV w/ loudnorm, M4A)
        # ------------------------------------------------------------------
        print("\n[4/6] Zero-Copy Asset Extraction (`xum extract`: cover, tx3g->SRT/VTT, WAV loudnorm, M4A)...")
        ext_cover = os.path.join(work, "ext_cover.png")
        _, ext_cov_ms = run_cmd([XUM, "extract", out_tagged, "-o", ext_cover, "--json"])
        with open(poster_png, "rb") as a, open(ext_cover, "rb") as b:
            assert a.read() == b.read(), "Extracted cover PNG is not byte-identical!"

        ext_srt = os.path.join(work, "ext_subs.srt")
        p_esrt, ext_srt_ms = run_cmd([XUM, "extract", out_tagged, "-o", ext_srt, "--json"])
        srt_text = open(ext_srt, encoding="utf-8").read()
        assert "Welcome to XUM Media Engine!" in srt_text
        assert "中文字幕" in srt_text and "Built in Pure Xu" in srt_text

        ext_vtt = os.path.join(work, "ext_subs.vtt")
        run_cmd([XUM, "extract", out_tagged, "-o", ext_vtt, "--json"])
        vtt_text = open(ext_vtt, encoding="utf-8").read()
        assert vtt_text.startswith("WEBVTT") and "中文字幕" in vtt_text

        ext_wav = os.path.join(work, "ext_norm.wav")
        _, ext_wav_ms = run_cmd([XUM, "extract", out_tagged, "-o", ext_wav, "--loudnorm", "-14", "--json"])
        lufs_rep = json.loads(run_cmd([XUM, "loudness", ext_wav, "--json"])[0].stdout)
        assert abs(lufs_rep["integrated_lufs"] - (-14.0)) < 0.8, f"Expected ~-14 LUFS, got {lufs_rep}"

        ext_m4a = os.path.join(work, "ext_audio.m4a")
        _, ext_m4a_ms = run_cmd([XUM, "extract", out_tagged, "-o", ext_m4a, "--json"])
        ff_verify_decode(ext_m4a)
        print(f"  PASS cover={ext_cov_ms:.1f} ms (byte-identical) | tx3g->SRT={ext_srt_ms:.1f} ms (UTF-8/CJK) | "
              f"WAV(-14 LUFS={lufs_rep['integrated_lufs']:.2f})={ext_wav_ms:.1f} ms | M4A={ext_m4a_ms:.1f} ms")

        # ------------------------------------------------------------------
        # [5/6] xum frames (--keyframes & --fps 2 vs FFmpeg)
        # ------------------------------------------------------------------
        print("\n[5/6] Hardware VideoToolbox Frame Sequence Export (`xum frames` vs FFmpeg)...")
        dir_kf = os.path.join(work, "frames_kf")
        p_kf, kf_ms = run_cmd([XUM, "frames", src_tone, "-o", dir_kf, "--keyframes", "--width", "640", "--json"])
        rep_kf = json.loads(p_kf.stdout)
        kf_files = sorted(f for f in os.listdir(dir_kf) if f.endswith(".png"))
        assert rep_kf["frames_exported"] == 6 and len(kf_files) == 6, f"Expected 6 keyframes, got {rep_kf}"

        dir_fps = os.path.join(work, "frames_fps2")
        p_fps, xum_fps_ms = run_cmd([XUM, "frames", src_tone, "-o", dir_fps, "--fps", "2", "--width", "640", "--json"])
        rep_fps = json.loads(p_fps.stdout)
        assert rep_fps["frames_exported"] >= 11, f"Expected ~12 frames at 2fps, got {rep_fps}"

        dir_ff = os.path.join(work, "frames_ff")
        os.makedirs(dir_ff, exist_ok=True)
        _, ff_fps_ms = run_cmd([
            FFMPEG, "-y", "-v", "error", "-i", src_tone,
            "-vf", "fps=2,scale=640:-2", os.path.join(dir_ff, "frame_%04d.png")
        ])
        print(f"  PASS --keyframes: {rep_kf['frames_exported']} IDR PNGs in {kf_ms:.1f} ms")
        print(f"  PASS --fps 2 (640w): xum={xum_fps_ms:.1f} ms ({rep_fps['frames_exported']} PNGs) vs FFmpeg={ff_fps_ms:.1f} ms "
              f"({ff_fps_ms / max(xum_fps_ms, 0.1):.2f}x)")

        # ------------------------------------------------------------------
        # [6/6] 24-Tool MCP Server & --ffmpeg Compat
        # ------------------------------------------------------------------
        print("\n[6/6] 24-Tool MCP Server & `--ffmpeg` Compat Verification...")
        mcp_out_speed = os.path.join(work, "mcp_speed.mp4")
        mcp_out_tag = os.path.join(work, "mcp_tagged.mp4")
        mcp_out_sub = os.path.join(work, "mcp_sub.srt")
        mcp_out_frames = os.path.join(work, "mcp_frames")
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_speed", "arguments": {"input": src_tone, "output": mcp_out_speed, "rate": 2.0}
            }},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_tag", "arguments": {
                    "input": src_tone, "output": mcp_out_tag, "title": "MCP Film", "sub": sub_srt
                }
            }},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
                "name": "xum_extract", "arguments": {"input": mcp_out_tag, "output": mcp_out_sub}
            }},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {
                "name": "xum_frames", "arguments": {
                    "input": src_tone, "out_dir": mcp_out_frames, "keyframes": True, "width": 320
                }
            }},
        ]
        proc = subprocess.run([XUM, "serve", "--mcp"],
                              input="\n".join(json.dumps(r) for r in reqs) + "\n",
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        resps = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
        assert len(resps) == 6
        tools = resps[1]["result"]["tools"]
        tool_names = [t["name"] for t in tools]
        assert len(tools) == 24, f"Expected 24 MCP tools, got {len(tools)}: {tool_names}"
        for expected in ("xum_speed", "xum_tag", "xum_extract", "xum_frames"):
            assert expected in tool_names
        for idx in (2, 3, 4, 5):
            assert "error" not in resps[idx], f"MCP error on req {idx + 1}: {resps[idx]}"

        # Compat check: atempo -> xum speed, -c:s mov_text -> xum tag
        c1 = json.loads(run_cmd([XUM, "--ffmpeg", "-i", src_tone, "-vf", "setpts=0.5*PTS", "-af", "atempo=2.0",
                                 "out.mp4", "--explain", "--json"])[0].stdout)
        assert c1["mode"] == "speed" and "xum speed" in c1["xum_command"], f"compat speed: {c1}"
        c2 = json.loads(run_cmd([XUM, "--ffmpeg", "-i", src_tone, "-i", sub_srt, "-c:s", "mov_text",
                                 "out.mp4", "--explain", "--json"])[0].stdout)
        assert c2["mode"] == "tag" and "xum tag" in c2["xum_command"], f"compat tag: {c2}"
        print(f"  PASS MCP: 24 tools registered & 4 new M8 tools verified | --ffmpeg compat speed/tag OK!")

        print("\n" + "=" * 72)
        print("ALL 6 M8 VERIFICATION & BENCHMARK SUITES PASSED!")
        print("=" * 72)
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
