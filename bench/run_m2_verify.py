#!/usr/bin/env python3
"""
Milestone 2 Verification & Benchmark Suite for xum (Apple Silicon M4):
  1. Native xu-dev M:N Multi-Core GOP-Parallel Transcode Scaling (--jobs 1/2/3/4) vs FFmpeg
     on 10s 4K60 10-bit PQ HDR10 HEVC + AAC (600 frames, 10 GOPs) -> 1080p SDR + Full GPU Filter Chain
  2. Stitched MKV parallel output integrity check
  3. Atomic Checkpoint & `--resume` Fault-Recovery Verification
  4. Multi-Core Pure-Xu `xum quality` (PSNR + 8x8 SSIM) Accuracy & Speed vs FFmpeg `psnr;ssim`
  5. Declarative `.xun` Media Pipeline (`xum plan` + `xum run` + CLI flag override)
  6. Dynamic `dlopen` Codec Plugin Discovery (`xum plugins --json`)
"""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XUM = os.path.join(ROOT, "xum")


def run_cmd(cmd, check=True, capture=True):
    t0 = time.perf_counter()
    res = subprocess.run(
        cmd,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
        text=True,
    )
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if check and res.returncode != 0:
        print(f"COMMAND FAILED ({res.returncode}): {' '.join(cmd)}", file=sys.stderr)
        if res.stdout:
            print("STDOUT:", res.stdout[-1200:], file=sys.stderr)
        if res.stderr:
            print("STDERR:", res.stderr[-1200:], file=sys.stderr)
        sys.exit(1)
    return res, dt_ms


def verify_ffmpeg_decode(path, expected_frames, expected_w, expected_h, expect_audio=True):
    # Full bitstream decode check with zero error tolerance
    res, _ = run_cmd(["ffmpeg", "-v", "error", "-i", path, "-f", "null", "-"], check=False)
    if res.returncode != 0 or res.stderr.strip():
        raise AssertionError(f"FFmpeg decode error on {path}: rc={res.returncode} stderr={res.stderr}")
    # Probe stream geometry & exact frame count
    pr, _ = run_cmd([
        "ffprobe", "-v", "error", "-count_frames",
        "-show_entries", "stream=codec_type,codec_name,width,height,nb_read_frames",
        "-of", "json", path,
    ])
    info = json.loads(pr.stdout)
    streams = info.get("streams", [])
    vstreams = [s for s in streams if s.get("codec_type") == "video"]
    astreams = [s for s in streams if s.get("codec_type") == "audio"]
    assert len(vstreams) == 1, f"Expected 1 video stream in {path}, got {len(vstreams)}"
    v = vstreams[0]
    w = int(v["width"])
    h = int(v["height"])
    n = int(v["nb_read_frames"])
    assert (w, h) == (expected_w, expected_h), f"Geometry mismatch in {path}: {w}x{h} != {expected_w}x{expected_h}"
    assert n == expected_frames, f"Frame count mismatch in {path}: {n} != {expected_frames}"
    if expect_audio:
        assert len(astreams) >= 1, f"Missing audio stream in {path}"


