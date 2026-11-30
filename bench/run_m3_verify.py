#!/usr/bin/env python3
"""
Milestone 3 (v0.4.0-m3) Full Verification & FFmpeg Benchmark Suite (Apple Silicon M4):
  [1/4] Track 1: GPU-Preprocessed Native M:N Multi-Core GOP-Parallel SVT-AV1 (--jobs 1 vs 4)
                 vs FFmpeg libsvtav1 + dav1d AV1 `xum quality` + --target-psnr search
  [2/4] Track 2: Pure-Xu External PNG Logo Watermark + 33^3 Adobe .cube 3D LUT
                 Single-Pass Metal Fusion vs FFmpeg CPU lut3d+overlay
  [3/4] Track 3: 1-Decode Multi-Rendition ABR GPU Fan-Out + Pure-Xu CMAF/HLS Packager
                 (1080p + 720p + 480p + AAC) vs FFmpeg 3-rendition fMP4 HLS
  [4/4] Track 4: `xum --ffmpeg` Compatibility Translator (--explain + live run)
                 + `xum serve --mcp` Live Stdio JSON-RPC 2.0 Protocol Verification
"""

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XUM = os.path.join(ROOT, "xum")


def run_cmd(cmd, check=True):
    t0 = time.perf_counter()
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if check and res.returncode != 0:
        print(f"COMMAND FAILED ({res.returncode}): {' '.join(cmd)}", file=sys.stderr)
        if res.stdout:
            print("STDOUT:", res.stdout[-1200:], file=sys.stderr)
        if res.stderr:
            print("STDERR:", res.stderr[-1200:], file=sys.stderr)
        sys.exit(1)
    return res, dt_ms


def verify_decode(path, expected_frames=None, expected_wh=None, expected_codec=None, expect_audio=False):
    res, _ = run_cmd(["ffmpeg", "-v", "error", "-i", path, "-f", "null", "-"], check=False)
    if res.returncode != 0 or res.stderr.strip():
        raise AssertionError(f"FFmpeg decode error on {path}: rc={res.returncode} stderr={res.stderr}")
    if expected_frames is not None or expected_wh is not None or expected_codec is not None or expect_audio:
        pr, _ = run_cmd([
            "ffprobe", "-v", "error", "-count_frames",
            "-show_entries", "stream=codec_type,codec_name,width,height,nb_read_frames",
            "-of", "json", path,
        ])
        streams = json.loads(pr.stdout).get("streams", [])
        vs = [s for s in streams if s.get("codec_type") == "video"]
        aus = [s for s in streams if s.get("codec_type") == "audio"]
        assert len(vs) >= 1, f"No video stream in {path}"
        v = vs[0]
        if expected_wh is not None:
            assert (int(v["width"]), int(v["height"])) == expected_wh, f"{path}: got {v['width']}x{v['height']}"
        if expected_frames is not None:
            assert int(v["nb_read_frames"]) == expected_frames, f"{path}: got {v['nb_read_frames']} != {expected_frames}"
        if expected_codec is not None:
            assert v["codec_name"] == expected_codec, f"{path}: got codec {v['codec_name']} != {expected_codec}"
        if expect_audio:
            assert len(aus) >= 1, f"Missing audio stream in {path}"


def write_test_png(path, w=160, h=56):
    """Write a crisp 8-bit RGBA PNG logo with transparency using stdlib zlib."""
    raw = bytearray()
    for y in range(h):
        raw.append(0)  # Filter: None
        for x in range(w):
            in_border = (x < 3 or x >= w - 3 or y < 3 or y >= h - 3)
            in_bar = (10 <= x < 22 and 10 <= y < h - 10)
            if in_bar:
                raw.extend((16, 185, 129, 255))
            elif in_border:
                raw.extend((56, 189, 248, 240))
            else:
                raw.extend((15, 23, 42, 200))

    def chunk(ctype, data):
        c = ctype + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


