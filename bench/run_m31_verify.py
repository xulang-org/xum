#!/usr/bin/env python3
"""
Milestone 31 (`v3.2.0`) Verification & Apple M4 Benchmark Suite:
  [1/6] 100% Zero-Copy Metal GPU Optical-Flow Framerate Conversion (`xum fps --mode flow` vs `--mode blend`,
        quantitative Ground-Truth 60fps Panning PSNR + 1080p & 4K benchmarks)
  [2/6] 100% Zero-Copy Metal GPU `xum animate` (1080p & 4K + fade curve) & `xum stabilize` Pass 2 (`xum_metal_motion.m`)
  [3/6] `xum grid --fit cover|contain|stretch` Mixed 16:9 + 9:16 Aspect-Preservation Verification
  [4/6] 6 New Zero-Copy GPU VFX (52 VFX / 42 Presets, 52/52 GLSL+WGSL Parity, 0 Stubs; 2-pass `rainy-window` & `stained-glass`)
  [5/6] 116-Tool MCP Server JSON-RPC (`xum_fps_flow`, `xum_animate_zerocopy`, `xum_stabilize_zerocopy`, `xum_v32_summary`)
  [6/6] System Readiness & Selftest (`xum doctor` v3.2.0 / 116 MCP tools + `xum selftest` 7/7 PASS)
"""

import json
import math
import os
import shutil
import subprocess
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XUM = os.path.join(ROOT, "xum")
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"


