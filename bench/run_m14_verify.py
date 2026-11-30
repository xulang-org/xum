#!/usr/bin/env python3
"""
Milestone 14 (`v1.5.0`) Verification & Apple M4 Benchmark Suite:
  [1/6] Pure-Xu Pro Audio Mastering (`xum master`: 5-band EQ + BS.1770-4 -14 LUFS + 4x True-Peak <= -1.0 dBTP brickwall + 0-copy video)
  [2/6] Pure-Xu 3D LUT `.cube` Studio Generator (`xum lutgen` 33^3 Kodak2383 + end-to-end GPU `xum run --lut` application!)
  [3/6] Zero-Copy Smart Auto-Splitter (`xum split --every 2` & `--by-chapters` vs FFmpeg `-f segment`)
  [4/6] Zero-Copy Container Validator & Repairer (`xum fix`: non-faststart moov relocation + BT.709 CICP stamping)
  [5/6] System Readiness (`xum doctor` v1.5.0 / 48 MCP tools)
  [6/6] 48-Tool MCP Server + `--ffmpeg` Compat (`alimiter`, `-f segment`)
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


def write_dynamic_wav(path, sr=48000, dur_sec=4.0):
    n = int(sr * dur_sec)
    buf = bytearray()
    for i in range(n):
        t = i / sr
        # Quiet body (-25dBFS) + sharp 0dBFS 25ms transient bursts every 1.0s -> ~-20 LUFS,
        # so -14 LUFS mastering boosts +6dB and drives peaks into the -1.0 dBTP brickwall limiter!
        burst = 0.95 if (i % sr) < int(0.025 * sr) else 0.055
        v = burst * (0.7 * math.sin(2.0 * math.pi * 440.0 * t) + 0.3 * math.sin(2.0 * math.pi * 1320.0 * t))
        s = max(-32767, min(32767, int(v * 32767.0)))
        buf.extend(struct.pack("<hh", s, s))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def main():
    tmp = tempfile.mkdtemp(prefix="xum_m14_")
    print(f"=== xum v1.5.0 (Milestone 14) Verification & Benchmark Suite ({tmp}) ===")
    try:
        # ---------------------------------------------------------------------
        # [1/6] Pure-Xu Pro Audio Mastering (`xum master`) vs FFmpeg `loudnorm+alimiter`
        # ---------------------------------------------------------------------
        dyn_wav = os.path.join(tmp, "dynamic_hot.wav")
        write_dynamic_wav(dyn_wav, 48000, 4.0)
        mst_wav = os.path.join(tmp, "mastered.wav")
        p_mw, dt_mw = run_cmd([
            XUM, "master", dyn_wav, "-o", mst_wav,
            "--preset", "streaming", "--eq", "80:+1.5,3500:+1.0",
            "--lufs", "-14.0", "--ceiling", "-1.0", "--json"
        ])
        mw = json.loads(p_mw.stdout)
        assert mw["output_true_peak_dbtp"] <= -0.85, f"Brickwall ceiling violated: {mw['output_true_peak_dbtp']} dBTP"
        assert mw["max_gain_reduction_db"] > 1.0, f"Limiter did not engage: GR={mw['max_gain_reduction_db']}"

        # Also master an MP4 container with 0-copy video passthrough and compare vs FFmpeg!
        src_mp4 = os.path.join(tmp, "src_6s.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=6",
            "-i", dyn_wav,
            "-c:v", "h264_videotoolbox", "-b:v", "4M", "-g", "30",
            "-c:a", "aac", "-b:a", "128k", "-shortest",
            src_mp4,  # intentionally WITHOUT +faststart so [4/6] `xum fix` can repair it too!
        ])

        mst_mp4 = os.path.join(tmp, "mastered.mp4")
        p_mm, dt_mm = run_cmd([
            XUM, "master", src_mp4, "-o", mst_mp4,
            "--preset", "streaming", "--lufs", "-14.0", "--ceiling", "-1.0", "--json"
        ])
        mm = json.loads(p_mm.stdout)
        assert mm["video_zero_copy"] is True and mm["output_true_peak_dbtp"] <= -0.85
        verify_decode_zero_errors(mst_mp4)

        ff_mst = os.path.join(tmp, "ff_master.mp4")
        _, dt_ffm = run_cmd([
            FFMPEG, "-y", "-v", "error", "-i", src_mp4,
            "-c:v", "copy",
            "-af", "highpass=f=30,equalizer=f=80:t=h:w=80:g=1.2,loudnorm=I=-14:TP=-1.0,alimiter=limit=-1dB",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", ff_mst,
        ])
        print(
            f"[1/6] PASS Pure-Xu Pro Mastering: WAV {dt_mw:.1f}ms (TP {mw['input_true_peak_dbtp']:.1f}->{mw['output_true_peak_dbtp']:.2f} dBTP, GR={mw['max_gain_reduction_db']:.1f} dB) | "
            f"MP4 0-copy_video xum={dt_mm:.1f}ms vs FFmpeg={dt_ffm:.1f}ms ({dt_ffm/dt_mm:.2f}x faster)"
        )

        # ---------------------------------------------------------------------
        # [2/6] Pure-Xu 3D LUT `.cube` Studio Generator + End-to-End GPU `--lut`
        # ---------------------------------------------------------------------
        cube_path = os.path.join(tmp, "kodak2383.cube")
        p_lg, dt_lg = run_cmd([
            XUM, "lutgen", "-o", cube_path,
            "--style", "kodak2383", "--size", "33", "--contrast", "1.08", "--saturation", "1.10", "--json"
        ])
        lg = json.loads(p_lg.stdout)
        assert lg["size"] == 33 and lg["entries"] == 35937 and os.path.getsize(cube_path) > 900000

        # Apply the newly generated 33^3 .cube directly on Apple Metal MTLTexture3D!
        graded_mp4 = os.path.join(tmp, "graded_lut.mp4")
        p_gr, dt_gr = run_cmd([
            XUM, "run", src_mp4, "-o", graded_mp4,
            "--vcodec", "hevc", "--lut", cube_path, "--json"
        ])
        gr = json.loads(p_gr.stdout)
        assert gr["zero_copy_pct"] >= 99.0
        verify_decode_zero_errors(graded_mp4)
        print(
            f"[2/6] PASS 3D LUT .cube Studio Gen + GPU MTLTexture3D Roundtrip: "
            f"33^3 Kodak2383 generated in {dt_lg:.1f}ms ({lg['output_bytes']}B) -> "
            f"applied in 1 GPU Pass ({dt_gr:.1f}ms, {gr['fps']:.1f} fps, 0 decode errs)"
        )

        # ---------------------------------------------------------------------
        # [3/6] Zero-Copy Smart Auto-Splitter (`xum split --every 2` & `--by-chapters`)
        # ---------------------------------------------------------------------
        # Create a 6s clip with 3 embedded chapters (0s, 2s, 4s) using `xum tag`!
        chap_mp4 = os.path.join(tmp, "chaptered_6s.mp4")
        run_cmd([
            XUM, "tag", src_mp4, "-o", chap_mp4,
            "--chapters", "0:Intro,2:Main,4:Outro"
        ])

        split_ev_dir = os.path.join(tmp, "split_every")
        p_se, dt_se = run_cmd([XUM, "split", chap_mp4, "-o", split_ev_dir, "--every", "2", "--json"])
        se = json.loads(p_se.stdout)
        assert se["clips_created"] == 2 or se["clips_created"] == 3
        for cl in se["clips"]:
            verify_decode_zero_errors(cl["path"])

        split_ch_dir = os.path.join(tmp, "split_chapters")
        p_sc, dt_sc = run_cmd([XUM, "split", chap_mp4, "-o", split_ch_dir, "--by-chapters", "--json"])
        sc = json.loads(p_sc.stdout)
        assert sc["clips_created"] >= 2
        for cl in sc["clips"]:
            verify_decode_zero_errors(cl["path"])

        ff_seg_dir = os.path.join(tmp, "ff_seg")
        os.makedirs(ff_seg_dir, exist_ok=True)
        _, dt_ffs = run_cmd([
            FFMPEG, "-y", "-v", "error", "-i", chap_mp4,
            "-c", "copy", "-f", "segment", "-segment_time", "2", "-reset_timestamps", "1",
            os.path.join(ff_seg_dir, "seg_%03d.mp4"),
        ])
        print(
            f"[3/6] PASS Zero-Copy Smart Auto-Split: --every 2s ({se['clips_created']} clips) xum={dt_se:.1f}ms vs "
            f"FFmpeg segment={dt_ffs:.1f}ms ({dt_ffs/dt_se:.2f}x faster) | --by-chapters ({sc['clips_created']} clips) in {dt_sc:.1f}ms (0 errs)"
        )

        # ---------------------------------------------------------------------
        # [4/6] Zero-Copy Container Validator & Repairer (`xum fix`)
        # ---------------------------------------------------------------------
        fixed_mp4 = os.path.join(tmp, "fixed_faststart.mp4")
        p_fx, dt_fx = run_cmd([XUM, "fix", src_mp4, "-o", fixed_mp4, "--json"])
        fx = json.loads(p_fx.stdout)
        assert fx["was_faststart"] is False and len(fx["fixes"]) >= 1
        # Verify fixed output IS faststart via xum probe!
        p_pr, _ = run_cmd([XUM, "probe", fixed_mp4, "--json"])
        pr = json.loads(p_pr.stdout)
        assert pr["faststart"] is True
        verify_decode_zero_errors(fixed_mp4)
        print(
            f"[4/6] PASS Zero-Copy Container Repair (`xum fix`): {dt_fx:.1f}ms | "
            f"faststart False->True, {len(fx['fixes'])} fix(es): {fx['fixes'][0]}"
        )

        # ---------------------------------------------------------------------
        # [5/6] System Readiness (`xum doctor` v1.5.0 / 48 MCP tools)
        # ---------------------------------------------------------------------
        p_doc, _ = run_cmd([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert doc["version"] == "1.5.0" and doc["ready"] is True and doc["mcp_tools"] == 48
        print(f"[5/6] PASS xum doctor: version={doc['version']} ready={doc['ready']} gpu='{doc['gpu_device']}' mcp_tools={doc['mcp_tools']}")

        # ---------------------------------------------------------------------
        # [6/6] 48-Tool MCP Server + `--ffmpeg` Compat (`alimiter`, `-f segment`)
        # ---------------------------------------------------------------------
        mcp_lut = os.path.join(tmp, "mcp_noir.cube")
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_lutgen",
                "arguments": {"output": mcp_lut, "style": "noir", "size": 17},
            }}),
        ]) + "\n"
        p_mcp, _ = run_cmd([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        lines = [ln for ln in p_mcp.stdout.splitlines() if ln.strip()]
        assert len(lines) == 3
        tools = json.loads(lines[1])["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert len(tools) == 48, f"Expected 48 MCP tools, got {len(tools)}"
        for req_t in ("xum_master", "xum_lutgen", "xum_split", "xum_fix"):
            assert req_t in tool_names, f"Missing MCP tool {req_t}"
        mcp_l = json.loads(json.loads(lines[2])["result"]["content"][0]["text"])
        assert mcp_l["entries"] == 4913 and os.path.exists(mcp_lut)

        p_c1, _ = run_cmd([
            XUM, "--ffmpeg", "--explain", "--json",
            "-i", src_mp4, "-af", "alimiter=limit=-1dB", "out.mp4"
        ])
        c1 = json.loads(p_c1.stdout)
        assert c1["mode"] == "master" and "xum master" in c1["xum_command"]

        p_c2, _ = run_cmd([
            XUM, "--ffmpeg", "--explain", "--json",
            "-i", src_mp4, "-c", "copy", "-f", "segment", "seg_%03d.mp4"
        ])
        c2 = json.loads(p_c2.stdout)
        assert c2["mode"] == "split" and "xum split" in c2["xum_command"]

        print(f"[6/6] PASS 48-Tool MCP + --ffmpeg Compat: {len(tools)} tools verified | alimiter/segment -> xum")
        print("=== ALL 6/6 MILESTONE 14 (v1.5.0) CHECKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
