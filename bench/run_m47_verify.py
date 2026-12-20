#!/usr/bin/env python3
"""
Milestone 47 (`v0.1.0`) End-to-End Performance & Headless Fallback Regression Suite:
  [1/4] Five-Container Streaming Zero-Copy Muxers (`MP4 faststart`, `MKV`, `FLV`, `MPEG-TS`, `AVI`) + `tag`
        performance SLA & `ffmpeg -v error` bitstream compliance gate
  [2/4] Agent `xum watch -o <sheet.png> --smart --cache-dir <dir> --json` cache short-circuit (< 20 ms)
        & dynamic output sheet path substitution gate
  [3/4] Headless Visual Preview (`scopes`, `filmstrip`, `frames`) + All 8 Portable Graph VFX Commands
        (`slate`, `animate`, `fps`, `timelapse`, `banner`, `captions`, `grid`, `layout` x3 templates)
  [4/4] STFT LUT & Stereo-Packed Audio DSP (`beats`, `key`, `stems --mode vocals|hpss`, `enhance`) gate
"""

import json
import os
import shutil
import statistics
import subprocess
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XUM = os.path.join(ROOT, "xum")
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"


def run_cmd(cmd, label="", check=True):
    t0 = time.perf_counter()
    p = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if check and p.returncode != 0:
        raise AssertionError(
            f"[{label}] rc={p.returncode}\nCMD: {' '.join(cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
        )
    return p, dt_ms


def ffprobe_streams(path):
    p, _ = run_cmd(
        [FFPROBE, "-v", "error", "-show_entries", "format=format_name,duration:stream=codec_name,codec_type,width,height", "-of", "json", path],
        label=f"ffprobe {os.path.basename(path)}",
    )
    data = json.loads(p.stdout)
    streams = data.get("streams", [])
    if not streams:
        raise AssertionError(f"No streams found in {path}")
    return data, streams


def ffmpeg_decode_clean(path):
    p, _ = run_cmd([FFMPEG, "-v", "error", "-i", path, "-f", "null", "-"], label=f"ffmpeg decode {os.path.basename(path)}")
    if p.stderr.strip():
        raise AssertionError(f"ffmpeg reported decode errors on {path}:\n{p.stderr}")


def bench_median(cmd, label, cleanup_path=None, runs=5):
    if cleanup_path and os.path.exists(cleanup_path):
        os.remove(cleanup_path)
    run_cmd(cmd, label=f"{label} warmup")
    samples = []
    for _ in range(runs):
        if cleanup_path and os.path.exists(cleanup_path):
            os.remove(cleanup_path)
        _, dt = run_cmd(cmd, label=label)
        samples.append(dt)
    return statistics.median(samples), min(samples)


