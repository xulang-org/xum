#!/usr/bin/env python3
"""Cross-platform end-to-end media verification suite for xum (macOS, Linux, Windows).

Generates compact deterministic media fixtures via FFmpeg and verifies real end-to-end
xum workflows (inspection, 5-container zero-copy muxers, audio DSP, visuals, scenes,
GIF89a, PSNR/SSIM quality, portable transcode/FX, slideshow, 10-bit decode, and UTF-8
non-ASCII paths) using ffprobe and `ffmpeg -v error -f null -`.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile


def run_cmd(cmd: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"Command failed (rc={proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout[-800:]}\nSTDERR:\n{proc.stderr[-800:]}"
        )
    return proc


def verify_media(ffmpeg: str, ffprobe: str, path: Path, label: str) -> None:
    if not path.is_file() or path.stat().st_size == 0:
        raise AssertionError(f"[{label}] Missing or empty output: {path}")
    dec = run_cmd([ffmpeg, "-v", "error", "-i", str(path), "-f", "null", "-"], check=False)
    if dec.returncode != 0 or dec.stderr.strip():
        raise AssertionError(f"[{label}] FFmpeg decode errors on {path.name}: {dec.stderr.strip()[:400]}")
    pr = run_cmd([
        ffprobe, "-v", "error",
        "-show_entries", "stream=codec_type,codec_name,width,height",
        "-of", "json", str(path),
    ])
    streams = json.loads(pr.stdout).get("streams", [])
    if not streams:
        raise AssertionError(f"[{label}] ffprobe found 0 streams in {path.name}")
    desc = ", ".join(
        f"{s.get('codec_name')} {s['width']}x{s['height']}" if s.get("width") else f"{s.get('codec_type')}:{s.get('codec_name')}"
        for s in streams
    )
    print(f"  PASS {label:32s} -> {path.name} ({path.stat().st_size} B, {desc})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xum", type=Path, required=True, help="Path to xum / xum.exe binary")
    parser.add_argument("--require-video", action="store_true", help="Fail if neither portable video nor Apple VT is available")
    args = parser.parse_args()

    xum = str(args.xum.resolve())
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise SystemExit("ffmpeg and ffprobe must be on PATH for ci_e2e_smoke.py")

    print(f"=== xum Cross-Platform E2E Media Smoke ({platform.system()} {platform.machine()}) ===")
    doc_p = run_cmd([xum, "doctor", "--json"])
    doc = json.loads(doc_p.stdout)
    has_video = bool(doc.get("apple_metal_vt") or doc.get("portable_video"))
    has_port_video = bool(doc.get("portable_video"))
    print(
        f"  doctor: version={doc.get('version')}, os={doc.get('os')}, "
        f"portable_bridge={doc.get('portable_bridge')}, portable_video={has_port_video}, "
        f"apple_metal_vt={doc.get('apple_metal_vt')}, gpu={doc.get('gpu_device')}"
    )
    if args.require_video and not has_video:
        raise SystemExit("FAIL: --require-video set, but neither apple_metal_vt nor portable_video is available!")

    with tempfile.TemporaryDirectory(prefix="xum-e2e-") as tmp_s:
        td = Path(tmp_s)

        # 1. Generate compact deterministic fixtures
        clip_a = td / "clip_a.mp4"
        clip_b = td / "clip_b.mp4"
        clip_a_dist = td / "clip_a_dist.mp4"
        scenes_mp4 = td / "scenes_2cut.mp4"
        audio_wav = td / "audio_2s.wav"
        slide1 = td / "slide1.png"
        slide2 = td / "slide2.png"

        run_cmd([
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=1.5",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.5",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-g", "15",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", "-b:a", "128k",
            "-movflags", "+faststart", str(clip_a),
        ])
        run_cmd([
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "smptehdbars=size=640x360:rate=30:duration=1.5",
            "-f", "lavfi", "-i", "sine=frequency=660:sample_rate=48000:duration=1.5",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-g", "15",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", "-b:a", "128k",
            "-movflags", "+faststart", str(clip_b),
        ])
        run_cmd([
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(clip_a), "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26",
            "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(clip_a_dist),
        ])
        clist = td / "concat.txt"
        clist.write_text(f"file '{clip_a.as_posix()}'\nfile '{clip_b.as_posix()}'\n", encoding="utf-8")
        run_cmd([
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(clist),
            "-c", "copy", "-movflags", "+faststart", str(scenes_mp4),
        ])
        aeval = "if(between(t,0.7,1.3),0,0.25*sin(2*PI*440*t))|if(between(t,0.7,1.3),0,0.25*sin(2*PI*554*t))"
        run_cmd([
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"aevalsrc='{aeval}':s=48000:d=2",
            "-c:a", "pcm_s16le", str(audio_wav),
        ])
        run_cmd([
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc2=size=320x180:duration=1", "-frames:v", "1", str(slide1),
        ])
        run_cmd([
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "smptehdbars=size=320x180:duration=1", "-frames:v", "1", str(slide2),
        ])

        # Optional 10-bit HEVC fixture (tests cross-platform 10-bit portable decode)
        clip_10bit = td / "clip_10bit.mp4"
        enc10 = run_cmd([
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=15:duration=1",
            "-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le",
            "-tag:v", "hvc1", "-movflags", "+faststart", str(clip_10bit),
        ], check=False)
        has_10bit_fixture = (enc10.returncode == 0 and clip_10bit.is_file() and clip_10bit.stat().st_size > 0)

        # 2. Inspection & Hashing
        pj = json.loads(run_cmd([xum, "probe", str(clip_a), "--json"]).stdout)
        assert len(pj.get("streams", [])) >= 2, f"probe streams mismatch: {pj}"
        print(f"  PASS {'probe --json':32s} -> {len(pj['streams'])} streams")

        bj = json.loads(run_cmd([xum, "bitrate", str(clip_a), "--json"]).stdout)
        assert isinstance(bj, dict)
        print(f"  PASS {'bitrate --json':32s} -> OK")

        hj = json.loads(run_cmd([xum, "hash", str(clip_a), "--json"]).stdout)
        assert isinstance(hj, dict)
        print(f"  PASS {'hash --json':32s} -> OK")

        # 3. Zero-Copy Container Muxers (MP4/MKV/TS/M2TS/FLV/AVI + AIFF/CAF) + concat/split/loop
        for lbl, cmd, outp in [
            ("remux MP4 faststart", [xum, "remux", str(clip_a), str(td / "r.mp4")], td / "r.mp4"),
            ("remux MKV", [xum, "remux", str(clip_a), str(td / "r.mkv")], td / "r.mkv"),
            ("remux MPEG-TS", [xum, "remux", str(clip_a), str(td / "r.ts")], td / "r.ts"),
            ("remux Blu-ray M2TS", [xum, "remux", str(clip_a), str(td / "r.m2ts")], td / "r.m2ts"),
            ("--ffmpeg FLV remux", [xum, "--ffmpeg", "-i", str(clip_a), "-c", "copy", str(td / "r.flv")], td / "r.flv"),
            ("--ffmpeg AVI remux", [xum, "--ffmpeg", "-i", str(clip_a), "-c", "copy", str(td / "r.avi")], td / "r.avi"),
            ("--ffmpeg AIFF PCM", [xum, "--ffmpeg", "-i", str(audio_wav), str(td / "r.aiff")], td / "r.aiff"),
            ("--ffmpeg CAF PCM", [xum, "--ffmpeg", "-i", str(audio_wav), str(td / "r.caf")], td / "r.caf"),
            ("concat zero-copy", [xum, "concat", str(clip_a), str(clip_b), "-o", str(td / "cat.mp4")], td / "cat.mp4"),
            ("loop --count 2", [xum, "loop", str(clip_a), "--count", "2", "-o", str(td / "loop.mp4")], td / "loop.mp4"),
        ]:
            run_cmd(cmd)
            verify_media(ffmpeg, ffprobe, outp, lbl)

        split_dir = td / "splits"
        run_cmd([xum, "split", str(scenes_mp4), "--every", "1.5", "-o", str(split_dir)])
        parts = sorted(split_dir.glob("*.mp4"))
        assert len(parts) >= 2, f"Expected >=2 split parts, got {parts}"
        verify_media(ffmpeg, ffprobe, parts[0], "split --every 1.5")

        # 4. Audio DSP & Visuals (incl. UTF-8 Chinese filename)
        lj = json.loads(run_cmd([xum, "loudness", str(audio_wav), "--json"]).stdout)
        assert -30.0 < float(lj.get("integrated_lufs", -99.0)) < 0.0, f"Unexpected LUFS: {lj}"
        print(f"  PASS {'loudness --json':32s} -> {lj['integrated_lufs']:.2f} LUFS")

        sj = json.loads(run_cmd([xum, "silence", str(audio_wav), "--json"]).stdout)
        assert len(sj.get("spans", [])) >= 1, f"Expected silence gap: {sj}"
        print(f"  PASS {'silence --json':32s} -> {len(sj['spans'])} gap(s)")

        wave_utf8 = td / "测试_波形.png"
        run_cmd([xum, "waveform", str(audio_wav), "-o", str(wave_utf8)])
        verify_media(ffmpeg, ffprobe, wave_utf8, "waveform UTF-8 PNG")

        spec_png = td / "spec.png"
        run_cmd([xum, "spectrogram", str(audio_wav), "-o", str(spec_png)])
        verify_media(ffmpeg, ffprobe, spec_png, "spectrogram PNG")

        # 5. Video Decode, Scenes, GIF89a, PSNR/SSIM Quality, Portable Transcode, Slideshow & 10-bit Decode
        if has_video:
            scj = json.loads(run_cmd([xum, "scenes", str(scenes_mp4), "--json"]).stdout)
            assert scj.get("frames", 0) == 90, f"Expected 90 frames in scenes, got {scj}"
            assert len(scj.get("scenes", [])) >= 2, f"Expected >=2 scenes, got {scj}"
            print(f"  PASS {'scenes (90f, 2 scenes)':32s} -> {len(scj['scenes'])} scenes, {scj['proc_fps']:.0f} fps")

            gif_utf8 = td / "测试视频_导出.gif"
            run_cmd([xum, "gif", str(clip_a), "-o", str(gif_utf8), "--width", "320", "--fps", "10"])
            verify_media(ffmpeg, ffprobe, gif_utf8, "gif UTF-8 GIF89a")

            qj = json.loads(run_cmd([xum, "quality", str(clip_a), str(clip_a_dist), "--json"]).stdout)
            assert qj.get("frames", 0) == 45, f"Expected 45 quality frames, got {qj}"
            assert qj.get("psnr_avg", 0.0) > 25.0 and qj.get("ssim_avg", 0.0) > 0.85, f"Unexpected quality: {qj}"
            print(f"  PASS {'quality PSNR/SSIM':32s} -> PSNR={qj['psnr_avg']:.2f} dB, SSIM={qj['ssim_avg']:.4f}")

        if has_port_video:
            run_utf8 = td / "测试_转码.mp4"
            run_cmd([
                xum, "run", str(clip_a), "-o", str(run_utf8),
                "--backend", "portable", "--resize", "320x180",
                "--contrast", "1.1", "--vcodec", "h264", "--bitrate", "1M",
            ])
            verify_media(ffmpeg, ffprobe, run_utf8, "run --backend portable UTF-8")

            fx_out = td / "fx_noir.mp4"
            run_cmd([
                xum, "fx", str(clip_a), "-o", str(fx_out),
                "--backend", "portable", "--preset", "noir", "--vcodec", "h264",
            ])
            verify_media(ffmpeg, ffprobe, fx_out, "fx --backend portable noir")

            ss_out = td / "slideshow.mp4"
            run_cmd([
                xum, "slideshow", str(slide1), str(slide2), "-o", str(ss_out),
                "--resize", "320x180", "--fps", "10",
                "--slide-sec", "0.5", "--trans-sec", "0.2", "--vcodec", "h264",
            ])
            verify_media(ffmpeg, ffprobe, ss_out, "slideshow (cross-platform)")

            cmp_out = td / "compare_wipe.mp4"
            run_cmd([
                xum, "compare", str(clip_a), str(clip_b), "-o", str(cmp_out),
                "--mode", "wipe", "--vcodec", "h264",
            ])
            verify_media(ffmpeg, ffprobe, cmp_out, "compare wipe (cross-platform)")

            cm_out = td / "colormatch.mp4"
            cm_lut = td / "colormatch.cube"
            run_cmd([
                xum, "colormatch", str(clip_a), "--ref", str(clip_b),
                "-o", str(cm_out), "--export-lut", str(cm_lut),
                "--lut-size", "17", "--vcodec", "h264",
            ])
            lut_txt = cm_lut.read_text(encoding="utf-8")
            assert "LUT_3D_SIZE 17" in lut_txt, f"Expected LUT_3D_SIZE 17 in {cm_lut}"
            verify_media(ffmpeg, ffprobe, cm_out, "colormatch 3D LUT")

            stab_out = td / "stabilize.mp4"
            run_cmd([
                xum, "stabilize", str(clip_a), "-o", str(stab_out),
                "--smooth", "4", "--vcodec", "h264",
            ])
            verify_media(ffmpeg, ffprobe, stab_out, "stabilize 2-pass")

            vis_out = td / "visualizer_bars.mp4"
            run_cmd([
                xum, "visualizer", str(audio_wav), "-o", str(vis_out),
                "--style", "bars", "--theme", "cyber",
                "--resize", "320x180", "--fps", "10", "--max-sec", "1.0", "--vcodec", "h264",
            ])
            verify_media(ffmpeg, ffprobe, vis_out, "visualizer bars")

            if has_10bit_fixture:
                # Explicitly test 10-bit portable decode path with XUM_FORCE_PORTABLE=1
                old_env = os.environ.get("XUM_FORCE_PORTABLE")
                os.environ["XUM_FORCE_PORTABLE"] = "1"
                try:
                    sc10 = json.loads(run_cmd([xum, "scenes", str(clip_10bit), "--json"]).stdout)
                    assert sc10.get("frames", 0) == 15, f"Expected 15 frames from 10-bit scenes, got {sc10}"
                    out10 = td / "out_10bit_to_8bit.mp4"
                    run_cmd([
                        xum, "run", str(clip_10bit), "-o", str(out10),
                        "--backend", "portable", "--vcodec", "h264", "--bitrate", "800k",
                    ])
                    verify_media(ffmpeg, ffprobe, out10, "10-bit HEVC portable decode")
                finally:
                    if old_env is None:
                        os.environ.pop("XUM_FORCE_PORTABLE", None)
                    else:
                        os.environ["XUM_FORCE_PORTABLE"] = old_env

        # 6. Live Broadcast Engine (`xum live` fMP4 + Multi-Rendition ABR LL-HLS)
        if has_video:
            live_mp4 = td / "live_ingest.mp4"
            run_cmd([
                xum, "live", "--in", "lavfi:testsrc2", "--size", "320x180",
                "--fps", "15", "--vb", "600", "--gop", "15",
                "--duration", "1.0", "--audio", "--osd", "XUM E2E", "--timecode",
                "--out", str(live_mp4),
            ])
            verify_media(ffmpeg, ffprobe, live_mp4, "live ingest -> fMP4")

            abr_dir = td / "live_abr"
            run_cmd([
                xum, "live", "--in", "lavfi:testsrc2", "--size", "320x180",
                "--fps", "15", "--gop", "15", "--duration", "1.2",
                "--abr", str(abr_dir), "--ladder", "180p:320x180:500,90p:160x90:250",
                "--ll-hls",
            ])
            master_m3u8 = abr_dir / "master.m3u8"
            assert master_m3u8.is_file() and "#EXT-X-STREAM-INF" in master_m3u8.read_text(encoding="utf-8"), (
                f"Expected ABR master.m3u8 in {abr_dir}"
            )
            print(f"  PASS {'live --abr LL-HLS':32s} -> master.m3u8 ({master_m3u8.stat().st_size} B)")

        # 7. Phase 2-4 Correctness & Parity Regression Guards
        bad_red = td / "bad_redact.mp4"
        p_red_bad = run_cmd([xum, "run", str(clip_a), "-o", str(bad_red), "--backend", "portable", "--redact", "invalid_zone"], check=False)
        assert p_red_bad.returncode != 0 and not bad_red.exists(), "Expected invalid --redact spec to fail before writing output"
        p_red_port = run_cmd([xum, "run", str(clip_a), "-o", str(bad_red), "--backend", "portable", "--redact", "mosaic:10:10:60:60"], check=False)
        assert p_red_port.returncode != 0 and not bad_red.exists(), "Expected portable backend to reject unsupported --redact"
        print(f"  PASS {'redact & backend guard':32s} -> rejected invalid/portable redact")

        if has_video:
            bf2_src = td / "bf2_3s.mp4"
            bf2_trim = td / "bf2_trim_2s.mp4"
            run_cmd([
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=3",
                "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-bf", "2", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", str(bf2_src),
            ])
            run_cmd([xum, "remux", str(bf2_src), str(bf2_trim), "--no-audio", "--start", "1.0", "--duration", "2.0"])
            pr_trim = json.loads(run_cmd([
                ffprobe, "-v", "error", "-count_frames",
                "-show_entries", "stream=nb_read_frames,duration",
                "-select_streams", "v:0", "-of", "json", str(bf2_trim),
            ]).stdout)["streams"][0]
            assert int(pr_trim["nb_read_frames"]) == 60, pr_trim
            assert abs(float(pr_trim["duration"]) - 2.0) <= 0.05, pr_trim
            verify_media(ffmpeg, ffprobe, bf2_trim, "T1 B-frame presentation trim")

            c_base = td / "concat_base.mp4"
            c_high = td / "concat_high.mp4"
            bad_cat = td / "bad_concat.mp4"
            run_cmd([
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=1",
                "-c:v", "libx264", "-profile:v", "baseline", "-pix_fmt", "yuv420p", str(c_base),
            ])
            run_cmd([
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=1",
                "-c:v", "libx264", "-profile:v", "high", "-pix_fmt", "yuv420p", str(c_high),
            ])
            p_cat = run_cmd([xum, "concat", str(c_base), str(c_high), "-o", str(bad_cat)], check=False)
            assert p_cat.returncode != 0 and not bad_cat.exists(), "Expected incompatible profile concat to fail pre-write"
            print(f"  PASS {'C1 incompatible concat guard':32s} -> rejected Baseline+High")

            src_10f = td / "src_10f.mp4"
            fmp4_out = td / "frag_10f.mp4"
            bad_fmp4 = td / "bad_frag.mp4"
            run_cmd([
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=10:duration=1",
                "-c:v", "libx264", "-preset", "ultrafast", "-g", "10", "-bf", "0", "-pix_fmt", "yuv420p", str(src_10f),
            ])
            run_cmd([
                xum, "--ffmpeg", "--strict", "-i", str(src_10f),
                "-c", "copy", "-movflags", "frag_every_frame+empty_moov", str(fmp4_out),
            ])
            raw_f = fmp4_out.read_bytes()
            moof_cnt = 0
            pos = 0
            while pos + 8 <= len(raw_f):
                sz = int.from_bytes(raw_f[pos:pos + 4], "big")
                box = raw_f[pos + 4:pos + 8]
                if sz < 8:
                    break
                if box == b"moof":
                    moof_cnt += 1
                pos += sz
            assert moof_cnt == 10, f"Expected 10 moof boxes, got {moof_cnt}"
            verify_media(ffmpeg, ffprobe, fmp4_out, "F1 strict frag_every_frame")
            p_fbad = run_cmd([
                xum, "--ffmpeg", "--strict", "-i", str(src_10f),
                "-c", "copy", "-movflags", "frag_custom", str(bad_fmp4),
            ], check=False)
            assert p_fbad.returncode != 0 and not bad_fmp4.exists(), "Expected unsupported --movflags in --strict to fail"
            print(f"  PASS {'F1 strict unsupported movflags':32s} -> rejected pre-write")

        mcp_counts = {}
        for prof in ("agent", "core", "full"):
            req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}) + "\n"
            mp = subprocess.run([xum, "serve", "--mcp", "--profile", prof], input=req, text=True, capture_output=True, check=True)
            out_s = mp.stdout.strip()
            if "Content-Length:" in out_s:
                out_s = out_s.split("\r\n\r\n", 1)[1] if "\r\n\r\n" in out_s else out_s.split("\n\n", 1)[1]
            tools = json.loads(out_s)["result"]["tools"]
            names = [t["name"] for t in tools]
            assert len(names) == len(set(names)), f"Duplicate MCP tools in {prof}"
            mcp_counts[prof] = len(tools)
        assert doc.get("mcp_tools") == mcp_counts["full"], (doc.get("mcp_tools"), mcp_counts)
        assert doc.get("mcp_agent_tools") == mcp_counts["agent"], (doc.get("mcp_agent_tools"), mcp_counts)
        assert doc.get("mcp_core_tools") == mcp_counts["core"], (doc.get("mcp_core_tools"), mcp_counts)
        print(f"  PASS {'M1 MCP registry parity':32s} -> agent={mcp_counts['agent']}, core={mcp_counts['core']}, full={mcp_counts['full']}")

    print("=== ALL CROSS-PLATFORM E2E MEDIA CHECKS PASSED ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
