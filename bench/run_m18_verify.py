#!/usr/bin/env python3
"""
Milestone 18 (`v1.9.0`) Verification & Apple M4 Benchmark Suite:
  [1/6] Pure-Xu GCC-PHAT Multi-Cam / External Audio Auto-Sync (`xum sync` measure + 1-cmd aligned MP4 mux)
  [2/6] Hardware Before/After Dynamic Wipe & SBS Video Comparator (`xum compare` wipe + sbs + 0-copy audio)
  [3/6] Smart Auto-Chapterizer (`xum chapterize` scenes->MP4 chpl + silence->YouTube timestamps)
  [4/6] Zero-Copy Deep ISOBMFF Box Tree & GOP Inspector (`xum inspect`)
  [5/6] System Readiness (`xum doctor` v1.9.0 / 64 MCP tools)
  [6/6] 64-Tool MCP Server (`xum_inspect` & `xum_sync` live JSON-RPC calls)
"""

import json
import math
import os
import random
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


def write_sync_wavs(ref_path, delayed_path, delay_ms=275.0, sr=48000, dur_sec=3.5):
    rng = random.Random(42)
    n = int(sr * dur_sec)
    shift = int(round(sr * delay_ms / 1000.0))
    twopi = 2.0 * math.pi
    sig = [0.0] * n
    # Realistic speech-like broadband bursts + slate claps at 0.6s, 1.5s, 2.3s
    for c_sec in (0.6, 1.5, 2.3):
        c0 = int(c_sec * sr)
        for k in range(min(4800, n - c0)):
            env = math.exp(-k / 900.0)
            u = k / 4800.0
            sig[c0 + k] += 0.72 * env * (
                math.sin(twopi * (300.0 + 2200.0 * u * u) * (k / sr))
                + 0.35 * (rng.random() * 2.0 - 1.0)
            )

    def save_wav(p, samples):
        buf = bytearray()
        for v in samples:
            iv = int(max(-0.98, min(0.98, v)) * 32767.0)
            buf.extend(struct.pack("<hh", iv, iv))
        with wave.open(p, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(bytes(buf))

    save_wav(ref_path, sig)
    # Delayed external recorder: shifted by +delay_ms, 0.7x gain, slight ambient hiss!
    del_sig = [0.0] * n
    for i in range(n):
        noise = 0.015 * (rng.random() * 2.0 - 1.0)
        base = sig[i - shift] * 0.70 if i >= shift else 0.0
        del_sig[i] = base + noise
    save_wav(delayed_path, del_sig)


def write_podcast_wav(path, sr=48000):
    # 7.0s podcast: talk [0..1.8s], pause [1.8..2.8s], talk [2.8..4.5s], pause [4.5..5.4s], talk [5.4..7.0s]
    n = sr * 7
    twopi = 2.0 * math.pi
    buf = bytearray()
    for i in range(n):
        t = i / sr
        talking = (t < 1.8) or (2.8 <= t < 4.5) or (t >= 5.4)
        v = 0.32 * math.sin(twopi * (240.0 + 60.0 * math.sin(twopi * 3.0 * t)) * t) if talking else 0.0
        iv = int(v * 32767.0)
        buf.extend(struct.pack("<hh", iv, iv))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def main():
    tmp = tempfile.mkdtemp(prefix="xum_m18_")
    print(f"=== xum v1.9.0 (Milestone 18) Verification & Benchmark Suite ({tmp}) ===")
    try:
        # ---------------------------------------------------------------------
        # [1/6] Pure-Xu GCC-PHAT Multi-Cam / External Audio Auto-Sync (`xum sync`)
        # ---------------------------------------------------------------------
        ref_wav = os.path.join(tmp, "cam_scratch.wav")
        ext_wav = os.path.join(tmp, "zoom_ext_delayed275ms.wav")
        write_sync_wavs(ref_wav, ext_wav, delay_ms=275.0)

        p_sy, dt_sy = run_cmd([XUM, "sync", ref_wav, ext_wav, "--json"])
        sy = json.loads(p_sy.stdout)
        err_ms = abs(sy["offset_ms"] - 275.0)
        assert err_ms <= 2.0, f"GCC-PHAT offset inaccurate: got {sy['offset_ms']}ms (expected 275.0ms)"
        assert sy["psr_sigma"] > 6.0 and sy["apply_delay_ms"] in (-276, -275, -274)

        # Now generate a 720p30 video with cam_scratch audio and 1-cmd auto-sync mux with ext_wav!
        raw_vid = os.path.join(tmp, "cam_vid_silent.mp4")
        run_cmd([XUM, "generate", "-o", raw_vid, "--pattern", "bars", "--resize", "1280x720",
                 "--fps", "30", "--duration", "3.5", "--no-audio", "--vcodec", "hevc"])
        cam_mp4 = os.path.join(tmp, "cam_full.mp4")
        run_cmd([XUM, "mux", raw_vid, "--audio", ref_wav, "-o", cam_mp4])

        synced_mp4 = os.path.join(tmp, "synced_master.mp4")
        p_sm, dt_sm = run_cmd([XUM, "sync", cam_mp4, ext_wav, "-o", synced_mp4, "--json"])
        sm = json.loads(p_sm.stdout)
        assert sm["aligned_muxed"] is True and sm["output_bytes"] > 50000
        verify_decode_zero_errors(synced_mp4)
        # Re-measure residual offset after alignment!
        p_res, _ = run_cmd([XUM, "sync", cam_mp4, synced_mp4, "--json"])
        res = json.loads(p_res.stdout)
        assert abs(res["offset_ms"]) <= 35.0, f"Residual sync error too high: {res['offset_ms']}ms"
        print(
            f"[1/6] PASS Pure-Xu GCC-PHAT Auto-Sync: measured={sy['offset_ms']:.2f}ms (true=275.0ms, err={err_ms:.2f}ms, "
            f"PSR={sy['psr_sigma']:.1f}σ, {dt_sy:.1f}ms) | 1-cmd aligned MP4={dt_sm:.1f}ms (residual={res['offset_ms']:.1f}ms, 0 errs)"
        )

        # ---------------------------------------------------------------------
        # [2/6] Hardware Before/After Dynamic Wipe & SBS Comparator (`xum compare`)
        # ---------------------------------------------------------------------
        graded_mp4 = os.path.join(tmp, "graded.mp4")
        run_cmd([XUM, "run", cam_mp4, "-o", graded_mp4, "--temp", "0.6", "--saturation", "1.6", "--vcodec", "hevc"])

        cmp_wipe = os.path.join(tmp, "compare_wipe.mp4")
        p_cw, dt_cw = run_cmd([
            XUM, "compare", cam_mp4, graded_mp4, "-o", cmp_wipe,
            "--mode", "wipe", "--label-a", "ORIG", "--label-b", "GRADED", "--vcodec", "hevc", "--json"
        ])
        cw = json.loads(p_cw.stdout)
        assert cw["frames_encoded"] >= 100 and cw["audio_zero_copy"] is True
        verify_decode_zero_errors(cmp_wipe)

        cmp_sbs = os.path.join(tmp, "compare_sbs.mp4")
        p_cs, dt_cs = run_cmd([
            XUM, "compare", cam_mp4, graded_mp4, "-o", cmp_sbs,
            "--mode", "sbs", "--vcodec", "hevc", "--json"
        ])
        cs = json.loads(p_cs.stdout)
        assert cs["frames_encoded"] >= 100
        verify_decode_zero_errors(cmp_sbs)
        print(
            f"[2/6] PASS Hardware Before/After Compare (720p30 105f + 0-copy AAC): "
            f"wipe={dt_cw:.1f}ms ({cw['encode_fps']:.1f} fps) | sbs={dt_cs:.1f}ms ({cs['encode_fps']:.1f} fps) | 0 decode errs"
        )

        # ---------------------------------------------------------------------
        # [3/6] Smart Auto-Chapterizer (`xum chapterize`: scenes + silence)
        # ---------------------------------------------------------------------
        # Build a 3-scene 6s MP4 using FFmpeg concat for deterministic scene transitions
        scene_mp4 = os.path.join(tmp, "three_scenes.mp4")
        fc = (
            "color=c=0x114488:s=640x360:r=30:d=2.0[a];"
            "color=c=0xcc6611:s=640x360:r=30:d=2.0[b];"
            "color=c=0x22aa55:s=640x360:r=30:d=2.0[c];"
            "[a][b][c]concat=n=3:v=1:a=0[v]"
        )
        run_cmd([FFMPEG, "-y", "-v", "error", "-filter_complex", fc, "-map", "[v]",
                 "-c:v", "hevc_videotoolbox", "-b:v", "2M", "-movflags", "+faststart", scene_mp4])

        chap_mp4 = os.path.join(tmp, "chaptered.mp4")
        yt_vid = os.path.join(tmp, "yt_chapters.txt")
        p_chv, dt_chv = run_cmd([
            XUM, "chapterize", scene_mp4, "--mode", "scenes", "--min-sec", "1.0",
            "-o", chap_mp4, "--youtube", yt_vid, "--json"
        ])
        chv = json.loads(p_chv.stdout)
        assert chv["chapter_count"] == 3 and chv["embedded_mp4"] is True
        assert os.path.exists(yt_vid) and "0:00 Intro" in chv["youtube_text"]
        verify_decode_zero_errors(chap_mp4)

        pod_wav = os.path.join(tmp, "podcast.wav")
        write_podcast_wav(pod_wav)
        p_chp, dt_chp = run_cmd([
            XUM, "chapterize", pod_wav, "--mode", "silence", "--min-sec", "1.0", "--silence-min", "0.5", "--json"
        ])
        chp = json.loads(p_chp.stdout)
        assert chp["chapter_count"] == 3 and "0:00 Intro" in chp["youtube_text"]
        print(
            f"[3/6] PASS Smart Auto-Chapterize: video scenes->chpl+YT (3 ch)={dt_chv:.1f}ms | "
            f"podcast silence->YT (3 ch)={dt_chp:.1f}ms"
        )

        # ---------------------------------------------------------------------
        # [4/6] Zero-Copy Deep ISOBMFF Box Tree & GOP Inspector (`xum inspect`)
        # ---------------------------------------------------------------------
        p_ins, dt_ins = run_cmd([XUM, "inspect", chap_mp4, "--json"])
        ins = json.loads(p_ins.stdout)
        box_kinds = {b["kind"] for b in ins["boxes"]}
        assert ins["is_faststart"] is True and ins["moov_offset"] < ins["mdat_offset"]
        for req_b in ("ftyp", "moov", "mvhd", "trak", "mdia", "stbl", "udta", "mdat"):
            assert req_b in box_kinds, f"Missing box {req_b} in {box_kinds}"
        assert ins["total_frames"] == 180 and ins["i_frames"] >= 1 and len(ins["gops"]) >= 1
        print(
            f"[4/6] PASS Zero-Copy Box Tree & GOP Inspect: {ins['box_count']} atoms (moov@{ins['moov_offset']} < mdat@{ins['mdat_offset']}, "
            f"overhead={ins['overhead_pct']:.2f}%), {ins['gop_count']} GOPs (I={ins['i_frames']} P={ins['p_frames']} B={ins['b_frames']}) in {dt_ins:.1f}ms ({ins['elapsed_ms']:.2f}ms core)"
        )

        # ---------------------------------------------------------------------
        # [5/6] System Readiness (`xum doctor` v1.9.0 / 64 MCP tools)
        # ---------------------------------------------------------------------
        p_doc, _ = run_cmd([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert doc["ready"] is True and doc["mcp_tools"] >= 64
        print(f"[5/6] PASS xum doctor: version={doc['version']} ready={doc['ready']} gpu='{doc['gpu_device']}' mcp_tools={doc['mcp_tools']}")

        # ---------------------------------------------------------------------
        # [6/6] 64-Tool MCP Server (`xum_inspect` & `xum_sync` RPC calls)
        # ---------------------------------------------------------------------
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_inspect",
                "arguments": {"input": chap_mp4},
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_sync",
                "arguments": {"ref": ref_wav, "target": ext_wav},
            }}),
        ]) + "\n"
        p_mcp, _ = run_cmd([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        lines = [ln for ln in p_mcp.stdout.splitlines() if ln.strip()]
        assert len(lines) == 4
        tools = json.loads(lines[1])["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert len(tools) >= 64, f"Expected >=64 MCP tools, got {len(tools)}"
        for req_t in ("xum_sync", "xum_compare", "xum_chapterize", "xum_inspect"):
            assert req_t in tool_names, f"Missing MCP tool {req_t}"
        mcp_i = json.loads(json.loads(lines[2])["result"]["content"][0]["text"])
        mcp_s = json.loads(json.loads(lines[3])["result"]["content"][0]["text"])
        assert mcp_i["is_faststart"] is True and mcp_i["box_count"] >= 10
        assert abs(mcp_s["offset_ms"] - 275.0) <= 2.0
        print(f"[6/6] PASS 64-Tool MCP Server: {len(tools)} tools verified | xum_inspect & xum_sync RPC passed")
        print("=== ALL 6/6 MILESTONE 18 (v1.9.0) CHECKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
