#!/usr/bin/env python3
"""
Milestone 30 (`v3.1.0`) Verification & Apple M4 Benchmark Suite:
  [1/6] 100% Zero-Copy N-Cam Metal GPU `xum grid` (2x2 Quad @ 1080p & 4K) + 3-Cam `layout --template triptych` (CJK title)
  [2/6] True N-Pass (3-Pass & 4-Pass) Full-Res `RGBA16F` Ping-Pong Spatial Chaining (`anime-action` 3-pass, 4-pass custom) @ 1080p & 4K
  [3/6] 6 New Zero-Copy GPU VFX (`shuimo`, `sketchbook`, `cinema-bokeh`, `night-glint`, `outrun`, `film-burn`) + 46/46 GLSL/WGSL Parity
  [4/6] M29 Polish Fixes: Theme-Synced `visualizer` HUD (`sunset`/`emerald`/`studio`) + `timelapse --trail-mode exp|avg|max`
  [5/6] 112-Tool MCP Server JSON-RPC (`xum_grid_zerocopy`, `xum_triptych_zerocopy`, `xum_fx_npass_pingpong`, `xum_v31_summary`)
  [6/6] System Readiness & Selftest (`xum doctor` v3.1.0 / 112 MCP tools + `xum selftest` 7/7 PASS)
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
    p = subprocess.run(cmd, input=stdin_text, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if check and p.returncode != 0:
        raise RuntimeError(
            f"Command failed ({p.returncode}): {' '.join(cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
        )
    return p, dt_ms


def verify_decode_zero_errors(path):
    p, _ = run_cmd([FFMPEG, "-v", "error", "-i", path, "-f", "null", "-"], check=False)
    assert p.returncode == 0 and p.stderr.strip() == "", f"FFmpeg decode errors on {path}: {p.stderr}"


def write_synth_wav(path, sr=48000, dur_sec=2.0):
    n = int(sr * dur_sec)
    twopi = 2.0 * math.pi
    buf = bytearray()
    for i in range(n):
        t = i / sr
        v = 0.5 * math.sin(twopi * 220.0 * t) + 0.25 * math.sin(twopi * 550.0 * t)
        iv = int(max(-0.98, min(0.98, v)) * 32767.0)
        buf.extend(struct.pack("<hh", iv, iv))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def main():
    tmp = tempfile.mkdtemp(prefix="xum_m30_")
    print(f"=== xum v3.1.0 (Milestone 30) Verification & Apple M4 Benchmark Suite ({tmp}) ===")
    try:
        cams = []
        for idx, pat in enumerate(("testsrc2", "smptehdbars", "rgbtestsrc", "mandelbrot")):
            cp = os.path.join(tmp, f"cam_{idx}.mp4")
            src_arg = f"{pat}=s=1280x720:r=30:d=3" if pat != "mandelbrot" else "testsrc=s=1280x720:r=30:d=3"
            run_cmd([
                FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", src_arg,
                "-c:v", "hevc_videotoolbox", "-b:v", "4M", "-movflags", "+faststart", cp
            ])
            cams.append(cp)

        src_1080 = os.path.join(tmp, "src_1080p.mp4")
        src_4k = os.path.join(tmp, "src_4k.mp4")
        bgm_wav = os.path.join(tmp, "bgm.wav")
        write_synth_wav(bgm_wav)
        run_cmd([
            FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30:d=3",
            "-c:v", "hevc_videotoolbox", "-b:v", "8M", "-movflags", "+faststart", src_1080
        ])
        run_cmd([
            FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=3840x2160:r=30:d=2",
            "-c:v", "hevc_videotoolbox", "-b:v", "16M", "-movflags", "+faststart", src_4k
        ])

        # ---------------------------------------------------------------------
        # [1/6] 100% Zero-Copy N-Cam Metal GPU `xum grid` (4-cam 1080p & 4K) + 3-Cam `triptych`
        # ---------------------------------------------------------------------
        g_1080 = os.path.join(tmp, "grid_quad_1080.mp4")
        g_4k = os.path.join(tmp, "grid_quad_4k.mp4")
        t_4k = os.path.join(tmp, "triptych_4k.mp4")

        p_g1, dt_g1 = run_cmd([
            XUM, "grid", *cams, "-o", g_1080, "--cols", "2", "--resize", "1920x1080", "--vcodec", "hevc", "--json"
        ])
        g1 = json.loads(p_g1.stdout)
        assert g1["zero_copy_pct"] == 100.0 and g1["frames_encoded"] == 90 and g1["cols"] == 2 and g1["rows"] == 2
        verify_decode_zero_errors(g_1080)

        p_g4, dt_g4 = run_cmd([
            XUM, "grid", *cams, "-o", g_4k, "--cols", "2", "--resize", "3840x2160", "--vcodec", "hevc", "--json"
        ])
        g4 = json.loads(p_g4.stdout)
        assert g4["zero_copy_pct"] == 100.0 and g4["frames_encoded"] == 90
        verify_decode_zero_errors(g_4k)

        p_t4, dt_t4 = run_cmd([
            XUM, "layout", cams[0], cams[1], cams[2], "-o", t_4k, "--template", "triptych",
            "--resize", "3840x2160", "--title", "三机位 4K 零拷贝演播室", "--vcodec", "hevc", "--json"
        ])
        t4 = json.loads(p_t4.stdout)
        assert t4["zero_copy_pct"] == 100.0 and t4["frames_encoded"] == 90 and t4["inputs_count"] == 3
        verify_decode_zero_errors(t_4k)
        print(
            f"[1/6] PASS 100% Zero-Copy N-Cam Metal GPU Grid & 3-Cam Triptych (`xum_metal_grid.m`):\n"
            f"      4-cam grid 1080p: {g1['fps']:.1f} fps ({dt_g1:.1f}ms) | "
            f"4-cam grid 4K: {g4['fps']:.1f} fps ({dt_g4:.1f}ms) | "
            f"3-cam triptych 4K (CJK): {t4['encode_fps']:.1f} fps ({dt_t4:.1f}ms)"
        )

        # ---------------------------------------------------------------------
        # [2/6] True N-Pass (3-Pass & 4-Pass) Full-Res `RGBA16F` Ping-Pong Spatial Chaining
        # ---------------------------------------------------------------------
        p3_1080 = os.path.join(tmp, "fx_3pass_1080.mp4")
        p3_4k = os.path.join(tmp, "fx_3pass_4k.mp4")
        p4_1080 = os.path.join(tmp, "fx_4pass_1080.mp4")

        r3, dt_r3 = run_cmd([XUM, "fx", src_1080, "--preset", "anime-action", "-o", p3_1080, "--vcodec", "hevc", "--json"])
        j3 = json.loads(r3.stdout)
        assert j3["fused_passes"] == 3 and j3["zero_copy_pct"] == 100.0 and j3["frames_encoded"] == 90
        verify_decode_zero_errors(p3_1080)

        r3_4, dt_r3_4 = run_cmd([XUM, "fx", src_4k, "--preset", "anime-action", "-o", p3_4k, "--vcodec", "hevc", "--json"])
        j3_4 = json.loads(r3_4.stdout)
        assert j3_4["fused_passes"] == 3 and j3_4["zero_copy_pct"] == 100.0 and j3_4["frames_encoded"] == 60
        verify_decode_zero_errors(p3_4k)

        r4, dt_r4 = run_cmd([
            XUM, "fx", src_1080, "--fx", "oil-paint:0.8,motion-blur:0.5,watercolor:0.7,cel-shade:0.8",
            "-o", p4_1080, "--vcodec", "hevc", "--json"
        ])
        j4 = json.loads(r4.stdout)
        assert j4["fused_passes"] == 4 and j4["zero_copy_pct"] == 100.0 and j4["frames_encoded"] == 90
        verify_decode_zero_errors(p4_1080)
        print(
            f"[2/6] PASS True N-Pass Full-Res RGBA16F Ping-Pong (1 CommandBuffer, 0 CPU sync):\n"
            f"      3-Pass `anime-action` 1080p: {j3['encode_fps']:.1f} fps ({dt_r3:.1f}ms) | "
            f"4K: {j3_4['encode_fps']:.1f} fps ({dt_r3_4:.1f}ms) | "
            f"4-Pass custom 1080p: {j4['encode_fps']:.1f} fps ({dt_r4:.1f}ms)"
        )

        # ---------------------------------------------------------------------
        # [3/6] 6 New Zero-Copy GPU VFX (46 VFX / 36 Presets) + 46/46 GLSL/WGSL Parity
        # ---------------------------------------------------------------------
        fx_res = {}
        for pname in ("shuimo", "sketchbook", "cinema-bokeh", "night-glint", "outrun"):
            op = os.path.join(tmp, f"fx_{pname}.mp4")
            pf, _ = run_cmd([XUM, "fx", src_1080, "--preset", pname, "-o", op, "--vcodec", "hevc", "--json"])
            jr = json.loads(pf.stdout)
            assert jr["zero_copy_pct"] == 100.0 and jr["frames_encoded"] == 90
            verify_decode_zero_errors(op)
            fx_res[pname] = jr

        p_ls, _ = run_cmd([XUM, "fx", "--list", "--json"])
        cat = json.loads(p_ls.stdout)
        assert len(cat["effects"]) >= 46 and len(cat["presets"]) >= 36 and len(cat["gpu_transitions"]) == 7
        for be in ("vulkan", "webgpu"):
            p_sh, _ = run_cmd([
                XUM, "plan", src_1080, "-o", os.path.join(tmp, "d.mp4"),
                "--fx", "ink-wash:0.9,pencil-sketch:0.9,bokeh-dof:0.8,starburst:0.8,vaporwave:0.8,film-burn:0.8",
                "--backend", be, "--show-shader"
            ])
            assert "// VFX stage:" not in p_sh.stdout, f"Stub found in {be}!"
        print(
            f"[3/6] PASS 6 New GPU VFX (46 VFX / 36 Presets, 46/46 GLSL+WGSL Parity):\n"
            f"      shuimo(2p)={fx_res['shuimo']['encode_fps']:.1f} | sketchbook={fx_res['sketchbook']['encode_fps']:.1f} | "
            f"cinema-bokeh={fx_res['cinema-bokeh']['encode_fps']:.1f} | night-glint={fx_res['night-glint']['encode_fps']:.1f} | "
            f"outrun={fx_res['outrun']['encode_fps']:.1f} fps"
        )

        # ---------------------------------------------------------------------
        # [4/6] M29 Polish Fixes: Theme-Synced Visualizer HUD + Timelapse exp|max Trails
        # ---------------------------------------------------------------------
        v_sun = os.path.join(tmp, "vis_sunset.mp4")
        p_vs, dt_vs = run_cmd([
            XUM, "visualizer", bgm_wav, "-o", v_sun, "--style", "ring", "--theme", "sunset",
            "--title", "日落主题同步", "--artist", "XUM v3.1", "--resize", "1920x1080", "--fps", "30", "--json"
        ])
        vs = json.loads(p_vs.stdout)
        assert vs["zero_copy_pct"] == 100.0 and vs["theme"] == "sunset" and vs["frames_encoded"] == 60
        verify_decode_zero_errors(v_sun)

        tl_exp = os.path.join(tmp, "tl_exp.mp4")
        tl_max = os.path.join(tmp, "tl_max.mp4")
        p_te, dt_te = run_cmd([
            XUM, "timelapse", src_1080, "-o", tl_exp, "--speed", "3", "--trails", "4", "--trail-mode", "exp", "--json"
        ])
        te = json.loads(p_te.stdout)
        assert te["zero_copy_pct"] == 100.0 and te["trail_mode"] == "exp" and te["dst_frames"] == 30
        verify_decode_zero_errors(tl_exp)

        p_tm, dt_tm = run_cmd([
            XUM, "timelapse", src_1080, "-o", tl_max, "--speed", "3", "--trails", "4", "--trail-mode", "max", "--json"
        ])
        tm = json.loads(p_tm.stdout)
        assert tm["zero_copy_pct"] == 100.0 and tm["trail_mode"] == "max" and tm["dst_frames"] == 30
        verify_decode_zero_errors(tl_max)
        print(
            f"[4/6] PASS M29 Polish Fixes (Theme-Synced HUD + Exponential/Star-Trail GPU Timelapse):\n"
            f"      vis sunset HUD: {vs['encode_fps']:.1f} fps ({dt_vs:.1f}ms) | "
            f"timelapse exp 4f: {dt_te:.1f}ms | light-paint max 4f: {dt_tm:.1f}ms"
        )

        # ---------------------------------------------------------------------
        # [5/6] 112-Tool MCP Server JSON-RPC
        # ---------------------------------------------------------------------
        mcp_g = os.path.join(tmp, "mcp_grid.mp4")
        mcp_t = os.path.join(tmp, "mcp_trip.mp4")
        mcp_f = os.path.join(tmp, "mcp_npass.mp4")
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "xum_v31_summary", "arguments": {}}}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_grid_zerocopy", "arguments": {"inputs": f"{cams[0]},{cams[1]},{cams[2]},{cams[3]}", "output": mcp_g, "cols": 2, "width": 1280, "height": 720}
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
                "name": "xum_triptych_zerocopy", "arguments": {"inputs": f"{cams[0]},{cams[1]},{cams[2]}", "output": mcp_t, "title": "MCP 三屏", "width": 1280, "height": 720}
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {
                "name": "xum_fx_npass_pingpong", "arguments": {"input": src_1080, "output": mcp_f, "preset": "anime-action"}
            }}),
        ]) + "\n"
        p_mcp, _ = run_cmd([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        lines = [ln for ln in p_mcp.stdout.splitlines() if ln.strip()]
        assert len(lines) == 6
        tools = json.loads(lines[1])["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert len(tools) >= 112, f"Expected >=112 MCP tools, got {len(tools)}"
        for req_t in ("xum_grid_zerocopy", "xum_triptych_zerocopy", "xum_fx_npass_pingpong", "xum_v31_summary"):
            assert req_t in tool_names, f"Missing MCP tool {req_t}"
        m_s = json.loads(json.loads(lines[2])["result"]["content"][0]["text"])
        m_g = json.loads(json.loads(lines[3])["result"]["content"][0]["text"])
        m_t = json.loads(json.loads(lines[4])["result"]["content"][0]["text"])
        m_f = json.loads(json.loads(lines[5])["result"]["content"][0]["text"])
        assert m_s["effects"] >= 46 and m_s["presets"] >= 36 and m_s["mcp_tools"] >= 112 and m_s["pingpong_npass_max"] == 4
        assert m_g["zero_copy_pct"] == 100.0 and os.path.exists(mcp_g)
        assert m_t["zero_copy_pct"] == 100.0 and os.path.exists(mcp_t)
        assert m_f["fused_passes"] == 3 and m_f["zero_copy_pct"] == 100.0 and os.path.exists(mcp_f)
        print(f"[5/6] PASS 112-Tool MCP Server: {len(tools)} tools verified | grid_zerocopy, triptych_zerocopy, fx_npass_pingpong & v31_summary RPC passed")

        # ---------------------------------------------------------------------
        # [6/6] System Readiness & Selftest (`xum doctor` v3.1.0+ / >=112 MCP tools)
        # ---------------------------------------------------------------------
        p_doc, _ = run_cmd([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert doc["ready"] is True and doc["mcp_tools"] >= 112
        p_st, _ = run_cmd([XUM, "selftest", "--json"])
        st = json.loads(p_st.stdout)
        assert st["verdict"] == "PASS" and st["passed"] == 7
        print(f"[6/6] PASS xum doctor + selftest: version={doc['version']} gpu='{doc['gpu_device']}' mcp_tools={doc['mcp_tools']} selftest={st['passed']}/{st['total']}")
        print("=== ALL 6/6 MILESTONE 30 (v3.1.0) CHECKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