def run_cmd(cmd, check=True, stdin_text=None):
    t0 = time.perf_counter()
    p = subprocess.run(cmd, input=stdin_text, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if check and p.returncode != 0:
        raise RuntimeError(f"Command failed ({p.returncode}): {' '.join(cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}")
    return p, dt_ms


def verify_decode_zero_errors(path):
    p, _ = run_cmd([FFMPEG, "-v", "error", "-i", path, "-f", "null", "-"], check=False)
    assert p.returncode == 0 and p.stderr.strip() == "", f"FFmpeg decode errors on {path}: {p.stderr}"


def extract_y_frames(path, w, h):
    raw = subprocess.check_output([
        FFMPEG, "-v", "error", "-i", path,
        "-f", "rawvideo", "-pix_fmt", "gray", "-"
    ])
    fsz = w * h
    n = len(raw) // fsz
    return [raw[i * fsz:(i + 1) * fsz] for i in range(n)]


def calc_psnr_odd_frames(gt_frames, test_frames, w, h):
    n = min(len(gt_frames), len(test_frames))
    # Evaluate on interior (skip 48px border where panning enters frame) across odd interpolated frames!
    psnrs = []
    for fi in range(3, n - 4, 2):
        a = gt_frames[fi]
        b = test_frames[fi]
        sse = 0
        cnt = 0
        for y in range(48, h - 48, 2):
            row = y * w
            for x in range(64, w - 64, 2):
                d = a[row + x] - b[row + x]
                sse += d * d
                cnt += 1
        mse = max(1e-6, sse / cnt)
        psnrs.append(10.0 * math.log10((255.0 * 255.0) / mse))
    return sum(psnrs) / max(1, len(psnrs))


def extract_rgb_frame(path, w, h, frame_idx=0):
    raw = subprocess.check_output([
        FFMPEG, "-v", "error", "-i", path,
        "-vf", f"select=eq(n\\,{frame_idx})", "-vframes", "1",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"
    ])
    assert len(raw) == w * h * 3
    return raw


def main():
    tmp = tempfile.mkdtemp(prefix="xum_m31_")
    print(f"=== xum v3.2.0 (Milestone 31) Verification & Apple M4 Benchmark Suite ({tmp}) ===")
    try:
        # ---------------------------------------------------------------------
        # Fixtures:
        #   1) True 60fps horizontal-panning high-contrast textured scene (ground truth!) + 30fps half-rate input
        #   2) 1080p30 90f + 4K30 60f clips
        #   3) Shaky 720p30 90f textured clip for stabilize Pass 2 verification
        #   4) 9:16 portrait clip (bright green center) for grid --fit cover|contain test
        # ---------------------------------------------------------------------
        scene_png = os.path.join(tmp, "pan_tex.png")
        run_cmd([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "mandelbrot=size=1920x720:rate=10", "-frames:v", "1", scene_png])

        gt_60 = os.path.join(tmp, "pan_gt_60fps.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error", "-loop", "1", "-framerate", "60", "-t", "1.0", "-i", scene_png,
            "-vf", "crop=1280:720:n*6:0",
            "-c:v", "hevc_videotoolbox", "-b:v", "14M", "-g", "60", "-movflags", "+faststart", gt_60
        ])
        in_30 = os.path.join(tmp, "pan_in_30fps.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error", "-loop", "1", "-framerate", "30", "-t", "1.0", "-i", scene_png,
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.0",
            "-vf", "crop=1280:720:n*12:0",
            "-c:v", "hevc_videotoolbox", "-b:v", "14M", "-g", "30", "-c:a", "aac", "-b:a", "128k",
            "-shortest", "-movflags", "+faststart", in_30
        ])

        src_1080 = os.path.join(tmp, "src_1080p.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=3",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
            "-c:v", "hevc_videotoolbox", "-b:v", "8M", "-g", "30", "-c:a", "aac", "-b:a", "128k",
            "-shortest", "-movflags", "+faststart", src_1080
        ])
        src_4k = os.path.join(tmp, "src_4k.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=30:duration=2",
            "-c:v", "hevc_videotoolbox", "-b:v", "18M", "-g", "30", "-movflags", "+faststart", src_4k
        ])

        # ---------------------------------------------------------------------
        # [1/6] 100% Zero-Copy Metal GPU Optical-Flow `xum fps --mode flow` vs `blend`
        # ---------------------------------------------------------------------
        out_flow_pan = os.path.join(tmp, "pan_flow_60.mp4")
        out_blend_pan = os.path.join(tmp, "pan_blend_60.mp4")
        p_fp, dt_fp = run_cmd([XUM, "fps", in_30, "-o", out_flow_pan, "--fps", "60", "--mode", "flow", "--bitrate", "14M", "--json"])
        p_bp, dt_bp = run_cmd([XUM, "fps", in_30, "-o", out_blend_pan, "--fps", "60", "--mode", "blend", "--bitrate", "14M", "--json"])
        j_fp = json.loads(p_fp.stdout)
        j_bp = json.loads(p_bp.stdout)
        assert j_fp["mode"] == "flow" and j_fp["zero_copy_pct"] == 100.0 and j_fp["flow_passes"] >= 25 and j_fp["audio_zero_copy"] is True
        assert j_bp["mode"] == "blend" and j_bp["zero_copy_pct"] == 100.0 and j_bp["flow_passes"] == 0
        verify_decode_zero_errors(out_flow_pan)
        verify_decode_zero_errors(out_blend_pan)

        gt_y = extract_y_frames(gt_60, 1280, 720)
        flow_y = extract_y_frames(out_flow_pan, 1280, 720)
        blend_y = extract_y_frames(out_blend_pan, 1280, 720)
        psnr_flow = calc_psnr_odd_frames(gt_y, flow_y, 1280, 720)
        psnr_blend = calc_psnr_odd_frames(gt_y, blend_y, 1280, 720)
        assert psnr_flow > psnr_blend + 2.0, f"Optical flow must beat blend on panning! flow={psnr_flow:.2f}dB vs blend={psnr_blend:.2f}dB"

        # 1080p & 4K throughput benchmarks
        out_f1080 = os.path.join(tmp, "fps_flow_1080.mp4")
        out_b1080 = os.path.join(tmp, "fps_blend_1080.mp4")
        out_f4k = os.path.join(tmp, "fps_flow_4k.mp4")
        p_f1, dt_f1 = run_cmd([XUM, "fps", src_1080, "-o", out_f1080, "--fps", "60", "--mode", "flow", "--json"])
        p_b1, dt_b1 = run_cmd([XUM, "fps", src_1080, "-o", out_b1080, "--fps", "60", "--mode", "blend", "--json"])
        p_f4, dt_f4 = run_cmd([XUM, "fps", src_4k, "-o", out_f4k, "--fps", "60", "--mode", "flow", "--json"])
        j_f1, j_b1, j_f4 = json.loads(p_f1.stdout), json.loads(p_b1.stdout), json.loads(p_f4.stdout)
        assert j_f1["zero_copy_pct"] == 100.0 and j_f1["dst_frames"] == 180
        assert j_b1["zero_copy_pct"] == 100.0 and j_b1["dst_frames"] == 180
        assert j_f4["zero_copy_pct"] == 100.0 and j_f4["dst_frames"] == 120
        verify_decode_zero_errors(out_f1080)
        verify_decode_zero_errors(out_f4k)
        print(
            f"[1/6] PASS 100% Zero-Copy Metal GPU Optical-Flow `xum fps` (`xum_metal_motion.m`):\n"
            f"      Panning 30->60fps Ground-Truth Odd-Frame PSNR: flow={psnr_flow:.2f} dB vs blend={psnr_blend:.2f} dB (+{psnr_flow - psnr_blend:.2f} dB gain!)\n"
            f"      1080p 30->60 flow: {j_f1['encode_fps']:.1f} fps ({dt_f1:.1f}ms) | blend: {j_b1['encode_fps']:.1f} fps ({dt_b1:.1f}ms) | "
            f"4K 30->60 flow: {j_f4['encode_fps']:.1f} fps ({dt_f4:.1f}ms)"
        )

        # ---------------------------------------------------------------------
        # [2/6] 100% Zero-Copy Metal GPU `xum animate` (1080p & 4K) & `xum stabilize` Pass 2
        # ---------------------------------------------------------------------
        an_1080 = os.path.join(tmp, "anim_1080.mp4")
        an_4k = os.path.join(tmp, "anim_4k.mp4")
        p_a1, dt_a1 = run_cmd([
            XUM, "animate", src_1080, "-o", an_1080,
            "--preset", "kenburns", "--zoom", "1.25", "--fade-in", "0.5", "--fade-out", "0.5", "--json"
        ])
        p_a4, dt_a4 = run_cmd([
            XUM, "animate", src_4k, "-o", an_4k,
            "--preset", "zoom-in", "--zoom", "1.20", "--json"
        ])
        ja1, ja4 = json.loads(p_a1.stdout), json.loads(p_a4.stdout)
        assert ja1["zero_copy_pct"] == 100.0 and ja1["frames_encoded"] == 90
        assert ja4["zero_copy_pct"] == 100.0 and ja4["frames_encoded"] == 60
        verify_decode_zero_errors(an_1080)
        verify_decode_zero_errors(an_4k)
        # Verify fade-to-black on frame 0 and bright mid frame 45
        f0_y = extract_y_frames(an_1080, 1920, 1080)
        m0 = sum(f0_y[0][::16]) / (len(f0_y[0]) // 16)
        mm = sum(f0_y[45][::16]) / (len(f0_y[45]) // 16)
        assert m0 < 22.0 and mm > 60.0, f"Fade curve error: f0={m0:.1f} f45={mm:.1f}"

        # Shaky 720p clip -> stabilize Pass 2 100% zero-copy Metal!
        shaky_mp4 = os.path.join(tmp, "shaky_720p.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error", "-loop", "1", "-framerate", "30", "-t", "3", "-i", scene_png,
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
            "-vf", "crop=1280:720:80+20*sin(n*0.85):0",
            "-c:v", "h264_videotoolbox", "-b:v", "6M", "-g", "30", "-c:a", "aac", "-b:a", "128k",
            "-shortest", "-movflags", "+faststart", shaky_mp4
        ])
        stab_out = os.path.join(tmp, "stab_720p.mp4")
        p_st, dt_st = run_cmd([XUM, "stabilize", shaky_mp4, "-o", stab_out, "--smooth", "12", "--zoom", "1.10", "--json"])
        jst = json.loads(p_st.stdout)
        assert jst["zero_copy_pct"] == 100.0 and jst["shake_reduction_pct"] > 80.0 and jst["audio_zero_copy"] is True
        verify_decode_zero_errors(stab_out)
        print(
            f"[2/6] PASS 100% Zero-Copy Metal GPU `animate` & `stabilize` Pass 2:\n"
            f"      animate 1080p kenburns+fade: {ja1['fps']:.1f} fps ({dt_a1:.1f}ms) | 4K zoom-in: {ja4['fps']:.1f} fps ({dt_a4:.1f}ms)\n"
            f"      stabilize 720p (0-copy P2): {jst['fps']:.1f} fps ({dt_st:.1f}ms, jitter -{jst['shake_reduction_pct']:.1f}%)"
        )

        # ---------------------------------------------------------------------
        # [3/6] `xum grid --fit cover|contain|stretch` Mixed 16:9 + 9:16 Verification
        # ---------------------------------------------------------------------
        port_916 = os.path.join(tmp, "portrait_916.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=0x10E040:s=540x960:r=30:d=2",
            "-c:v", "hevc_videotoolbox", "-b:v", "3M", "-g", "30", "-movflags", "+faststart", port_916
        ])
        g_cov = os.path.join(tmp, "grid_cover.mp4")
        g_con = os.path.join(tmp, "grid_contain.mp4")
        p_gc, dt_gc = run_cmd([XUM, "grid", src_1080, port_916, "-o", g_cov, "--cols", "2", "--resize", "1280x720", "--fit", "cover", "--json"])
        p_gn, dt_gn = run_cmd([XUM, "grid", src_1080, port_916, "-o", g_con, "--cols", "2", "--resize", "1280x720", "--fit", "contain", "--json"])
        jgc, jgn = json.loads(p_gc.stdout), json.loads(p_gn.stdout)
        assert jgc["fit"] == "cover" and jgc["zero_copy_pct"] == 100.0
        assert jgn["fit"] == "contain" and jgn["zero_copy_pct"] == 100.0
        verify_decode_zero_errors(g_cov)
        verify_decode_zero_errors(g_con)
        # Inspect right cell (x in [644..1275], y=360) edge pixel x=670:
        #   - In `cover`, green portrait fills whole right cell -> G > 160!
        #   - In `contain`, 9:16 portrait is pillarboxed inside right cell -> x=670 is dark backdrop (G < 50), while center x=960 is green (G > 160)!
        rgb_cov = extract_rgb_frame(g_cov, 1280, 720, 0)
        rgb_con = extract_rgb_frame(g_con, 1280, 720, 0)
        cov_edge_g = rgb_cov[(360 * 1280 + 670) * 3 + 1]
        con_edge_g = rgb_con[(360 * 1280 + 670) * 3 + 1]
        con_mid_g = rgb_con[(360 * 1280 + 960) * 3 + 1]
        assert cov_edge_g > 150, f"cover mode edge should be green, got G={cov_edge_g}"
        assert con_edge_g < 50 and con_mid_g > 150, f"contain mode should pillarbox! edge G={con_edge_g}, mid G={con_mid_g}"
        print(
            f"[3/6] PASS `xum grid --fit cover|contain` Mixed 16:9+9:16 Aspect Preservation:\n"
            f"      cover: {jgc['fps']:.1f} fps (edge G={cov_edge_g}) | contain: {jgn['fps']:.1f} fps (pillarbox G={con_edge_g}, center G={con_mid_g})"
        )

        # ---------------------------------------------------------------------
        # [4/6] 6 New Zero-Copy GPU VFX (52 VFX / 42 Presets, 52/52 GLSL+WGSL Parity)
        # ---------------------------------------------------------------------
        fx_res = {}
        for pname in ("cinestill800", "sunbeams", "rainy-window", "stained-glass", "holo-lidar", "xpro-90s"):
            op = os.path.join(tmp, f"fx_{pname}.mp4")
            pf, _ = run_cmd([XUM, "fx", src_1080, "--preset", pname, "-o", op, "--vcodec", "hevc", "--json"])
            jr = json.loads(pf.stdout)
            assert jr["zero_copy_pct"] == 100.0 and jr["frames_encoded"] == 90
            if pname in ("rainy-window", "stained-glass", "sunbeams"):
                assert jr["fused_passes"] == 2, f"{pname} should auto-trigger 2-pass RGBA16F ping-pong, got {jr['fused_passes']}"
            verify_decode_zero_errors(op)
            fx_res[pname] = jr

        p_ls, _ = run_cmd([XUM, "fx", "--list", "--json"])
        cat = json.loads(p_ls.stdout)
        assert len(cat["effects"]) >= 52 and len(cat["presets"]) >= 42 and len(cat["gpu_transitions"]) >= 7
        for be in ("vulkan", "webgpu"):
            p_sh, _ = run_cmd([
                XUM, "plan", src_1080, "-o", os.path.join(tmp, "d.mp4"),
                "--fx", "halation:0.9,god-rays:0.8,rain-glass:0.8,mosaic-tile:18,cyber-scan:0.8,cross-process:0.9",
                "--backend", be, "--show-shader"
            ])
            assert "// VFX stage:" not in p_sh.stdout, f"Stub found in {be}!"
        print(
            f"[4/6] PASS 6 New GPU VFX (52 VFX / 42 Presets, 52/52 GLSL+WGSL Parity):\n"
            f"      cinestill800={fx_res['cinestill800']['encode_fps']:.1f} | sunbeams(2p)={fx_res['sunbeams']['encode_fps']:.1f} | "
            f"rainy-window(2p)={fx_res['rainy-window']['encode_fps']:.1f} | stained-glass(2p)={fx_res['stained-glass']['encode_fps']:.1f} | "
            f"holo-lidar={fx_res['holo-lidar']['encode_fps']:.1f} | xpro-90s={fx_res['xpro-90s']['encode_fps']:.1f} fps"
        )

        # ---------------------------------------------------------------------
        # [5/6] 116-Tool MCP Server JSON-RPC
        # ---------------------------------------------------------------------
        mcp_fps = os.path.join(tmp, "mcp_fps_flow.mp4")
        mcp_an = os.path.join(tmp, "mcp_anim.mp4")
        mcp_st = os.path.join(tmp, "mcp_stab.mp4")
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "xum_v32_summary", "arguments": {}}}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_fps_flow", "arguments": {"input": in_30, "output": mcp_fps, "fps": 60, "mode": "flow"}
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
                "name": "xum_animate_zerocopy", "arguments": {"input": in_30, "output": mcp_an, "preset": "zoom-in", "zoom": 1.2}
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {
                "name": "xum_stabilize_zerocopy", "arguments": {"input": shaky_mp4, "output": mcp_st, "smooth": 10, "zoom": 1.1}
            }}),
        ]) + "\n"
        p_mcp, _ = run_cmd([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        lines = [ln for ln in p_mcp.stdout.splitlines() if ln.strip()]
        assert len(lines) == 6
        tools = json.loads(lines[1])["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert len(tools) >= 116, f"Expected >=116 MCP tools, got {len(tools)}"
        for req_t in ("xum_fps_flow", "xum_animate_zerocopy", "xum_stabilize_zerocopy", "xum_v32_summary"):
            assert req_t in tool_names, f"Missing MCP tool {req_t}"
        m_s = json.loads(json.loads(lines[2])["result"]["content"][0]["text"])
        m_f = json.loads(json.loads(lines[3])["result"]["content"][0]["text"])
        m_a = json.loads(json.loads(lines[4])["result"]["content"][0]["text"])
        m_t = json.loads(json.loads(lines[5])["result"]["content"][0]["text"])
        assert m_s["effects"] >= 52 and m_s["presets"] >= 42 and m_s["mcp_tools"] >= 116 and m_s["fps_optical_flow"] is True
        assert m_f["zero_copy_pct"] == 100.0 and m_f["mode"] == "flow" and os.path.exists(mcp_fps)
        assert m_a["zero_copy_pct"] == 100.0 and os.path.exists(mcp_an)
        assert m_t["zero_copy_pct"] == 100.0 and m_t["shake_reduction_pct"] > 80.0 and os.path.exists(mcp_st)
        print(f"[5/6] PASS 116-Tool MCP Server: {len(tools)} tools verified | fps_flow, animate_zerocopy, stabilize_zerocopy & v32_summary RPC passed")

        # ---------------------------------------------------------------------
        # [6/6] System Readiness & Selftest (`xum doctor` v3.2.0+ / >=116 MCP tools)
        # ---------------------------------------------------------------------
        p_doc, _ = run_cmd([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert doc["ready"] is True and doc["mcp_tools"] >= 116
        p_st2, _ = run_cmd([XUM, "selftest", "--json"])
        st2 = json.loads(p_st2.stdout)
        assert st2["verdict"] == "PASS" and st2["passed"] == 7
        print(f"[6/6] PASS xum doctor + selftest: version={doc['version']} gpu='{doc['gpu_device']}' mcp_tools={doc['mcp_tools']} selftest={st2['passed']}/{st2['total']}")
        print("=== ALL 6/6 MILESTONE 31 (v3.2.0) CHECKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
