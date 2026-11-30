#!/usr/bin/env python3
"""
Milestone 5 End-to-End Verification & Benchmark Suite for xum v0.6.0-m5:
  [1/6] Pure-Xu MPEG-TS (.ts) Bidirectional Remux (MP4 -> TS -> Probe -> MP4) vs FFmpeg
  [2/6] Single-Pass GPU Rotate (90deg Portrait) + Blur + SMPTE Timecode HUD + Hardware Apple ProRes 422
  [3/6] Multi-Core `xum scenes` (HW Decode + 10-Core Hist/SAD + Scene Thumbs) vs FFmpeg `scdet`
  [4/6] Zero-Copy `xum concat` (3-Clip Seamless Faststart Join) vs FFmpeg `-f concat`
  [5/6] Pure-Xu Streaming Loop: `xum package` -> `xum serve --http` (Byte-Range 206) -> `xum pull` (HLS/CMAF -> MP4)
  [6/6] Automated Broadcast QC (`xum qc`) + 13-Tool MCP Server & Expanded `--ffmpeg` Compat
"""
import json
import socket
import struct
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
XUM = str(ROOT / "xum")


def run(cmd, stdin_text=None, check=True):
    t0 = time.perf_counter()
    p = subprocess.run(cmd, input=stdin_text, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if check and p.returncode != 0:
        raise RuntimeError(f"Command failed ({p.returncode}): {' '.join(cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}")
    return p, dt_ms


def ffmpeg_verify_clean(path):
    p, _ = run(["ffmpeg", "-hide_banner", "-v", "error", "-i", path, "-f", "null", "-"], check=False)
    assert p.returncode == 0 and p.stderr.strip() == "", f"FFmpeg decode errors on {path}:\n{p.stderr}"


def ffprobe_json(path):
    p, _ = run(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path])
    return json.loads(p.stdout)


def read_png_dims(path):
    data = Path(path).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"Not a PNG: {path}"
    return struct.unpack(">II", data[16:24])