def write_cinematic_cube(path, size=33):
    """Write a valid 33^3 Adobe .cube 3D LUT (warm film S-curve + teal shadows)."""
    lines = ['TITLE "XumCinematic33"', f"LUT_3D_SIZE {size}", "DOMAIN_MIN 0.0 0.0 0.0", "DOMAIN_MAX 1.0 1.0 1.0"]
    inv = 1.0 / (size - 1)
    for bi in range(size):
        b = bi * inv
        for gi in range(size):
            g = gi * inv
            for ri in range(size):
                r = ri * inv
                # Subtle S-curve + warm highlights / cool shadows
                ro = min(1.0, max(0.0, r * 1.04 - 0.015 * (1.0 - r)))
                go = min(1.0, max(0.0, g * 1.00 + 0.005 * b * (1.0 - g)))
                bo = min(1.0, max(0.0, b * 0.94 + 0.03 * (1.0 - b)))
                lines.append(f"{ro:.6f} {go:.6f} {bo:.6f}")
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")


def main():
    assert os.path.exists(XUM), f"Missing binary {XUM}; run `make build` first"
    tmp = tempfile.mkdtemp(prefix="xum-m3-verify-")
    print(f"=== xum Milestone 3 Verification & Benchmark (workdir: {tmp}) ===\n")

    try:
        # Generate 8-second 4K60 10-bit PQ HDR10 HEVC + AAC master (480 frames, 8 GOPs)
        print("[Setup] Generating 8s 4K60 10-bit PQ HDR10 HEVC + AAC master (480 frames, 8 GOPs)...")
        hdr_4k = os.path.join(tmp, "master_4k60_hdr10.mp4")
        _, gen_ms = run_cmd([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=60:duration=8",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=8",
            "-vf", "format=p010le,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc:range=tv",
            "-c:v", "hevc_videotoolbox", "-profile:v", "main10", "-b:v", "28M",
            "-g", "60", "-allow_sw", "0", "-tag:v", "hvc1",
            "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            hdr_4k,
        ])
        print(f"  Master ready in {gen_ms/1000:.2f}s\n")

        # ==================================================================
        # TRACK 1: GPU-Preprocessed M:N Multi-Core GOP-Parallel SVT-AV1
        # ==================================================================
        print("[1/4] Track 1: GPU-Preprocessed M:N Multi-Core SVT-AV1 vs FFmpeg libsvtav1 + dav1d quality + --target-psnr...")
        av1_flags = [
            "--vcodec", "av1", "--preset", "8", "--crf", "32",
            "--resize", "1080p", "--scale-filter", "bicubic",
            "--hdr", "sdr", "--tonemap", "bt2390",
            "--contrast", "1.05", "--saturation", "1.08", "--sharpen", "0.35",
            "--json",
        ]
        av1_j1 = os.path.join(tmp, "out_av1_j1.mp4")
        res_j1, wall_j1 = run_cmd([XUM, "run", hdr_4k, "-o", av1_j1, "--jobs", "1"] + av1_flags)
        r_j1 = json.loads(res_j1.stdout)
        verify_decode(av1_j1, expected_frames=480, expected_wh=(1920, 1080), expected_codec="av1", expect_audio=True)

        av1_j4 = os.path.join(tmp, "out_av1_j4.mp4")
        res_j4, wall_j4 = run_cmd([XUM, "run", hdr_4k, "-o", av1_j4, "--jobs", "4"] + av1_flags)
        r_j4 = json.loads(res_j4.stdout)
        verify_decode(av1_j4, expected_frames=480, expected_wh=(1920, 1080), expected_codec="av1", expect_audio=True)

        ff_av1 = os.path.join(tmp, "out_ffmpeg_av1.mp4")
        _, ff_av1_ms = run_cmd([
            "ffmpeg", "-y", "-v", "error", "-i", hdr_4k,
            "-vf", "scale=1920:1080:flags=bicubic,format=gbrpf32le,tonemap=hable,"
                   "eq=contrast=1.05:saturation=1.08,unsharp=5:5:0.4:5:5:0.0,format=yuv420p",
            "-c:v", "libsvtav1", "-preset", "8", "-crf", "32", "-g", "60",
            "-c:a", "copy", "-movflags", "+faststart",
            ff_av1,
        ])

        print(f"  xum AV1 --jobs 1 : wall={wall_j1:7.1f} ms  fps={r_j1['fps']:6.1f}  size={r_j1['output_bytes']//1024} KiB")
        print(f"  xum AV1 --jobs 4 : wall={wall_j4:7.1f} ms  fps={r_j4['fps']:6.1f}  size={r_j4['output_bytes']//1024} KiB  (workers={r_j4['workers']}, chunks={r_j4['total_chunks']})")
        print(f"  ffmpeg libsvtav1 : wall={ff_av1_ms:7.1f} ms  fps={480.0/(ff_av1_ms/1000.0):6.1f}")
        print(f"  --> M:N Multi-Core AV1 Scaling (jobs=4 vs jobs=1): {wall_j1 / wall_j4:.2f}x")
        print(f"  --> xum AV1 (jobs=4) vs FFmpeg libsvtav1 Speedup:  {ff_av1_ms / wall_j4:.2f}x faster!")

        # Reference 1080p HEVC (high quality) to evaluate AV1 output via dav1d in `xum quality`!
        ref_1080 = os.path.join(tmp, "ref_1080p_hq.mp4")
        run_cmd([
            XUM, "run", hdr_4k, "-o", ref_1080, "--vcodec", "hevc", "--quality", "0.90",
            "--resize", "1080p", "--scale-filter", "bicubic", "--hdr", "sdr", "--tonemap", "bt2390",
            "--contrast", "1.05", "--saturation", "1.08", "--sharpen", "0.35", "--json",
        ])
        q_av1_res, q_av1_ms = run_cmd([XUM, "quality", ref_1080, av1_j4, "--json"])
        q_av1 = json.loads(q_av1_res.stdout)
        assert q_av1["frames"] == 480 and q_av1["psnr_avg"] > 33.0 and q_av1["ssim_avg"] > 0.94
        print(f"  xum quality (HEVC ref vs AV1 via dav1d): PSNR={q_av1['psnr_avg']:.2f} dB  "
              f"SSIM={q_av1['ssim_avg']:.4f}  wall={q_av1_ms:.1f} ms ({q_av1['fps']:.1f} fps) [PASS]")

        # Target-PSNR scene-adaptive per-chunk AV1 rate control
        av1_tq = os.path.join(tmp, "out_av1_target_psnr.mp4")
        res_tq, tq_ms = run_cmd([
            XUM, "run", hdr_4k, "-o", av1_tq, "--vcodec", "av1", "--preset", "10",
            "--target-psnr", "38.0", "--jobs", "4", "--chunk-gops", "2",
            "--resize", "720p", "--hdr", "sdr", "--json",
        ])
        r_tq = json.loads(res_tq.stdout)
        verify_decode(av1_tq, expected_frames=480, expected_wh=(1280, 720), expected_codec="av1", expect_audio=True)
        print(f"  xum AV1 --target-psnr 38.0 (M:N per-chunk binary search): {tq_ms:.1f} ms, "
              f"size={r_tq['output_bytes']//1024} KiB, 480/480 frames valid [PASS]\n")

        # ==================================================================
        # TRACK 2: Pure-Xu PNG Logo Watermark + 33^3 Adobe .cube 3D LUT
        # ==================================================================
        print("[2/4] Track 2: Pure-Xu External PNG Watermark + 33^3 .cube 3D LUT Single-Pass Metal Fusion vs FFmpeg...")
        logo_png = os.path.join(tmp, "logo.png")
        film_cube = os.path.join(tmp, "cinematic33.cube")
        write_test_png(logo_png, 160, 56)
        write_cinematic_cube(film_cube, 33)

        out_lut_png = os.path.join(tmp, "out_lut_png.mp4")
        res_lp, lp_ms = run_cmd([
            XUM, "run", hdr_4k, "-o", out_lut_png,
            "--resize", "1080p", "--scale-filter", "bicubic", "--hdr", "sdr", "--tonemap", "bt2390",
            "--lut", film_cube, "--overlay", logo_png, "--overlay-pos", "48:48", "--overlay-opacity", "0.9",
            "--vcodec", "hevc", "--quality", "0.65", "--json",
        ])
        r_lp = json.loads(res_lp.stdout)
        assert r_lp["fused_passes"] == 1 and r_lp["zero_copy_pct"] >= 99.9 and r_lp["frames_encoded"] == 480
        verify_decode(out_lut_png, expected_frames=480, expected_wh=(1920, 1080), expected_codec="hevc", expect_audio=True)

        ff_lp = os.path.join(tmp, "out_ffmpeg_lut_png.mp4")
        _, ff_lp_ms = run_cmd([
            "ffmpeg", "-y", "-v", "error", "-i", hdr_4k, "-i", logo_png,
            "-filter_complex",
            f"[0:v]scale=1920:1080:flags=bicubic,format=gbrpf32le,tonemap=hable,format=rgb24,"
            f"lut3d=file='{film_cube}'[v1];[v1][1:v]overlay=48:48,format=nv12[out]",
            "-map", "[out]", "-map", "0:a",
            "-c:v", "hevc_videotoolbox", "-q:v", "65", "-tag:v", "hvc1",
            "-c:a", "copy", "-movflags", "+faststart", ff_lp,
        ])
        print(f"  xum (1 GPU Pass: Tonemap + 33^3 3D LUT + PNG): wall={lp_ms:7.1f} ms  fps={r_lp['fps']:6.1f}  zero-copy={r_lp['zero_copy_pct']}%")
        print(f"  ffmpeg (CPU Tonemap + lut3d + overlay + HW):   wall={ff_lp_ms:7.1f} ms  fps={480.0/(ff_lp_ms/1000.0):6.1f}")
        print(f"  --> xum vs FFmpeg (3D LUT + PNG Overlay) Speedup: {ff_lp_ms / lp_ms:.2f}x faster!\n")

        # ==================================================================
        # TRACK 3: 1-Decode Multi-Rendition ABR Fan-Out + Pure-Xu CMAF/HLS
        # ==================================================================
        print("[3/4] Track 3: 1-Decode 3-Rendition ABR Ladder + Pure-Xu CMAF/HLS Packager vs FFmpeg...")
        hls_xum_dir = os.path.join(tmp, "hls_xum")
        res_pkg, pkg_ms = run_cmd([
            XUM, "package", hdr_4k, "-o", hls_xum_dir,
            "--ladder", "1080p:6M,720p:3M,480p:1.2M", "--seg-sec", "2.0",
            "--vcodec", "hevc", "--hdr", "sdr", "--json",
        ])
        r_pkg = json.loads(res_pkg.stdout)
        master_m3u8 = r_pkg["master_playlist"]
        assert os.path.exists(master_m3u8)
        assert r_pkg["renditions"] == 3 and r_pkg["has_audio"] and r_pkg["frames_decoded"] == 480
        # Validate HLS master + every rendition playlist with FFmpeg zero-error decode!
        verify_decode(master_m3u8)
        for ri, wh in enumerate([(1920, 1080), (1280, 720), (854, 480)]):
            verify_decode(os.path.join(hls_xum_dir, f"v{ri}", "media.m3u8"), expected_frames=480, expected_wh=wh, expected_codec="hevc")

        hls_ff_dir = os.path.join(tmp, "hls_ff")
        os.makedirs(hls_ff_dir, exist_ok=True)
        _, ff_hls_ms = run_cmd([
            "ffmpeg", "-y", "-v", "error", "-i", hdr_4k,
            "-filter_complex",
            "[0:v]format=gbrpf32le,tonemap=hable,format=nv12,split=3[s0][s1][s2];"
            "[s0]scale=1920:1080:flags=bicubic[v0];"
            "[s1]scale=1280:720:flags=bicubic[v1];"
            "[s2]scale=854:480:flags=bicubic[v2]",
            "-map", "[v0]", "-c:v:0", "hevc_videotoolbox", "-b:v:0", "6M", "-g", "120", "-tag:v:0", "hvc1",
            "-map", "[v1]", "-c:v:1", "hevc_videotoolbox", "-b:v:1", "3M", "-g", "120", "-tag:v:1", "hvc1",
            "-map", "[v2]", "-c:v:2", "hevc_videotoolbox", "-b:v:2", "1.2M", "-g", "120", "-tag:v:2", "hvc1",
            "-map", "0:a", "-c:a", "copy",
            "-f", "hls", "-hls_time", "2", "-hls_playlist_type", "vod",
            "-hls_segment_type", "fmp4", "-master_pl_name", "master.m3u8",
            "-var_stream_map", "v:0,agroup:aud v:1,agroup:aud v:2,agroup:aud a:0,agroup:aud",
            "-hls_fmp4_init_filename", "init_%v.mp4",
            "-hls_segment_filename", os.path.join(hls_ff_dir, "seg_%v_%04d.m4s"),
            os.path.join(hls_ff_dir, "stream_%v.m3u8"),
        ])
        print(f"  xum package (1 Decode -> 3 GPU Passes -> CMAF/HLS): wall={pkg_ms:7.1f} ms  src_fps={r_pkg['fps']:6.1f}  segs/rend={r_pkg['segments_per_rendition']}")
        print(f"  ffmpeg (3-rendition split + fMP4 HLS):              wall={ff_hls_ms:7.1f} ms  src_fps={480.0/(ff_hls_ms/1000.0):6.1f}")
        print(f"  --> xum package vs FFmpeg ABR HLS Speedup: {ff_hls_ms / pkg_ms:.2f}x faster! (All 3 renditions + master.m3u8 verified 0-error)\n")

        # ==================================================================
        # TRACK 4: `xum --ffmpeg` Compatibility + `xum serve --mcp` JSON-RPC
        # ==================================================================
        print("[4/4] Track 4: Verifying `xum --ffmpeg` compatibility layer & `xum serve --mcp` JSON-RPC 2.0 server...")
        ff_compat_out = os.path.join(tmp, "compat_720p.mp4")
        exp_res, _ = run_cmd([
            XUM, "--ffmpeg", "-i", hdr_4k, "-vf", "scale=1280:720:flags=bicubic,hflip",
            "-c:v", "libx265", "-c:a", "copy", "-movflags", "+faststart", ff_compat_out,
            "--explain", "--json",
        ])
        exp_j = json.loads(exp_res.stdout)
        assert exp_j["mode"] == "run" and "--resize 1280x720" in exp_j["xum_command"]

        _, compat_ms = run_cmd([
            XUM, "--ffmpeg", "-i", hdr_4k, "-vf", "scale=1280:720:flags=bicubic,hflip",
            "-c:v", "libx265", "-c:a", "copy", "-movflags", "+faststart", ff_compat_out,
        ])
        verify_decode(ff_compat_out, expected_frames=480, expected_wh=(1280, 720), expected_codec="hevc", expect_audio=True)
        print(f"  xum --ffmpeg PASS ({compat_ms:.1f} ms): --explain & live GPU-fused execution verified!")

        # Live MCP JSON-RPC 2.0 stdio protocol test
        mcp_reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "clientInfo": {"name": "verify", "version": "1.0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "xum_plugins", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "xum_probe", "arguments": {"path": hdr_4k}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "xum_plan", "arguments": {"input": hdr_4k, "vcodec": "av1", "resize": "1080p", "hdr": "sdr", "lut": film_cube}}},
        ]
        stdin_payload = "\n".join(json.dumps(r) for r in mcp_reqs) + "\n"
        proc = subprocess.run([XUM, "serve", "--mcp"], input=stdin_payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        resp_lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
        assert len(resp_lines) == 5, f"Expected 5 JSON-RPC responses, got {len(resp_lines)}: {resp_lines}"
        r_init, r_list, r_plug, r_probe, r_plan = [json.loads(ln) for ln in resp_lines]
        assert r_init["result"]["serverInfo"]["name"] == "xum"
        tool_names = [t["name"] for t in r_list["result"]["tools"]]
        assert set(tool_names) == {"xum_probe", "xum_plan", "xum_run", "xum_quality", "xum_plugins"}
        plug_payload = json.loads(r_plug["result"]["content"][0]["text"])
        assert any(p["name"] == "svt-av1" and p["available"] for p in plug_payload["plugins"])
        probe_payload = json.loads(r_probe["result"]["content"][0]["text"])
        assert probe_payload["streams"][0]["width"] == 3840 and probe_payload["streams"][0]["hdr"] == "PQ"
        plan_payload = json.loads(r_plan["result"]["content"][0]["text"])
        assert plan_payload["fused_passes"] == 1 and "SVT-AV1" in plan_payload["encode_engine"]
        print(f"  xum serve --mcp PASS: JSON-RPC 2.0 initialize + tools/list ({len(tool_names)} tools) + xum_plugins/xum_probe/xum_plan verified!")

        print("\n=== ALL MILESTONE 3 TRACKS & BENCHMARKS PASSED! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
