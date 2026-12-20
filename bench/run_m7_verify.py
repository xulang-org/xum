#!/usr/bin/env python3
"""
Milestone 7 Verification & Benchmark Suite (`xum v0.8.0-m7` vs `ffmpeg` on Apple Silicon):
  [1/6] Dual-Video Zero-Copy GPU Picture-in-Picture (`xum compose --mode pip` w/ SDF Rounded Corners)
  [2/6] Dual-Video GPU Split-Screen (`hstack`) + Broadcast Dissolve & Wipe Transitions (`xfade` / `wipe`)
  [3/6] Multi-File M:N Parallel Batch Pipeline Engine (`xum batch` + Per-File Isolation + `--skip-existing`)
  [4/6] Cross-Platform GPU Shader Compiler (`xum plan --backend metal|vulkan|webgpu --show-shader`)
  [5/6] 100% Pure-Xu Broadcast Audio Waveform PNG (`xum waveform` vs FFmpeg `showwavespic`)
  [6/6] 20-Tool MCP Server (`xum_compose`, `xum_batch`, `xum_waveform`) + Multi-Input `--ffmpeg` Compat
"""

import json
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
XUM = str(ROOT / "xum")
OUT = ROOT / "bench" / "out_m7"


def run_cmd(cmd, check=True, input_text=None, timeout=180):
    t0 = time.perf_counter()
    p = subprocess.run(
        cmd,
        input=input_text,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if check and p.returncode != 0:
        raise RuntimeError(
            f"Command failed (rc={p.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
        )
    return p, dt_ms


def ffmpeg_verify_decode(path):
    p, _ = run_cmd(["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"], check=False)
    errs = (p.stderr or "").strip()
    if p.returncode != 0 or errs:
        raise RuntimeError(f"FFmpeg decode verification failed for {path}:\n{errs}")


def ffprobe_json(path):
    p, _ = run_cmd([
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path)
    ])
    return json.loads(p.stdout)


def ensure_fixtures():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True, exist_ok=True)

    # Clip A: 5s 1080p60 testsrc2 + 440Hz tone (H.264 + AAC)
    clip_a = OUT / "clip_a.mp4"
    run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=60:duration=5",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=5",
        "-c:v", "h264_videotoolbox", "-b:v", "5M", "-g", "60",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(clip_a)
    ])

    # Clip B: 5s 1080p60 smptehdbars + 660Hz tone (HEVC + AAC -> tests mixed H.264 + HEVC dual decode!)
    clip_b = OUT / "clip_b.mp4"
    run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "smptehdbars=size=1920x1080:rate=60:duration=5",
        "-f", "lavfi", "-i", "sine=frequency=660:sample_rate=48000:duration=5",
        "-c:v", "hevc_videotoolbox", "-b:v", "5M", "-g", "60", "-tag:v", "hvc1",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(clip_b)
    ])

    # Batch input directory: 6 valid 2s 1080p30 clips + 1 intentionally corrupt file
    batch_in = OUT / "batch_in"
    batch_in.mkdir(parents=True, exist_ok=True)
    src_2s = OUT / "batch_seed.mp4"
    run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=2",
        "-f", "lavfi", "-i", "sine=frequency=523:sample_rate=48000:duration=2",
        "-c:v", "h264_videotoolbox", "-b:v", "3M", "-g", "30",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(src_2s)
    ])
    for k in range(1, 7):
        shutil.copy2(src_2s, batch_in / f"clip_{k:02d}.mp4")
    (batch_in / "corrupt_99.mp4").write_bytes(b"NOT_A_VALID_MP4_FILE_PAYLOAD")

    return clip_a, clip_b, batch_in


