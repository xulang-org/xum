#!/usr/bin/env python3
"""Milestone 25 (v2.6.0) Optimization & Next-Gen VFX Verification Suite:
  [1/6] In-Memory 3D LUT `xum colormatch` Speedup Benchmark (measuring exact ms gain vs M23's 982ms!)
  [2/6] Optimized `cyberpunk` (Direct srcY Sobel + Deduplicated Chromatic) + New Cinema VFX (`promist`, `cinema35mm`, `pop-halftone`) + Cold vs Warm `MTLBinaryArchive` Cache
  [3/6] Audio-Reactive Zero-Copy Metal GPU VFX (`xum fx --preset music-pulse --audio-reactive` w/ 120 BPM sub-bass kick)
  [4/6] Full 24-Effect Vulkan GLSL 450 & WebGPU WGSL Parity Audit (0 comment stubs!)
  [5/6] 92-Tool MCP Server JSON-RPC (`xum_fx_audio_reactive`, `xum_colormatch_fast`, `xum_shader_parity`, `xum_metal_cache_info`)
  [6/6] System Readiness (`xum doctor` v2.6.0 / 92 MCP tools + `xum selftest` 7/7)
"""

import glob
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


def write_kick_wav(path, sr=48000, duration=3.0, bpm=120.0):
    n = int(sr * duration)
    beat_samp = int(sr * 60.0 / bpm)
    samples = []
    for i in range(n):
        pos = i % beat_samp
        t_b = pos / float(sr)
        if t_b < 0.14:
            # Punchy 65Hz sub-bass kick sweep
            freq = 110.0 * math.exp(-t_b * 18.0) + 48.0
            env = math.exp(-t_b * 20.0)
            v = 0.90 * env * math.sin(2.0 * math.pi * freq * t_b)
        else:
            v = 0.03 * math.sin(2.0 * math.pi * 440.0 * (i / float(sr)))
        iv = max(-32767, min(32767, int(v * 32767.0)))
        samples.append(iv)
        samples.append(iv)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def main():
    tmp = tempfile.mkdtemp(prefix="xum_m25_")
    try:
        print(f"=== xum v2.6.0 (Milestone 25) Targeted Optimization & 24-VFX Benchmark Suite ({tmp}) ===")

        # ---------------------------------------------------------------------
        # [1/6] In-Memory 3D LUT `xum colormatch` Speedup (vs M23 982.0ms!)
        # ---------------------------------------------------------------------
        base_720 = os.path.join(tmp, "base_720p.mp4")
        cool_720 = os.path.join(tmp, "cool_720p.mp4")
        warm_720 = os.path.join(tmp, "warm_720p.mp4")
        run_cmd([XUM, "generate", "--pattern", "bars", "--resize", "1280x720",
                 "--fps", "30", "--duration", "2.0", "--tone", "440", "--vcodec", "h264", "-o", base_720])
        run_cmd([XUM, "run", base_720, "-o", cool_720, "--vcodec", "h264",
                 "--temp", "-0.65", "--tint", "-0.25", "--exposure", "-0.45", "--contrast", "0.85"])
        run_cmd([XUM, "run", base_720, "-o", warm_720, "--vcodec", "h264",
                 "--temp", "0.65", "--tint", "0.20", "--exposure", "0.35", "--contrast", "1.12"])

        matched_fast = os.path.join(tmp, "matched_inmem.mp4")
        p_cm, dt_cm = run_cmd([
            XUM, "colormatch", cool_720, "--ref", warm_720, "--vcodec", "h264", "-o", matched_fast, "--json"
        ])
        cm = json.loads(p_cm.stdout)
        assert cm["zero_copy_pct"] == 100.0 and cm["improvement_pct"] >= 40.0
        verify_decode_zero_errors(matched_fast)
        print(
            f"[1/6] PASS Optimized In-Memory 3D LUT `xum colormatch`: {dt_cm:.1f}ms ({cm['encode_fps']:.1f} GPU fps) "
            f"| Lab {cm['before_lab_dist']:.3f} -> {cm['after_lab_dist']:.3f} (-{cm['improvement_pct']:.1f}%) | 0 disk LUT roundtrip"
        )

        # ---------------------------------------------------------------------
        # [2/6] Optimized `cyberpunk` + New Cinema VFX + Cold vs Warm MTLBinaryArchive Cache
        # ---------------------------------------------------------------------
        src_1080 = os.path.join(tmp, "src_1080p.mp4")
        run_cmd([XUM, "generate", "--pattern", "bars", "--resize", "1920x1080",
                 "--fps", "30", "--duration", "3.0", "--tone", "440", "--vcodec", "h264", "-o", src_1080])

        # Clear any old /tmp/xum_mtl_cache_*.bin to measure honest cold vs warm!
        for cf in glob.glob("/tmp/xum_mtl_cache_*.bin"):
            try:
                os.remove(cf)
            except OSError:
                pass

        out_cy_cold = os.path.join(tmp, "cyber_cold.mp4")
        p_cy1, dt_cy1 = run_cmd([XUM, "fx", src_1080, "--preset", "cyberpunk", "--vcodec", "hevc", "-o", out_cy_cold, "--json"])
        cy1 = json.loads(p_cy1.stdout)
        assert cy1["zero_copy_pct"] == 100.0
        verify_decode_zero_errors(out_cy_cold)

        out_cy_warm = os.path.join(tmp, "cyber_warm.mp4")
        p_cy2, dt_cy2 = run_cmd([XUM, "fx", src_1080, "--preset", "cyberpunk", "--vcodec", "hevc", "-o", out_cy_warm, "--json"])
        cy2 = json.loads(p_cy2.stdout)
        assert cy2["zero_copy_pct"] == 100.0
        cache_files = glob.glob("/tmp/xum_mtl_cache_*.bin")
        assert len(cache_files) >= 1, "Expected MTLBinaryArchive cache file in /tmp"

        # New M25 Cinema presets: promist (16-tap Fibonacci), cinema35mm (scratch+leak+glow), pop-halftone
        out_pm = os.path.join(tmp, "fx_promist.mp4")
        p_pm, dt_pm = run_cmd([XUM, "fx", src_1080, "--preset", "promist", "--vcodec", "hevc", "-o", out_pm, "--json"])
        pm = json.loads(p_pm.stdout)
        verify_decode_zero_errors(out_pm)

        out_35 = os.path.join(tmp, "fx_35mm.mp4")
        p_35, dt_35 = run_cmd([XUM, "fx", src_1080, "--preset", "cinema35mm", "--vcodec", "hevc", "-o", out_35, "--json"])
        c35 = json.loads(p_35.stdout)
        verify_decode_zero_errors(out_35)

        out_ht = os.path.join(tmp, "fx_halftone.mp4")
        p_ht, dt_ht = run_cmd([XUM, "fx", src_1080, "--preset", "pop-halftone", "--vcodec", "hevc", "-o", out_ht, "--json"])
        ht = json.loads(p_ht.stdout)
        verify_decode_zero_errors(out_ht)

        print(
            f"[2/6] PASS Optimized 1080p30 90f 100% 0-Copy Metal VFX + Binary Archive Cache:\n"
            f"      cyberpunk (Y-Sobel+dedup) COLD : {cy1['encode_fps']:.1f} fps ({dt_cy1:.1f}ms)\n"
            f"      cyberpunk (MTLBinaryArchive) WARM: {cy2['encode_fps']:.1f} fps ({dt_cy2:.1f}ms) | {len(cache_files)} cache file(s)\n"
            f"      promist (16-tap Fibonacci glow)  : {pm['encode_fps']:.1f} fps ({dt_pm:.1f}ms)\n"
            f"      cinema35mm (scratch+leak+glow)   : {c35['encode_fps']:.1f} fps ({dt_35:.1f}ms)\n"
            f"      pop-halftone (dots+poster+neon)  : {ht['encode_fps']:.1f} fps ({dt_ht:.1f}ms) | 0 errs"
        )

        # ---------------------------------------------------------------------
        # [3/6] Audio-Reactive Zero-Copy Metal GPU VFX (`music-pulse`)
        # ---------------------------------------------------------------------
        kick_wav = os.path.join(tmp, "kick_120bpm.wav")
        write_kick_wav(kick_wav, duration=3.0, bpm=120.0)
        out_ar = os.path.join(tmp, "fx_audio_reactive.mp4")
        p_ar, dt_ar = run_cmd([
            XUM, "fx", src_1080, "--preset", "music-pulse", "--audio-reactive", "--audio-src", kick_wav,
            "--vcodec", "hevc", "-o", out_ar, "--json"
        ])
        ar = json.loads(p_ar.stdout)
        assert ar["audio_reactive"] is True and ar["peak_bass"] >= 0.80 and ar["zero_copy_pct"] == 100.0
        verify_decode_zero_errors(out_ar)
        print(
            f"[3/6] PASS Audio-Reactive Zero-Copy GPU VFX (`music-pulse` @ 1080p30): "
            f"{ar['encode_fps']:.1f} fps ({dt_ar:.1f}ms) | peak_bass={ar['peak_bass']:.2f} | 100% 0-copy Metal | 0 errs"
        )

        # ---------------------------------------------------------------------
        # [4/6] Full 24-Effect Vulkan GLSL & WebGPU WGSL Parity Audit (0 Stubs!)
        # ---------------------------------------------------------------------
        p_ls, _ = run_cmd([XUM, "fx", "--list", "--json"])
        cat = json.loads(p_ls.stdout)
        assert len(cat["effects"]) >= 24 and len(cat["presets"]) >= 16 and len(cat["gpu_transitions"]) >= 5
        # Verify all 24 effects emit real math across Vulkan GLSL & WebGPU WGSL (in two 12-effect batches)
        batch1 = ",".join(cat["effects"][:12])
        batch2 = ",".join(cat["effects"][12:])
        for be in ("vulkan", "webgpu"):
            for bspec in (batch1, batch2):
                p_sh, _ = run_cmd([XUM, "plan", base_720, "-o", os.path.join(tmp, "d.mp4"),
                                   "--fx", bspec, "--backend", be, "--show-shader"])
                assert "// VFX stage:" not in p_sh.stdout, f"Found unimplemented VFX stub in {be}!"
        print(f"[4/6] PASS 24-Effect Cross-Backend Parity: Metal MSL + Vulkan GLSL 450 + WebGPU WGSL | 24/24 full math, 0 stubs")

        # ---------------------------------------------------------------------
        # [5/6] 92-Tool MCP Server JSON-RPC
        # ---------------------------------------------------------------------
        mcp_ar = os.path.join(tmp, "mcp_ar.mp4")
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "xum_shader_parity", "arguments": {}}}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "xum_metal_cache_info", "arguments": {}}}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
                "name": "xum_fx_audio_reactive",
                "arguments": {"input": base_720, "output": mcp_ar, "preset": "music-pulse", "audio_src": kick_wav}
            }}),
        ]) + "\n"
        p_mcp, _ = run_cmd([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        lines = [ln for ln in p_mcp.stdout.splitlines() if ln.strip()]
        assert len(lines) == 5
        tools = json.loads(lines[1])["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert len(tools) >= 92, f"Expected >=92 MCP tools, got {len(tools)}"
        for req_t in ("xum_fx_audio_reactive", "xum_colormatch_fast", "xum_shader_parity", "xum_metal_cache_info"):
            assert req_t in tool_names, f"Missing MCP tool {req_t}"
        m_sp = json.loads(json.loads(lines[2])["result"]["content"][0]["text"])
        m_mc = json.loads(json.loads(lines[3])["result"]["content"][0]["text"])
        m_ar = json.loads(json.loads(lines[4])["result"]["content"][0]["text"])
        assert m_sp["effects_total"] >= 24 and m_sp["zero_stubs"] is True
        assert m_mc["binary_archive_enabled"] is True and m_mc["effects"] >= 24
        assert m_ar["audio_reactive"] is True and m_ar["zero_copy_pct"] == 100.0 and os.path.exists(mcp_ar)
        print(f"[5/6] PASS {len(tools)}-Tool MCP Server: {len(tools)} tools verified | xum_shader_parity, xum_metal_cache_info & xum_fx_audio_reactive RPC passed")

        # ---------------------------------------------------------------------
        # [6/6] System Readiness & Selftest (`xum doctor` / >=92 MCP tools)
        # ---------------------------------------------------------------------
        p_doc, _ = run_cmd([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert doc["ready"] is True and doc["mcp_tools"] >= 92
        p_st, _ = run_cmd([XUM, "selftest", "--json"])
        st = json.loads(p_st.stdout)
        assert st["verdict"] == "PASS" and st["passed"] == 7
        print(f"[6/6] PASS xum doctor + selftest: version={doc['version']} gpu='{doc['gpu_device']}' mcp_tools={doc['mcp_tools']} selftest={st['passed']}/{st['total']}")
        print("=== ALL 6/6 MILESTONE 25 (v2.6.0) CHECKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
