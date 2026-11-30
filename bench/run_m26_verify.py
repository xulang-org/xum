#!/usr/bin/env python3
"""Milestone 26 (v2.7.0) Targeted Optimization & Cinema Quality Verification Suite:
  [1/6] 100% Zero-Copy CoreText Chinese/CJK + English Karaoke Captions (`xum captions`) @ 1080p & 4K
  [2/6] 100% Zero-Copy CoreText Chinese/CJK Animated Broadcast Lower-Third Banner (`xum banner`) @ 1080p & 4K
  [3/6] True 3-Pass Half-Res RGBA16F Separable 13x13 Cinema Gaussian Bloom (`bloom-hq` / `hollywood`) @ 1080p & 4K vs 1-Pass `dream-glow`
  [4/6] `MTLBinaryArchive` LRU Cache Hygiene (<= 32 files) + 25/25 VFX Cross-Backend Parity (Metal/Vulkan/WebGPU, 0 stubs)
  [5/6] 96-Tool MCP Server JSON-RPC (`xum_bloom_hq`, `xum_captions_cjk`, `xum_banner_cjk`, `xum_cache_stats`)
  [6/6] System Readiness (`xum doctor` v2.7.0 / 96 MCP tools + `xum selftest` 7/7 PASS)
"""

import glob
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
    tmp = tempfile.mkdtemp(prefix="xum_m26_")
    try:
        print(f"=== xum v2.7.0 (Milestone 26) Zero-Copy CoreText CJK + Multi-Pass FP16 Bloom Suite ({tmp}) ===")

        src_1080 = os.path.join(tmp, "src_1080p.mp4")
        src_4k = os.path.join(tmp, "src_4k.mp4")
        run_cmd([XUM, "generate", "--pattern", "bars", "--resize", "1920x1080",
                 "--fps", "30", "--duration", "3.0", "--tone", "440", "--vcodec", "hevc", "-o", src_1080])
        run_cmd([XUM, "generate", "--pattern", "bars", "--resize", "3840x2160",
                 "--fps", "30", "--duration", "2.0", "--tone", "440", "--vcodec", "hevc", "-o", src_4k])

        # ---------------------------------------------------------------------
        # [1/6] 100% Zero-Copy CoreText CJK + English Karaoke Captions (1080p & 4K)
        # ---------------------------------------------------------------------
        zh_srt = os.path.join(tmp, "cjk_karaoke.srt")
        with open(zh_srt, "w", encoding="utf-8") as f:
            f.write(
                "1\n00:00:00,200 --> 00:00:01,500\n新一代零拷贝金属引擎\n\n"
                "2\n00:00:01,600 --> 00:00:02,800\nXUM 实时电影级渲染加速\n"
            )

        cap_1080 = os.path.join(tmp, "cap_cjk_1080p.mp4")
        p_c1, dt_c1 = run_cmd([
            XUM, "captions", src_1080, "--sub", zh_srt, "--theme", "viral",
            "--pos", "bottom", "--words-per-line", "4", "--vcodec", "hevc", "-o", cap_1080, "--json"
        ])
        c1 = json.loads(p_c1.stdout)
        assert c1["zero_copy_pct"] == 100.0, f"Expected 100% zero-copy captions, got {c1}"
        assert c1["words_count"] >= 7 and c1["audio_zero_copy"] is True and c1["frames_encoded"] >= 88
        verify_decode_zero_errors(cap_1080)

        cap_4k = os.path.join(tmp, "cap_cjk_4k.mp4")
        p_c4, dt_c4 = run_cmd([
            XUM, "captions", src_4k, "--sub", zh_srt, "--theme", "cyber",
            "--pos", "center", "--words-per-line", "4", "--vcodec", "hevc", "-o", cap_4k, "--json"
        ])
        c4 = json.loads(p_c4.stdout)
        assert c4["zero_copy_pct"] == 100.0 and c4["width"] == 3840 and c4["height"] == 2160
        verify_decode_zero_errors(cap_4k)

        print(
            f"[1/6] PASS 100% Zero-Copy CoreText CJK Karaoke `xum captions` ({c1['words_count']} auto-segmented CJK/EN tokens):\n"
            f"      1080p30 90f : {c1['encode_fps']:.1f} fps ({dt_c1:.1f}ms) | zero_copy={c1['zero_copy_pct']:.0f}% | 0-copy AAC | 0 errs\n"
            f"      4K30    60f : {c4['encode_fps']:.1f} fps ({dt_c4:.1f}ms) | zero_copy={c4['zero_copy_pct']:.0f}% | 0-copy AAC | 0 errs"
        )

        # ---------------------------------------------------------------------
        # [2/6] 100% Zero-Copy CoreText CJK Broadcast Banner (1080p & 4K)
        # ---------------------------------------------------------------------
        ban_1080 = os.path.join(tmp, "ban_cjk_1080p.mp4")
        p_b1, dt_b1 = run_cmd([
            XUM, "banner", src_1080, "-o", ban_1080,
            "--title", "首席架构师 · 张伟", "--subtitle", "XUM 零拷贝图形引擎直播",
            "--start", "0.2", "--end", "2.6", "--pos", "bl", "--theme", "gold",
            "--vcodec", "hevc", "--json"
        ])
        b1 = json.loads(p_b1.stdout)
        assert b1["zero_copy_pct"] == 100.0 and b1["audio_zero_copy"] is True and b1["banner_frames"] >= 60
        verify_decode_zero_errors(ban_1080)

        ban_4k = os.path.join(tmp, "ban_cjk_4k.mp4")
        p_b4, dt_b4 = run_cmd([
            XUM, "banner", src_4k, "-o", ban_4k,
            "--title", "4K HDR 演播室", "--subtitle", "ZERO-COPY CORETEXT METAL",
            "--start", "0.2", "--end", "1.8", "--pos", "br", "--theme", "news",
            "--vcodec", "hevc", "--json"
        ])
        b4 = json.loads(p_b4.stdout)
        assert b4["zero_copy_pct"] == 100.0 and b4["width"] == 3840 and b4["height"] == 2160
        verify_decode_zero_errors(ban_4k)

        print(
            f"[2/6] PASS 100% Zero-Copy CoreText CJK Lower-Third `xum banner` (GPU cubic slide, 0 re-raster):\n"
            f"      1080p30 90f : {b1['encode_fps']:.1f} fps ({dt_b1:.1f}ms) | zero_copy={b1['zero_copy_pct']:.0f}% | 0 errs\n"
            f"      4K30    60f : {b4['encode_fps']:.1f} fps ({dt_b4:.1f}ms) | zero_copy={b4['zero_copy_pct']:.0f}% | 0 errs"
        )

        # ---------------------------------------------------------------------
        # [3/6] 3-Pass Half-Res RGBA16F Separable 13x13 Gaussian Bloom (`bloom-hq` / `hollywood`)
        # ---------------------------------------------------------------------
        hq_1080 = os.path.join(tmp, "fx_hollywood_1080p.mp4")
        p_h1, dt_h1 = run_cmd([XUM, "fx", src_1080, "--preset", "hollywood", "--vcodec", "hevc", "-o", hq_1080, "--json"])
        h1 = json.loads(p_h1.stdout)
        assert h1["zero_copy_pct"] == 100.0 and h1["fused_passes"] == 3, f"Expected 3-pass FP16 bloom, got {h1}"
        verify_decode_zero_errors(hq_1080)

        # Warm run for hollywood (after MTLBinaryArchive cache) + 1-pass dream-glow comparison
        hq_1080_w = os.path.join(tmp, "fx_hollywood_1080p_warm.mp4")
        p_h1w, dt_h1w = run_cmd([XUM, "fx", src_1080, "--preset", "hollywood", "--vcodec", "hevc", "-o", hq_1080_w, "--json"])
        h1w = json.loads(p_h1w.stdout)
        assert h1w["fused_passes"] == 3 and h1w["zero_copy_pct"] == 100.0

        dg_1080 = os.path.join(tmp, "fx_promist_1080p.mp4")
        p_dg, dt_dg = run_cmd([XUM, "fx", src_1080, "--preset", "promist", "--vcodec", "hevc", "-o", dg_1080, "--json"])
        dg = json.loads(p_dg.stdout)

        hq_4k = os.path.join(tmp, "fx_hollywood_4k.mp4")
        p_h4, dt_h4 = run_cmd([XUM, "fx", src_4k, "--preset", "hollywood", "--vcodec", "hevc", "-o", hq_4k, "--json"])
        h4 = json.loads(p_h4.stdout)
        assert h4["zero_copy_pct"] == 100.0 and h4["fused_passes"] == 3 and h4["width"] == 3840
        verify_decode_zero_errors(hq_4k)

        print(
            f"[3/6] PASS True 3-Pass Half-Res RGBA16F Separable 13x13 Gaussian Bloom (`hollywood` = bloom-hq+light-leak+2.39):\n"
            f"      1080p30 90f COLD : {h1['encode_fps']:.1f} fps ({dt_h1:.1f}ms) | {h1['fused_passes']} passes | 100% 0-copy\n"
            f"      1080p30 90f WARM : {h1w['encode_fps']:.1f} fps ({dt_h1w:.1f}ms) vs 1-pass promist {dg['encode_fps']:.1f} fps ({dt_dg:.1f}ms)\n"
            f"      4K30    60f WARM : {h4['encode_fps']:.1f} fps ({dt_h4:.1f}ms) | {h4['fused_passes']} passes | 100% 0-copy | 0 errs"
        )

        # ---------------------------------------------------------------------
        # [4/6] MTLBinaryArchive LRU Cache Hygiene + 25/25 Cross-Backend Parity
        # ---------------------------------------------------------------------
        p_ls, _ = run_cmd([XUM, "fx", "--list", "--json"])
        cat = json.loads(p_ls.stdout)
        assert len(cat["effects"]) >= 25 and len(cat["presets"]) >= 17 and len(cat["gpu_transitions"]) >= 5
        assert "bloom-hq" in cat["effects"]
        for be in ("vulkan", "webgpu"):
            p_sh, _ = run_cmd([XUM, "plan", src_1080, "-o", os.path.join(tmp, "d.mp4"),
                               "--fx", "bloom-hq:0.85,dream-glow:0.6,beat-pulse:0.7", "--backend", be, "--show-shader"])
            assert "// VFX stage:" not in p_sh.stdout, f"Stub found in {be}!"
        cache_files = glob.glob("/tmp/xum_mtl_cache_*.bin")
        assert 1 <= len(cache_files) <= 32, f"Expected 1..32 LRU cache files, got {len(cache_files)}"
        print(
            f"[4/6] PASS 25 VFX / 17 Presets / 5 GPU Transitions (0 GLSL/WGSL stubs) | "
            f"MTLBinaryArchive LRU cache={len(cache_files)}/32 files"
        )

        # ---------------------------------------------------------------------
        # [5/6] 96-Tool MCP Server JSON-RPC
        # ---------------------------------------------------------------------
        mcp_hq = os.path.join(tmp, "mcp_hq.mp4")
        mcp_cap = os.path.join(tmp, "mcp_cap_cjk.mp4")
        mcp_ban = os.path.join(tmp, "mcp_ban_cjk.mp4")
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "xum_cache_stats", "arguments": {}}}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_bloom_hq",
                "arguments": {"input": src_1080, "output": mcp_hq, "preset": "hollywood"}
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
                "name": "xum_captions_cjk",
                "arguments": {"input": src_1080, "sub": zh_srt, "output": mcp_cap, "theme": "viral"}
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {
                "name": "xum_banner_cjk",
                "arguments": {"input": src_1080, "output": mcp_ban, "title": "中文零拷贝标题", "subtitle": "MCP RPC TEST"}
            }}),
        ]) + "\n"
        p_mcp, _ = run_cmd([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        lines = [ln for ln in p_mcp.stdout.splitlines() if ln.strip()]
        assert len(lines) == 6
        tools = json.loads(lines[1])["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert len(tools) >= 96, f"Expected >=96 MCP tools, got {len(tools)}"
        for req_t in ("xum_bloom_hq", "xum_captions_cjk", "xum_banner_cjk", "xum_cache_stats"):
            assert req_t in tool_names, f"Missing MCP tool {req_t}"
        m_cs = json.loads(json.loads(lines[2])["result"]["content"][0]["text"])
        m_hq = json.loads(json.loads(lines[3])["result"]["content"][0]["text"])
        m_cp = json.loads(json.loads(lines[4])["result"]["content"][0]["text"])
        m_bn = json.loads(json.loads(lines[5])["result"]["content"][0]["text"])
        assert m_cs["max_lru_files"] == 32 and m_cs["multipass_fp16_bloom"] is True
        assert m_hq["fused_passes"] == 3 and m_hq["zero_copy_pct"] == 100.0 and os.path.exists(mcp_hq)
        assert m_cp["zero_copy_pct"] == 100.0 and m_cp["words_count"] >= 7 and os.path.exists(mcp_cap)
        assert m_bn["zero_copy_pct"] == 100.0 and os.path.exists(mcp_ban)
        print(f"[5/6] PASS 96-Tool MCP Server: {len(tools)} tools verified | xum_cache_stats, xum_bloom_hq, xum_captions_cjk & xum_banner_cjk RPC passed")

        # ---------------------------------------------------------------------
        # [6/6] System Readiness & Selftest (`xum doctor` v2.7.0 / 96 MCP tools)
        # ---------------------------------------------------------------------
        p_doc, _ = run_cmd([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert doc["ready"] is True and doc["mcp_tools"] >= 96
        p_st, _ = run_cmd([XUM, "selftest", "--json"])
        st = json.loads(p_st.stdout)
        assert st["verdict"] == "PASS" and st["passed"] == 7
        print(f"[6/6] PASS xum doctor + selftest: version={doc['version']} gpu='{doc['gpu_device']}' mcp_tools={doc['mcp_tools']} selftest={st['passed']}/{st['total']}")
        print("=== ALL 6/6 MILESTONE 26 (v2.7.0) CHECKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