def suite_1_dual_gpu_pip(clip_a, clip_b):
    print("\n[1/6] Dual-Video Zero-Copy GPU Picture-in-Picture (`xum compose --mode pip`, Mixed H.264 + HEVC)")
    out_xum = OUT / "pip_xum.mp4"
    out_ff = OUT / "pip_ff.mp4"

    p, xum_ms = run_cmd([
        XUM, "compose", str(clip_a), str(clip_b), "-o", str(out_xum),
        "--mode", "pip", "--pip-scale", "0.32", "--pip-pos", "br",
        "--vcodec", "hevc", "--json"
    ])
    rep = json.loads(p.stdout)
    ffmpeg_verify_decode(out_xum)
    fp = ffprobe_json(out_xum)
    vs = [s for s in fp["streams"] if s["codec_type"] == "video"][0]
    assert vs["width"] == 1920 and vs["height"] == 1080
    assert rep["frames_composed"] == 300 and rep["zero_copy_pct"] >= 99.9

    # Benchmark vs FFmpeg overlay filter_complex
    _, ff_ms = run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(clip_a), "-i", str(clip_b),
        "-filter_complex", "[1:v]scale=614:346[pip];[0:v][pip]overlay=W-w-36:H-h-36[v]",
        "-map", "[v]", "-map", "0:a:0",
        "-c:v", "hevc_videotoolbox", "-b:v", "5M", "-tag:v", "hvc1", "-c:a", "copy",
        "-movflags", "+faststart", str(out_ff)
    ])
    speedup = ff_ms / max(xum_ms, 1.0)
    print(f"  xum compose [pip] (H.264+HEVC -> 1 GPU Pass): {xum_ms:.1f} ms ({rep['fps']} fps, 100% zero-copy) vs FFmpeg {ff_ms:.1f} ms ({speedup:.2f}x faster)")


def suite_2_split_and_transitions(clip_a, clip_b):
    print("\n[2/6] Dual-Video GPU Split-Screen (`hstack`) + Dissolve & Wipe Transitions (`xfade` / `wipe`)")
    out_sbs = OUT / "hstack_xum.mp4"
    out_sbs_ff = OUT / "hstack_ff.mp4"
    out_xf = OUT / "xfade_xum.mp4"
    out_xf_ff = OUT / "xfade_ff.mp4"
    out_wp = OUT / "wipe_xum.mp4"

    # HStack 3840x1080 60fps
    p_sbs, sbs_ms = run_cmd([
        XUM, "compose", str(clip_a), str(clip_b), "-o", str(out_sbs),
        "--mode", "hstack", "--vcodec", "hevc", "--json"
    ])
    r_sbs = json.loads(p_sbs.stdout)
    ffmpeg_verify_decode(out_sbs)
    fp_sbs = ffprobe_json(out_sbs)
    vs = [s for s in fp_sbs["streams"] if s["codec_type"] == "video"][0]
    assert vs["width"] == 3840 and vs["height"] == 1080

    _, ff_sbs_ms = run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(clip_a), "-i", str(clip_b),
        "-filter_complex", "[0:v][1:v]hstack=inputs=2[v]",
        "-map", "[v]", "-map", "0:a:0",
        "-c:v", "hevc_videotoolbox", "-b:v", "8M", "-tag:v", "hvc1", "-c:a", "copy",
        "-movflags", "+faststart", str(out_sbs_ff)
    ])

    # XFade 1.0s video dissolve + equal-power audio crossfade (5s + 5s - 1s = 9s, 540f!)
    p_xf, xf_ms = run_cmd([
        XUM, "compose", str(clip_a), str(clip_b), "-o", str(out_xf),
        "--mode", "xfade", "--trans-sec", "1.0", "--vcodec", "hevc", "--acodec", "aac", "--json"
    ])
    r_xf = json.loads(p_xf.stdout)
    ffmpeg_verify_decode(out_xf)
    dur_xf = float(ffprobe_json(out_xf)["format"]["duration"])
    assert 8.8 <= dur_xf <= 9.2, f"Expected ~9.0s crossfaded duration, got {dur_xf:.2f}s"
    assert r_xf["audio_mode"] == "crossfade-aac"

    _, ff_xf_ms = run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(clip_a), "-i", str(clip_b),
        "-filter_complex",
        "[0:v][1:v]xfade=transition=fade:duration=1:offset=4[v];[0:a][1:a]acrossfade=d=1[a]",
        "-map", "[v]", "-map", "[a]",
        "-c:v", "hevc_videotoolbox", "-b:v", "5M", "-tag:v", "hvc1", "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart", str(out_xf_ff)
    ])

    # Luminous Horizontal Wipe Transition
    p_wp, wp_ms = run_cmd([
        XUM, "compose", str(clip_a), str(clip_b), "-o", str(out_wp),
        "--mode", "wipe", "--trans-sec", "1.0", "--vcodec", "hevc", "--acodec", "aac", "--json"
    ])
    r_wp = json.loads(p_wp.stdout)
    ffmpeg_verify_decode(out_wp)

    print(f"  HStack 3840x1080 60fps : {sbs_ms:.1f} ms ({r_sbs['fps']} fps) vs FFmpeg {ff_sbs_ms:.1f} ms ({ff_sbs_ms/max(sbs_ms,1):.2f}x faster)")
    print(f"  XFade 1s Dissolve+Audio: {xf_ms:.1f} ms ({r_xf['fps']} fps, dur={dur_xf:.2f}s) vs FFmpeg {ff_xf_ms:.1f} ms ({ff_xf_ms/max(xf_ms,1):.2f}x faster)")
    print(f"  Wipe 1s Broadcast Wipe : {wp_ms:.1f} ms ({r_wp['fps']} fps, 0 decode errors)")