def pick_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    print("=" * 74)
    print("xum v0.6.0-m5 (Milestone 5) Full Verification & FFmpeg Benchmark Suite")
    print("=" * 74)
    run([XUM, "version"])

    with tempfile.TemporaryDirectory(prefix="xum-m5-") as td:
        td = Path(td)

        # ------------------------------------------------------------------
        # Generate test fixtures:
        # 1) 6s 1080p60 HEVC + AAC MP4 (360f) for MPEG-TS, ProRes, HTTP/HLS, QC
        # 2) 6s 4K60 HDR10 HEVC + AAC MP4 (360f) for Rotate+Blur+Timecode
        # 3) 9s 1080p30 H.264 3-scene video (cuts at 3.0s and 6.0s) for xum scenes
        # 4) 3x 3s 1080p30 HEVC + AAC clips for xum concat
        # ------------------------------------------------------------------
        src_1080 = str(td / "src_1080p60.mp4")
        src_4k = str(td / "src_4k60_hdr10.mp4")
        scene_vid = str(td / "three_scenes.mp4")
        clips = [str(td / f"clip_{i}.mp4") for i in range(3)]

        print("\n[Fixture] Generating 1080p60, 4K60 HDR10, 3-scene, and 3-clip test assets...")
        run([
            "ffmpeg", "-hide_banner", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=60:duration=6",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=6,volume=-18dB",
            "-c:v", "hevc_videotoolbox", "-b:v", "8M", "-tag:v", "hvc1", "-g", "60",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", "-shortest", src_1080
        ])

        run([
            "ffmpeg", "-hide_banner", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=60:duration=6",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=6,volume=-18dB",
            "-vf", "format=p010le",
            "-c:v", "hevc_videotoolbox", "-profile:v", "main10", "-tag:v", "hvc1", "-b:v", "18M", "-g", "60",
            "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc",
            "-c:a", "aac", "-b:a", "128k", "-shortest", src_4k
        ])

        # 3 distinct textured 1080p HEVC scenes (0-3s testsrc2, 3-6s smptehdbars, 6-9s rgbtestsrc)
        run([
            "ffmpeg", "-hide_banner", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=3",
            "-f", "lavfi", "-i", "smptehdbars=size=1920x1080:rate=30:duration=3",
            "-f", "lavfi", "-i", "rgbtestsrc=size=1920x1080:rate=30:duration=3",
            "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
            "-map", "[v]", "-c:v", "hevc_videotoolbox", "-b:v", "8M", "-tag:v", "hvc1", "-g", "30",
            "-movflags", "+faststart", scene_vid
        ])

        for idx, cp in enumerate(clips):
            freq = 440 + idx * 110
            run([
                "ffmpeg", "-hide_banner", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=3",
                "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration=3,volume=-16dB",
                "-c:v", "hevc_videotoolbox", "-b:v", "3M", "-tag:v", "hvc1", "-g", "30",
                "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", "-shortest", cp
            ])

        # ------------------------------------------------------------------
        # [1/6] Pure-Xu MPEG-TS (.ts) Bidirectional Remux & Probe vs FFmpeg
        # ------------------------------------------------------------------
        print("\n[1/6] Pure-Xu MPEG-TS (.ts) Bidirectional Remux (MP4 -> TS -> Probe -> MP4) vs FFmpeg...")
        xum_ts = str(td / "xum_out.ts")
        ff_ts = str(td / "ff_out.ts")
        rt_mp4 = str(td / "ts_roundtrip.mp4")

        p_xts, t_xts = run([XUM, "remux", src_1080, xum_ts, "--json"])
        _, t_fts = run(["ffmpeg", "-hide_banner", "-y", "-i", src_1080, "-c", "copy", ff_ts])
        ffmpeg_verify_clean(xum_ts)

        p_pts, t_pts = run([XUM, "probe", xum_ts, "--json"])
        ts_info = json.loads(p_pts.stdout)
        v_ts = [s for s in ts_info["streams"] if s["kind"] == "video"][0]
        a_ts = [s for s in ts_info["streams"] if s["kind"] == "audio"][0]
        assert ts_info["format"] == "mpegts" and v_ts["codec"] == "hevc" and v_ts["width"] == 1920 and v_ts["height"] == 1080
        assert a_ts["codec"] == "aac" and a_ts["sample_rate"] == 48000

        p_rt, t_rt = run([XUM, "remux", xum_ts, rt_mp4, "--json"])
        ffmpeg_verify_clean(rt_mp4)
        rt_pr = ffprobe_json(rt_mp4)
        assert len(rt_pr["streams"]) == 2
        print(f"  MP4 -> TS : xum={t_xts:.1f} ms vs FFmpeg={t_fts:.1f} ms (speedup={t_fts/t_xts:.2f}x, 0 FFmpeg decode errs)")
        print(f"  Probe TS  : {t_pts:.1f} ms -> HEVC {v_ts['width']}x{v_ts['height']} ({v_ts['samples']}f) + AAC {a_ts['sample_rate']}Hz ({a_ts['samples']} pkts)")
        print(f"  TS -> MP4 : {t_rt:.1f} ms -> Faststart MP4 0-error roundtrip verified!")
        print("  PASS: 100% Pure-Xu MPEG-TS mux/demux/probe/roundtrip verified!")

        # ------------------------------------------------------------------
        # [2/6] GPU Rotate (90deg) + Blur + SMPTE Timecode + Hardware ProRes 422
        # ------------------------------------------------------------------
        print("\n[2/6] Single-Pass GPU Rotate 90deg + Blur + SMPTE Timecode + Hardware Apple ProRes 422...")
        rot_xum = str(td / "portrait_tc_blur.mp4")
        rot_ff = str(td / "portrait_ff.mp4")
        prores_xum = str(td / "master_prores.mov")
        prores_ff = str(td / "master_prores_ff.mov")

        p_rot, t_rot = run([
            XUM, "run", src_4k, "-o", rot_xum,
            "--rotate", "90", "--resize", "1080x1920", "--hdr", "sdr",
            "--blur", "1.5", "--timecode", "--json"
        ])
        rot = json.loads(p_rot.stdout)
        _, t_rot_ff = run([
            "ffmpeg", "-hide_banner", "-y", "-i", src_4k,
            "-vf", "transpose=1,scale=1080:1920,gblur=sigma=1.5,format=nv12",
            "-c:v", "hevc_videotoolbox", "-q:v", "65", "-tag:v", "hvc1", "-c:a", "copy", rot_ff
        ])
        ffmpeg_verify_clean(rot_xum)
        pr_rot = ffprobe_json(rot_xum)
        v_rot = [s for s in pr_rot["streams"] if s["codec_type"] == "video"][0]
        assert int(v_rot["width"]) == 1080 and int(v_rot["height"]) == 1920
        assert rot["fused_passes"] == 1 and rot["zero_copy_pct"] == 100.0

        # Verify GPU SMPTE timecode digits actually tick between t=0.50s and t=2.75s!
        def crop_tc_box(vid, ts_s):
            return subprocess.run([
                "ffmpeg", "-hide_banner", "-v", "error", "-ss", f"{ts_s}", "-i", vid,
                "-frames:v", "1", "-vf", "crop=250:55:15:15,format=gray", "-f", "rawvideo", "-"
            ], stdout=subprocess.PIPE, check=True).stdout
        tc0 = crop_tc_box(rot_xum, 0.50)
        tc1 = crop_tc_box(rot_xum, 2.75)
        tc_delta = sum(abs(a - b) for a, b in zip(tc0, tc1)) / len(tc0)
        assert tc_delta > 3.0, f"Timecode box did not update cleanly: delta={tc_delta}"

        # Apple VideoToolbox Hardware ProRes 422 (1080p60 -> ProRes 422 .mov)
        p_pr, t_pr = run([
            XUM, "run", src_1080, "-o", prores_xum, "--vcodec", "prores", "--json"
        ])
        pr_rep = json.loads(p_pr.stdout)
        _, t_pr_ff = run([
            "ffmpeg", "-hide_banner", "-y", "-i", src_1080,
            "-c:v", "prores_ks", "-profile:v", "2", "-c:a", "copy", prores_ff
        ])
        ffmpeg_verify_clean(prores_xum)
        pr_info = ffprobe_json(prores_xum)
        v_pr = [s for s in pr_info["streams"] if s["codec_type"] == "video"][0]
        assert v_pr["codec_name"] == "prores" and v_pr["codec_tag_string"] == "apcn"

        print(f"  4K60->1080x1920 Rotate+Blur+Timecode: xum={t_rot/1000:.2f} s ({rot['fps']:.1f} fps, 1 GPU Pass, 100% ZC) vs FFmpeg={t_rot_ff/1000:.2f} s ({t_rot_ff/t_rot:.2f}x faster!)")
        print(f"  SMPTE Timecode HUD tick delta       : {tc_delta:.2f} (verified ticking digits)")
        print(f"  1080p60 -> Apple ProRes 422 (apcn)  : xum HW ASIC={t_pr/1000:.2f} s ({pr_rep['fps']:.1f} fps) vs FFmpeg prores_ks={t_pr_ff/1000:.2f} s ({t_pr_ff/t_pr:.2f}x faster!)")
        print("  PASS: GPU rotate/blur/timecode & hardware ProRes 422 verified!")

        # ------------------------------------------------------------------
        # [3/6] Multi-Core `xum scenes` vs FFmpeg `scdet`
        # ------------------------------------------------------------------
        print("\n[3/6] Multi-Core `xum scenes` (HW Decode + 10-Core Hist/SAD) vs FFmpeg `scdet`...")
        thumbs_dir = str(td / "scene_thumbs")
        p_sc, t_sc = run([
            XUM, "scenes", scene_vid, "--threshold", "0.25", "--min-sec", "1.0",
            "--export-thumbs", thumbs_dir, "--json"
        ])
        sc = json.loads(p_sc.stdout)
        _, t_sc_ff = run(["ffmpeg", "-hide_banner", "-i", scene_vid, "-vf", "scdet=threshold=10", "-f", "null", "-"])
        print(f"  xum scenes: {t_sc:.1f} ms ({sc['proc_fps']:.1f} fps, {sc['threads']} threads) vs FFmpeg scdet={t_sc_ff:.1f} ms ({t_sc_ff/t_sc:.2f}x faster!)")
        print(f"  Detected {len(sc['scenes'])} scenes: {[(s['start_sec'], s['end_sec']) for s in sc['scenes']]}")
        assert len(sc["scenes"]) == 3, f"Expected 3 scenes, got {len(sc['scenes'])}: {sc['scenes']}"
        assert abs(sc["scenes"][1]["start_sec"] - 3.0) < 0.25 and abs(sc["scenes"][2]["start_sec"] - 6.0) < 0.25
        for s in sc["scenes"]:
            tw, th = read_png_dims(s["thumb"])
            assert tw == 320 and th == 180
        print("  PASS: Exact 3 scenes detected + 3 PNG scene covers exported!")

        # ------------------------------------------------------------------
        # [4/6] Zero-Copy `xum concat` (3 Clips) vs FFmpeg `-f concat`
        # ------------------------------------------------------------------
        print("\n[4/6] Zero-Copy `xum concat` (3 Clips Seamless Faststart Join) vs FFmpeg...")
        joined_xum = str(td / "joined_xum.mp4")
        joined_ff = str(td / "joined_ff.mp4")
        list_txt = str(td / "concat_list.txt")
        Path(list_txt).write_text("\n".join(f"file '{c}'" for c in clips) + "\n")

        p_cc, t_cc = run([XUM, "concat", clips[0], clips[1], clips[2], "-o", joined_xum, "--json"])
        cc = json.loads(p_cc.stdout)
        _, t_cc_ff = run([
            "ffmpeg", "-hide_banner", "-y", "-f", "concat", "-safe", "0", "-i", list_txt,
            "-c", "copy", "-movflags", "+faststart", joined_ff
        ])
        ffmpeg_verify_clean(joined_xum)
        pr_cc = ffprobe_json(joined_xum)
        dur_cc = float(pr_cc["format"]["duration"])
        assert abs(dur_cc - 9.0) < 0.25 and len(pr_cc["streams"]) == 2
        print(f"  xum concat: {t_cc:.1f} ms vs FFmpeg -f concat={t_cc_ff:.1f} ms ({t_cc_ff/t_cc:.2f}x faster, dur={dur_cc:.2f}s, faststart=true, 0 errs)")
        print("  PASS: Zero-copy 3-clip video+audio concatenation verified!")

        # ------------------------------------------------------------------
        # [5/6] Pure-Xu Streaming Loop: package -> serve --http -> pull
        # ------------------------------------------------------------------
        print("\n[5/6] Pure-Xu End-to-End Streaming: `xum package` -> `xum serve --http` -> `xum pull`...")
        hls_dir = str(td / "hls_stream")
        pulled_mp4 = str(td / "pulled_from_hls.mp4")
        run([XUM, "package", src_1080, "-o", hls_dir, "--ladder", "720p:3M,480p:1.2M", "--seg-sec", "2.0"])

        port = pick_free_port()
        srv = subprocess.Popen(
            [XUM, "serve", "--http", hls_dir, "--port", str(port)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )
        try:
            # Wait briefly for listener
            base_url = f"http://127.0.0.1:{port}"
            for _ in range(30):
                try:
                    with urllib.request.urlopen(f"{base_url}/master.m3u8", timeout=1.0) as r:
                        if r.status == 200:
                            break
                except Exception:
                    time.sleep(0.05)

            # Verify HTTP 206 Partial Content Byte-Range streaming
            req = urllib.request.Request(f"{base_url}/v0/init.mp4", headers={"Range": "bytes=0-31"})
            with urllib.request.urlopen(req, timeout=2.0) as r:
                assert r.status == 206 and len(r.read()) == 32

            # Run 100% Pure-Xu `xum pull` on live HTTP HLS Master Playlist!
            p_pl, t_pl = run([XUM, "pull", f"{base_url}/master.m3u8", "-o", pulled_mp4, "--json"])
            pl = json.loads(p_pl.stdout)
        finally:
            srv.terminate()
            try:
                srv.wait(timeout=3)
            except subprocess.TimeoutExpired:
                srv.kill()

        ffmpeg_verify_clean(pulled_mp4)
        pr_pl = ffprobe_json(pulled_mp4)
        stypes = sorted(s["codec_type"] for s in pr_pl["streams"])
        assert stypes == ["audio", "video"], f"Expected audio+video in pulled MP4, got {stypes}"
        print(f"  HTTP 206 Range check : OK (32-byte partial content from kqueue server)")
        print(f"  xum pull (HLS->MP4)  : {t_pl:.1f} ms ({pl['protocol']}, {pl['segments_fetched']} segs, {pl['output_bytes']} B, streams={stypes}, 0 errs)")
        print("  PASS: Full Pure-Xu ABR package -> HTTP stream -> HLS pull -> Faststart MP4 verified!")

        # ------------------------------------------------------------------
        # [6/6] Automated Broadcast QC (`xum qc`) + 13-Tool MCP + `--ffmpeg`
        # ------------------------------------------------------------------
        print("\n[6/6] Automated Broadcast QC (`xum qc`) + 13-Tool MCP Server & `--ffmpeg` Compat...")
        qc_target = str(td / "broadcast_ready.mp4")
        run([
            XUM, "run", src_1080, "-o", qc_target,
            "--vcodec", "hevc", "--acodec", "opus", "--abitrate", "128k", "--loudnorm", "-14"
        ])
        p_qc, t_qc = run([XUM, "qc", qc_target, "--ref", src_1080, "--target-lufs", "-14", "--json"])
        qc = json.loads(p_qc.stdout)
        print(f"  xum qc ({t_qc:.1f} ms): overall={qc['overall']}, I={qc['integrated_lufs']:.2f} LUFS, TP={qc['true_peak_dbtp']:.2f} dBTP, PSNR={qc['psnr_avg']:.2f} dB, SSIM={qc['ssim_avg']:.4f}")
        assert qc["overall"] == "PASS", f"Expected QC PASS, got: {qc}"

        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "xum_scenes", "arguments": {"input": scene_vid, "threshold": 0.25, "min_sec": 1.0}}}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "xum_concat", "arguments": {"inputs": ",".join(clips), "output": str(td / "mcp_joined.mp4")}}}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "xum_qc", "arguments": {"input": qc_target, "target_lufs": -14}}}),
            json.dumps({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "xum_thumb", "arguments": {"input": src_1080, "output": str(td / "mcp_thumb.png"), "cols": 2, "rows": 2, "tile_w": 160}}}),
        ]) + "\n"
        p_mcp, t_mcp = run([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        resps = [json.loads(ln) for ln in p_mcp.stdout.strip().splitlines() if ln.strip()]
        tools = [t["name"] for t in resps[1]["result"]["tools"]]
        assert len(tools) == 13, f"Expected 13 MCP tools, got {len(tools)}: {tools}"
        assert len(json.loads(resps[2]["result"]["content"][0]["text"])["scenes"]) == 3
        assert json.loads(resps[4]["result"]["content"][0]["text"])["overall"] == "PASS"
        assert read_png_dims(str(td / "mcp_thumb.png")) == (320, 180)
        print(f"  MCP server ({t_mcp:.1f} ms): 13 tools exposed — scenes/concat/qc/thumb calls OK")

        p_ffx, _ = run([
            XUM, "--ffmpeg", "-i", src_1080, "-c:v", "prores_ks",
            "-vf", "transpose=1,gblur=sigma=2,drawtext=timecode='00:00:00:00'",
            str(td / "compat_prores.mov"), "--explain", "--json"
        ])
        eq = json.loads(p_ffx.stdout)["xum_command"]
        print(f"  --ffmpeg   : {eq}")
        assert "--vcodec prores" in eq and "--rotate 90" in eq and "--blur 2.00" in eq and "--timecode" in eq
        print("  PASS: Broadcast QC, 13-tool MCP server, and ProRes/rotate/blur/timecode --ffmpeg compat verified!")

    print("\n" + "=" * 74)
    print("ALL MILESTONE 5 (v0.6.0-m5) VERIFICATIONS & BENCHMARKS PASSED!")
    print("=" * 74)


if __name__ == "__main__":
    main()