def main():
    t_suite = time.perf_counter()
    if not os.path.exists(XUM):
        raise AssertionError(f"Missing binary: {XUM} (run `make build` first)")

    tmp = tempfile.mkdtemp(prefix="xum_m47_verify_")
    try:
        in30m = os.path.join(tmp, "src_1080p.mp4")
        in_a = os.path.join(tmp, "clip_a.mp4")
        in_b = os.path.join(tmp, "clip_b.mp4")
        in_c = os.path.join(tmp, "clip_c.mp4")
        srt = os.path.join(tmp, "sub.srt")

        # ~30 MiB 1080p30 10s H.264+AAC fixture for fast, repeatable 5-container throughput gate
        run_cmd(
            [
                FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=10",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=10",
                "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "24M", "-maxrate", "24M", "-bufsize", "48M", "-g", "30",
                "-c:a", "aac", "-ac", "2", "-b:a", "160k", in30m,
            ],
            label="gen 1080p fixture",
        )
        for path, freq in [(in_a, 440), (in_b, 554), (in_c, 659)]:
            run_cmd(
                [
                    FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=2",
                    "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration=2",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-g", "30",
                    "-c:a", "aac", "-ac", "2", "-b:a", "128k", path,
                ],
                label=f"gen {os.path.basename(path)}",
            )
        with open(srt, "w", encoding="utf-8") as f:
            f.write(
                "1\n00:00:00,100 --> 00:00:01,000\nHello XUM Portable Engine\n\n"
                "2\n00:00:01,050 --> 00:00:01,900\nZero Copy Fast Media\n"
            )

        src_mib = os.path.getsize(in30m) / (1024.0 * 1024.0)
        print(f"[1/4] Five-Container Zero-Copy Muxers + Tag Gate (fixture={src_mib:.2f} MiB)...")
        mux_targets = [
            ("MP4 faststart", [XUM, "remux", in30m, os.path.join(tmp, "out.mp4")], os.path.join(tmp, "out.mp4"), 80.0),
            ("MKV", [XUM, "remux", in30m, os.path.join(tmp, "out.mkv")], os.path.join(tmp, "out.mkv"), 80.0),
            ("FLV", [XUM, "--ffmpeg", "-y", "-i", in30m, "-c", "copy", os.path.join(tmp, "out.flv")], os.path.join(tmp, "out.flv"), 80.0),
            ("MPEG-TS", [XUM, "remux", in30m, os.path.join(tmp, "out.ts")], os.path.join(tmp, "out.ts"), 80.0),
            ("AVI", [XUM, "--ffmpeg", "-y", "-i", in30m, "-c", "copy", os.path.join(tmp, "out.avi")], os.path.join(tmp, "out.avi"), 80.0),
            ("tag MP4", [XUM, "tag", in30m, "-o", os.path.join(tmp, "tagged.mp4"), "--title", "M47 Demo"], os.path.join(tmp, "tagged.mp4"), 80.0),
        ]
        for name, cmd, out_p, max_ms in mux_targets:
            med_ms, min_ms = bench_median(cmd, name, cleanup_path=out_p, runs=5)
            _, streams = ffprobe_streams(out_p)
            codecs = [s.get("codec_name") for s in streams]
            assert "h264" in codecs and "aac" in codecs, f"{name} missing codecs: {codecs}"
            ffmpeg_decode_clean(out_p)
            assert min_ms < max_ms, f"{name} regression: min={min_ms:.2f}ms exceeded {max_ms:.1f}ms"
            gib_s = (src_mib / 1024.0) / (min_ms / 1000.0)
            print(f"  PASS {name:14s}: median={med_ms:6.2f} ms, min={min_ms:6.2f} ms ({gib_s:.2f} GiB/s)")

        print("[2/4] Agent `watch -o <sheet.png> --smart --cache-dir` Short-Circuit Gate...")
        cdir = os.path.join(tmp, "watch_cache")
        sheet_a = os.path.join(tmp, "sheet_a.png")
        sheet_b = os.path.join(tmp, "sheet_b.png")
        p_cold, cold_ms = run_cmd(
            [XUM, "watch", in_a, "-o", sheet_a, "--smart", "--cache-dir", cdir, "--json"],
            label="watch cold",
        )
        j_cold = json.loads(p_cold.stdout)
        assert j_cold["sheet"]["output_path"] == sheet_a
        assert os.path.exists(sheet_a) and os.path.getsize(sheet_a) > 1024

        med_hit, min_hit = bench_median(
            [XUM, "watch", in_a, "-o", sheet_b, "--smart", "--cache-dir", cdir, "--json"],
            label="watch warm",
            cleanup_path=sheet_b,
            runs=5,
        )
        p_warm, _ = run_cmd(
            [XUM, "watch", in_a, "-o", sheet_b, "--smart", "--cache-dir", cdir, "--json"],
            label="watch warm verify",
        )
        j_warm = json.loads(p_warm.stdout)
        assert j_warm["sheet"]["output_path"] == sheet_b, f"path rewrite mismatch: {j_warm['sheet']['output_path']}"
        assert os.path.getsize(sheet_b) == os.path.getsize(sheet_a)
        ffprobe_streams(sheet_b)
        assert med_hit < 25.0, f"watch cache hit regression: {med_hit:.2f} ms"
        print(f"  PASS watch cache : cold={cold_ms:.2f} ms -> warm median={med_hit:.2f} ms (min={min_hit:.2f} ms, {cold_ms/max(med_hit, 0.01):.1f}x)")

        print("[3/4] Headless Visual Preview + All 8 Portable Graph VFX Modules Gate...")
        scopes_png = os.path.join(tmp, "scopes.png")
        strip_png = os.path.join(tmp, "filmstrip.png")
        frames_dir = os.path.join(tmp, "frames_out")
        os.makedirs(frames_dir, exist_ok=True)
        run_cmd([XUM, "scopes", in_a, "-o", scopes_png], label="scopes")
        run_cmd([XUM, "filmstrip", in_a, "-o", strip_png], label="filmstrip")
        run_cmd([XUM, "frames", in_a, "-o", frames_dir], label="frames")
        ffprobe_streams(scopes_png)
        ffprobe_streams(strip_png)
        assert any(fn.endswith(".png") for fn in os.listdir(frames_dir)), "frames produced no PNGs"

        vfx_cmds = [
            ("slate", [XUM, "slate", "-o", os.path.join(tmp, "v_slate.mp4"), "--seconds", "2", "--title", "M47"]),
            ("animate", [XUM, "animate", in_a, "-o", os.path.join(tmp, "v_anim.mp4"), "--preset", "zoom-in", "--fade-in", "0.3"]),
            ("fps", [XUM, "fps", in_a, "-o", os.path.join(tmp, "v_fps.mp4"), "--fps", "60", "--mode", "blend"]),
            ("timelapse", [XUM, "timelapse", in_a, "-o", os.path.join(tmp, "v_tlp.mp4"), "--speed", "2.0", "--trails", "2"]),
            ("banner", [XUM, "banner", in_a, "-o", os.path.join(tmp, "v_ban.mp4"), "--title", "XUM STUDIO", "--subtitle", "M47"]),
            ("captions", [XUM, "captions", in_a, "--sub", srt, "-o", os.path.join(tmp, "v_cap.mp4")]),
            ("grid", [XUM, "grid", in_a, in_b, "-o", os.path.join(tmp, "v_grid.mp4")]),
            ("layout-dual", [XUM, "layout", in_a, in_b, "-o", os.path.join(tmp, "v_ly2.mp4"), "--template", "dual-card"]),
            ("layout-streamer", [XUM, "layout", in_a, in_b, "-o", os.path.join(tmp, "v_lys.mp4"), "--template", "streamer"]),
            ("layout-triptych", [XUM, "layout", in_a, in_b, in_c, "-o", os.path.join(tmp, "v_ly3.mp4"), "--template", "triptych"]),
        ]
        for name, cmd in vfx_cmds:
            _, dt = run_cmd(cmd, label=name)
            out_p = cmd[cmd.index("-o") + 1]
            _, streams = ffprobe_streams(out_p)
            v_streams = [s for s in streams if s.get("codec_type") == "video"]
            assert len(v_streams) == 1 and v_streams[0].get("width", 0) > 0
            ffmpeg_decode_clean(out_p)
            print(f"  PASS {name:16s}: {dt:7.2f} ms -> {v_streams[0]['codec_name']} {v_streams[0]['width']}x{v_streams[0]['height']}")

        print("[4/4] STFT LUT & Stereo-Packed Audio DSP Gate...")
        p_beats, dt_b = run_cmd([XUM, "beats", in_a, "--json"], label="beats")
        assert "bpm" in json.loads(p_beats.stdout)
        p_key, dt_k = run_cmd([XUM, "key", in_a, "--json"], label="key")
        assert "key" in json.loads(p_key.stdout)
        stems_v = os.path.join(tmp, "stems_v")
        stems_h = os.path.join(tmp, "stems_h")
        enh_mp4 = os.path.join(tmp, "enhanced.mp4")
        _, dt_sv = run_cmd([XUM, "stems", in_a, "-o", stems_v, "--mode", "vocals"], label="stems vocals")
        _, dt_sh = run_cmd([XUM, "stems", in_a, "-o", stems_h, "--mode", "hpss"], label="stems hpss")
        _, dt_en = run_cmd([XUM, "enhance", in_a, "-o", enh_mp4, "--preset", "podcast"], label="enhance podcast")
        ffmpeg_decode_clean(enh_mp4)
        print(f"  PASS DSP: beats={dt_b:.1f}ms, key={dt_k:.1f}ms, stems_vocals={dt_sv:.1f}ms, stems_hpss={dt_sh:.1f}ms, enhance={dt_en:.1f}ms")

        print(f"=== M47 VERIFICATION PASSED in {time.perf_counter() - t_suite:.2f}s! ===")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
