#!/usr/bin/env python3
"""
Milestone 17 (`v1.8.0`) Verification & Apple M4 Benchmark Suite:
  [1/6] Pure-Xu Musical Key, Camelot Wheel & Chroma Analyzer (`xum key`)
  [2/6] Single-Pass Hardware Broadcast Anomaly Detector (`xum anomalies`: black + freeze + PSE flash) vs FFmpeg
  [3/6] Hardware Audio-Reactive Video Visualizer (`xum visualizer`: bars + ring styles, HEVC + AAC)
  [4/6] Zero-Copy Multi-Track Media Muxer (`xum mux`: video + external audio + tx3g sub + delay + shortest) vs FFmpeg
  [5/6] System Readiness (`xum doctor` v1.8.0 / 60 MCP tools)
  [6/6] 60-Tool MCP Server + `--ffmpeg` Compat (`blackdetect`/`freezedetect`, multi-input `-c copy` -> `xum mux`)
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
        raise RuntimeError(
            f"Command failed ({p.returncode}): {' '.join(cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
        )
    return p, dt_ms


def verify_decode_zero_errors(path):
    p, _ = run_cmd([FFMPEG, "-v", "error", "-i", path, "-f", "null", "-"], check=False)
    assert p.returncode == 0 and p.stderr.strip() == "", f"FFmpeg decode errors on {path}: {p.stderr}"


def write_chord_progression_wav(path, chords, sr=48000, chord_sec=0.8):
    buf = bytearray()
    n_per = int(sr * chord_sec)
    twopi = 2.0 * math.pi
    for freqs in chords:
        for i in range(n_per):
            t = i / sr
            env = min(1.0, i / 800.0) * min(1.0, (n_per - i) / 800.0)
            s = 0.0
            for idx, f in enumerate(freqs):
                w = 0.30 if idx == 0 else 0.22
                s += w * math.sin(twopi * f * t) + 0.06 * math.sin(twopi * 2.0 * f * t)
            v = max(-0.98, min(0.98, s * env))
            iv = int(v * 32767.0)
            buf.extend(struct.pack("<hh", iv, iv))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def main():
    tmp = tempfile.mkdtemp(prefix="xum_m17_")
    print(f"=== xum v1.8.0 (Milestone 17) Verification & Benchmark Suite ({tmp}) ===")
    try:
        # ---------------------------------------------------------------------
        # [1/6] Pure-Xu Musical Key, Camelot Wheel & Chroma Analyzer (`xum key`)
        # ---------------------------------------------------------------------
        amin_wav = os.path.join(tmp, "prog_amin.wav")
        # A minor progression: Am -> Dm -> E -> Am
        write_chord_progression_wav(
            amin_wav,
            [
                [220.00, 261.63, 329.63, 440.00],  # Am
                [146.83, 220.00, 293.66, 349.23],  # Dm
                [164.81, 246.94, 329.63, 415.30],  # E
                [220.00, 261.63, 329.63, 440.00],  # Am
            ],
        )
        cmaj_wav = os.path.join(tmp, "prog_cmaj.wav")
        # C major progression: C -> F -> G -> C
        write_chord_progression_wav(
            cmaj_wav,
            [
                [130.81, 261.63, 329.63, 392.00],  # C
                [174.61, 261.63, 349.23, 440.00],  # F
                [196.00, 246.94, 293.66, 392.00],  # G
                [130.81, 261.63, 329.63, 392.00],  # C
            ],
        )
        p_ka, dt_ka = run_cmd([XUM, "key", amin_wav, "--json"])
        ka = json.loads(p_ka.stdout)
        assert ka["key"] == "A minor" and ka["camelot"] == "8A" and ka["open_key"] == "1m"

        p_kc, dt_kc = run_cmd([XUM, "key", cmaj_wav, "--json"])
        kc = json.loads(p_kc.stdout)
        assert kc["key"] == "C major" and kc["camelot"] == "8B" and kc["open_key"] == "1d"
        print(
            f"[1/6] PASS Pure-Xu Musical Key & Camelot: Am='{ka['key']}' ({ka['camelot']}, r={ka['correlation']:.3f}, {dt_ka:.1f}ms) | "
            f"Cmaj='{kc['key']}' ({kc['camelot']}, r={kc['correlation']:.3f}, {dt_kc:.1f}ms)"
        )

        # ---------------------------------------------------------------------
        # [2/6] Single-Pass Hardware Broadcast Anomaly Detector (`xum anomalies`) vs FFmpeg
        # ---------------------------------------------------------------------
        # Construct a 5.0s 720p30 test clip with:
        #   0.0..1.0s: moving testsrc2
        #   1.0..1.6s: pure black (0.6s)
        #   1.6..2.6s: static frozen color frame (1.0s)
        #   2.6..3.6s: 5 Hz white/black strobe flash hazard (1.0s)
        #   3.6..5.0s: moving testsrc2
        anom_mp4 = os.path.join(tmp, "anomalies_720p30.mp4")
        fc = (
            "testsrc2=s=1280x720:r=30:d=1.0[s0];"
            "color=c=black:s=1280x720:r=30:d=0.6[s1];"
            "color=c=0x4488cc:s=1280x720:r=30:d=1.0[s2];"
            "color=c=white:s=1280x720:r=30:d=1.0,geq=lum='if(mod(floor(N/3),2),240,16)':cb=128:cr=128[s3];"
            "testsrc2=s=1280x720:r=30:d=1.4[s4];"
            "[s0][s1][s2][s3][s4]concat=n=5:v=1:a=0[v]"
        )
        run_cmd([
            FFMPEG, "-y", "-v", "error", "-filter_complex", fc, "-map", "[v]",
            "-c:v", "hevc_videotoolbox", "-b:v", "4M", "-movflags", "+faststart", anom_mp4
        ])

        p_an, dt_an = run_cmd([XUM, "anomalies", anom_mp4, "--json"])
        an = json.loads(p_an.stdout)
        assert an["black_count"] >= 1, f"Expected black span: {an}"
        assert an["freeze_count"] >= 1, f"Expected freeze span: {an}"
        assert an["flash_count"] >= 1, f"Expected flash span: {an}"
        assert an["verdict"] == "FAIL", f"Expected FAIL verdict on flash hazard: {an}"

        _, dt_ffan = run_cmd([
            FFMPEG, "-v", "info", "-i", anom_mp4,
            "-vf", "blackdetect=d=0.2:pix_th=0.1,freezedetect=n=0.005:d=0.5",
            "-f", "null", "-"
        ])
        print(
            f"[2/6] PASS Hardware Broadcast Anomalies (720p30 150f): "
            f"xum={dt_an:.1f}ms ({an['proc_fps']:.0f} fps, black={an['black_count']} freeze={an['freeze_count']} "
            f"flash={an['flash_count']} verdict={an['verdict']}) vs FFmpeg black+freeze={dt_ffan:.1f}ms ({dt_ffan/dt_an:.2f}x faster)"
        )

        # ---------------------------------------------------------------------
        # [3/6] Hardware Audio-Reactive Video Visualizer (`xum visualizer`)
        # ---------------------------------------------------------------------
        vis_bars = os.path.join(tmp, "vis_bars.mp4")
        p_vb, dt_vb = run_cmd([
            XUM, "visualizer", amin_wav, "-o", vis_bars,
            "--style", "bars", "--theme", "cyber",
            "--title", "XUM SYNTH", "--artist", "APPLE M4",
            "--resize", "1280x720", "--fps", "30", "--vcodec", "hevc", "--bitrate", "4M", "--json"
        ])
        vb = json.loads(p_vb.stdout)
        assert vb["frames_encoded"] >= 90 and vb["output_bytes"] > 50000
        verify_decode_zero_errors(vis_bars)

        vis_ring = os.path.join(tmp, "vis_ring.mp4")
        p_vr, dt_vr = run_cmd([
            XUM, "visualizer", cmaj_wav, "-o", vis_ring,
            "--style", "ring", "--theme", "sunset",
            "--resize", "1280x720", "--fps", "30", "--max-sec", "2.0", "--vcodec", "hevc", "--json"
        ])
        vr = json.loads(p_vr.stdout)
        assert vr["frames_encoded"] == 60 and vr["output_bytes"] > 30000
        verify_decode_zero_errors(vis_ring)
        print(
            f"[3/6] PASS Hardware Audio Visualizer (720p30 HEVC+AAC): "
            f"bars (96f)={dt_vb:.1f}ms ({vb['encode_fps']:.1f} fps) | ring (60f)={dt_vr:.1f}ms ({vr['encode_fps']:.1f} fps) | 0 decode errs"
        )

        # ---------------------------------------------------------------------
        # [4/6] Zero-Copy Multi-Track Media Muxer (`xum mux`) vs FFmpeg
        # ---------------------------------------------------------------------
        srt_path = os.path.join(tmp, "captions.srt")
        with open(srt_path, "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,200 --> 00:00:01,500\nWelcome to xum v1.8!\n\n2\n00:00:01,800 --> 00:00:03,000\nZero-Copy Multi-Track Mux\n")

        mux_xum = os.path.join(tmp, "muxed_xum.mp4")
        p_mx, dt_mx = run_cmd([
            XUM, "mux", anom_mp4, "--audio", vis_bars, "--sub", srt_path,
            "--audio-delay", "100", "--shortest", "-o", mux_xum, "--json"
        ])
        mx = json.loads(p_mx.stdout)
        assert mx["track_count"] == 3 and mx["video_zero_copy"] is True and mx["audio_zero_copy"] is True
        assert mx["has_subtitles"] is True and mx["sub_cues"] == 2 and mx["shortest_applied"] is True
        verify_decode_zero_errors(mux_xum)

        # Verify ffprobe sees all 3 streams (video + aac audio + mov_text/tx3g subtitle)
        p_fp, _ = run_cmd([FFPROBE, "-v", "error", "-show_streams", "-of", "json", mux_xum])
        streams = json.loads(p_fp.stdout)["streams"]
        ct_set = {s["codec_type"] for s in streams}
        assert ct_set == {"video", "audio", "subtitle"}, f"Unexpected stream types: {ct_set}"

        mux_ff = os.path.join(tmp, "muxed_ff.mp4")
        _, dt_ffmx = run_cmd([
            FFMPEG, "-y", "-v", "error", "-i", anom_mp4, "-i", vis_bars, "-i", srt_path,
            "-map", "0:v:0", "-map", "1:a:0", "-map", "2:0",
            "-c:v", "copy", "-c:a", "copy", "-c:s", "mov_text", "-shortest",
            "-movflags", "+faststart", mux_ff
        ])
        print(
            f"[4/6] PASS Zero-Copy Multi-Track Mux (V+A+tx3g + shortest + 100ms delay): "
            f"xum={dt_mx:.1f}ms vs FFmpeg={dt_ffmx:.1f}ms ({dt_ffmx/dt_mx:.2f}x faster) | 3 tracks ffprobe verified, 0 errs"
        )

        # ---------------------------------------------------------------------
        # [5/6] System Readiness (`xum doctor` v1.8.0 / 60 MCP tools)
        # ---------------------------------------------------------------------
        p_doc, _ = run_cmd([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert doc["ready"] is True and doc["mcp_tools"] >= 60
        print(f"[5/6] PASS xum doctor: version={doc['version']} ready={doc['ready']} gpu='{doc['gpu_device']}' mcp_tools={doc['mcp_tools']}")

        # ---------------------------------------------------------------------
        # [6/6] 60-Tool MCP Server + `--ffmpeg` Compat (`blackdetect`, multi-input `-c copy`)
        # ---------------------------------------------------------------------
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_key",
                "arguments": {"input": amin_wav},
            }}),
        ]) + "\n"
        p_mcp, _ = run_cmd([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        lines = [ln for ln in p_mcp.stdout.splitlines() if ln.strip()]
        assert len(lines) == 3
        tools = json.loads(lines[1])["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert len(tools) >= 60, f"Expected >=60 MCP tools, got {len(tools)}"
        for req_t in ("xum_key", "xum_anomalies", "xum_visualizer", "xum_mux"):
            assert req_t in tool_names, f"Missing MCP tool {req_t}"
        mcp_k = json.loads(json.loads(lines[2])["result"]["content"][0]["text"])
        assert mcp_k["key"] == "A minor" and mcp_k["camelot"] == "8A"

        p_c1, _ = run_cmd([
            XUM, "--ffmpeg", "--explain", "--json",
            "-i", anom_mp4, "-vf", "blackdetect,freezedetect", "null"
        ])
        c1 = json.loads(p_c1.stdout)
        assert c1["mode"] == "anomalies" and "xum anomalies" in c1["xum_command"]

        p_c2, _ = run_cmd([
            XUM, "--ffmpeg", "--explain", "--json",
            "-i", anom_mp4, "-i", vis_bars, "-c", "copy", "out.mp4"
        ])
        c2 = json.loads(p_c2.stdout)
        assert c2["mode"] == "mux" and "xum mux" in c2["xum_command"]

        print(f"[6/6] PASS 60-Tool MCP + --ffmpeg Compat: {len(tools)} tools verified | blackdetect/mux -> xum")
        print("=== ALL 6/6 MILESTONE 17 (v1.8.0) CHECKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
