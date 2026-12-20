#!/usr/bin/env python3
"""
Milestone 20 (`v2.1.0`) Verification & Apple M4 Benchmark Suite:
  [1/6] Zero-Copy Multi-Language Track Packager (`xum tracks`: 1V + 3 Audio [eng/zho/jpn] + 2 tx3g Subs [eng/zho]) vs FFmpeg
  [2/6] Hardware Animated Broadcast Lower-Third Banner (`xum banner`: cubic slide/fade + frosted glass + 0-copy audio)
  [3/6] Pure-Xu Broadcast Audio Technical QC (`xum audio-qc`: clean PASS vs DC+clipping+phase-inverted FAIL)
  [4/6] Upgraded Pure-Xu Web Media Studio v2.1.0 (`xum studio`: SVG dashboard + /api/bitrate + /api/audio-qc + /api/anomalies)
  [5/6] System Readiness & Selftest (`xum doctor` v2.1.0 / 72 MCP tools + `xum selftest` 7/7 PASS)
  [6/6] 72-Tool MCP Server (`xum_tracks_list` & `xum_audio_qc` live JSON-RPC calls)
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


def write_test_wav(path, freq=440.0, defective=False, sr=48000, dur_sec=2.0):
    n = int(sr * dur_sec)
    twopi = 2.0 * math.pi
    buf = bytearray()
    for i in range(n):
        t = i / sr
        if defective:
            l = max(-1.0, min(1.0, 0.08 + 1.25 * math.sin(twopi * freq * t)))
            r = max(-1.0, min(1.0, 0.08 - 1.25 * math.sin(twopi * freq * t)))
        else:
            env = 0.20 + 0.12 * math.sin(twopi * 3.0 * t)
            v = env * (0.7 * math.sin(twopi * freq * t) + 0.3 * math.sin(twopi * (freq * 4.5) * t))
            l = r = max(-0.98, min(0.98, v))
        buf.extend(struct.pack("<hh", int(l * 32767.0), int(r * 32767.0)))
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
    tmp = tempfile.mkdtemp(prefix="xum_m20_")
    print(f"=== xum v2.1.0 (Milestone 20) Verification & Benchmark Suite ({tmp}) ===")
    try:
        # ---------------------------------------------------------------------
        # [1/6] Zero-Copy Multi-Language Track Packager (`xum tracks`) vs FFmpeg
        # ---------------------------------------------------------------------
        base_mp4 = os.path.join(tmp, "base_720p.mp4")
        alt_jp_mp4 = os.path.join(tmp, "alt_jpn.mp4")
        zh_wav = os.path.join(tmp, "track_zho.wav")
        write_test_wav(zh_wav, freq=523.25, defective=False)

        run_cmd([XUM, "generate", "-o", base_mp4, "--pattern", "bars", "--resize", "1280x720", "--fps", "30", "--duration", "2.5", "--tone", "440", "--vcodec", "hevc"])
        run_cmd([XUM, "generate", "-o", alt_jp_mp4, "--pattern", "grid", "--resize", "640x360", "--fps", "30", "--duration", "2.5", "--tone", "660", "--vcodec", "hevc"])

        en_srt = os.path.join(tmp, "en.srt")
        zh_srt = os.path.join(tmp, "zh.srt")
        with open(en_srt, "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,200 --> 00:00:02,200\nEnglish Soft Subtitles\n")
        with open(zh_srt, "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,200 --> 00:00:02,200\n中文字幕轨道测试\n")

        multi_mp4 = os.path.join(tmp, "multi_lang_6tracks.mp4")
        p_tr, dt_tr = run_cmd([
            XUM, "tracks", base_mp4, "-o", multi_mp4,
            "--set-lang", "2:eng",
            "--add-audio", f"jpn:{alt_jp_mp4}",
            "--add-audio", f"zho:{zh_wav}",
            "--add-sub", f"eng:{en_srt}",
            "--add-sub", f"zho:{zh_srt}",
            "--json"
        ])
        tr = json.loads(p_tr.stdout)
        assert tr["video_tracks"] == 1 and tr["audio_tracks"] == 3 and tr["subtitle_tracks"] == 2
        assert tr["zero_copy_tracks"] == 3  # 1V + 2 zero-copy MP4 audios (zho WAV encoded)
        verify_decode_zero_errors(multi_mp4)

        # Verify all 6 tracks and ISO-639-2 language codes via ffprobe!
        p_fp, _ = run_cmd([FFPROBE, "-v", "error", "-show_streams", "-of", "json", multi_mp4])
        fstreams = json.loads(p_fp.stdout)["streams"]
        assert len(fstreams) == 6, f"Expected 6 streams, got {len(fstreams)}"
        a_langs = [s.get("tags", {}).get("language") for s in fstreams if s["codec_type"] == "audio"]
        s_langs = [s.get("tags", {}).get("language") for s in fstreams if s["codec_type"] == "subtitle"]
        assert a_langs == ["eng", "jpn", "zho"], f"Unexpected audio langs: {a_langs}"
        assert s_langs == ["eng", "zho"], f"Unexpected sub langs: {s_langs}"

        # Also benchmark pure zero-copy 5-track pack (1V + 2A + 2S) vs FFmpeg
        zc_mp4 = os.path.join(tmp, "multi_zc.mp4")
        _, dt_zc = run_cmd([
            XUM, "tracks", base_mp4, "-o", zc_mp4,
            "--set-lang", "2:eng", "--add-audio", f"jpn:{alt_jp_mp4}",
            "--add-sub", f"eng:{en_srt}", "--add-sub", f"zho:{zh_srt}"
        ])
        ff_mp4 = os.path.join(tmp, "multi_ff.mp4")
        _, dt_fftr = run_cmd([
            FFMPEG, "-y", "-v", "error", "-i", base_mp4, "-i", alt_jp_mp4, "-i", en_srt, "-i", zh_srt,
            "-map", "0:v:0", "-map", "0:a:0", "-map", "1:a:0", "-map", "2:0", "-map", "3:0",
            "-c:v", "copy", "-c:a", "copy", "-c:s", "mov_text",
            "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=jpn",
            "-metadata:s:s:0", "language=eng", "-metadata:s:s:1", "language=zho",
            "-movflags", "+faststart", ff_mp4
        ])
        print(
            f"[1/6] PASS Zero-Copy Multi-Language Packager (6 tracks: 1V+3A[eng/jpn/zho]+2S[eng/zho]): "
            f"6-track(+WAV)={dt_tr:.1f}ms | 5-track 0-copy xum={dt_zc:.1f}ms vs FFmpeg={dt_fftr:.1f}ms ({dt_fftr/dt_zc:.2f}x faster) | ffprobe verified"
        )

        # ---------------------------------------------------------------------
        # [2/6] Hardware Animated Broadcast Lower-Third Banner (`xum banner`)
        # ---------------------------------------------------------------------
        ban_mp4 = os.path.join(tmp, "lower_third.mp4")
        p_bn, dt_bn = run_cmd([
            XUM, "banner", base_mp4, "-o", ban_mp4,
            "--title", "JANE DOE", "--subtitle", "CHIEF ARCHITECT",
            "--start", "0.3", "--end", "2.2", "--pos", "bl", "--theme", "cyber",
            "--vcodec", "hevc", "--json"
        ])
        bn = json.loads(p_bn.stdout)
        assert bn["frames_encoded"] == 75 and bn["banner_frames"] >= 50 and bn["audio_zero_copy"] is True
        verify_decode_zero_errors(ban_mp4)
        print(
            f"[2/6] PASS Hardware Animated Lower-Third Banner (720p30 75f + 0-copy AAC): "
            f"{dt_bn:.1f}ms ({bn['encode_fps']:.1f} fps, {bn['banner_frames']} overlaid frames, 0 decode errs)"
        )

        # ---------------------------------------------------------------------
        # [3/6] Pure-Xu Broadcast Audio Technical QC (`xum audio-qc`)
        # ---------------------------------------------------------------------
        clean_wav = os.path.join(tmp, "clean_master.wav")
        bad_wav = os.path.join(tmp, "bad_master.wav")
        write_test_wav(clean_wav, freq=440.0, defective=False)
        write_test_wav(bad_wav, freq=440.0, defective=True)

        p_qc1, dt_qc1 = run_cmd([XUM, "audio-qc", clean_wav, "--json"])
        qc1 = json.loads(p_qc1.stdout)
        assert qc1["verdict"] == "PASS" and qc1["clipped_runs"] == 0 and qc1["phase_correlation"] > 0.99

        p_qc2, dt_qc2 = run_cmd([XUM, "audio-qc", bad_wav, "--json"])
        qc2 = json.loads(p_qc2.stdout)
        assert qc2["verdict"] == "FAIL"
        for iss in ("DC_OFFSET", "DIGITAL_CLIPPING", "PHASE_INVERTED"):
            assert iss in qc2["issues"], f"Expected {iss} in {qc2['issues']}"
        print(
            f"[3/6] PASS Pure-Xu Broadcast Audio QC: clean=PASS ({dt_qc1:.1f}ms, crest={qc1['crest_factor_db']:.1f}dB, phase={qc1['phase_correlation']:.2f}) | "
            f"defective=FAIL ({dt_qc2:.1f}ms, caught {qc2['issues']}, clips={qc2['clipped_runs']})"
        )

        # ---------------------------------------------------------------------
        # [4/6] Upgraded Pure-Xu Web Media Studio v2.1.0 (`xum studio`)
        # ---------------------------------------------------------------------
        port = free_port()
        srv = subprocess.Popen(
            [XUM, "studio", tmp, "--addr", f"127.0.0.1:{port}", "--max-requests", "5"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        base_url = f"http://127.0.0.1:{port}"
        ui_ok = False
        for _ in range(30):
            try:
                with urllib.request.urlopen(f"{base_url}/", timeout=2.0) as r:
                    html = r.read().decode("utf-8")
                    assert r.status == 200 and "xum Studio v" in html and "Bitrate SVG" in html
                    ui_ok = True
                    break
            except urllib.error.URLError:
                time.sleep(0.05)
        assert ui_ok, "xum studio v2.1 failed to serve /"

        with urllib.request.urlopen(f"{base_url}/api/health", timeout=2.0) as r:
            hp = json.loads(r.read().decode("utf-8"))
            assert hp["version"] != "" and hp["mcp_tools"] >= 72

        with urllib.request.urlopen(f"{base_url}/api/bitrate?file=lower_third.mp4", timeout=2.0) as r:
            br = json.loads(r.read().decode("utf-8"))
            assert br["avg_kbps"] > 0 and len(br["windows"]) >= 1

        with urllib.request.urlopen(f"{base_url}/api/audio-qc?file=bad_master.wav", timeout=2.0) as r:
            aq = json.loads(r.read().decode("utf-8"))
            assert aq["verdict"] == "FAIL" and aq["clipped_runs"] > 0

        with urllib.request.urlopen(f"{base_url}/api/anomalies?file=lower_third.mp4", timeout=2.0) as r:
            an = json.loads(r.read().decode("utf-8"))
            assert an["frames"] == 75

        srv.wait(timeout=5.0)
        assert srv.returncode == 0
        print(f"[4/6] PASS Pure-Xu Web Media Studio v2.1.0 (127.0.0.1:{port}): SVG UI + /api/bitrate + /api/audio-qc + /api/anomalies verified")

        # ---------------------------------------------------------------------
        # [5/6] System Readiness & Selftest (`xum doctor` v2.1.0 / 72 MCP tools)
        # ---------------------------------------------------------------------
        p_doc, _ = run_cmd([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert doc["ready"] is True and doc["mcp_tools"] >= 72
        p_st, _ = run_cmd([XUM, "selftest", "--json"])
        st = json.loads(p_st.stdout)
        assert st["verdict"] == "PASS" and st["passed"] == 7
        print(f"[5/6] PASS xum doctor + selftest: version={doc['version']} gpu='{doc['gpu_device']}' mcp_tools={doc['mcp_tools']} selftest={st['passed']}/{st['total']}")

        # ---------------------------------------------------------------------
        # [6/6] 72-Tool MCP Server (`xum_tracks_list` & `xum_audio_qc` RPC)
        # ---------------------------------------------------------------------
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_tracks_list", "arguments": {"input": multi_mp4}
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_audio_qc", "arguments": {"input": bad_wav}
            }}),
        ]) + "\n"
        p_mcp, _ = run_cmd([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        lines = [ln for ln in p_mcp.stdout.splitlines() if ln.strip()]
        assert len(lines) == 4
        tools = json.loads(lines[1])["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert len(tools) >= 72, f"Expected >=72 MCP tools, got {len(tools)}"
        for req_t in ("xum_tracks", "xum_tracks_list", "xum_banner", "xum_audio_qc"):
            assert req_t in tool_names, f"Missing MCP tool {req_t}"
        m_tl = json.loads(json.loads(lines[2])["result"]["content"][0]["text"])
        m_aq = json.loads(json.loads(lines[3])["result"]["content"][0]["text"])
        assert m_tl["audio_tracks"] == 3 and m_tl["subtitle_tracks"] == 2
        assert m_aq["verdict"] == "FAIL" and m_aq["clipped_runs"] > 0
        print(f"[6/6] PASS 72-Tool MCP Server: {len(tools)} tools verified | xum_tracks_list & xum_audio_qc RPC passed")
        print("=== ALL 6/6 MILESTONE 20 (v2.1.0) CHECKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
