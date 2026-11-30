#!/usr/bin/env python3
"""
Milestone 19 (`v2.0.0` Flagship Release) Verification & Apple M4 Benchmark Suite:
  [1/6] Declarative GPU Multi-Clip Timeline NLE (`xum timeline`: 3-clip JSON EDL + xfade + fade + ducked BGM + loudnorm)
  [2/6] Broadcast Voice Processor & Split-Band Dynamic De-Esser (`xum voice`: WAV + 0-copy video MP4 vs FFmpeg)
  [3/6] Pure-Xu Local Web Media Studio (`xum studio`: live HTTP UI + REST API + path-jail security test)
  [4/6] Full-Stack In-Process Engine Self-Test (`xum selftest`: 7/7 core subsystem checks)
  [5/6] System Readiness (`xum doctor` v2.0.0 / 68 MCP tools)
  [6/6] 68-Tool MCP Server (`xum_selftest` & `xum_voice` live JSON-RPC calls)
"""

import json
import math
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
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


def write_voice_wav(path, sr=48000, dur_sec=3.0):
    n = int(sr * dur_sec)
    twopi = 2.0 * math.pi
    buf = bytearray()
    for i in range(n):
        t = i / sr
        # Low 45 Hz mic plosive pop + 260 Hz vocal fundamental + loud 6.5 kHz harsh sibilant "sss" bursts!
        plosive = 0.25 * math.sin(twopi * 45.0 * t) if (0.3 <= t < 0.6) else 0.0
        body = 0.16 * math.sin(twopi * 260.0 * t) + 0.08 * math.sin(twopi * 520.0 * t)
        sib = 0.42 * math.sin(twopi * 6500.0 * t) if ((i // 24000) % 2 == 1) else 0.0
        v = max(-0.98, min(0.98, plosive + body + sib))
        iv = int(v * 32767.0)
        buf.extend(struct.pack("<hh", iv, iv))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def write_bgm_wav(path, sr=48000, dur_sec=2.0):
    n = int(sr * dur_sec)
    twopi = 2.0 * math.pi
    buf = bytearray()
    for i in range(n):
        t = i / sr
        v = 0.25 * (math.sin(twopi * 220.0 * t) + 0.7 * math.sin(twopi * 329.63 * t))
        iv = int(max(-0.98, min(0.98, v)) * 32767.0)
        buf.extend(struct.pack("<hh", iv, iv))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    tmp = tempfile.mkdtemp(prefix="xum_m19_")
    print(f"=== xum v2.0.0 FLAGSHIP (Milestone 19) Verification & Benchmark Suite ({tmp}) ===")
    try:
        # ---------------------------------------------------------------------
        # [1/6] Declarative GPU Multi-Clip Timeline NLE (`xum timeline`)
        # ---------------------------------------------------------------------
        c1 = os.path.join(tmp, "clip1_bars.mp4")
        c2 = os.path.join(tmp, "clip2_grid.mp4")
        c3 = os.path.join(tmp, "clip3_grad.mp4")
        bgm = os.path.join(tmp, "bgm.wav")
        write_bgm_wav(bgm)

        run_cmd([XUM, "generate", "-o", c1, "--pattern", "bars", "--resize", "1280x720", "--fps", "30", "--duration", "2.0", "--tone", "440", "--vcodec", "hevc"])
        run_cmd([XUM, "generate", "-o", c2, "--pattern", "grid", "--resize", "1280x720", "--fps", "30", "--duration", "2.0", "--tone", "660", "--vcodec", "hevc"])
        run_cmd([XUM, "generate", "-o", c3, "--pattern", "gradient", "--resize", "1280x720", "--fps", "30", "--duration", "2.0", "--tone", "880", "--vcodec", "hevc"])

        edl_path = os.path.join(tmp, "edit.json")
        with open(edl_path, "w", encoding="utf-8") as f:
            json.dump({
                "width": 1280, "height": 720, "fps": 30, "vcodec": "hevc",
                "bgm": bgm, "bgm_db": -16.0, "loudnorm": -14.0,
                "clips": [
                    {"src": c1, "start": 0.0, "end": 1.5},
                    {"src": c2, "start": 0.3, "end": 1.8, "transition": "xfade", "trans_sec": 0.5},
                    {"src": c3, "start": 0.2, "end": 1.7, "transition": "fade", "trans_sec": 0.4},
                ],
            }, f)

        master_mp4 = os.path.join(tmp, "timeline_master.mp4")
        p_tl, dt_tl = run_cmd([XUM, "timeline", edl_path, "-o", master_mp4, "--json"])
        tl = json.loads(p_tl.stdout)
        assert tl["clips_count"] == 3 and tl["transitions_count"] == 2 and tl["has_bgm"] is True
        assert tl["frames_encoded"] >= 100 and tl["output_bytes"] > 60000
        verify_decode_zero_errors(master_mp4)
        print(
            f"[1/6] PASS GPU Declarative Timeline NLE (3 clips + xfade + dip-to-black + ducked BGM + -14 LUFS): "
            f"{dt_tl:.1f}ms ({tl['frames_encoded']}f @ {tl['encode_fps']:.1f} fps, {tl['output_bytes']}B, 0 decode errs)"
        )

        # ---------------------------------------------------------------------
        # [2/6] Broadcast Voice Processor & Dynamic De-Esser (`xum voice`) vs FFmpeg
        # ---------------------------------------------------------------------
        raw_vo = os.path.join(tmp, "raw_voice.wav")
        write_voice_wav(raw_vo)
        clean_wav = os.path.join(tmp, "clean_voice.wav")
        p_vw, dt_vw = run_cmd([XUM, "voice", raw_vo, "-o", clean_wav, "--preset", "podcast", "--deess", "0.85", "--lufs", "-16", "--json"])
        vw = json.loads(p_vw.stdout)
        assert vw["deess_max_gr_db"] > 4.0 and vw["peak_dbfs"] <= -0.9 and -18.0 <= vw["output_lufs"] <= -14.0

        # Zero-copy video MP4 voice mastering vs FFmpeg highpass+equalizer+acompressor+loudnorm
        vo_mp4 = os.path.join(tmp, "talking_head.mp4")
        run_cmd([XUM, "mux", c1, "--audio", raw_vo, "--shortest", "-o", vo_mp4])

        clean_mp4 = os.path.join(tmp, "talking_clean_xum.mp4")
        p_vm, dt_vm = run_cmd([XUM, "voice", vo_mp4, "-o", clean_mp4, "--preset", "broadcast", "--deess", "0.80", "--lufs", "-16", "--json"])
        vm = json.loads(p_vm.stdout)
        assert vm["video_zero_copy"] is True and vm["deess_max_gr_db"] > 4.0
        verify_decode_zero_errors(clean_mp4)

        ff_mp4 = os.path.join(tmp, "talking_clean_ff.mp4")
        _, dt_ffv = run_cmd([
            FFMPEG, "-y", "-v", "error", "-i", vo_mp4,
            "-c:v", "copy",
            "-af", "highpass=f=85,equalizer=f=300:width_type=q:w=1.3:g=-2,equalizer=f=3200:width_type=q:w=1.1:g=2.5,acompressor=ratio=3,loudnorm=I=-16:TP=-1",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", ff_mp4
        ])
        print(
            f"[2/6] PASS Broadcast Voice + Dynamic De-Esser: WAV={dt_vw:.1f}ms (de-ess GR={vw['deess_max_gr_db']:.1f}dB, {vw['output_lufs']:.2f} LUFS) | "
            f"0-copy MP4 xum={dt_vm:.1f}ms vs FFmpeg={dt_ffv:.1f}ms ({dt_ffv/dt_vm:.2f}x faster, 0 errs)"
        )

        # ---------------------------------------------------------------------
        # [3/6] Pure-Xu Local Web Media Studio (`xum studio`)
        # ---------------------------------------------------------------------
        port = free_port()
        srv = subprocess.Popen(
            [XUM, "studio", tmp, "--addr", f"127.0.0.1:{port}", "--max-requests", "5"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        base = f"http://127.0.0.1:{port}"
        # Wait briefly for listener bind
        html_ok = False
        for _ in range(30):
            try:
                with urllib.request.urlopen(f"{base}/", timeout=2.0) as r:
                    body = r.read().decode("utf-8")
                    assert r.status == 200 and "xum Studio v" in body
                    html_ok = True
                    break
            except urllib.error.URLError:
                time.sleep(0.05)
        assert html_ok, "xum studio failed to serve /"

        with urllib.request.urlopen(f"{base}/api/health", timeout=2.0) as r:
            hp = json.loads(r.read().decode("utf-8"))
            assert hp["version"] != "" and hp["mcp_tools"] >= 68

        with urllib.request.urlopen(f"{base}/api/files", timeout=2.0) as r:
            fl = json.loads(r.read().decode("utf-8"))
            assert "timeline_master.mp4" in fl["files"]

        with urllib.request.urlopen(f"{base}/api/inspect?file=timeline_master.mp4", timeout=2.0) as r:
            ins = json.loads(r.read().decode("utf-8"))
            assert ins["is_faststart"] is True and ins["box_count"] >= 10

        # Path traversal security test -> must return HTTP 400!
        got_400 = False
        try:
            urllib.request.urlopen(f"{base}/api/probe?file=../../etc/passwd", timeout=2.0)
        except urllib.error.HTTPError as e:
            got_400 = (e.code == 400)
        assert got_400, "xum studio did not reject path traversal with HTTP 400!"
        srv.wait(timeout=5.0)
        assert srv.returncode == 0
        print(f"[3/6] PASS Pure-Xu Web Media Studio (127.0.0.1:{port}): UI + /api/health + /api/files + /api/inspect + 400 path-jail verified")

        # ---------------------------------------------------------------------
        # [4/6] Full-Stack In-Process Engine Self-Test (`xum selftest`)
        # ---------------------------------------------------------------------
        p_st, dt_st = run_cmd([XUM, "selftest", "--json"])
        st = json.loads(p_st.stdout)
        assert st["verdict"] == "PASS" and st["passed"] == 7 and st["total"] == 7
        print(f"[4/6] PASS Full-Stack Engine Selftest: {st['passed']}/{st['total']} PASS in {dt_st:.1f}ms ({st['elapsed_ms']:.1f}ms core)")

        # ---------------------------------------------------------------------
        # [5/6] System Readiness (`xum doctor` v2.0.0 / 68 MCP tools)
        # ---------------------------------------------------------------------
        p_doc, _ = run_cmd([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert doc["ready"] is True and doc["mcp_tools"] >= 68
        print(f"[5/6] PASS xum doctor: version={doc['version']} ready={doc['ready']} gpu='{doc['gpu_device']}' mcp_tools={doc['mcp_tools']}")

        # ---------------------------------------------------------------------
        # [6/6] 68-Tool MCP Server (`xum_selftest` & `xum_voice` live JSON-RPC)
        # ---------------------------------------------------------------------
        mcp_vo = os.path.join(tmp, "mcp_voice.wav")
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "xum_selftest", "arguments": {}}}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_voice",
                "arguments": {"input": raw_vo, "output": mcp_vo, "preset": "podcast", "deess": 0.8},
            }}),
        ]) + "\n"
        p_mcp, _ = run_cmd([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        lines = [ln for ln in p_mcp.stdout.splitlines() if ln.strip()]
        assert len(lines) == 4
        tools = json.loads(lines[1])["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert len(tools) >= 68, f"Expected >=68 MCP tools, got {len(tools)}"
        for req_t in ("xum_timeline", "xum_voice", "xum_selftest", "xum_studio_info"):
            assert req_t in tool_names, f"Missing MCP tool {req_t}"
        m_st = json.loads(json.loads(lines[2])["result"]["content"][0]["text"])
        m_vo = json.loads(json.loads(lines[3])["result"]["content"][0]["text"])
        assert m_st["verdict"] == "PASS" and m_st["passed"] == 7
        assert m_vo["deess_max_gr_db"] > 4.0 and os.path.exists(mcp_vo)
        print(f"[6/6] PASS 68-Tool MCP Server: {len(tools)} tools verified | xum_selftest & xum_voice RPC passed")
        print("=== ALL 6/6 MILESTONE 19 (v2.0.0 FLAGSHIP) CHECKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