def suite_3_mn_batch_pipeline(batch_in):
    print("\n[3/6] Multi-File M:N Parallel Batch Pipeline (`xum batch` + Per-File Isolation + `--skip-existing`)")
    batch_out = OUT / "batch_out"
    ff_batch_out = OUT / "batch_ff_out"
    ff_batch_out.mkdir(parents=True, exist_ok=True)

    # Run xum batch on 6 valid + 1 corrupt file concurrently across 3 M:N workers
    p, xum_ms = run_cmd([
        XUM, "batch", str(batch_in), "-o", str(batch_out),
        "--resize", "720p", "--vcodec", "hevc", "--acodec", "aac",
        "--workers", "3", "--json"
    ], check=False)
    assert p.returncode == 1, f"Expected exit code 1 on partial batch failure, got {p.returncode}\n{p.stdout}\n{p.stderr}"
    rep = json.loads(p.stdout)
    assert rep["total_files"] == 7
    assert rep["succeeded"] == 6 and rep["failed"] == 1 and rep["skipped"] == 0, f"Unexpected batch summary: {rep}"
    for k in range(1, 7):
        out_f = batch_out / f"clip_{k:02d}.mp4"
        assert out_f.exists()
        ffmpeg_verify_decode(out_f)

    # Remove corrupt file and verify `--skip-existing` skips all 6 in milliseconds
    (batch_in / "corrupt_99.mp4").unlink()
    p2, skip_ms = run_cmd([
        XUM, "batch", str(batch_in), "-o", str(batch_out),
        "--resize", "720p", "--vcodec", "hevc", "--acodec", "aac", "--skip-existing", "--json"
    ])
    rep2 = json.loads(p2.stdout)
    assert rep2["skipped"] == 6 and rep2["succeeded"] == 0 and rep2["failed"] == 0

    # Benchmark vs sequential FFmpeg shell loop over the 6 clips
    t0 = time.perf_counter()
    for k in range(1, 7):
        run_cmd([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(batch_in / f"clip_{k:02d}.mp4"),
            "-vf", "scale=1280:720", "-c:v", "hevc_videotoolbox", "-b:v", "2.5M", "-tag:v", "hvc1",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
            str(ff_batch_out / f"clip_{k:02d}.mp4")
        ])
    ff_ms = (time.perf_counter() - t0) * 1000.0

    print(f"  xum batch (6 ok + 1 isolated fail, 3 M:N workers): {xum_ms:.1f} ms ({rep['aggregate_fps']} agg fps) vs FFmpeg loop {ff_ms:.1f} ms ({ff_ms/max(xum_ms,1):.2f}x faster)")
    print(f"  xum batch --skip-existing (6/6 skipped)          : {skip_ms:.1f} ms")


def suite_4_cross_platform_shaders(clip_a):
    print("\n[4/6] Cross-Platform Multi-Backend GPU Shader Codegen (`--backend metal|vulkan|webgpu`)")
    checks = {
        "metal": ("#include <metal_stdlib>", "kernel void xum_fused_kernel", "dstY.write"),
        "vulkan": ("#version 450", "layout(local_size_x = 16, local_size_y = 16", "imageStore(dstY"),
        "webgpu": ("@compute @workgroup_size(16, 16, 1)", "fn xum_fused_kernel", "textureStore(dstY"),
    }
    sizes = {}
    for bk, tokens in checks.items():
        p, _ = run_cmd([
            XUM, "plan", str(clip_a), "--reframe", "1080x1920", "--bg-blur", "20",
            "--exposure", "0.2", "--vignette", "0.25", "--backend", bk, "--show-shader"
        ])
        for tok in tokens:
            assert tok in p.stdout, f"Backend {bk} shader missing token '{tok}'"
        sizes[bk] = len(p.stdout)
    print(f"  Verified 3 GPU backends from 1 FusionConfig IR: Metal MSL ({sizes['metal']}B), Vulkan GLSL 450 ({sizes['vulkan']}B), WebGPU WGSL ({sizes['webgpu']}B)")


