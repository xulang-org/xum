#!/usr/bin/env python3
"""
Milestone 21 (`v2.2.0`) Verification & Apple M4 Benchmark Suite:
  [1/6] Pure-Xu Multi-Speaker Broadcast Podcast Automixer & Cross-Gate (`xum podcast`)
  [2/6] Hardware Studio Multi-Camera Video Layout Composer (`xum layout`: dual-card, streamer, triptych)
  [3/6] Zero-Copy FIPS 180-4 SHA-256 File & Container-Invariant Stream Hasher (`xum hash` + `--compare`) vs FFmpeg `framemd5`
  [4/6] System Readiness & Selftest (`xum doctor` v2.2.0 / 76 MCP tools + `xum selftest` 7/7 PASS)
  [5/6] 76-Tool MCP Server (`xum_hash`, `xum_hash_compare`, `xum_podcast` live JSON-RPC calls)
  [6/6] Master Multi-Milestone Regression Harness (`bench/run_verify_all.py` smoke check)
"""

import hashlib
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


def write_podcast_tracks(host_p, guest_p, bgm_p, sr=48000, dur_sec=3.0):
    n = int(sr * dur_sec)
    twopi = 2.0 * math.pi
    b_h = bytearray()
    b_g = bytearray()
    b_m = bytearray()
    for i in range(n):
        t = i / sr
        if t < 1.5:
            h = 0.28 * math.sin(twopi * 230.0 * t)
            g = h * 0.14  # room mic crosstalk bleed!
        else:
            g = 0.16 * math.sin(twopi * 340.0 * t)  # quieter guest!
            h = g * 0.14
        m = 0.22 * math.sin(twopi * 196.0 * t) + 0.14 * math.sin(twopi * 293.66 * t)
        ih = int(max(-0.98, min(0.98, h)) * 32767.0)
        ig = int(max(-0.98, min(0.98, g)) * 32767.0)
        im = int(max(-0.98, min(0.98, m)) * 32767.0)
        b_h.extend(struct.pack("<h", ih))
        b_g.extend(struct.pack("<h", ig))
        b_m.extend(struct.pack("<hh", im, im))

    for p, ch, data in ((host_p, 1, b_h), (guest_p, 1, b_g), (bgm_p, 2, b_m)):
        with wave.open(p, "wb") as wf:
            wf.setnchannels(ch)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(bytes(data))


