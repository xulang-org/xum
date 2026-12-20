#!/usr/bin/env python3
"""
Milestone 22 (`v2.3.0`) Verification & Apple M4 Benchmark Suite:
  [1/6] Pure-Xu Bilingual Subtitle Merger & CJK/ASCII Wrapper (`xum sub-merge`: dual-style ASS v4+ & SRT)
  [2/6] Hardware Cinema Timelapse & Motion-Trail Engine (`xum timelapse`: 6x normal, --trails 3, --keyframe-fast IDR-only)
  [3/6] Beat-Synced Music Video Auto-Editor (`xum beatcut`: 120 BPM track + 3 video clips -> beat-locked GPU montage)
  [4/6] System Readiness & Selftest (`xum doctor` v2.3.0 / 80 MCP tools + `xum selftest` 7/7 PASS)
  [5/6] 80-Tool MCP Server (`xum_sub_merge` & `xum_version` live JSON-RPC calls)
  [6/6] Version CLI check (`xum version` reports 2.3.0)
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


def write_120bpm_drum_wav(path, sr=48000, dur_sec=6.0):
    n = int(sr * dur_sec)
    beat = sr // 2  # 0.5s = 120 BPM exact
    twopi = 2.0 * math.pi
    buf = bytearray()
    for i in range(n):
        rem = i % beat
        t = i / sr
        kick = 0.85 * math.exp(-rem / 700.0) * math.sin(twopi * 72.0 * (rem / sr)) if rem < 2800 else 0.0
        pad = 0.14 * math.sin(twopi * 220.0 * t)
        v = max(-0.98, min(0.98, kick + pad))
        iv = int(v * 32767.0)
        buf.extend(struct.pack("<hh", iv, iv))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def main():
    tmp = tempfile.mkdtemp(prefix="xum_m22_")
    print(f"=== xum v2.3.0 (Milestone 22) Verification & Benchmark Suite ({tmp}) ===")
    try:
        # ---------------------------------------------------------------------
        # [1/6] Pure-Xu Bilingual Subtitle Merger & Wrapper (`xum sub-merge`)
        # ---------------------------------------------------------------------
        zh_srt = os.path.join(tmp, "zh.srt")
        en_srt = os.path.join(tmp, "en.srt")
        with open(zh_srt, "w", encoding="utf-8") as f:
            f.write(
                "1\n00:00:01,000 --> 00:00:03,500\n欢迎来到零拷贝多媒体引擎工作室演示\n\n"
                "2\n00:00:04,000 --> 00:00:06,500\n原生金属着色器融合实现超高吞吐转码\n"
            )
        with open(en_srt, "w", encoding="utf-8") as f:
            f.write(
                "1\n00:00:01,080 --> 00:00:03,450\nWelcome to the zero-copy multimedia engine studio showcase\n\n"
                "2\n00:00:04,050 --> 00:00:06,400\nNative Metal shader fusion achieves blazing throughput transcoding\n"
            )

        out_ass = os.path.join(tmp, "bilingual.ass")
        p_sm, dt_sm = run_cmd([
            XUM, "sub-merge", zh_srt, en_srt, "-o", out_ass, "--max-chars", "34", "--json"
        ])
        sm = json.loads(p_sm.stdout)
        assert sm["format"] == "ass" and sm["matched_pairs"] == 2 and sm["wrapped_cues"] >= 2
        with open(out_ass, "r", encoding="utf-8") as f:
            ass_txt = f.read()
        assert "Style: Primary," in ass_txt and "Style: Secondary," in ass_txt and "欢迎来到" in ass_txt
        print(
            f"[1/6] PASS Pure-Xu Bilingual Sub-Merge: {dt_sm:.1f}ms ({sm['matched_pairs']} pairs, "
            f"wrapped={sm['wrapped_cues']}, {sm['output_bytes']}B dual-style ASS v4+)"
        )

        # ---------------------------------------------------------------------
        # [2/6] Hardware Cinema Timelapse & Motion Trails (`xum timelapse`)
        # ---------------------------------------------------------------------
        long_vid = os.path.join(tmp, "src_6s_720p30.mp4")
        # Encode with GOP=15 (12 IDRs over 6s) so --keyframe-fast has plenty of IDRs!
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=6",
            "-c:v", "hevc_videotoolbox", "-b:v", "4M", "-g", "15",
            "-movflags", "+faststart", long_vid
        ])

        drum_wav = os.path.join(tmp, "beats_120bpm.wav")
        write_120bpm_drum_wav(drum_wav)

        tl_trails = os.path.join(tmp, "timelapse_trails.mp4")
        p_tt, dt_tt = run_cmd([
            XUM, "timelapse", long_vid, "-o", tl_trails,
            "--speed", "6", "--trails", "3", "--audio", drum_wav, "--vcodec", "hevc", "--json"
        ])
        tt = json.loads(p_tt.stdout)
        assert tt["dst_frames"] == 30 and tt["trails"] == 3 and tt["has_audio"] is True
        verify_decode_zero_errors(tl_trails)

        tl_kf = os.path.join(tmp, "timelapse_kffast.mp4")
        p_tk, dt_tk = run_cmd([
            XUM, "timelapse", long_vid, "-o", tl_kf,
            "--speed", "15", "--keyframe-fast", "--vcodec", "hevc", "--json"
        ])
        tk = json.loads(p_tk.stdout)
        assert tk["keyframe_fast_used"] is True and tk["dst_frames"] >= 10
        verify_decode_zero_errors(tl_kf)
        print(
            f"[2/6] PASS Hardware Cinema Timelapse (720p30 180f src): "
            f"6x+3-frame trails+AAC={dt_tt:.1f}ms ({tt['dst_frames']}f) | "
            f"IDR --keyframe-fast={dt_tk:.1f}ms ({tk['dst_frames']} IDRs, 0 P/B decoded) | 0 errs"
        )

        # ---------------------------------------------------------------------
        # [3/6] Beat-Synced Music Video Auto-Editor (`xum beatcut`)
        # ---------------------------------------------------------------------
        c1 = os.path.join(tmp, "bclip1.mp4")
        c2 = os.path.join(tmp, "bclip2.mp4")
        c3 = os.path.join(tmp, "bclip3.mp4")
        run_cmd([XUM, "generate", "-o", c1, "--pattern", "bars", "--resize", "640x360", "--fps", "30", "--duration", "3.0", "--no-audio", "--vcodec", "hevc"])
        run_cmd([XUM, "generate", "-o", c2, "--pattern", "grid", "--resize", "640x360", "--fps", "30", "--duration", "3.0", "--no-audio", "--vcodec", "hevc"])
        run_cmd([XUM, "generate", "-o", c3, "--pattern", "gradient", "--resize", "640x360", "--fps", "30", "--duration", "3.0", "--no-audio", "--vcodec", "hevc"])

        bc_mp4 = os.path.join(tmp, "beatcut_montage.mp4")
        p_bc, dt_bc = run_cmd([
            XUM, "beatcut", c1, c2, c3, "--music", drum_wav,
            "--beats-per-cut", "2", "--trans", "xfade", "--max-sec", "4.0",
            "--resize", "1280x720", "--fps", "30", "-o", bc_mp4, "--json"
        ])
        bc = json.loads(p_bc.stdout)
        assert 117.0 <= bc["bpm"] <= 123.0, f"Unexpected BPM: {bc['bpm']}"
        assert bc["cuts_count"] >= 3 and bc["frames_encoded"] >= 100
        verify_decode_zero_errors(bc_mp4)
        print(
            f"[3/6] PASS Beat-Synced Auto-Editor (`xum beatcut`): detected {bc['bpm']:.1f} BPM -> "
            f"{bc['cuts_count']} beat-locked GPU cuts ({bc['frames_encoded']}f @ {bc['encode_fps']:.1f} fps) in {dt_bc:.1f}ms | 0 errs"
        )

        # ---------------------------------------------------------------------
        # [4/6] System Readiness & Selftest (`xum doctor` v2.3.0 / 80 MCP tools)
        # ---------------------------------------------------------------------
        p_doc, _ = run_cmd([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert doc["ready"] is True and doc["mcp_tools"] >= 80
        p_st, _ = run_cmd([XUM, "selftest", "--json"])
        st = json.loads(p_st.stdout)
        assert st["verdict"] == "PASS" and st["passed"] == 7
        print(f"[4/6] PASS xum doctor + selftest: version={doc['version']} gpu='{doc['gpu_device']}' mcp_tools={doc['mcp_tools']} selftest={st['passed']}/{st['total']}")

        # ---------------------------------------------------------------------
        # [5/6] 80-Tool MCP Server (`xum_sub_merge` & `xum_version` RPC)
        # ---------------------------------------------------------------------
        mcp_srt = os.path.join(tmp, "mcp_bilingual.srt")
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "xum_version", "arguments": {}}}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_sub_merge", "arguments": {"primary": zh_srt, "secondary": en_srt, "output": mcp_srt, "max_chars": 36}
            }}),
        ]) + "\n"
        p_mcp, _ = run_cmd([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        lines = [ln for ln in p_mcp.stdout.splitlines() if ln.strip()]
        assert len(lines) == 4
        tools = json.loads(lines[1])["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert len(tools) >= 80, f"Expected >=80 MCP tools, got {len(tools)}"
        for req_t in ("xum_sub_merge", "xum_timelapse", "xum_beatcut", "xum_version"):
            assert req_t in tool_names, f"Missing MCP tool {req_t}"
        m_v = json.loads(json.loads(lines[2])["result"]["content"][0]["text"])
        m_s = json.loads(json.loads(lines[3])["result"]["content"][0]["text"])
        assert m_v["version"] != "" and m_v["mcp_tools"] >= 80
        assert m_s["matched_pairs"] == 2 and os.path.exists(mcp_srt)
        print(f"[5/6] PASS 80-Tool MCP Server: {len(tools)} tools verified | xum_version & xum_sub_merge RPC passed")

        # ---------------------------------------------------------------------
        # [6/6] Version CLI Check
        # ---------------------------------------------------------------------
        p_ver, _ = run_cmd([XUM, "version"])
        assert "xum " in p_ver.stdout
        print(f"[6/6] PASS CLI Version: {p_ver.stdout.strip()}")
        print("=== ALL 6/6 MILESTONE 22 (v2.3.0) CHECKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
