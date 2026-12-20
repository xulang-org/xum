#!/usr/bin/env python3
"""Milestone 23 (v2.4.0) Comprehensive Verification & Apple Silicon Benchmark Suite:
  [1/6] Hardware Auto Color-Match & 33^3 Adobe .cube 3D LUT Engine (`xum colormatch`, 1-pass zero-copy Metal)
  [2/6] Hardware Animated Word-by-Word Viral Karaoke Captions (`xum captions`, SDF pill + 0-copy audio)
  [3/6] Pure-Xu Live HTTP/HLS/CMAF Stream Health & RFC 8216 Conformance Auditor (`xum stream-check`)
  [4/6] System Readiness & Selftest (`xum doctor` v2.4.0 / 84 MCP tools + `xum selftest`)
  [5/6] 84-Tool MCP Server JSON-RPC (`xum_capabilities`, `xum_stream_check`, `xum_colormatch` live RPC)
  [6/6] CLI Version & Metadata Integrity Check
"""

import json
import os
import shutil
import socket
import subprocess
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XUM = os.path.join(ROOT, "xum")
FFMPEG = "/opt/homebrew/bin/ffmpeg"


def run_cmd(cmd, stdin_text=None, check=True):
    t0 = time.perf_counter()
    p = subprocess.run(cmd, input=stdin_text, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    dt = (time.perf_counter() - t0) * 1000.0
    if check and p.returncode != 0:
        raise RuntimeError(f"Command failed ({p.returncode}): {' '.join(cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}")
    return p, dt


def verify_decode_zero_errors(path):
    p, _ = run_cmd([FFMPEG, "-v", "error", "-i", path, "-f", "null", "-"])
    assert p.stderr.strip() == "", f"FFmpeg decode errors on {path}:\n{p.stderr}"


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    tmp = tempfile.mkdtemp(prefix="xum_m23_")
    try:
        print(f"=== xum v2.4.0 (Milestone 23) Verification & Benchmark Suite ({tmp}) ===")

        # ---------------------------------------------------------------------
        # [1/6] Hardware Auto Color-Match & 33^3 .cube 3D LUT (`xum colormatch`)
        # ---------------------------------------------------------------------
        base_mp4 = os.path.join(tmp, "base.mp4")
        cool_mp4 = os.path.join(tmp, "cam_b_cool.mp4")
        warm_mp4 = os.path.join(tmp, "cam_a_warm.mp4")
        run_cmd([XUM, "generate", "--pattern", "bars", "--resize", "1280x720",
                 "--fps", "30", "--duration", "2.0", "--tone", "440", "--vcodec", "h264", "-o", base_mp4])
        # Synthesize mismatched multi-cam shots: cool dark Camera B vs warm bright Camera A
        run_cmd([XUM, "run", base_mp4, "-o", cool_mp4, "--vcodec", "h264",
                 "--temp", "-0.65", "--tint", "-0.25", "--exposure", "-0.45", "--contrast", "0.85"])
        run_cmd([XUM, "run", base_mp4, "-o", warm_mp4, "--vcodec", "h264",
                 "--temp", "0.65", "--tint", "0.20", "--exposure", "0.35", "--contrast", "1.12"])

        lut_cube = os.path.join(tmp, "match_33.cube")
        matched_mp4 = os.path.join(tmp, "cam_b_matched.mp4")
        p_cm, dt_cm = run_cmd([
            XUM, "colormatch", cool_mp4, "--ref", warm_mp4,
            "--export-lut", lut_cube, "--strength", "1.0", "--vcodec", "h264",
            "-o", matched_mp4, "--json"
        ])
        cm = json.loads(p_cm.stdout)
        assert cm["lut_size"] == 33 and os.path.exists(lut_cube)
        assert cm["zero_copy_pct"] == 100.0 and cm["frames_encoded"] >= 58
        assert cm["after_lab_dist"] < cm["before_lab_dist"], f"Color match did not converge: {cm}"
        assert cm["improvement_pct"] >= 40.0, f"Expected >=40% Lab improvement, got {cm['improvement_pct']}"
        verify_decode_zero_errors(matched_mp4)

        # Verify valid 33^3 Adobe .cube LUT format (35,937 triplets)
        with open(lut_cube, "r", encoding="utf-8") as f:
            cube_lines = [ln.strip() for ln in f if ln.strip() and not ln.startswith(("TITLE", "DOMAIN_", "LUT_3D_SIZE", "#"))]
        assert len(cube_lines) == 33 * 33 * 33, f"Expected 35937 LUT entries, got {len(cube_lines)}"

        # Also verify still PNG reference color matching (--ref ref.png -> LUT-only export)
        ref_png_dir = os.path.join(tmp, "ref_frames")
        run_cmd([XUM, "frames", warm_mp4, "-o", ref_png_dir, "--keyframes", "--max-frames", "1"])
        ref_png = sorted(os.listdir(ref_png_dir))[0]
        ref_png_path = os.path.join(ref_png_dir, ref_png)
        still_cube = os.path.join(tmp, "from_png.cube")
        p_cm2, dt_cm2 = run_cmd([
            XUM, "colormatch", cool_mp4, "--ref", ref_png_path,
            "--export-lut", still_cube, "--lut-size", "17", "--json"
        ])
        cm2 = json.loads(p_cm2.stdout)
        assert cm2["lut_size"] == 17 and os.path.exists(still_cube) and cm2["before_lab_dist"] > 0.2
        print(
            f"[1/6] PASS Hardware Auto Color-Match (`xum colormatch`): Lab dist {cm['before_lab_dist']:.3f} -> "
            f"{cm['after_lab_dist']:.3f} (-{cm['improvement_pct']:.1f}%) | 33^3 .cube + 100% 0-copy Metal "
            f"({cm['frames_encoded']}f @ {cm['encode_fps']:.1f} fps, {dt_cm:.1f}ms) | PNG-ref 17^3 LUT={dt_cm2:.1f}ms"
        )

        # ---------------------------------------------------------------------
        # [2/6] Hardware Animated Word-by-Word Karaoke Captions (`xum captions`)
        # ---------------------------------------------------------------------
        cap_src = os.path.join(tmp, "cap_src.mp4")
        run_cmd([XUM, "generate", "--pattern", "gradient", "--resize", "1280x720",
                 "--fps", "30", "--duration", "3.0", "--tone", "523.25", "--vcodec", "h264", "-o", cap_src])
        cap_srt = os.path.join(tmp, "viral.srt")
        with open(cap_srt, "w", encoding="utf-8") as f:
            f.write(
                "1\n00:00:00,200 --> 00:00:01,500\nXUM ENGINE RUNS ON METAL GPU\n\n"
                "2\n00:00:01,600 --> 00:00:02,800\nZERO COPY MULTIMEDIA AT 200 FPS\n"
            )
        cap_out = os.path.join(tmp, "viral_captions.mp4")
        p_cap, dt_cap = run_cmd([
            XUM, "captions", cap_src, "--sub", cap_srt,
            "--theme", "viral", "--pos", "bottom", "--words-per-line", "4",
            "--vcodec", "h264", "-o", cap_out, "--json"
        ])
        cap = json.loads(p_cap.stdout)
        assert cap["words_count"] == 12 and cap["chunks_count"] == 4
        assert cap["frames_encoded"] >= 88 and cap["captioned_frames"] >= 70
        assert cap["audio_zero_copy"] is True
        verify_decode_zero_errors(cap_out)
        print(
            f"[2/6] PASS Hardware Karaoke Captions (`xum captions`): {cap['words_count']} words/{cap['chunks_count']} chunks, "
            f"{cap['captioned_frames']}/{cap['frames_encoded']}f @ {cap['encode_fps']:.1f} fps ({dt_cap:.1f}ms, 0-copy AAC) | 0 errs"
        )

        # ---------------------------------------------------------------------
        # [3/6] Pure-Xu Live HTTP/HLS/CMAF Stream Health Auditor (`xum stream-check`)
        # ---------------------------------------------------------------------
        hls_dir = os.path.join(tmp, "hls_pkg")
        run_cmd([XUM, "package", base_mp4, "-o", hls_dir,
                 "--ladder", "720p:2M,480p:1M", "--seg-sec", "1.0", "--vcodec", "h264"])
        port = free_port()
        srv = subprocess.Popen(
            [XUM, "serve", "--http", hls_dir, "--addr", f"127.0.0.1:{port}"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            # Wait briefly for kqueue listener
            ready_http = False
            for _ in range(30):
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        ready_http = True
                        break
                except OSError:
                    time.sleep(0.05)
            assert ready_http, "xum serve --http failed to bind"

            live_url = f"http://127.0.0.1:{port}/master.m3u8"
            p_sc, dt_sc = run_cmd([XUM, "stream-check", live_url, "--max-segments", "4", "--json"])
            sc = json.loads(p_sc.stdout)
            assert sc["verdict"] == "PASS", f"Expected PASS on live CMAF HLS, got {sc}"
            assert sc["playlist_type"] == "master" and sc["is_http"] is True
            assert sc["variants_count"] >= 2 and sc["failed_requests"] == 0 and sc["total_bytes"] > 10000
            for v in sc["variants"]:
                assert v["init_ok"] is True and v["segments_ok"] == v["segments_checked"] and v["is_cmaf"] is True
        finally:
            srv.terminate()
            try:
                srv.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                srv.kill()

        # Negative RFC 8216 conformance test: TARGETDURATION overrun + missing 404 segment -> FAIL
        bad_m3u = os.path.join(tmp, "broken.m3u8")
        with open(bad_m3u, "w", encoding="utf-8") as f:
            f.write("#EXTM3U\n#EXT-X-VERSION:7\n#EXT-X-TARGETDURATION:2\n#EXTINF:4.500,\nmissing_seg.m4s\n#EXT-X-ENDLIST\n")
        p_bad, dt_bad = run_cmd([XUM, "stream-check", bad_m3u, "--json"])
        bad = json.loads(p_bad.stdout)
        assert bad["verdict"] == "FAIL" and bad["failed_requests"] >= 1 and len(bad["errors"]) >= 2
        print(
            f"[3/6] PASS Pure-Xu Live HLS/CMAF Stream-Check: live HTTP PASS ({sc['variants_count']} variants, "
            f"{sc['total_requests']} reqs, avg TTFB={sc['avg_ttfb_ms']:.2f}ms, {sc['throughput_mbps']:.1f} Mbps, {dt_sc:.1f}ms) | "
            f"corrupt RFC 8216 FAIL caught ({len(bad['errors'])} errs, {dt_bad:.1f}ms)"
        )

        # ---------------------------------------------------------------------
        # [4/6] System Readiness & Selftest (`xum doctor` v2.4.0 / 84 MCP tools)
        # ---------------------------------------------------------------------
        p_doc, _ = run_cmd([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert doc["ready"] is True and doc["mcp_tools"] >= 84
        p_st, _ = run_cmd([XUM, "selftest", "--json"])
        st = json.loads(p_st.stdout)
        assert st["verdict"] == "PASS" and st["passed"] == 7
        print(f"[4/6] PASS xum doctor + selftest: version={doc['version']} gpu='{doc['gpu_device']}' mcp_tools={doc['mcp_tools']} selftest={st['passed']}/{st['total']}")

        # ---------------------------------------------------------------------
        # [5/6] 84-Tool MCP Server (`xum_capabilities`, `xum_stream_check`, `xum_colormatch`)
        # ---------------------------------------------------------------------
        mcp_lut = os.path.join(tmp, "mcp_match.cube")
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "xum_capabilities", "arguments": {}}}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_stream_check", "arguments": {"target": os.path.join(hls_dir, "master.m3u8")}
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
                "name": "xum_colormatch", "arguments": {"input": cool_mp4, "ref": warm_mp4, "export_lut": mcp_lut}
            }}),
        ]) + "\n"
        p_mcp, _ = run_cmd([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        lines = [ln for ln in p_mcp.stdout.splitlines() if ln.strip()]
        assert len(lines) == 5
        tools = json.loads(lines[1])["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert len(tools) >= 84, f"Expected >=84 MCP tools, got {len(tools)}"
        for req_t in ("xum_colormatch", "xum_captions", "xum_stream_check", "xum_capabilities"):
            assert req_t in tool_names, f"Missing MCP tool {req_t}"
        m_cap = json.loads(json.loads(lines[2])["result"]["content"][0]["text"])
        m_sc = json.loads(json.loads(lines[3])["result"]["content"][0]["text"])
        m_cm = json.loads(json.loads(lines[4])["result"]["content"][0]["text"])
        assert m_cap["version"] != "" and m_cap["mcp_tools"] >= 84
        assert m_sc["verdict"] == "PASS" and m_sc["variants_count"] >= 2
        assert m_cm["lut_size"] == 33 and os.path.exists(mcp_lut)
        print(f"[5/6] PASS 84-Tool MCP Server: {len(tools)} tools verified | xum_capabilities, xum_stream_check & xum_colormatch RPC passed")

        # ---------------------------------------------------------------------
        # [6/6] CLI Version Check
        # ---------------------------------------------------------------------
        p_ver, _ = run_cmd([XUM, "version"])
        assert "xum " in p_ver.stdout
        print(f"[6/6] PASS CLI Version: {p_ver.stdout.strip()}")
        print("=== ALL 6/6 MILESTONE 23 (v2.4.0) CHECKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