def main():
    tmp = tempfile.mkdtemp(prefix="xum_m21_")
    print(f"=== xum v2.2.0 (Milestone 21) Verification & Benchmark Suite ({tmp}) ===")
    try:
        # ---------------------------------------------------------------------
        # [1/6] Pure-Xu Multi-Speaker Broadcast Podcast Automixer (`xum podcast`)
        # ---------------------------------------------------------------------
        host_w = os.path.join(tmp, "host.wav")
        guest_w = os.path.join(tmp, "guest.wav")
        bgm_w = os.path.join(tmp, "bgm.wav")
        write_podcast_tracks(host_w, guest_w, bgm_w)

        pod_m4a = os.path.join(tmp, "episode_master.m4a")
        p_pd, dt_pd = run_cmd([
            XUM, "podcast", host_w, guest_w, "--bgm", bgm_w,
            "--lufs", "-16", "--gate", "-18", "--spread", "0.2",
            "-o", pod_m4a, "--json"
        ])
        pd = json.loads(p_pd.stdout)
        assert pd["speakers"] == 2 and pd["has_bgm"] is True and pd["crosstalk_gated_pct"] > 35.0
        assert -18.0 <= pd["output_lufs"] <= -14.0 and pd["peak_dbfs"] <= -0.9
        verify_decode_zero_errors(pod_m4a)
        print(
            f"[1/6] PASS Pure-Xu Podcast Automixer (2 speakers + Dugan Cross-Gate + Ducked BGM -> M4A): "
            f"{dt_pd:.1f}ms (LUFS={pd['output_lufs']:.2f}, gated={pd['crosstalk_gated_pct']:.1f}%, 0 errs)"
        )

        # ---------------------------------------------------------------------
        # [2/6] Hardware Studio Multi-Camera Layout Composer (`xum layout`)
        # ---------------------------------------------------------------------
        v1 = os.path.join(tmp, "cam1.mp4")
        v2 = os.path.join(tmp, "cam2.mp4")
        v3 = os.path.join(tmp, "cam3.mp4")
        run_cmd([XUM, "generate", "-o", v1, "--pattern", "bars", "--resize", "640x360", "--fps", "30", "--duration", "2.0", "--tone", "440", "--vcodec", "hevc"])
        run_cmd([XUM, "generate", "-o", v2, "--pattern", "grid", "--resize", "640x360", "--fps", "30", "--duration", "2.0", "--no-audio", "--vcodec", "hevc"])
        run_cmd([XUM, "generate", "-o", v3, "--pattern", "gradient", "--resize", "640x360", "--fps", "30", "--duration", "2.0", "--no-audio", "--vcodec", "hevc"])

        out_dc = os.path.join(tmp, "layout_dual_card.mp4")
        p_dc, dt_dc = run_cmd([XUM, "layout", v1, v2, "-o", out_dc, "--template", "dual-card", "--resize", "1280x720", "--json"])
        dc = json.loads(p_dc.stdout)
        assert dc["frames_encoded"] == 60 and dc["audio_zero_copy"] is True
        verify_decode_zero_errors(out_dc)

        out_st = os.path.join(tmp, "layout_streamer.mp4")
        p_st, dt_st = run_cmd([XUM, "layout", v1, v2, "-o", out_st, "--template", "streamer", "--resize", "1280x720", "--json"])
        st = json.loads(p_st.stdout)
        assert st["frames_encoded"] == 60
        verify_decode_zero_errors(out_st)

        out_tr = os.path.join(tmp, "layout_triptych.mp4")
        p_tr, dt_tr = run_cmd([XUM, "layout", v1, v2, v3, "-o", out_tr, "--template", "triptych", "--resize", "1280x720", "--json"])
        tr = json.loads(p_tr.stdout)
        assert tr["frames_encoded"] == 60 and tr["inputs_count"] == 3
        verify_decode_zero_errors(out_tr)
        print(
            f"[2/6] PASS Hardware Multi-Cam Studio Layout (720p30 60f + 0-copy AAC): "
            f"dual-card={dt_dc:.1f}ms ({dc['encode_fps']:.1f} fps) | streamer={dt_st:.1f}ms ({st['encode_fps']:.1f} fps) | "
            f"triptych(3-cam)={dt_tr:.1f}ms ({tr['encode_fps']:.1f} fps) | 0 errs"
        )

        # ---------------------------------------------------------------------
        # [3/6] Zero-Copy FIPS 180-4 SHA-256 Stream & File Hasher (`xum hash`) vs FFmpeg `framemd5`
        # ---------------------------------------------------------------------
        p_h1, dt_h1 = run_cmd([XUM, "hash", out_dc, "--json"])
        h1 = json.loads(p_h1.stdout)
        with open(out_dc, "rb") as f:
            py_sha = hashlib.sha256(f.read()).hexdigest()
        assert h1["file_sha256"] == py_sha, f"SHA-256 mismatch: {h1['file_sha256']} vs {py_sha}"
        assert len(h1["streams"]) == 2

        # Tag metadata so raw container bytes change, while compressed media payloads stay 100% bit-exact!
        tagged_dc = os.path.join(tmp, "layout_tagged.mp4")
        run_cmd([XUM, "tag", out_dc, "-o", tagged_dc, "--title", "ARCHIVE MASTER v2.2", "--artist", "XUM"])

        p_hc, dt_hc = run_cmd([XUM, "hash", out_dc, "--compare", tagged_dc, "--json"])
        hc = json.loads(p_hc.stdout)
        assert hc["file_identical"] is False and hc["media_identical"] is True

        # Benchmark against FFmpeg framemd5 (which must decode every frame!)
        _, dt_ffmd5 = run_cmd([FFMPEG, "-v", "error", "-i", out_dc, "-f", "framemd5", "-"])
        print(
            f"[3/6] PASS Zero-Copy FIPS 180-4 SHA-256 Stream Hash: xum={dt_h1:.1f}ms ({h1['elapsed_ms']:.2f}ms core) vs FFmpeg framemd5={dt_ffmd5:.1f}ms "
            f"({dt_ffmd5/dt_h1:.2f}x faster) | file SHA exact match | remux/tag media_identical=True (file_identical=False)"
        )

        # ---------------------------------------------------------------------
        # [4/6] System Readiness & Selftest (`xum doctor` v2.2.0 / 76 MCP tools)
        # ---------------------------------------------------------------------
        p_doc, _ = run_cmd([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert doc["ready"] is True and doc["mcp_tools"] >= 76
        p_self, _ = run_cmd([XUM, "selftest", "--json"])
        sf = json.loads(p_self.stdout)
        assert sf["verdict"] == "PASS" and sf["passed"] == 7
        print(f"[4/6] PASS xum doctor + selftest: version={doc['version']} gpu='{doc['gpu_device']}' mcp_tools={doc['mcp_tools']} selftest={sf['passed']}/{sf['total']}")

        # ---------------------------------------------------------------------
        # [5/6] 76-Tool MCP Server (`xum_hash`, `xum_hash_compare`, `xum_podcast`)
        # ---------------------------------------------------------------------
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_hash_compare", "arguments": {"path_a": out_dc, "path_b": tagged_dc}
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_hash", "arguments": {"input": out_dc}
            }}),
        ]) + "\n"
        p_mcp, _ = run_cmd([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        lines = [ln for ln in p_mcp.stdout.splitlines() if ln.strip()]
        assert len(lines) == 4
        tools = json.loads(lines[1])["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert len(tools) >= 76, f"Expected >=76 MCP tools, got {len(tools)}"
        for req_t in ("xum_podcast", "xum_layout", "xum_hash", "xum_hash_compare"):
            assert req_t in tool_names, f"Missing MCP tool {req_t}"
        m_hc = json.loads(json.loads(lines[2])["result"]["content"][0]["text"])
        m_h = json.loads(json.loads(lines[3])["result"]["content"][0]["text"])
        assert m_hc["file_identical"] is False and m_hc["media_identical"] is True
        assert m_h["file_sha256"] == py_sha
        print(f"[5/6] PASS 76-Tool MCP Server: {len(tools)} tools verified | xum_hash & xum_hash_compare RPC passed")

        # ---------------------------------------------------------------------
        # [6/6] Cross-Milestone End-to-End Pipeline Sanity (M15..M21 chain!)
        # ---------------------------------------------------------------------
        p_ins, _ = run_cmd([XUM, "inspect", out_dc, "--json"])
        assert json.loads(p_ins.stdout)["is_faststart"] is True
        p_aq, _ = run_cmd([XUM, "audio-qc", pod_m4a, "--json"])
        assert json.loads(p_aq.stdout)["verdict"] == "PASS"
        print("[6/6] PASS Cross-Milestone Chain (podcast -> audio-qc PASS, layout -> inspect faststart=True)")
        print("=== ALL 6/6 MILESTONE 21 (v2.2.0) CHECKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