def main():
    assert os.path.exists(XUM), f"Missing binary {XUM}; run `make build` first"
    tmp = tempfile.mkdtemp(prefix="xum-m2-verify-")
    print(f"=== xum Milestone 2 Verification & Benchmark (workdir: {tmp}) ===\n")

    try:
        # ------------------------------------------------------------------
        # 0. Verify `xum plugins --json`
        # ------------------------------------------------------------------
        print("[1/5] Verifying dynamic dlopen codec plugins (`xum plugins --json`)...")
        res, dt = run_cmd([XUM, "plugins", "--json"])
        pdata = json.loads(res.stdout)
        plugins = {p["name"]: p for p in pdata["plugins"]}
        assert plugins["xum-containers"]["available"], "xum-containers must be available"
        assert plugins["apple-videotoolbox-metal"]["available"], "Apple HW pipeline must be available"
        avail_ext = [k for k, v in plugins.items() if v["available"] and k not in ("xum-containers", "apple-videotoolbox-metal")]
        print(f"  PASS ({dt:.1f} ms): {len(plugins)} engines probed; dynamic dlopen plugins available: {', '.join(avail_ext)}\n")

        # ------------------------------------------------------------------
        # Generate 10-second 4K60 10-bit PQ HDR10 HEVC + AAC fixture (600 frames, 10 GOPs)
        # ------------------------------------------------------------------
        print("[2/5] Generating 10s 4K60 10-bit PQ HDR10 HEVC + AAC fixture (600 frames, 10 GOPs)...")
        hdr_4k = os.path.join(tmp, "src_4k60_hdr10_10s.mp4")
        _, gen_ms = run_cmd([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=60:duration=10",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=10",
            "-vf", "format=p010le,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc:range=tv",
            "-c:v", "hevc_videotoolbox", "-profile:v", "main10", "-b:v", "28M",
            "-g", "60", "-allow_sw", "0", "-tag:v", "hvc1",
            "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            hdr_4k,
        ])
        probe_res, _ = run_cmd([XUM, "probe", hdr_4k, "--json"])
        pinfo = json.loads(probe_res.stdout)
        vs = [s for s in pinfo["streams"] if s["kind"] == "video"][0]
        print(f"  Fixture ready in {gen_ms/1000:.2f}s: {vs['width']}x{vs['height']} {vs['codec']} "
              f"{vs['samples']} frames, {vs['keyframes']} keyframes (GOP avg={vs['gop_avg']}), "
              f"color={vs['color']['bit_depth']}-bit {vs['color']['hdr']}\n")
        assert vs["samples"] == 600, f"Expected 600 frames, got {vs['samples']}"
        assert vs["keyframes"] >= 8, f"Expected >=8 GOP keyframes for parallel test, got {vs['keyframes']}"

        # ------------------------------------------------------------------
        # Test 2: M:N Multi-Core GOP-Parallel Scaling (--jobs 1, 2, 3, 4) vs FFmpeg
        # ------------------------------------------------------------------
        print("[3/5] Benchmarking Native M:N Multi-Core GOP-Parallel Scaling vs FFmpeg (4K60 10-bit HDR10 -> 1080p SDR + Full GPU Filter Chain)...")
        base_flags = [
            "--resize", "1080p", "--scale-filter", "bicubic",
            "--hdr", "sdr", "--tonemap", "bt2390",
            "--vcodec", "hevc", "--quality", "0.65",
            "--exposure", "0.08", "--contrast", "1.05", "--saturation", "1.08",
            "--sharpen", "0.35", "--vignette", "0.18", "--overlay-badge",
            "--json",
        ]

        xum_results = {}
        for j in (1, 2, 3, 4):
            out_p = os.path.join(tmp, f"out_j{j}.mp4")
            cmd = [XUM, "run", hdr_4k, "-o", out_p, "--jobs", str(j)] + base_flags
            res, wall_ms = run_cmd(cmd)
            rep = json.loads(res.stdout)
            verify_ffmpeg_decode(out_p, 600, 1920, 1080, expect_audio=True)
            assert rep["frames_encoded"] == 600, f"jobs={j} encoded {rep['frames_encoded']} != 600"
            assert rep["zero_copy_pct"] >= 99.9, f"jobs={j} zero-copy={rep['zero_copy_pct']}%"
            xum_results[j] = (wall_ms, rep)
            print(f"  xum --jobs {j}: wall={wall_ms:7.1f} ms  internal={rep['total_ms']:7.1f} ms  "
                  f"fps={rep['fps']:6.1f} ({rep['speed_x']:.2f}x RT)  "
                  f"chunks={rep['total_chunks']}  workers={rep['workers']}  zero-copy={rep['zero_copy_pct']}%")

        # Also test MKV parallel stitched output
        out_mkv = os.path.join(tmp, "out_j4.mkv")
        res_mkv, mkv_ms = run_cmd([XUM, "run", hdr_4k, "-o", out_mkv, "--jobs", "4"] + base_flags)
        rep_mkv = json.loads(res_mkv.stdout)
        verify_ffmpeg_decode(out_mkv, 600, 1920, 1080, expect_audio=True)
        print(f"  xum --jobs 4 (MKV stitched): wall={mkv_ms:7.1f} ms  fps={rep_mkv['fps']:6.1f}  frames={rep_mkv['frames_encoded']} [PASS]")

        # Head-to-head FFmpeg equivalent (HDR tonemap + scale + eq + unsharp + vignette + hevc_videotoolbox)
        ff_out = os.path.join(tmp, "out_ffmpeg.mp4")
        _, ff_ms = run_cmd([
            "ffmpeg", "-y", "-v", "error", "-i", hdr_4k,
            "-vf", "scale=1920:1080:flags=bicubic,format=gbrpf32le,tonemap=hable,"
                   "eq=contrast=1.05:saturation=1.08:brightness=0.03,"
                   "unsharp=5:5:0.4:5:5:0.0,vignette=PI/8,format=nv12",
            "-c:v", "hevc_videotoolbox", "-q:v", "65", "-tag:v", "hvc1",
            "-c:a", "copy", "-movflags", "+faststart",
            ff_out,
        ])
        ff_fps = 600.0 / (ff_ms / 1000.0)
        best_j = min(xum_results.keys(), key=lambda k: xum_results[k][0])
        best_wall, best_rep = xum_results[best_j]
        j1_wall, _ = xum_results[1]
        print(f"  ffmpeg (HW encode + CPU HDR tonemap/filters): wall={ff_ms:7.1f} ms  fps={ff_fps:6.1f} ({ff_fps/60.0:.2f}x RT)")
        print(f"  --> M:N Parallel Speedup (jobs={best_j} vs jobs=1): {j1_wall / best_wall:.2f}x")
        print(f"  --> xum (jobs={best_j}) vs FFmpeg Speedup:         {ff_ms / best_wall:.2f}x faster!\n")

        # ------------------------------------------------------------------
        # Test 3: Atomic Checkpoint & `--resume` Verification
        # ------------------------------------------------------------------
        print("[4/5] Verifying atomic checkpoints & `--resume` recovery + `.xun` declarative pipeline...")
        res_out = os.path.join(tmp, "resumed.mp4")
        res1, t_full = run_cmd([
            XUM, "run", hdr_4k, "-o", res_out,
            "--jobs", "4", "--chunk-gops", "2", "--keep-state",
        ] + base_flags)
        r1 = json.loads(res1.stdout)
        state_dir = res_out + ".xum-state"
        assert os.path.isdir(state_dir), "Expected .xum-state directory with --keep-state"
        assert r1["total_chunks"] == 5, f"Expected 5 chunks (10 GOPs / 2), got {r1['total_chunks']}"

        # Simulate crash / interruption by deleting chunks 2 and 4 (keep 3 of 5 completed)
        removed = 0
        for cid in (2, 4):
            for ext in (".vdat", ".meta"):
                for p in Path(state_dir).rglob(f"chunk_{cid:04d}{ext}"):
                    p.unlink()
                    removed += 1
        assert removed == 4, f"Expected to remove 4 checkpoint files, removed {removed}"

        res2, t_resume = run_cmd([
            XUM, "run", hdr_4k, "-o", res_out,
            "--jobs", "4", "--chunk-gops", "2", "--resume",
        ] + base_flags)
        r2 = json.loads(res2.stdout)
        assert r2["resumed_chunks"] == 3, f"Expected 3 resumed chunks, got {r2['resumed_chunks']}"
        assert r2["encoded_chunks"] == 2, f"Expected 2 encoded chunks, got {r2['encoded_chunks']}"
        assert r2["frames_encoded"] == 600, f"Expected 600 stitched frames after resume, got {r2['frames_encoded']}"
        assert not os.path.exists(state_dir), "Expected .xum-state auto-cleaned after successful non-keep-state run"
        verify_ffmpeg_decode(res_out, 600, 1920, 1080, expect_audio=True)
        print(f"  --resume PASS: skipped {r2['resumed_chunks']}/{r2['total_chunks']} chunks, "
              f"re-encoded {r2['encoded_chunks']}, time {t_full:.1f} ms -> {t_resume:.1f} ms "
              f"({t_full / t_resume:.2f}x faster on 60% checkpoint!)")

        # Verify `.xun` declarative pipeline (`xum plan` + `xum run` + CLI override)
        xun_file = os.path.join(tmp, "job.xun")
        xun_out = os.path.join(tmp, "xun_out.mp4")
        xun_override = os.path.join(tmp, "xun_override.mp4")
        with open(xun_file, "w") as f:
            f.write(
                f'input: "{hdr_4k}"\n'
                f'output: "{xun_out}"\n'
                f'encode:\n'
                f'  vcodec: "hevc"\n'
                f'  quality: 0.65\n'
                f'  hdr: "sdr"\n'
                f'  tonemap: "bt2390"\n'
                f'  copy_audio: true\n'
                f'filters:\n'
                f'  resize: "1080p"\n'
                f'  scale_filter: "bicubic"\n'
                f'  exposure: 0.08\n'
                f'  contrast: 1.05\n'
                f'  saturation: 1.08\n'
                f'  sharpen: 0.35\n'
                f'  vignette: 0.18\n'
                f'  overlay_badge: true\n'
                f'parallel:\n'
                f'  jobs: 3\n'
            )
        plan_res, _ = run_cmd([XUM, "plan", xun_file, "--json"])
        plan_j = json.loads(plan_res.stdout)
        assert plan_j["dst_resolution"] == "1920x1080" and plan_j["fused_passes"] == 1
        xun_res, xun_ms = run_cmd([XUM, "run", xun_file, "-o", xun_override, "--json"])
        xun_j = json.loads(xun_res.stdout)
        assert xun_j["output"] == xun_override and xun_j["workers"] == 3 and xun_j["frames_encoded"] == 600
        verify_ffmpeg_decode(xun_override, 600, 1920, 1080, expect_audio=True)
        print(f"  .xun DSL PASS: planned & executed in {xun_ms:.1f} ms (workers={xun_j['workers']}, "
              f"fps={xun_j['fps']}, CLI `-o` override verified)\n")

        # ------------------------------------------------------------------
        # Test 4: Multi-Core `xum quality` Accuracy & Speed vs FFmpeg `psnr;ssim`
        # ------------------------------------------------------------------
        print("[5/5] Verifying Multi-Core `xum quality` (PSNR + 8x8 SSIM) Accuracy & Speed vs FFmpeg...")
        ref_1080 = os.path.join(tmp, "ref_1080p60.mp4")
        dist_1080 = os.path.join(tmp, "dist_1080p60.mp4")
        run_cmd([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=60:duration=5",
            "-pix_fmt", "nv12", "-c:v", "hevc_videotoolbox", "-b:v", "24M", "-tag:v", "hvc1",
            ref_1080,
        ])
        run_cmd([
            "ffmpeg", "-y", "-v", "error", "-i", ref_1080,
            "-c:v", "hevc_videotoolbox", "-b:v", "2.5M", "-tag:v", "hvc1",
            dist_1080,
        ])

        q1_res, q1_wall_ms = run_cmd([XUM, "quality", ref_1080, dist_1080, "--threads", "1", "--json"])
        q1 = json.loads(q1_res.stdout)
        q_res, q_wall_ms = run_cmd([XUM, "quality", ref_1080, dist_1080, "--json"])
        q = json.loads(q_res.stdout)

        ff_q_res, ff_q_ms = run_cmd([
            "ffmpeg", "-v", "info", "-i", dist_1080, "-i", ref_1080,
            "-filter_complex", "[0:v]split[d1][d2];[1:v]split[r1][r2];[d1][r1]psnr;[d2][r2]ssim",
            "-f", "null", "-",
        ])
        m_psnr = re.search(r"PSNR\s+y:([0-9.]+)", ff_q_res.stderr)
        m_ssim = re.search(r"SSIM\s+Y:([0-9.]+)", ff_q_res.stderr)
        assert m_psnr and m_ssim, f"Failed to parse FFmpeg PSNR/SSIM from stderr:\n{ff_q_res.stderr[-600:]}"
        ff_psnr_y = float(m_psnr.group(1))
        ff_ssim_y = float(m_ssim.group(1))
        psnr_diff = abs(q["psnr_avg"] - ff_psnr_y)
        ssim_diff = abs(q["ssim_avg"] - ff_ssim_y)

        print(f"  xum quality ( 1 thread  + HW VT): PSNR={q1['psnr_avg']:.2f} dB  SSIM={q1['ssim_avg']:.4f}  "
              f"wall={q1_wall_ms:.1f} ms  ({q1['fps']:.1f} fps, {q1['frames']} frames)")
        print(f"  xum quality ({q['threads']:2d} threads + HW VT): PSNR={q['psnr_avg']:.2f} dB  SSIM={q['ssim_avg']:.4f}  "
              f"wall={q_wall_ms:.1f} ms  ({q['fps']:.1f} fps, {q['frames']} frames)")
        print(f"  ffmpeg -filter_complex psnr;ssim: PSNR={ff_psnr_y:.2f} dB  SSIM={ff_ssim_y:.4f}  "
              f"wall={ff_q_ms:.1f} ms  ({q['frames'] / (ff_q_ms / 1000.0):.1f} fps)")
        print(f"  --> Multi-Core Speedup ({q['threads']}T vs 1T): {q1_wall_ms / q_wall_ms:.2f}x  |  "
              f"vs FFmpeg: {ff_q_ms / q_wall_ms:.2f}x faster!")
        print(f"  --> Accuracy Delta: |ΔPSNR| = {psnr_diff:.2f} dB, |ΔSSIM| = {ssim_diff:.4f}")

        assert q["frames"] == 300, f"Expected 300 frames evaluated, got {q['frames']}"
        assert psnr_diff < 0.35, f"PSNR mismatch too large: {q['psnr_avg']} vs {ff_psnr_y}"
        assert ssim_diff < 0.015, f"SSIM mismatch too large: {q['ssim_avg']} vs {ff_ssim_y}"

        print("\n=== ALL MILESTONE 2 CHECKS & BENCHMARKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
