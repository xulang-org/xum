#!/usr/bin/env python3
"""Milestone 24 (v2.5.0) Verification & Honest Stress Benchmark Suite:
  [1/6] 18 Zero-Copy Single-Pass Metal GPU VFX & 12 Presets (`xum fx`, 1080p light vs heavy 5-stage stack + time-window fade)
  [2/6] 4K (3840x2160) Zero-Copy GPU VFX Stress Test (measuring honest heavy multi-tap 4K FPS!)
  [3/6] 3 New Zero-Copy Dual-Video GPU Cinema Transitions (`xum compose --mode iris|zoom|glitch-cut`)
  [4/6] Cross-Platform VFX Shader Codegen Parity (`--backend metal|vulkan|webgpu` + `xum fx --list`)
  [5/6] 88-Tool MCP Server JSON-RPC (`xum_fx_list`, `xum_fx_plan`, `xum_compose_transition`, `xum_capabilities`)
  [6/6] System Readiness (`xum doctor` v2.5.0 / 88 MCP tools + `xum selftest` 7/7)
"""

import json
import os
import shutil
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


def main():
    tmp = tempfile.mkdtemp(prefix="xum_m24_")
    try:
        print(f"=== xum v2.5.0 (Milestone 24) GPU VFX & Stress Benchmark Suite ({tmp}) ===")

        # ---------------------------------------------------------------------
        # [1/6] 1080p Zero-Copy Metal GPU VFX: Preset Stack + Time-Windowed Fade + Surreal
        # ---------------------------------------------------------------------
        src_1080 = os.path.join(tmp, "src_1080p.mp4")
        run_cmd([XUM, "generate", "--pattern", "bars", "--resize", "1920x1080",
                 "--fps", "30", "--duration", "3.0", "--tone", "440", "--vcodec", "h264", "-o", src_1080])

        # A: 5-stage heavy Cyberpunk preset (chromatic + neon Sobel + duotone + glitch + letterbox)
        out_cyber = os.path.join(tmp, "fx_cyberpunk_1080p.mp4")
        p_cy, dt_cy = run_cmd([
            XUM, "fx", src_1080, "--preset", "cyberpunk", "--vcodec", "hevc", "-o", out_cyber, "--json"
        ])
        cy = json.loads(p_cy.stdout)
        assert cy["stage_count"] == 5 and cy["zero_copy_pct"] == 100.0 and cy["fused_passes"] == 1
        assert cy["frames_encoded"] >= 88
        verify_decode_zero_errors(out_cyber)

        # B: Time-windowed GPU VFX (--start 0.5 --end 2.2 --fade 0.3) with dreamy bloom + tilt-shift
        out_dream = os.path.join(tmp, "fx_dreamy_timed_1080p.mp4")
        p_dr, dt_dr = run_cmd([
            XUM, "fx", src_1080, "--preset", "dreamy",
            "--start", "0.5", "--end", "2.2", "--fade", "0.3",
            "--vcodec", "hevc", "-o", out_dream, "--json"
        ])
        dr = json.loads(p_dr.stdout)
        assert dr["stage_count"] == 3 and dr["zero_copy_pct"] == 100.0 and dr["frames_encoded"] >= 88
        verify_decode_zero_errors(out_dream)

        # C: Custom UV+Stylize stack exercising remaining effects (kaleidoscope, fisheye, vhs, thermal, posterize, sepia, pixelate)
        out_cust = os.path.join(tmp, "fx_custom_1080p.mp4")
        p_cu, dt_cu = run_cmd([
            XUM, "fx", src_1080,
            "--fx", "kaleidoscope:6,fisheye:0.35,radial-blur:0.4,vhs:0.6,posterize:8",
            "--vcodec", "hevc", "-o", out_cust, "--json"
        ])
        cu = json.loads(p_cu.stdout)
        assert cu["stage_count"] == 5 and cu["zero_copy_pct"] == 100.0
        verify_decode_zero_errors(out_cust)

        # D: Light post-grade stack (thermal + vhs + letterbox, 0 extra texture taps) to contrast vs heavy multi-tap
        out_light = os.path.join(tmp, "fx_thermal_1080p.mp4")
        p_lt, dt_lt = run_cmd([
            XUM, "fx", src_1080, "--preset", "thermal-cam", "--vcodec", "hevc", "-o", out_light, "--json"
        ])
        lt = json.loads(p_lt.stdout)
        assert lt["zero_copy_pct"] == 100.0
        verify_decode_zero_errors(out_light)

        print(
            f"[1/6] PASS 1080p30 90f 100% 0-Copy Metal GPU VFX (1 pass):\n"
            f"      thermal-cam (0 extra taps)   : {lt['encode_fps']:.1f} fps ({dt_lt:.1f}ms)\n"
            f"      cyberpunk (5-stage w/ Sobel) : {cy['encode_fps']:.1f} fps ({dt_cy:.1f}ms)\n"
            f"      dreamy (bloom+tilt-shift)    : {dr['encode_fps']:.1f} fps ({dt_dr:.1f}ms)\n"
            f"      surreal (kaleido+radial+vhs) : {cu['encode_fps']:.1f} fps ({dt_cu:.1f}ms) | 0 errs"
        )

        # ---------------------------------------------------------------------
        # [2/6] Honest 4K (3840x2160) Zero-Copy GPU VFX Stress Benchmark
        # ---------------------------------------------------------------------
        src_4k = os.path.join(tmp, "src_4k.mp4")
        run_cmd([XUM, "generate", "--pattern", "gradient", "--resize", "3840x2160",
                 "--fps", "30", "--duration", "2.0", "--tone", "440", "--vcodec", "hevc", "-o", src_4k])

        out_4k_light = os.path.join(tmp, "fx_4k_cinema.mp4")
        p_4l, dt_4l = run_cmd([
            XUM, "fx", src_4k, "--fx", "duotone:gold,vhs:0.5,letterbox:2.39",
            "--vcodec", "hevc", "-o", out_4k_light, "--json"
        ])
        r4l = json.loads(p_4l.stdout)
        assert r4l["width"] == 3840 and r4l["height"] == 2160 and r4l["zero_copy_pct"] == 100.0
        verify_decode_zero_errors(out_4k_light)

        out_4k_heavy = os.path.join(tmp, "fx_4k_heavy.mp4")
        p_4h, dt_4h = run_cmd([
            XUM, "fx", src_4k, "--fx", "bloom:0.8,tilt-shift:0.7,radial-blur:0.4,chromatic:0.5",
            "--vcodec", "hevc", "-o", out_4k_heavy, "--json"
        ])
        r4h = json.loads(p_4h.stdout)
        assert r4h["width"] == 3840 and r4h["height"] == 2160 and r4h["zero_copy_pct"] == 100.0
        verify_decode_zero_errors(out_4k_heavy)

        print(
            f"[2/6] PASS 4K (3840x2160, 60f) 100% 0-Copy Metal Stress Test:\n"
            f"      4K 0-tap stylize (duotone+vhs+2.39)     : {r4l['encode_fps']:.1f} fps ({dt_4l:.1f}ms)\n"
            f"      4K heavy 27-tap stack (bloom+tilt+rad)  : {r4h['encode_fps']:.1f} fps ({dt_4h:.1f}ms) | 0 errs"
        )

        # ---------------------------------------------------------------------
        # [3/6] 3 New Zero-Copy Dual-Video GPU Transitions (`iris`, `zoom`, `glitch-cut`)
        # ---------------------------------------------------------------------
        clip_a = os.path.join(tmp, "clip_a.mp4")
        clip_b = os.path.join(tmp, "clip_b.mp4")
        run_cmd([XUM, "generate", "--pattern", "bars", "--resize", "1280x720",
                 "--fps", "30", "--duration", "2.0", "--tone", "440", "--vcodec", "h264", "-o", clip_a])
        run_cmd([XUM, "generate", "--pattern", "checker", "--resize", "1280x720",
                 "--fps", "30", "--duration", "2.0", "--tone", "660", "--vcodec", "hevc", "-o", clip_b])

        tr_stats = {}
        for mode in ("iris", "zoom", "glitch-cut"):
            out_t = os.path.join(tmp, f"trans_{mode}.mp4")
            p_t, dt_t = run_cmd([
                XUM, "compose", clip_a, clip_b, "--mode", mode, "--trans-sec", "0.8",
                "--vcodec", "hevc", "-o", out_t, "--json"
            ])
            rt = json.loads(p_t.stdout)
            assert rt["zero_copy_pct"] == 100.0 and rt["frames_composed"] >= 90
            verify_decode_zero_errors(out_t)
            tr_stats[mode] = (rt["fps"], dt_t)
        print(
            f"[3/6] PASS 3 New 100% 0-Copy Dual-GPU Transitions (mixed H.264+HEVC 720p): "
            f"iris={tr_stats['iris'][0]:.1f}fps ({tr_stats['iris'][1]:.0f}ms) | "
            f"zoom={tr_stats['zoom'][0]:.1f}fps ({tr_stats['zoom'][1]:.0f}ms) | "
            f"glitch-cut={tr_stats['glitch-cut'][0]:.1f}fps ({tr_stats['glitch-cut'][1]:.0f}ms) | 0 errs"
        )

        # ---------------------------------------------------------------------
        # [4/6] Catalog & Cross-Platform VFX Shader Codegen (`metal`, `vulkan`, `webgpu`)
        # ---------------------------------------------------------------------
        p_ls, _ = run_cmd([XUM, "fx", "--list", "--json"])
        cat = json.loads(p_ls.stdout)
        assert len(cat["effects"]) >= 18 and len(cat["presets"]) >= 12 and len(cat["gpu_transitions"]) >= 5

        for be, needle in (("metal", "fx_env"), ("vulkan", "Fused xum GPU VFX"), ("webgpu", "Fused xum GPU VFX")):
            p_sh, _ = run_cmd([
                XUM, "plan", clip_a, "-o", os.path.join(tmp, "dummy.mp4"),
                "--fx", "bloom:0.7,chromatic:0.5,vhs:0.6,letterbox:2.39",
                "--backend", be, "--show-shader"
            ])
            assert needle in p_sh.stdout, f"VFX missing in {be} shader output"
        print(f"[4/6] PASS VFX Catalog & Cross-Backend Codegen: 18 effects / 12 presets / 5 GPU transitions | Metal+Vulkan+WebGPU verified")

        # ---------------------------------------------------------------------
        # [5/6] 88-Tool MCP Server JSON-RPC (`xum_fx_list`, `xum_fx_plan`, `xum_compose_transition`)
        # ---------------------------------------------------------------------
        mcp_tr = os.path.join(tmp, "mcp_zoom.mp4")
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "xum_fx_list", "arguments": {}}}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_fx_plan", "arguments": {"input": clip_a, "fx": "cyberpunk", "backend": "webgpu"}
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
                "name": "xum_compose_transition",
                "arguments": {"input_a": clip_a, "input_b": clip_b, "output": mcp_tr, "mode": "zoom", "trans_sec": 0.6}
            }}),
        ]) + "\n"
        p_mcp, _ = run_cmd([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        lines = [ln for ln in p_mcp.stdout.splitlines() if ln.strip()]
        assert len(lines) == 5
        tools = json.loads(lines[1])["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert len(tools) >= 88, f"Expected >=88 MCP tools, got {len(tools)}"
        for req_t in ("xum_fx", "xum_fx_list", "xum_compose_transition", "xum_fx_plan"):
            assert req_t in tool_names, f"Missing MCP tool {req_t}"
        m_fl = json.loads(json.loads(lines[2])["result"]["content"][0]["text"])
        m_fp = json.loads(json.loads(lines[3])["result"]["content"][0]["text"])
        m_ct = json.loads(json.loads(lines[4])["result"]["content"][0]["text"])
        assert m_fl["effects_count"] >= 18 and m_fl["presets_count"] >= 12
        assert m_fp["fx_stages"] == 5 and m_fp["shader_bytes"] > 1500
        assert m_ct["zero_copy_pct"] == 100.0 and os.path.exists(mcp_tr)
        print(f"[5/6] PASS 88-Tool MCP Server: {len(tools)} tools verified | xum_fx_list, xum_fx_plan & xum_compose_transition RPC passed")

        # ---------------------------------------------------------------------
        # [6/6] System Readiness & Selftest (`xum doctor` v2.5.0 / 88 MCP tools)
        # ---------------------------------------------------------------------
        p_doc, _ = run_cmd([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert doc["ready"] is True and doc["mcp_tools"] >= 88
        p_st, _ = run_cmd([XUM, "selftest", "--json"])
        st = json.loads(p_st.stdout)
        assert st["verdict"] == "PASS" and st["passed"] == 7
        print(f"[6/6] PASS xum doctor + selftest: version={doc['version']} gpu='{doc['gpu_device']}' mcp_tools={doc['mcp_tools']} selftest={st['passed']}/{st['total']}")
        print("=== ALL 6/6 MILESTONE 24 (v2.5.0) CHECKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