def suite_5_pure_xu_waveform(clip_a):
    print("\n[5/6] 100% Pure-Xu Broadcast Audio Waveform PNG (`xum waveform` vs FFmpeg `showwavespic`)")
    out_xum = OUT / "wave_xum.png"
    out_ff = OUT / "wave_ff.png"

    p, xum_ms = run_cmd([
        XUM, "waveform", str(clip_a), "-o", str(out_xum),
        "--width", "1280", "--height", "360", "--json"
    ])
    rep = json.loads(p.stdout)
    ffmpeg_verify_decode(out_xum)
    fp = ffprobe_json(out_xum)
    vs = fp["streams"][0]
    assert vs["codec_name"] == "png" and vs["width"] == 1280 and vs["height"] == 360

    _, ff_ms = run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(clip_a), "-filter_complex", "showwavespic=s=1280x360:split_channels=1",
        "-frames:v", "1", str(out_ff)
    ])
    print(f"  xum waveform (1280x360 Peak+RMS+LUFS PNG): {xum_ms:.1f} ms ({rep['output_bytes']/1024:.1f} KiB) vs FFmpeg {ff_ms:.1f} ms ({ff_ms/max(xum_ms,1):.2f}x faster)")


def suite_6_mcp_20_and_compat(clip_a, clip_b, batch_in):
    print("\n[6/6] 20-Tool MCP Server (`xum_compose`, `xum_batch`, `xum_waveform`) & Multi-Input `--ffmpeg` Compat")
    mcp_comp = OUT / "mcp_comp.mp4"
    mcp_batch = OUT / "mcp_batch_out"
    mcp_wave = OUT / "mcp_wave.png"

    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "xum_compose", "arguments": {"input_a": str(clip_a), "input_b": str(clip_b), "output": str(mcp_comp), "mode": "pip"}
        }},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
            "name": "xum_batch", "arguments": {"in_dir": str(batch_in), "out_dir": str(mcp_batch), "resize": "480p", "workers": 3}
        }},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
            "name": "xum_waveform", "arguments": {"input": str(clip_a), "output": str(mcp_wave), "width": 800, "height": 240}
        }},
    ]
    payload = "\n".join(json.dumps(r) for r in reqs) + "\n"
    p, mcp_ms = run_cmd([XUM, "serve", "--mcp"], input_text=payload)
    resps = [json.loads(ln) for ln in p.stdout.strip().splitlines() if ln.strip()]
    assert len(resps) == 5
    tools = [t["name"] for t in resps[1]["result"]["tools"]]
    assert len(tools) >= 20, f"Expected >=20 MCP tools, got {len(tools)}: {tools}"
    for req_t in ("xum_compose", "xum_batch", "xum_waveform"):
        assert req_t in tools, f"Missing MCP tool {req_t}"
    for r in resps[2:]:
        assert "error" not in r, f"MCP tool call failed: {r}"
    assert mcp_comp.exists() and mcp_wave.exists()

    # Check multi-input --ffmpeg compat translation
    pc, _ = run_cmd([
        XUM, "--ffmpeg", "-i", str(clip_a), "-i", str(clip_b),
        "-filter_complex", "[0:v][1:v]hstack=inputs=2[v]", "-c:v", "hevc",
        str(OUT / "compat_hstack.mp4"), "--explain", "--json"
    ])
    crep = json.loads(pc.stdout)
    assert crep["mode"] == "compose" and "--mode hstack" in crep["xum_command"], f"Unexpected compat: {crep}"
    print(f"  MCP Server: {len(tools)} tools exposed, xum_compose + xum_batch(6f) + xum_waveform executed in {mcp_ms:.1f} ms")
    print(f"  --ffmpeg compat: '{crep['xum_command']}'")


def main():
    print("Generating M7 dual-video & batch test fixtures via Apple Silicon VideoToolbox...")
    clip_a, clip_b, batch_in = ensure_fixtures()
    suite_1_dual_gpu_pip(clip_a, clip_b)
    suite_2_split_and_transitions(clip_a, clip_b)
    suite_3_mn_batch_pipeline(batch_in)
    suite_4_cross_platform_shaders(clip_a)
    suite_5_pure_xu_waveform(clip_a)
    suite_6_mcp_20_and_compat(clip_a, clip_b, batch_in)
    print("\nALL 6 MILESTONE 7 VERIFICATION & BENCHMARK SUITES PASSED!")


if __name__ == "__main__":
    main()
