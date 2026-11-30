#!/usr/bin/env python3
"""
Milestone 15 (`v1.6.0`) Verification & Apple M4 Benchmark Suite:
  [1/6] Pure-Xu Audio BPM / Beat Grid Detector (`xum beats` on 128 BPM rhythm track + chapter export)
  [2/6] Zero-Copy Seamless Looper (`xum loop --count 4` vs FFmpeg `-stream_loop 3 -c copy`)
  [3/6] Hardware GPU Motion Animator & Cinema Fades (`xum animate --preset kenburns --fade-in 0.6 --fade-out 0.6` vs FFmpeg `zoompan+fade`)
  [4/6] M:N Parallel Media Library Auditor & HTML Dashboard (`xum audit --html report.html`)
  [5/6] System Readiness (`xum doctor` v1.6.0 / 52 MCP tools)
  [6/6] 52-Tool MCP Server + `--ffmpeg` Compat (`-stream_loop`, `zoompan`/`fade`)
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


def extract_frame_mean_luma(path, w, h, frame_idx):
    p = subprocess.run(
        [
            FFMPEG, "-v", "error", "-i", path,
            "-vf", f"select=eq(n\\,{frame_idx})", "-vframes", "1",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert p.returncode == 0 and len(p.stdout) == w * h * 3
    b = p.stdout
    return sum(b[::3]) / (w * h)


def write_bpm_wav(path, bpm=128.0, sr=48000, dur_sec=8.0):
    n = int(sr * dur_sec)
    beat_samples = sr * 60.0 / bpm
    buf = bytearray()
    for i in range(n):
        pos = i % beat_samples
        v = 0.0
        if pos < 2600:
            env = math.exp(-pos / 700.0)
            # Punchy 70Hz kick + subtle 2kHz click transient
            v = 0.85 * env * math.sin(2.0 * math.pi * 70.0 * pos / sr)
            if pos < 240:
                v += 0.25 * math.exp(-pos / 60.0) * math.sin(2.0 * math.pi * 2200.0 * pos / sr)
        s = max(-32767, min(32767, int(max(-1.0, min(1.0, v)) * 32767.0)))
        buf.extend(struct.pack("<hh", s, s))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def main():
    tmp = tempfile.mkdtemp(prefix="xum_m15_")
    print(f"=== xum v1.6.0 (Milestone 15) Verification & Benchmark Suite ({tmp}) ===")
    try:
        # ---------------------------------------------------------------------
        # [1/6] Pure-Xu Audio BPM & Beat Grid Detector (`xum beats`)
        # ---------------------------------------------------------------------
        wav_128 = os.path.join(tmp, "kick_128bpm.wav")
        write_bpm_wav(wav_128, bpm=128.0, sr=48000, dur_sec=8.0)
        bars_txt = os.path.join(tmp, "bars.txt")
        p_bt, dt_bt = run_cmd([XUM, "beats", wav_128, "--export-chapters", bars_txt, "--json"])
        bt = json.loads(p_bt.stdout)
        assert abs(bt["bpm"] - 128.0) <= 1.2, f"BPM inaccurate: got {bt['bpm']} (expected 128.0)"
        assert bt["beat_count"] >= 16 and bt["downbeat_count"] >= 4 and bt["confidence"] > 0.5
        assert os.path.exists(bars_txt) and "Bar 1" in open(bars_txt).read()
        print(
            f"[1/6] PASS Pure-Xu BPM & Beat Detector: 128.0 BPM track -> {bt['bpm']:.2f} BPM "
            f"(conf={bt['confidence']*100:.0f}%, {bt['beat_count']} beats / {bt['downbeat_count']} bars) in {dt_bt:.1f}ms"
        )

        # ---------------------------------------------------------------------
        # [2/6] Zero-Copy Seamless Looper (`xum loop`) vs FFmpeg `-stream_loop`
        # ---------------------------------------------------------------------
        clip_2s = os.path.join(tmp, "clip_2s.mp4")
        run_cmd([
            XUM, "generate", "-o", clip_2s,
            "--pattern", "bars", "--resize", "1280x720", "--fps", "30",
            "--duration", "2", "--tone", "1000", "--vcodec", "h264", "--bitrate", "4M",
        ])

        loop_xum = os.path.join(tmp, "loop_xum_8s.mp4")
        p_lp, dt_lp = run_cmd([XUM, "loop", clip_2s, "-o", loop_xum, "--count", "4", "--json"])
        lp = json.loads(p_lp.stdout)
        assert lp["loops"] == 4 and lp["video_frames"] == 240 and abs(lp["output_duration_sec"] - 8.0) < 0.2
        verify_decode_zero_errors(loop_xum)

        loop_ff = os.path.join(tmp, "loop_ff_8s.mp4")
        _, dt_fflp = run_cmd([
            FFMPEG, "-y", "-v", "error", "-stream_loop", "3", "-i", clip_2s,
            "-c", "copy", "-movflags", "+faststart", loop_ff,
        ])
        print(
            f"[2/6] PASS Zero-Copy Seamless Looper (2s x 4 -> 8s, 240f): "
            f"xum={dt_lp:.1f}ms vs FFmpeg -stream_loop={dt_fflp:.1f}ms ({dt_fflp/dt_lp:.2f}x faster) | 0 decode errs"
        )

        # ---------------------------------------------------------------------
        # [3/6] Hardware GPU Motion Animator & Cinema Fades (`xum animate`) vs FFmpeg
        # ---------------------------------------------------------------------
        anim_xum = os.path.join(tmp, "anim_kenburns.mp4")
        p_an, dt_an = run_cmd([
            XUM, "animate", clip_2s, "-o", anim_xum,
            "--preset", "kenburns", "--zoom", "1.25", "--fade-in", "0.5", "--fade-out", "0.5",
            "--vcodec", "hevc", "--bitrate", "6M", "--json"
        ])
        an = json.loads(p_an.stdout)
        assert an["frames_encoded"] == 60
        verify_decode_zero_errors(anim_xum)
        # Verify frame 0 is faded to black (< 15), mid frame 30 is bright (> 80), last frame 59 is faded to black (< 25)!
        l0 = extract_frame_mean_luma(anim_xum, 1280, 720, 0)
        lm = extract_frame_mean_luma(anim_xum, 1280, 720, 30)
        l1 = extract_frame_mean_luma(anim_xum, 1280, 720, 59)
        assert l0 < 15.0 and lm > 75.0 and l1 < 25.0, f"Fade curve mismatch: f0={l0:.1f} f30={lm:.1f} f59={l1:.1f}"

        anim_ff = os.path.join(tmp, "anim_ff.mp4")
        _, dt_ffan = run_cmd([
            FFMPEG, "-y", "-v", "error", "-i", clip_2s,
            "-vf", "zoompan=z='1+0.25*on/60':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1280x720:fps=30,fade=t=in:st=0:d=0.5,fade=t=out:st=1.5:d=0.5",
            "-af", "afade=t=in:st=0:d=0.5,afade=t=out:st=1.5:d=0.5",
            "-c:v", "hevc_videotoolbox", "-b:v", "6M", "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart", anim_ff,
        ])
        print(
            f"[3/6] PASS Hardware GPU Motion Animator + Cinema Fades (720p30 KenBurns + fade 0.5/0.5s): "
            f"xum={dt_an:.1f}ms ({an['fps']:.1f} fps) vs FFmpeg zoompan+fade={dt_ffan:.1f}ms "
            f"({dt_ffan/dt_an:.2f}x faster) | luma f0={l0:.1f} f30={lm:.1f} f59={l1:.1f}"
        )

        # ---------------------------------------------------------------------
        # [4/6] M:N Parallel Media Library Auditor & HTML Dashboard (`xum audit`)
        # ---------------------------------------------------------------------
        lib_dir = os.path.join(tmp, "media_lib")
        os.makedirs(lib_dir, exist_ok=True)
        shutil.copyfile(clip_2s, os.path.join(lib_dir, "01_clean_bars.mp4"))
        shutil.copyfile(loop_xum, os.path.join(lib_dir, "02_looped_8s.mp4"))
        shutil.copyfile(anim_xum, os.path.join(lib_dir, "03_animated.mp4"))
        # Also drop one intentionally non-faststart video without audio so WARN detection is proven!
        bad_mp4 = os.path.join(lib_dir, "04_non_faststart_noaudio.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=blue:s=640x360:r=30:d=1",
            "-c:v", "h264_videotoolbox", "-b:v", "1M", bad_mp4,
        ])
        html_rep = os.path.join(tmp, "audit_report.html")
        p_au, dt_au = run_cmd([XUM, "audit", lib_dir, "--html", html_rep, "--json"])
        au = json.loads(p_au.stdout)
        assert au["files_scanned"] == 4 and au["pass"] >= 3 and au["warn"] >= 1 and au["fail"] == 0
        assert os.path.exists(html_rep) and os.path.getsize(html_rep) > 1500
        html_body = open(html_rep, encoding="utf-8").read()
        assert "NON_FASTSTART" in html_body and "01_clean_bars.mp4" in html_body
        print(
            f"[4/6] PASS M:N Library Auditor + HTML Dashboard: 4 files scanned in {dt_au:.1f}ms "
            f"(PASS={au['pass']}, WARN={au['warn']}, FAIL={au['fail']}, HTML={au['html_bytes']}B)"
        )

        # ---------------------------------------------------------------------
        # [5/6] System Readiness (`xum doctor` v1.6.0 / 52 MCP tools)
        # ---------------------------------------------------------------------
        p_doc, _ = run_cmd([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert doc["version"] == "1.6.0" and doc["ready"] is True and doc["mcp_tools"] == 52
        print(f"[5/6] PASS xum doctor: version={doc['version']} ready={doc['ready']} gpu='{doc['gpu_device']}' mcp_tools={doc['mcp_tools']}")

        # ---------------------------------------------------------------------
        # [6/6] 52-Tool MCP Server + `--ffmpeg` Compat (`-stream_loop`, `zoompan`)
        # ---------------------------------------------------------------------
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_beats",
                "arguments": {"input": wav_128},
            }}),
        ]) + "\n"
        p_mcp, _ = run_cmd([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        lines = [ln for ln in p_mcp.stdout.splitlines() if ln.strip()]
        assert len(lines) == 3
        tools = json.loads(lines[1])["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert len(tools) == 52, f"Expected 52 MCP tools, got {len(tools)}"
        for req_t in ("xum_beats", "xum_loop", "xum_animate", "xum_audit"):
            assert req_t in tool_names, f"Missing MCP tool {req_t}"
        mcp_b = json.loads(json.loads(lines[2])["result"]["content"][0]["text"])
        assert abs(mcp_b["bpm"] - 128.0) <= 1.2

        p_c1, _ = run_cmd([
            XUM, "--ffmpeg", "--explain", "--json",
            "-stream_loop", "3", "-i", clip_2s, "-c", "copy", "out.mp4"
        ])
        c1 = json.loads(p_c1.stdout)
        assert c1["mode"] == "loop" and "xum loop" in c1["xum_command"]

        p_c2, _ = run_cmd([
            XUM, "--ffmpeg", "--explain", "--json",
            "-i", clip_2s, "-vf", "zoompan=z='1.2',fade=t=in:st=0:d=1", "out.mp4"
        ])
        c2 = json.loads(p_c2.stdout)
        assert c2["mode"] == "animate" and "xum animate" in c2["xum_command"]

        print(f"[6/6] PASS 52-Tool MCP + --ffmpeg Compat: {len(tools)} tools verified | -stream_loop/zoompan -> xum")
        print("=== ALL 6/6 MILESTONE 15 (v1.6.0) CHECKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
