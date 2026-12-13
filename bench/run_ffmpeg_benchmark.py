#!/usr/bin/env python3
"""
Versioned `xum` vs `FFmpeg` Head-to-Head Benchmark Harness & Comparison Report Generator.

Capabilities:
  1. Generates deterministic real media fixtures once per run (1080p30 10s ~25 MiB H.264+AAC,
     1080p60 4s 240f H.264+AAC, 4K60 3s 180f 10-bit HEVC HDR10+AAC, 3x 720p30 multi-scene clips,
     10s stereo WAV + AAC MP4 with harmonic chords, speech-like bands, noise & silence spans).
  2. Benchmarks one or more `xum` binaries (e.g. v0.1.0 baseline vs v0.1.1 dev) and local
     `ffmpeg`/`ffprobe` head-to-head on the EXACT same fixtures and host session.
  3. Verifies every produced output with `ffprobe` and `ffmpeg -v error -i <out> -f null -`
     plus metric parity checks (LUFS, PSNR/SSIM, bit-exact remux/hash).
  4. Saves structured per-version JSON snapshots (`bench/reports/ffmpeg_bench_<ver>.json`)
     and renders a multi-version comparison Markdown report (`bench/reports/ffmpeg_comparison.md`).

Examples:
  # Benchmark current binary against FFmpeg and write v0.1.0 snapshot + comparison
  python3 bench/run_ffmpeg_benchmark.py --binary v0.1.0=./xum --with-ffmpeg

  # Head-to-head multi-version run (e.g. v0.1.0 vs v0.2.0 vs FFmpeg) on identical fixtures
  python3 bench/run_ffmpeg_benchmark.py \
      --binary v0.1.0=/tmp/xum_v010/xum \
      --binary v0.2.0=./xum \
      --with-ffmpeg \
      --reports-dir bench/reports

  # Regenerate comparison Markdown from existing saved JSON snapshots
  python3 bench/run_ffmpeg_benchmark.py \
      --compare bench/reports/ffmpeg_bench_v0.1.0.json bench/reports/ffmpeg_bench_v0.2.0.json \
      --md-out bench/reports/ffmpeg_comparison.md
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"


def run_cmd(cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None, check: bool = True) -> tuple[subprocess.CompletedProcess[str], float]:
    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"Command failed (rc={proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout[-1500:]}\nSTDERR:\n{proc.stderr[-1500:]}"
        )
    return proc, dt_ms


def clean_path(path: Path | None) -> None:
    if path is None or not path.exists():
        return
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def bench_command(
    cmd: list[str],
    runs: int,
    cleanup: Path | None = None,
    warmup: bool = True,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    keep_last_output: bool = True,
) -> dict[str, Any]:
    try:
        if warmup:
            clean_path(cleanup)
            run_cmd(cmd, cwd=cwd, env=env, check=True)
        samples: list[float] = []
        last_proc: subprocess.CompletedProcess[str] | None = None
        for idx in range(runs):
            clean_path(cleanup)
            proc, dt_ms = run_cmd(cmd, cwd=cwd, env=env, check=True)
            samples.append(round(dt_ms, 3))
            last_proc = proc
        if not keep_last_output:
            clean_path(cleanup)
        return {
            "status": "OK",
            "median_ms": round(statistics.median(samples), 3),
            "min_ms": round(min(samples), 3),
            "max_ms": round(max(samples), 3),
            "mean_ms": round(statistics.fmean(samples), 3),
            "samples_ms": samples,
            "runs": runs,
            "stdout": last_proc.stdout if last_proc else "",
            "stderr": last_proc.stderr if last_proc else "",
        }
    except Exception as exc:
        return {
            "status": "FAIL",
            "error": str(exc)[:600],
        }


def verify_decode_zero_errors(path: Path) -> str:
    proc, _ = run_cmd([FFMPEG, "-v", "error", "-i", str(path), "-f", "null", "-"], check=False)
    if proc.returncode != 0 or proc.stderr.strip():
        raise AssertionError(f"ffmpeg decode error on {path.name}: {proc.stderr.strip()[:300]}")
    probe, _ = run_cmd(
        [
            FFPROBE, "-v", "error",
            "-show_entries", "format=format_name,duration:stream=codec_name,codec_type,width,height",
            "-of", "json", str(path),
        ],
        check=True,
    )
    info = json.loads(probe.stdout)
    streams = info.get("streams", [])
    if not streams:
        raise AssertionError(f"ffprobe found 0 streams in {path.name}")
    parts = []
    for s in streams:
        ct = s.get("codec_type", "")
        cn = s.get("codec_name", "")
        if ct == "video" and s.get("width"):
            parts.append(f"{cn} {s['width']}x{s['height']}")
        else:
            parts.append(f"{ct}:{cn}")
    return f"0 decode errs ({', '.join(parts)})"


def framemd5_lines(path: Path) -> list[str]:
    proc, _ = run_cmd([FFMPEG, "-v", "error", "-i", str(path), "-f", "framemd5", "-"], check=True)
    return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip() and not ln.startswith("#")]


def video_payload_md5s(path: Path) -> list[str]:
    proc, _ = run_cmd([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:v:0", "-f", "framemd5", "-"], check=True)
    out: list[str] = []
    for ln in proc.stdout.splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        parts = [p.strip() for p in ln.split(",")]
        if len(parts) >= 6:
            out.append(f"{parts[4]}:{parts[5]}")
    return out


def probe_stream_summary(path: Path) -> dict[str, Any]:
    proc, _ = run_cmd(
        [
            FFPROBE, "-v", "error", "-count_packets",
            "-show_entries", "format=duration,size:stream=codec_type,codec_name,width,height,nb_read_packets",
            "-of", "json", str(path),
        ],
        check=True,
    )
    info = json.loads(proc.stdout)
    fmt = info.get("format", {})
    dur = float(fmt.get("duration", 0.0) or 0.0)
    vid = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    aud = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), {})
    return {
        "duration": dur,
        "width": int(vid.get("width", 0) or 0),
        "height": int(vid.get("height", 0) or 0),
        "vcodec": vid.get("codec_name", ""),
        "v_packets": int(vid.get("nb_read_packets", 0) or 0),
        "a_packets": int(aud.get("nb_read_packets", 0) or 0),
    }


def measure_visual_parity(a: Path, b: Path, *, rgb_display: bool = False) -> tuple[float, float]:
    conv = ",format=rgb24" if rgb_display else ""
    vf = (
        f"[0:v]setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709{conv},split[a1][a2];"
        f"[1:v]setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709{conv},split[b1][b2];"
        "[a1][b1]psnr;[a2][b2]ssim"
    )
    proc, _ = run_cmd([FFMPEG, "-v", "info", "-i", str(a), "-i", str(b), "-lavfi", vf, "-f", "null", "-"], check=False)
    pm = re.search(r"average:([0-9.]+|inf)", proc.stderr)
    sm = re.search(r"All:([0-9.]+)", proc.stderr)
    psnr = 100.0 if (pm and pm.group(1) == "inf") else (float(pm.group(1)) if pm else 0.0)
    ssim = float(sm.group(1)) if sm else 0.0
    return psnr, ssim


def measure_lufs(path: Path) -> float | None:
    proc, _ = run_cmd([FFMPEG, "-v", "info", "-i", str(path), "-af", "ebur128=framelog=quiet", "-f", "null", "-"], check=False)
    im = re.search(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", proc.stderr)
    return float(im.group(1)) if im else None


def detect_host_env() -> dict[str, Any]:
    cpu_brand = platform.processor() or platform.machine()
    if platform.system() == "Darwin":
        p, _ = run_cmd(["sysctl", "-n", "machdep.cpu.brand_string"], check=False)
        if p.returncode == 0 and p.stdout.strip():
            cpu_brand = p.stdout.strip()
    elif platform.system() == "Linux":
        cpuinfo = Path("/proc/cpuinfo")
        if cpuinfo.is_file():
            for ln in cpuinfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if ln.lower().startswith("model name") and ":" in ln:
                    cpu_brand = ln.split(":", 1)[1].strip()
                    break
    elif platform.system() == "Windows":
        cpu_brand = os.environ.get("PROCESSOR_IDENTIFIER") or cpu_brand
    ff_p, _ = run_cmd([FFMPEG, "-version"], check=False)
    ff_line = ff_p.stdout.splitlines()[0].strip() if ff_p.stdout else "unknown"
    ff_ver_m = re.search(r"ffmpeg version\s+([^\s]+)", ff_line)
    ff_ver = ff_ver_m.group(1) if ff_ver_m else ff_line

    xu_ver = "unknown"
    xu_exe = "xu.exe" if os.name == "nt" else "xu"
    xu_bin = ""
    find_sdk = ROOT / "tools" / "find_xu_sdk.py"
    if find_sdk.is_file():
        fp, _ = run_cmd([sys.executable, str(find_sdk), "--print-root", "--fallback"], check=False)
        if fp.returncode == 0 and fp.stdout.strip():
            cand = Path(fp.stdout.strip()) / "bin" / xu_exe
            if cand.is_file():
                xu_bin = str(cand)
    if not xu_bin:
        xu_bin = shutil.which(xu_exe) or str(Path.home() / ".xu" / "bin" / xu_exe)
    if Path(xu_bin).is_file():
        xp, _ = run_cmd([xu_bin, "--version"], check=False)
        xm = re.search(r"Xu Compiler Toolchain\s+(v[^\s]+)", xp.stdout + xp.stderr)
        if xm:
            xu_ver = xm.group(1)

    return {
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "os": f"{platform.system()} {platform.release()}",
        "arch": platform.machine(),
        "cpu": cpu_brand,
        "cpu_cores": os.cpu_count() or 1,
        "ffmpeg_version": ff_ver,
        "ffmpeg_banner": ff_line,
        "xu_version": xu_ver,
    }


def detect_xum_meta(bin_path: Path, label: str, commit_hint: str = "") -> dict[str, Any]:
    vp, _ = run_cmd([str(bin_path), "--version"], check=False)
    ver_line = vp.stdout.strip().splitlines()[0] if vp.stdout.strip() else label
    dp, _ = run_cmd([str(bin_path), "doctor", "--json"], check=False)
    doc: dict[str, Any] = {}
    if dp.returncode == 0:
        try:
            doc = json.loads(dp.stdout)
        except Exception:
            doc = {}
    resolved_commit = commit_hint
    if not resolved_commit:
        gp, _ = run_cmd(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], check=False)
        if gp.returncode == 0 and gp.stdout.strip():
            resolved_commit = gp.stdout.strip()
    return {
        "label": label,
        "binary": str(bin_path),
        "version_line": ver_line,
        "version": doc.get("version", label.lstrip("v")),
        "commit": resolved_commit,
        "gpu_device": doc.get("gpu_device", "unknown"),
        "apple_metal_vt": bool(doc.get("apple_metal_vt", False)),
        "portable_video": bool(doc.get("portable_video", False)),
        "svt_av1": bool(doc.get("svt_av1", False)),
        "mcp_tools": doc.get("mcp_tools", 0),
    }


def generate_fixtures(td: Path, include_hdr4k: bool = True) -> dict[str, Path]:
    print("=== Generating deterministic FFmpeg benchmark fixtures ===")
    fx: dict[str, Path] = {}

    # 1. ~25-30 MiB 1080p30 10s H.264+AAC fixture (containers, probe, bitrate, hash, tag, split)
    src_30m = td / "src_1080p_30m.mp4"
    run_cmd([
        FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=10",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=10",
        "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "22M", "-maxrate", "22M", "-bufsize", "44M", "-g", "30",
        "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-c:a", "aac", "-ac", "2", "-b:a", "160k",
        "-movflags", "+faststart", str(src_30m),
    ])
    fx["src_30m"] = src_30m

    # 2. 1080p60 4s (240 frames) H.264+AAC fixture (GPU FX, ProRes, ABR, quality, portable CPU)
    src_1080p60 = td / "src_1080p60_4s.mp4"
    run_cmd([
        FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=60:duration=4",
        "-f", "lavfi", "-i", "sine=frequency=523.25:sample_rate=48000:duration=4",
        "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "12M", "-g", "60",
        "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-c:a", "aac", "-ac", "2", "-b:a", "128k",
        "-movflags", "+faststart", str(src_1080p60),
    ])
    fx["src_1080p60"] = src_1080p60

    # 2b. Re-encoded 1080p60 target for PSNR/SSIM `quality` benchmark
    enc_1080p60 = td / "enc_1080p60_4s.mp4"
    run_cmd([
        FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(src_1080p60),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-g", "60",
        "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-c:a", "copy", "-movflags", "+faststart", str(enc_1080p60),
    ])
    fx["enc_1080p60"] = enc_1080p60

    # 3. 4K60 3s (180 frames) 10-bit HEVC HDR10 (BT.2020/PQ) + AAC fixture (macOS Apple Metal/VT only)
    src_4k_hdr = td / "src_4k60_hdr10_3s.mp4"
    if include_hdr4k and platform.system() == "Darwin":
        run_cmd([
            FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=60:duration=3",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
            "-c:v", "hevc_videotoolbox", "-profile:v", "main10", "-pix_fmt", "p010le",
            "-b:v", "28M", "-g", "60", "-tag:v", "hvc1",
            "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc",
            "-c:a", "aac", "-ac", "2", "-b:a", "128k",
            "-movflags", "+faststart", str(src_4k_hdr),
        ])
        fx["src_4k_hdr"] = src_4k_hdr
    else:
        fx["src_4k_hdr"] = src_1080p60

    # 4. 3x 720p30 2s clips + green-screen clip + 3-scene concatenated clip
    clips = []
    patterns = [
        ("clip_a.mp4", "testsrc2=size=1280x720:rate=30:duration=2", 440),
        ("clip_b.mp4", "smptehdbars=size=1280x720:rate=30:duration=2", 554),
        ("clip_c.mp4", "rgbtestsrc=size=1280x720:rate=30:duration=2", 659),
    ]
    for fname, src_f, freq in patterns:
        p = td / fname
        run_cmd([
            FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", src_f,
            "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration=2",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-g", "30",
            "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-c:a", "aac", "-ac", "2", "-b:a", "128k",
            "-movflags", "+faststart", str(p),
        ])
        clips.append(p)
    fx["clip_a"], fx["clip_b"], fx["clip_c"] = clips

    concat_list = td / "concat_list.txt"
    concat_list.write_text("".join(f"file '{c.as_posix()}'\n" for c in clips), encoding="utf-8")
    fx["concat_list"] = concat_list

    scenes_mp4 = td / "scenes_3cut.mp4"
    run_cmd([
        FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(concat_list),
        "-c", "copy", "-movflags", "+faststart", str(scenes_mp4),
    ])
    fx["scenes_mp4"] = scenes_mp4

    # Green screen foreground clip for chromakey compose (1280x720 60f)
    fg_green = td / "fg_green.mp4"
    run_cmd([
        FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=#00ff00:s=1280x720:r=30:d=2,drawbox=x=380:y=160:w=520:h=400:color=orange@1:t=fill",
        "-f", "lavfi", "-i", "sine=frequency=660:sample_rate=48000:duration=2",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-g", "30",
        "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-c:a", "aac", "-ac", "2", "-b:a", "128k",
        "-movflags", "+faststart", str(fg_green),
    ])
    fx["fg_green"] = fg_green

    # 5. 10s stereo WAV + MP4 with tones, beat pulses & 2 silence spans (for loudness/silence/enhance/master/speed/beats/key/stems)
    audio_wav = td / "audio_10s.wav"
    aeval_expr = (
        "if(between(t,2.0,3.5)+between(t,6.0,7.5),0,"
        "0.25*sin(2*PI*220*t)+0.18*sin(2*PI*440*t)+0.10*sin(2*PI*660*t)+0.03*sin(2*PI*4000*t))|"
        "if(between(t,2.0,3.5)+between(t,6.0,7.5),0,"
        "0.22*sin(2*PI*220*t)+0.18*sin(2*PI*440*t)+0.12*sin(2*PI*880*t)+0.03*sin(2*PI*4200*t))"
    )
    run_cmd([
        FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"aevalsrc='{aeval_expr}':s=48000:d=10",
        "-c:a", "pcm_s16le", str(audio_wav),
    ])
    fx["audio_wav"] = audio_wav

    audio_mp4 = td / "audio_10s.mp4"
    run_cmd([
        FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=10",
        "-i", str(audio_wav),
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-g", "30",
        "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-c:a", "aac", "-b:a", "160k",
        "-movflags", "+faststart", str(audio_mp4),
    ])
    fx["audio_mp4"] = audio_mp4

    hdr_mib = fx["src_4k_hdr"].stat().st_size / 1048576
    print(
        f"  Fixtures ready: src_30m={src_30m.stat().st_size / 1048576:.2f} MiB, "
        f"src_1080p60={src_1080p60.stat().st_size / 1048576:.2f} MiB, "
        f"src_4k_hdr={hdr_mib:.2f} MiB"
    )
    return fx


def build_workloads(
    fx: dict[str, Path],
    work_dir: Path,
    xum_bin: str | None,
    apple_metal_vt: bool = True,
) -> list[dict[str, Any]]:
    x = xum_bin or "xum"
    src_30m_mib = round(fx["src_30m"].stat().st_size / (1024.0 * 1024.0), 2)

    # All workloads share the exact same schema so FFmpeg and every xum version align 1:1
    all_workloads = [
        # --- Category 1: Inspection & Hashing ---
        {
            "id": "probe_mp4",
            "category": "Inspection & Hashing",
            "title": f"`probe` MP4 ({src_30m_mib:.1f} MiB 1080p)",
            "unit": "ms",
            "runs": 7,
            "xum_cmd": [x, "probe", str(fx["src_30m"]), "--json"],
            "ffmpeg_cmd": [FFPROBE, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(fx["src_30m"])],
            "verify": "json_streams",
        },
        {
            "id": "bitrate_mp4",
            "category": "Inspection & Hashing",
            "title": f"`bitrate` packet profile ({src_30m_mib:.1f} MiB)",
            "unit": "ms",
            "runs": 5,
            "xum_cmd": [x, "bitrate", str(fx["src_30m"]), "--json"],
            "ffmpeg_cmd": [FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=size,pts_time,flags", "-of", "csv=p=0", str(fx["src_30m"])],
            "verify": "bitrate_parity",
        },
        {
            "id": "hash_stream",
            "category": "Inspection & Hashing",
            "title": f"`hash` SHA-256 streams ({src_30m_mib:.1f} MiB)",
            "unit": "ms",
            "runs": 5,
            "input_file": fx["src_30m"],
            "xum_cmd": [x, "hash", str(fx["src_30m"]), "--json"],
            "ffmpeg_cmd": [FFMPEG, "-v", "error", "-i", str(fx["src_30m"]), "-c", "copy", "-f", "streamhash", "-hash", "sha256", "-"],
            "verify": "hash_parity",
        },

        # --- Category 2: Zero-Copy Container Muxers & Lossless Editing ---
        {
            "id": "remux_mp4",
            "category": "Zero-Copy Containers & Remux",
            "title": f"`remux` MP4 faststart ({src_30m_mib:.1f} MiB)",
            "unit": "ms",
            "size_mib": src_30m_mib,
            "runs": 5,
            "out_xum": work_dir / "remux_xum.mp4",
            "out_ff": work_dir / "remux_ff.mp4",
            "xum_cmd": [x, "remux", str(fx["src_30m"]), str(work_dir / "remux_xum.mp4")],
            "ffmpeg_cmd": [FFMPEG, "-y", "-v", "error", "-i", str(fx["src_30m"]), "-c", "copy", "-movflags", "+faststart", str(work_dir / "remux_ff.mp4")],
            "verify": "decode_and_md5",
        },
        {
            "id": "remux_mkv",
            "category": "Zero-Copy Containers & Remux",
            "title": f"`remux` MKV ({src_30m_mib:.1f} MiB)",
            "unit": "ms",
            "size_mib": src_30m_mib,
            "runs": 5,
            "out_xum": work_dir / "remux_xum.mkv",
            "out_ff": work_dir / "remux_ff.mkv",
            "xum_cmd": [x, "remux", str(fx["src_30m"]), str(work_dir / "remux_xum.mkv")],
            "ffmpeg_cmd": [FFMPEG, "-y", "-v", "error", "-i", str(fx["src_30m"]), "-c", "copy", str(work_dir / "remux_ff.mkv")],
            "verify": "decode_and_md5",
        },
        {
            "id": "remux_ts",
            "category": "Zero-Copy Containers & Remux",
            "title": f"`remux` MPEG-TS ({src_30m_mib:.1f} MiB)",
            "unit": "ms",
            "size_mib": src_30m_mib,
            "runs": 5,
            "out_xum": work_dir / "remux_xum.ts",
            "out_ff": work_dir / "remux_ff.ts",
            "xum_cmd": [x, "remux", str(fx["src_30m"]), str(work_dir / "remux_xum.ts")],
            "ffmpeg_cmd": [FFMPEG, "-y", "-v", "error", "-i", str(fx["src_30m"]), "-c", "copy", str(work_dir / "remux_ff.ts")],
            "verify": "decode_and_md5",
        },
        {
            "id": "remux_flv",
            "category": "Zero-Copy Containers & Remux",
            "title": f"`--ffmpeg` FLV remux ({src_30m_mib:.1f} MiB)",
            "unit": "ms",
            "size_mib": src_30m_mib,
            "runs": 5,
            "out_xum": work_dir / "remux_xum.flv",
            "out_ff": work_dir / "remux_ff.flv",
            "xum_cmd": [x, "--ffmpeg", "-y", "-i", str(fx["src_30m"]), "-c", "copy", str(work_dir / "remux_xum.flv")],
            "ffmpeg_cmd": [FFMPEG, "-y", "-v", "error", "-i", str(fx["src_30m"]), "-c", "copy", str(work_dir / "remux_ff.flv")],
            "verify": "decode_and_md5",
        },
        {
            "id": "remux_avi",
            "category": "Zero-Copy Containers & Remux",
            "title": f"`--ffmpeg` AVI remux ({src_30m_mib:.1f} MiB)",
            "unit": "ms",
            "size_mib": src_30m_mib,
            "runs": 5,
            "out_xum": work_dir / "remux_xum.avi",
            "out_ff": work_dir / "remux_ff.avi",
            "xum_cmd": [x, "--ffmpeg", "-y", "-i", str(fx["src_30m"]), "-c", "copy", str(work_dir / "remux_xum.avi")],
            "ffmpeg_cmd": [FFMPEG, "-y", "-v", "error", "-i", str(fx["src_30m"]), "-c", "copy", str(work_dir / "remux_ff.avi")],
            "verify": "decode_and_md5",
        },
        {
            "id": "tag_mp4",
            "category": "Zero-Copy Containers & Remux",
            "title": f"`tag` MP4 metadata ({src_30m_mib:.1f} MiB)",
            "unit": "ms",
            "size_mib": src_30m_mib,
            "runs": 5,
            "out_xum": work_dir / "tag_xum.mp4",
            "out_ff": work_dir / "tag_ff.mp4",
            "xum_cmd": [x, "tag", str(fx["src_30m"]), "-o", str(work_dir / "tag_xum.mp4"), "--title", "XUM Benchmark"],
            "ffmpeg_cmd": [FFMPEG, "-y", "-v", "error", "-i", str(fx["src_30m"]), "-c", "copy", "-movflags", "+faststart", "-metadata", "title=XUM Benchmark", str(work_dir / "tag_ff.mp4")],
            "verify": "decode_and_md5",
        },
        {
            "id": "concat_3clips",
            "category": "Zero-Copy Containers & Remux",
            "title": "`concat` 3x 720p clips (zero-copy)",
            "unit": "ms",
            "runs": 5,
            "out_xum": work_dir / "concat_xum.mp4",
            "out_ff": work_dir / "concat_ff.mp4",
            "xum_cmd": [x, "concat", str(fx["clip_a"]), str(fx["clip_b"]), str(fx["clip_c"]), "-o", str(work_dir / "concat_xum.mp4")],
            "ffmpeg_cmd": [FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(fx["concat_list"]), "-c", "copy", "-movflags", "+faststart", str(work_dir / "concat_ff.mp4")],
            "verify": "decode_and_md5",
        },
        {
            "id": "split_2s",
            "category": "Zero-Copy Containers & Remux",
            "title": "`split --every 2` (10s -> 5 clips)",
            "unit": "ms",
            "runs": 5,
            "out_xum": work_dir / "split_xum",
            "out_ff": work_dir / "split_ff",
            "xum_cmd": [x, "split", str(fx["src_30m"]), "-o", str(work_dir / "split_xum"), "--every", "2"],
            "ffmpeg_cmd": [FFMPEG, "-y", "-v", "error", "-i", str(fx["src_30m"]), "-c", "copy", "-f", "segment", "-segment_time", "2", "-reset_timestamps", "1", str(work_dir / "split_ff" / "part_%03d.mp4")],
            "prepare_ff_dir": work_dir / "split_ff",
            "verify": "dir_nonempty_mp4",
        },
        {
            "id": "loop_4x",
            "category": "Zero-Copy Containers & Remux",
            "title": "`loop --count 4` (zero-copy 2s -> 8s)",
            "unit": "ms",
            "runs": 5,
            "out_xum": work_dir / "loop_xum.mp4",
            "out_ff": work_dir / "loop_ff.mp4",
            "xum_cmd": [x, "loop", str(fx["clip_a"]), "-o", str(work_dir / "loop_xum.mp4"), "--count", "4"],
            "ffmpeg_cmd": [FFMPEG, "-y", "-v", "error", "-stream_loop", "3", "-i", str(fx["clip_a"]), "-c", "copy", "-movflags", "+faststart", str(work_dir / "loop_ff.mp4")],
            "verify": "decode_and_md5",
        },

        # --- Category 3: GPU / Hardware Video Transcode & Filter Fusion ---
        {
            "id": "hdr4k_to_1080p_fx",
            "category": "GPU / Hardware Video & ABR",
            "title": "`run` 4K60 HDR10 -> 1080p SDR + Full GPU FX (180f)",
            "unit": "ms",
            "frames": 180,
            "runs": 3,
            "out_xum": work_dir / "hdr_fx_xum.mp4",
            "out_ff": work_dir / "hdr_fx_ff.mp4",
            "xum_cmd": [
                x, "run", str(fx["src_4k_hdr"]), "-o", str(work_dir / "hdr_fx_xum.mp4"),
                "--resize", "1080p", "--scale-filter", "bilinear",
                "--hdr", "sdr", "--tonemap", "bt2390",
                "--contrast", "1.05", "--saturation", "1.1",
                "--sharpen", "0.3", "--vignette", "0.2",
                "--overlay-badge", "--vcodec", "hevc", "--bitrate", "8M",
            ],
            "ffmpeg_cmd": [
                FFMPEG, "-y", "-v", "error", "-hwaccel", "videotoolbox", "-hwaccel_output_format", "videotoolbox_vld",
                "-i", str(fx["src_4k_hdr"]),
                "-vf", "scale_vt=1920:1080:color_primaries=bt709:color_transfer=bt709:color_matrix=bt709,hwdownload,format=p010le,format=nv12,eq=contrast=1.05:saturation=1.1,unsharp=3:3:0.3,vignette=PI/6,drawbox=x=32:y=32:w=180:h=52:color=black@0.8:t=fill",
                "-c:v", "hevc_videotoolbox", "-b:v", "8M", "-tag:v", "hvc1", "-c:a", "copy", "-movflags", "+faststart",
                str(work_dir / "hdr_fx_ff.mp4"),
            ],
            "verify": "video_parity",
        },
        {
            "id": "hdr4k_to_1080p_scale",
            "category": "GPU / Hardware Video & ABR",
            "title": "`run` 4K60 HDR10 -> 1080p SDR scale (180f)",
            "unit": "ms",
            "frames": 180,
            "runs": 3,
            "out_xum": work_dir / "hdr_sc_xum.mp4",
            "out_ff": work_dir / "hdr_sc_ff.mp4",
            "xum_cmd": [
                x, "run", str(fx["src_4k_hdr"]), "-o", str(work_dir / "hdr_sc_xum.mp4"),
                "--resize", "1080p", "--hdr", "sdr", "--vcodec", "hevc", "--bitrate", "8M",
            ],
            "ffmpeg_cmd": [
                FFMPEG, "-y", "-v", "error", "-hwaccel", "videotoolbox", "-hwaccel_output_format", "videotoolbox_vld",
                "-i", str(fx["src_4k_hdr"]),
                "-vf", "scale_vt=1920:1080:color_primaries=bt709:color_transfer=bt709:color_matrix=bt709",
                "-c:v", "hevc_videotoolbox", "-b:v", "8M", "-tag:v", "hvc1", "-c:a", "copy", "-movflags", "+faststart",
                str(work_dir / "hdr_sc_ff.mp4"),
            ],
            "verify": "video_parity",
        },
        {
            "id": "rotate_blur",
            "category": "GPU / Hardware Video & ABR",
            "title": "`run` 1080p60 Portrait (`--rotate 90 --blur 1.5`, 240f)",
            "unit": "ms",
            "frames": 240,
            "runs": 3,
            "out_xum": work_dir / "rot_xum.mp4",
            "out_ff": work_dir / "rot_ff.mp4",
            "xum_cmd": [
                x, "run", str(fx["src_1080p60"]), "-o", str(work_dir / "rot_xum.mp4"),
                "--rotate", "90", "--blur", "1.5", "--vcodec", "hevc", "--bitrate", "6M",
            ],
            "ffmpeg_cmd": [
                FFMPEG, "-y", "-v", "error", "-hwaccel", "videotoolbox", "-i", str(fx["src_1080p60"]),
                "-vf", "transpose=1,gblur=sigma=1.5",
                "-c:v", "hevc_videotoolbox", "-b:v", "6M", "-tag:v", "hvc1", "-c:a", "copy", "-movflags", "+faststart",
                str(work_dir / "rot_ff.mp4"),
            ],
            "verify": "video_parity",
        },
        {
            "id": "prores_422",
            "category": "GPU / Hardware Video & ABR",
            "title": "`run --vcodec prores` 1080p60 -> ProRes 422 (240f)",
            "unit": "ms",
            "frames": 240,
            "runs": 3,
            "out_xum": work_dir / "prores_xum.mov",
            "out_ff": work_dir / "prores_ff.mov",
            "xum_cmd": [x, "run", str(fx["src_1080p60"]), "-o", str(work_dir / "prores_xum.mov"), "--vcodec", "prores"],
            "ffmpeg_cmd": [
                FFMPEG, "-y", "-v", "error", "-hwaccel", "videotoolbox", "-i", str(fx["src_1080p60"]),
                "-c:v", "prores_videotoolbox", "-profile:v", "2", "-c:a", "copy", str(work_dir / "prores_ff.mov"),
            ],
            "verify": "video_parity",
        },
        {
            "id": "abr_cmaf_hls",
            "category": "GPU / Hardware Video & ABR",
            "title": "`package` 4K60 -> 3-Rendition ABR CMAF/HLS (180f)",
            "unit": "ms",
            "frames": 180,
            "runs": 3,
            "out_xum": work_dir / "hls_xum",
            "out_ff": work_dir / "hls_ff",
            "xum_cmd": [
                x, "package", str(fx["src_4k_hdr"]), "-o", str(work_dir / "hls_xum"),
                "--ladder", "1080p:6M,720p:3M,480p:1.2M", "--seg-sec", "2.0",
                "--vcodec", "hevc", "--hdr", "sdr",
            ],
            "ffmpeg_cmd": [
                FFMPEG, "-y", "-v", "error", "-hwaccel", "videotoolbox", "-hwaccel_output_format", "videotoolbox_vld",
                "-i", str(fx["src_4k_hdr"]),
                "-filter_complex",
                "[0:v]split=3[s0][s1][s2];"
                "[s0]scale_vt=1920:1080:color_primaries=bt709:color_transfer=bt709:color_matrix=bt709[v0];"
                "[s1]scale_vt=1280:720:color_primaries=bt709:color_transfer=bt709:color_matrix=bt709[v1];"
                "[s2]scale_vt=854:480:color_primaries=bt709:color_transfer=bt709:color_matrix=bt709[v2]",
                "-map", "[v0]", "-c:v:0", "hevc_videotoolbox", "-b:v:0", "6M", "-g", "120", "-tag:v:0", "hvc1",
                "-map", "[v1]", "-c:v:1", "hevc_videotoolbox", "-b:v:1", "3M", "-g", "120", "-tag:v:1", "hvc1",
                "-map", "[v2]", "-c:v:2", "hevc_videotoolbox", "-b:v:2", "1.2M", "-g", "120", "-tag:v:2", "hvc1",
                "-map", "0:a", "-c:a", "copy",
                "-f", "hls", "-hls_time", "2", "-hls_playlist_type", "vod",
                "-hls_segment_type", "fmp4", "-master_pl_name", "master.m3u8",
                "-var_stream_map", "v:0,agroup:aud v:1,agroup:aud v:2,agroup:aud a:0,agroup:aud",
                "-hls_fmp4_init_filename", "init_%v.mp4",
                "-hls_segment_filename", str(work_dir / "hls_ff" / "seg_%v_%04d.m4s"),
                str(work_dir / "hls_ff" / "stream_%v.m3u8"),
            ],
            "prepare_ff_dir": work_dir / "hls_ff",
            "verify": "hls_master",
        },
        {
            "id": "chromakey_compose",
            "category": "GPU / Hardware Video & ABR",
            "title": "`compose --mode chromakey` Dual 720p (60f)",
            "unit": "ms",
            "frames": 60,
            "runs": 3,
            "out_xum": work_dir / "ck_xum.mp4",
            "out_ff": work_dir / "ck_ff.mp4",
            "xum_cmd": [
                x, "compose", str(fx["clip_a"]), str(fx["fg_green"]),
                "-o", str(work_dir / "ck_xum.mp4"), "--mode", "chromakey",
            ],
            "ffmpeg_cmd": [
                FFMPEG, "-y", "-v", "error", "-i", str(fx["clip_a"]), "-i", str(fx["fg_green"]),
                "-filter_complex", "[1:v]chromakey=0x00ff00:0.25:0.1[fg];[0:v][fg]overlay=shortest=1,format=nv12[out]",
                "-map", "[out]", "-map", "0:a", "-c:v", "hevc_videotoolbox", "-b:v", "6M", "-tag:v", "hvc1",
                "-c:a", "copy", "-movflags", "+faststart", str(work_dir / "ck_ff.mp4"),
            ],
            "verify": "video_parity",
        },

        # --- Category 4: Cross-Platform Portable CPU Pipeline ---
        {
            "id": "portable_grade_720p",
            "category": "Cross-Platform Portable CPU",
            "title": "`run --backend portable` 1080p60 -> 720p grade+vig (CPU libx264, 240f)",
            "unit": "ms",
            "frames": 240,
            "runs": 3,
            "out_xum": work_dir / "port_g720_xum.mp4",
            "out_ff": work_dir / "port_g720_ff.mp4",
            "xum_cmd": [
                x, "run", str(fx["src_1080p60"]), "-o", str(work_dir / "port_g720_xum.mp4"),
                "--backend", "portable", "--no-hw-enc",
                "--resize", "1280x720", "--contrast", "1.2", "--gamma", "0.9", "--vignette", "0.4",
                "--vcodec", "h264",
            ],
            "ffmpeg_cmd": [
                FFMPEG, "-y", "-v", "error", "-i", str(fx["src_1080p60"]),
                "-vf", "scale=1280:720,eq=contrast=1.2:gamma=0.9,vignette=PI/4*0.4",
                "-c:v", "libx264", "-preset", "veryfast", "-c:a", "copy", "-movflags", "+faststart",
                str(work_dir / "port_g720_ff.mp4"),
            ],
            "verify": "video_parity",
        },
        {
            "id": "portable_fx_noir",
            "category": "Cross-Platform Portable CPU",
            "title": "`fx --backend portable --preset noir` 1080p60 (CPU libx264, 240f)",
            "unit": "ms",
            "frames": 240,
            "runs": 3,
            "out_xum": work_dir / "port_noir_xum.mp4",
            "out_ff": work_dir / "port_noir_ff.mp4",
            "xum_cmd": [
                x, "fx", str(fx["src_1080p60"]), "-o", str(work_dir / "port_noir_xum.mp4"),
                "--backend", "portable", "--no-hw-enc", "--preset", "noir", "--vcodec", "h264",
            ],
            "ffmpeg_cmd": [
                FFMPEG, "-y", "-v", "error", "-i", str(fx["src_1080p60"]),
                "-vf", "eq=contrast=1.38:gamma=0.92:saturation=0,vignette=PI/4*0.55",
                "-c:v", "libx264", "-preset", "veryfast", "-c:a", "copy", "-movflags", "+faststart",
                str(work_dir / "port_noir_ff.mp4"),
            ],
            "verify": "video_display_parity",
        },

        # --- Category 5: Broadcast Audio DSP & Mastering ---
        {
            "id": "loudness_wav",
            "category": "Broadcast Audio DSP",
            "title": "`loudness` BS.1770-4 / EBU R128 (10s 48kHz WAV)",
            "unit": "ms",
            "runs": 5,
            "xum_cmd": [x, "loudness", str(fx["audio_wav"]), "--json"],
            "ffmpeg_cmd": [FFMPEG, "-v", "info", "-i", str(fx["audio_wav"]), "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
            "verify": "loudness_parity",
        },
        {
            "id": "silence_wav",
            "category": "Broadcast Audio DSP",
            "title": "`silence` RMS detector (10s WAV, 2 gaps)",
            "unit": "ms",
            "runs": 5,
            "xum_cmd": [x, "silence", str(fx["audio_wav"]), "--json"],
            "ffmpeg_cmd": [FFMPEG, "-v", "info", "-i", str(fx["audio_wav"]), "-af", "silencedetect=n=-35dB:d=0.5", "-f", "null", "-"],
            "verify": "silence_parity",
        },
        {
            "id": "enhance_podcast",
            "category": "Broadcast Audio DSP",
            "title": "`enhance --preset podcast` STFT denoise+EQ+LUFS (10s MP4)",
            "unit": "ms",
            "runs": 3,
            "out_xum": work_dir / "enh_xum.mp4",
            "out_ff": work_dir / "enh_ff.mp4",
            "xum_cmd": [x, "enhance", str(fx["audio_mp4"]), "-o", str(work_dir / "enh_xum.mp4"), "--preset", "podcast"],
            "ffmpeg_cmd": [
                FFMPEG, "-y", "-v", "error", "-i", str(fx["audio_mp4"]),
                "-c:v", "copy", "-af", "afftdn,acompressor,loudnorm=I=-16:TP=-1.5:LRA=11",
                "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(work_dir / "enh_ff.mp4"),
            ],
            "verify": "audio_dsp_parity",
        },
        {
            "id": "master_mp4",
            "category": "Broadcast Audio DSP",
            "title": "`master --lufs -14` EQ+Loudnorm+Limiter (10s MP4)",
            "unit": "ms",
            "runs": 3,
            "out_xum": work_dir / "master_xum.mp4",
            "out_ff": work_dir / "master_ff.mp4",
            "target_lufs": -14.0,
            "lufs_tol": 0.5,
            "xum_cmd": [x, "master", str(fx["audio_mp4"]), "-o", str(work_dir / "master_xum.mp4"), "--lufs", "-14"],
            "ffmpeg_cmd": [
                FFMPEG, "-y", "-v", "error", "-i", str(fx["audio_mp4"]),
                "-c:v", "copy", "-af", "equalizer=f=100:t=q:w=1:g=1,loudnorm=I=-14:TP=-1:LRA=11,alimiter=limit=0.89",
                "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(work_dir / "master_ff.mp4"),
            ],
            "verify": "audio_dsp_parity",
        },
        {
            "id": "speed_2x",
            "category": "Broadcast Audio DSP",
            "title": "`speed --rate 2.0` WSOLA pitch-kept + 0-copy video (10s MP4)",
            "unit": "ms",
            "runs": 3,
            "out_xum": work_dir / "speed_xum.mp4",
            "out_ff": work_dir / "speed_ff.mp4",
            "xum_cmd": [x, "speed", str(fx["audio_mp4"]), "-o", str(work_dir / "speed_xum.mp4"), "--rate", "2.0"],
            "ffmpeg_cmd": [
                FFMPEG, "-y", "-v", "error", "-itsscale", "0.5", "-i", str(fx["audio_mp4"]),
                "-i", str(fx["audio_mp4"]),
                "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af", "atempo=2.0",
                "-c:a", "aac", "-movflags", "+faststart", str(work_dir / "speed_ff.mp4"),
            ],
            "verify": "audio_dsp_parity",
        },
        {
            "id": "beats_dsp",
            "category": "Broadcast Audio DSP",
            "title": "`beats` STFT BPM & beat tracker (10s MP4)",
            "unit": "ms",
            "runs": 5,
            "xum_cmd": [x, "beats", str(fx["audio_mp4"]), "--json"],
            "ffmpeg_cmd": None,
            "verify": "beats_ok",
        },
        {
            "id": "key_dsp",
            "category": "Broadcast Audio DSP",
            "title": "`key` STFT chroma & musical key (10s MP4)",
            "unit": "ms",
            "runs": 5,
            "xum_cmd": [x, "key", str(fx["audio_mp4"]), "--json"],
            "ffmpeg_cmd": None,
            "verify": "key_ok",
        },
        {
            "id": "stems_hpss",
            "category": "Broadcast Audio DSP",
            "title": "`stems --mode hpss` STFT harmonic/percussive split (10s WAV)",
            "unit": "ms",
            "runs": 3,
            "out_xum": work_dir / "stems_xum",
            "xum_cmd": [x, "stems", str(fx["audio_wav"]), "-o", str(work_dir / "stems_xum"), "--mode", "hpss"],
            "ffmpeg_cmd": None,
            "verify": "dir_nonempty_wav",
        },

        # --- Category 6: Quality Metrics, Visual Inspection & Agent Runtime ---
        {
            "id": "quality_psnr_ssim",
            "category": "Quality, Visuals & Agent Runtime",
            "title": "`quality` 1080p60 PSNR + 8x8 SSIM (240f)",
            "unit": "ms",
            "frames": 240,
            "runs": 3,
            "xum_cmd": [x, "quality", str(fx["src_1080p60"]), str(fx["enc_1080p60"]), "--json"],
            "ffmpeg_cmd": [
                FFMPEG, "-v", "info", "-i", str(fx["src_1080p60"]), "-i", str(fx["enc_1080p60"]),
                "-lavfi", "[0:v][1:v]psnr;[0:v][1:v]ssim", "-f", "null", "-",
            ],
            "verify": "quality_parity",
        },
        {
            "id": "scenes_detect",
            "category": "Quality, Visuals & Agent Runtime",
            "title": "`scenes` 3-cut detection (720p 180f)",
            "unit": "ms",
            "frames": 180,
            "runs": 5,
            "xum_cmd": [x, "scenes", str(fx["scenes_mp4"]), "--json"],
            "ffmpeg_cmd": [FFMPEG, "-v", "info", "-i", str(fx["scenes_mp4"]), "-vf", "scdet=t=10", "-f", "null", "-"],
            "verify": "scenes_parity",
        },
        {
            "id": "waveform_png",
            "category": "Quality, Visuals & Agent Runtime",
            "title": "`waveform` 1280x360 stereo PNG (10s WAV)",
            "unit": "ms",
            "runs": 5,
            "out_xum": work_dir / "wave_xum.png",
            "out_ff": work_dir / "wave_ff.png",
            "xum_cmd": [x, "waveform", str(fx["audio_wav"]), "-o", str(work_dir / "wave_xum.png")],
            "ffmpeg_cmd": [
                FFMPEG, "-y", "-v", "error", "-i", str(fx["audio_wav"]),
                "-filter_complex", "showwavespic=s=1280x360", "-frames:v", "1", str(work_dir / "wave_ff.png"),
            ],
            "verify": "image_dim_parity",
        },
        {
            "id": "spectrogram_png",
            "category": "Quality, Visuals & Agent Runtime",
            "title": "`spectrogram` 1280x512 STFT PNG (10s WAV)",
            "unit": "ms",
            "runs": 5,
            "out_xum": work_dir / "spec_xum.png",
            "out_ff": work_dir / "spec_ff.png",
            "xum_cmd": [x, "spectrogram", str(fx["audio_wav"]), "-o", str(work_dir / "spec_xum.png")],
            "ffmpeg_cmd": [
                FFMPEG, "-y", "-v", "error", "-i", str(fx["audio_wav"]),
                "-lavfi", "showspectrumpic=s=1280x512:legend=0", "-frames:v", "1", str(work_dir / "spec_ff.png"),
            ],
            "verify": "image_dim_parity",
        },
        {
            "id": "gif_encode",
            "category": "Quality, Visuals & Agent Runtime",
            "title": "`gif` 720p -> 480w 12fps animated GIF89a",
            "unit": "ms",
            "runs": 3,
            "out_xum": work_dir / "out_xum.gif",
            "out_ff": work_dir / "out_ff.gif",
            "xum_cmd": [x, "gif", str(fx["clip_a"]), "-o", str(work_dir / "out_xum.gif"), "--width", "480", "--fps", "12"],
            "ffmpeg_cmd": [
                FFMPEG, "-y", "-v", "error", "-i", str(fx["clip_a"]),
                "-vf", "fps=12,scale=480:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse",
                str(work_dir / "out_ff.gif"),
            ],
            "verify": "gif_parity",
        },
        {
            "id": "watch_warm_cache",
            "category": "Quality, Visuals & Agent Runtime",
            "title": "`watch -o sheet.png --smart` warm cache hit",
            "unit": "ms",
            "runs": 5,
            "out_xum": work_dir / "watch_sheet.png",
            "watch_cache_dir": work_dir / "watch_cache",
            "xum_cmd": [
                x, "watch", str(fx["clip_a"]), "-o", str(work_dir / "watch_sheet.png"),
                "--smart", "--cache-dir", str(work_dir / "watch_cache"), "--json",
            ],
            "ffmpeg_cmd": None,
            "verify": "watch_sheet",
        },
    ]
    if apple_metal_vt:
        return all_workloads
    apple_only_ids = {
        "hdr4k_to_1080p_fx",
        "hdr4k_to_1080p_scale",
        "rotate_blur",
        "prores_422",
        "abr_cmaf_hls",
        "chromakey_compose",
    }
    return [w for w in all_workloads if w["id"] not in apple_only_ids]


def verify_xum_output(wl: dict[str, Any], res: dict[str, Any], ff_res: dict[str, Any] | None) -> str:
    if res.get("status") != "OK":
        return f"FAIL: {res.get('error', '')[:120]}"
    kind = wl.get("verify", "")
    out_p: Path | None = wl.get("out_xum")
    out_ff: Path | None = wl.get("out_ff")
    has_ff = out_ff is not None and out_ff.exists()
    if kind == "json_streams":
        data = json.loads(res["stdout"])
        streams = data.get("streams", [])
        assert len(streams) >= 2, f"Expected >=2 streams, got {len(streams)}"
        if ff_res and ff_res.get("status") == "OK":
            ff_streams = json.loads(ff_res["stdout"]).get("streams", [])
            assert len(streams) == len(ff_streams), f"Stream count mismatch: {len(streams)} vs {len(ff_streams)}"
        return f"JSON OK ({len(streams)} streams)"
    if kind == "bitrate_parity":
        data = json.loads(res["stdout"])
        x_bytes = int(data.get("total_bytes", 0))
        if ff_res and ff_res.get("status") == "OK":
            ff_lines = [ln for ln in ff_res.get("stdout", "").splitlines() if ln.strip()]
            ff_bytes = sum(int(ln.split(",")[1]) for ln in ff_lines if len(ln.split(",")) >= 2 and ln.split(",")[1].isdigit())
            assert x_bytes == ff_bytes, f"Bitrate total_bytes mismatch: {x_bytes} vs {ff_bytes}"
            return f"JSON OK (exact {x_bytes:,} B)"
        return "JSON OK"
    if kind == "hash_parity":
        data = json.loads(res["stdout"])
        assert isinstance(data, dict) and data, "Empty JSON from hash"
        fsha = str(data.get("file_sha256", "")).lower()
        msha = str(data.get("media_sha256", "")).lower()
        assert re.fullmatch(r"[0-9a-f]{64}", fsha), f"Invalid file_sha256: {fsha!r}"
        assert re.fullmatch(r"[0-9a-f]{64}", msha), f"Invalid media_sha256: {msha!r}"
        streams = data.get("streams", [])
        assert isinstance(streams, list) and len(streams) >= 1, f"Missing hashed streams: {data}"
        for st in streams:
            ssha = str(st.get("sha256", "")).lower()
            assert re.fullmatch(r"[0-9a-f]{64}", ssha), f"Invalid stream sha256: {st}"
            assert int(st.get("payload_bytes", 0)) > 0 and int(st.get("samples", 0)) > 0, f"Empty hashed stream: {st}"
        in_p = wl.get("input_file")
        if in_p is not None and Path(in_p).is_file():
            exp_fsha = hashlib.sha256(Path(in_p).read_bytes()).hexdigest().lower()
            assert fsha == exp_fsha, f"file_sha256 mismatch: {fsha} != {exp_fsha}"
        return f"SHA-256 exact ({len(streams)} streams)"
    if kind == "scenes_parity":
        data = json.loads(res["stdout"])
        assert isinstance(data, dict) and data, "Empty JSON from scenes"
        frames = int(data.get("frames", 0))
        assert frames >= 175, f"Unexpected scene frame count: {frames}"
        scenes = data.get("scenes", [])
        assert isinstance(scenes, list) and len(scenes) == 3, f"Expected 3 scenes (2 cuts), got {scenes}"
        cuts = sorted(float(sc["start_sec"]) for sc in scenes[1:])
        for got, exp in zip(cuts, (2.0, 4.0)):
            assert abs(got - exp) <= 0.05, f"Scene cut {got:.3f}s too far from expected {exp:.2f}s"
        if ff_res and ff_res.get("status") == "OK":
            ff_cuts = [float(m) for m in re.findall(r"lavfi\.scd\.time:\s*([0-9.]+)", ff_res.get("stderr", ""))]
            if ff_cuts:
                assert len(ff_cuts) == len(cuts), f"Scene cut count mismatch vs FFmpeg scdet: {cuts} vs {ff_cuts}"
                for xc, fc in zip(cuts, ff_cuts):
                    assert abs(xc - fc) <= 0.05, f"Scene cut timestamp mismatch: {xc:.3f}s vs FFmpeg {fc:.3f}s"
        return f"{len(scenes)} scenes (cuts {[round(c, 2) for c in cuts]})"
    if kind == "beats_ok":
        data = json.loads(res["stdout"])
        assert isinstance(data, dict) and data, "Empty JSON from beats"
        bpm = float(data.get("bpm", 0.0))
        beats = data.get("beats", [])
        assert 20.0 <= bpm <= 300.0, f"Implausible BPM: {bpm}"
        assert isinstance(beats, list) and len(beats) >= 1, f"Empty beats list: {data}"
        return f"{bpm:.1f} BPM ({len(beats)} beats)"
    if kind == "key_ok":
        data = json.loads(res["stdout"])
        assert isinstance(data, dict) and data, "Empty JSON from key"
        k_str = str(data.get("key", "")).strip()
        cam = str(data.get("camelot", "")).strip()
        assert k_str and cam, f"Missing musical key/camelot fields: {data}"
        return f"{k_str} ({cam})"
    if kind == "json_ok":
        data = json.loads(res["stdout"])
        assert isinstance(data, dict) and len(data) > 0, f"Expected non-empty JSON dict, got {data!r}"
        return "JSON OK"
    if kind == "silence_parity":
        data = json.loads(res["stdout"])
        spans = data.get("silences", data.get("spans", []))
        if ff_res and ff_res.get("status") == "OK":
            ff_cnt = len(re.findall(r"silence_start:", ff_res.get("stderr", "")))
            assert len(spans) == ff_cnt, f"Silence span count mismatch: {len(spans)} vs {ff_cnt}"
            return f"JSON OK ({len(spans)}/{ff_cnt} spans)"
        return "JSON OK"
    if kind == "decode":
        assert out_p is not None and out_p.exists()
        return verify_decode_zero_errors(out_p)
    if kind == "decode_and_md5":
        assert out_p is not None and out_p.exists()
        msg = verify_decode_zero_errors(out_p)
        if has_ff:
            m_x = framemd5_lines(out_p)
            m_f = framemd5_lines(out_ff)
            if m_x == m_f:
                return f"bit-exact framemd5 ({len(m_x)} pkts), {msg}"
            vp_x = video_payload_md5s(out_p)
            vp_f = video_payload_md5s(out_ff)
            assert vp_x == vp_f, f"Video payload MD5 mismatch ({len(vp_x)} vs {len(vp_f)} frames)"
            return f"exact video payload MD5 ({len(vp_x)}/{len(vp_f)}f), {msg}"
        return msg
    if kind == "dir_nonempty_mp4":
        assert out_p is not None and out_p.is_dir()
        mp4s = sorted(out_p.glob("*.mp4"))
        assert len(mp4s) >= 2, f"Expected >=2 split mp4s, got {len(mp4s)}"
        for mp in mp4s:
            verify_decode_zero_errors(mp)
        if has_ff and out_ff.is_dir():
            ff_mp4s = sorted(out_ff.glob("*.mp4"))
            assert len(mp4s) == len(ff_mp4s), f"Split clip count mismatch: {len(mp4s)} vs {len(ff_mp4s)}"
        return f"{len(mp4s)}/{len(mp4s)} clips verified, 0 decode errs"
    if kind == "dir_nonempty_wav":
        assert out_p is not None and out_p.is_dir()
        wavs = sorted(out_p.glob("*.wav"))
        assert len(wavs) >= 2, f"Expected >=2 stems wavs, got {len(wavs)}"
        return f"{len(wavs)} WAV stems OK"
    if kind in ("video_parity", "video_display_parity"):
        rgb_disp = (kind == "video_display_parity")
        assert out_p is not None and out_p.exists()
        msg = verify_decode_zero_errors(out_p)
        if has_ff:
            sx = probe_stream_summary(out_p)
            sf = probe_stream_summary(out_ff)
            assert (sx["width"], sx["height"]) == (sf["width"], sf["height"]), (
                f"Resolution mismatch: {sx['width']}x{sx['height']} vs {sf['width']}x{sf['height']}"
            )
            assert sx["v_packets"] == sf["v_packets"], (
                f"Frame count mismatch: {sx['v_packets']} vs {sf['v_packets']}"
            )
            assert abs(sx["duration"] - sf["duration"]) <= 0.08, (
                f"Duration mismatch: {sx['duration']:.3f}s vs {sf['duration']:.3f}s"
            )
            psnr, ssim = measure_visual_parity(out_p, out_ff, rgb_display=rgb_disp)
            assert ssim >= 0.94, f"Visual SSIM too low vs FFmpeg: {ssim:.4f} (PSNR {psnr:.2f} dB)"
            prefix = "RGB " if rgb_disp else ""
            return f"{prefix}PSNR {psnr:.2f} dB, SSIM {ssim:.4f}, {sx['v_packets']}f, {msg}"
        return msg
    if kind == "hls_master":
        assert out_p is not None and (out_p / "master.m3u8").is_file()
        verify_decode_zero_errors(out_p / "master.m3u8")
        if has_ff and (out_ff / "stream_0.m3u8").is_file():
            psnr, ssim = measure_visual_parity(out_p / "v0" / "media.m3u8", out_ff / "stream_0.m3u8")
            assert ssim >= 0.94, f"HLS 1080p SSIM too low vs FFmpeg: {ssim:.4f} (PSNR {psnr:.2f} dB)"
            return f"master.m3u8 + 1080p PSNR {psnr:.2f} dB, SSIM {ssim:.4f}, 0 decode errs"
        return "master.m3u8 + CMAF 0 decode errs"
    if kind == "audio_dsp_parity":
        assert out_p is not None and out_p.exists()
        msg = verify_decode_zero_errors(out_p)
        if has_ff:
            sx = probe_stream_summary(out_p)
            sf = probe_stream_summary(out_ff)
            vp_x = video_payload_md5s(out_p)
            vp_f = video_payload_md5s(out_ff)
            assert vp_x == vp_f, f"Video passthrough MD5 mismatch ({len(vp_x)} vs {len(vp_f)}f)"
            assert abs(sx["duration"] - sf["duration"]) <= 0.10, (
                f"Duration mismatch: {sx['duration']:.3f}s vs {sf['duration']:.3f}s"
            )
            lx = measure_lufs(out_p)
            lf = measure_lufs(out_ff)
            target_lufs = wl.get("target_lufs")
            if target_lufs is not None:
                lufs_tol = float(wl.get("lufs_tol", 0.5))
                assert lx is not None, "Failed to measure LUFS on output"
                assert abs(lx - float(target_lufs)) <= lufs_tol, (
                    f"Output LUFS {lx:.2f} outside target {float(target_lufs):.2f} ± {lufs_tol:.2f}"
                )
            lufs_note = f", {lx:.1f} vs {lf:.1f} LUFS" if (lx is not None and lf is not None) else ""
            return f"V_md5=exact ({len(vp_x)}f){lufs_note}, {msg}"
        return msg
    if kind == "gif_parity":
        assert out_p is not None and out_p.exists()
        msg = verify_decode_zero_errors(out_p)
        if has_ff:
            sx = probe_stream_summary(out_p)
            sf = probe_stream_summary(out_ff)
            assert (sx["width"], sx["height"]) == (sf["width"], sf["height"]), (
                f"GIF size mismatch: {sx['width']}x{sx['height']} vs {sf['width']}x{sf['height']}"
            )
            assert sx["v_packets"] == sf["v_packets"], (
                f"GIF frame count mismatch: {sx['v_packets']} vs {sf['v_packets']}"
            )
            assert abs(sx["duration"] - sf["duration"]) <= 0.03, (
                f"GIF duration mismatch: {sx['duration']:.3f}s vs {sf['duration']:.3f}s"
            )
            psnr, ssim = measure_visual_parity(out_p, out_ff)
            return f"{sx['v_packets']}f {sx['duration']:.3f}s (|Δt|={abs(sx['duration']-sf['duration']):.3f}s), PSNR {psnr:.2f} dB, SSIM {ssim:.4f}"
        return msg
    if kind == "image_dim_parity":
        assert out_p is not None and out_p.exists()
        msg = verify_decode_zero_errors(out_p)
        if has_ff:
            sx = probe_stream_summary(out_p)
            sf = probe_stream_summary(out_ff)
            assert (sx["width"], sx["height"]) == (sf["width"], sf["height"]), (
                f"Image dim mismatch: {sx['width']}x{sx['height']} vs {sf['width']}x{sf['height']}"
            )
            return f"dim={sx['width']}x{sx['height']} exact, {msg}"
        return msg
    if kind == "loudness_parity":
        data = json.loads(res["stdout"])
        x_lufs = float(data.get("integrated_lufs", data.get("lufs", 0.0)))
        if ff_res and ff_res.get("status") == "OK":
            m = re.search(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", ff_res.get("stderr", ""))
            if m:
                f_lufs = float(m.group(1))
                delta = abs(x_lufs - f_lufs)
                assert delta <= 0.25, f"LUFS parity delta too large: |Δ|={delta:.2f} LU"
                return f"{x_lufs:.2f} LUFS (|Δ|={delta:.2f} LU)"
        return f"{x_lufs:.2f} LUFS"
    if kind == "quality_parity":
        data = json.loads(res["stdout"])
        x_psnr = float(data.get("psnr_avg", data.get("psnr_db", data.get("psnr", 0.0))))
        x_ssim = float(data.get("ssim_avg", data.get("ssim", 0.0)))
        note = f"PSNR {x_psnr:.2f} dB, SSIM {x_ssim:.4f}"
        if ff_res and ff_res.get("status") == "OK":
            stderr = ff_res.get("stderr", "")
            pm = re.search(r"average:(\d+(?:\.\d+)?)", stderr)
            sm = re.search(r"All:(\d+(?:\.\d+)?)", stderr)
            deltas = []
            if pm:
                dp = abs(x_psnr - float(pm.group(1)))
                assert dp <= 0.5, f"PSNR parity delta too large: {dp:.2f} dB"
                deltas.append(f"|ΔPSNR|={dp:.2f} dB")
            if sm:
                ds = abs(x_ssim - float(sm.group(1)))
                assert ds <= 0.01, f"SSIM parity delta too large: {ds:.4f}"
                deltas.append(f"|ΔSSIM|={ds:.4f}")
            if deltas:
                note += " (" + ", ".join(deltas) + ")"
        return note
    if kind == "watch_sheet":
        data = json.loads(res["stdout"])
        assert out_p is not None and out_p.exists() and out_p.stat().st_size > 1024
        return f"sheet {out_p.stat().st_size // 1024} KiB OK"
    return "OK"


def benchmark_ffmpeg(fx: dict[str, Path], td: Path, apple_metal_vt: bool = True) -> dict[str, dict[str, Any]]:
    print("\n=== Benchmarking FFmpeg / ffprobe reference baseline ===")
    ff_work = td / "work_ffmpeg"
    ff_work.mkdir(parents=True, exist_ok=True)
    workloads = build_workloads(fx, ff_work, xum_bin=None, apple_metal_vt=apple_metal_vt)
    results: dict[str, dict[str, Any]] = {}
    for wl in workloads:
        wid = wl["id"]
        cmd = wl.get("ffmpeg_cmd")
        if not cmd:
            results[wid] = {"status": "NA"}
            continue
        prep_dir: Path | None = wl.get("prepare_ff_dir")
        out_ff: Path | None = wl.get("out_ff")
        # For directory outputs like split/hls, recreate parent before each run
        if prep_dir is not None:
            def _run_dir_bench() -> dict[str, Any]:
                try:
                    clean_path(out_ff)
                    prep_dir.mkdir(parents=True, exist_ok=True)
                    run_cmd(cmd, check=True)
                    samples = []
                    last_p = None
                    for _ in range(wl["runs"]):
                        clean_path(out_ff)
                        prep_dir.mkdir(parents=True, exist_ok=True)
                        last_p, dt = run_cmd(cmd, check=True)
                        samples.append(round(dt, 3))
                    return {
                        "status": "OK",
                        "median_ms": round(statistics.median(samples), 3),
                        "min_ms": round(min(samples), 3),
                        "max_ms": round(max(samples), 3),
                        "mean_ms": round(statistics.fmean(samples), 3),
                        "samples_ms": samples,
                        "runs": wl["runs"],
                        "stdout": last_p.stdout if last_p else "",
                        "stderr": last_p.stderr if last_p else "",
                    }
                except Exception as exc:
                    return {"status": "FAIL", "error": str(exc)[:600]}

            res = _run_dir_bench()
        else:
            res = bench_command(cmd, runs=wl["runs"], cleanup=out_ff, warmup=True)

        results[wid] = res
        if res["status"] == "OK":
            extra = ""
            if wl.get("frames"):
                fps = wl["frames"] / (res["median_ms"] / 1000.0)
                res["fps"] = round(fps, 2)
                extra = f" ({fps:6.1f} fps)"
            elif wl.get("size_mib"):
                mib_s = wl["size_mib"] / (res["median_ms"] / 1000.0)
                res["mib_s"] = round(mib_s, 1)
                extra = f" ({mib_s:6.1f} MiB/s)"
            print(f"  [FFmpeg] {wid:22s}: median={res['median_ms']:8.2f} ms, min={res['min_ms']:8.2f} ms{extra}")
        else:
            print(f"  [FFmpeg] {wid:22s}: FAIL ({res.get('error', '')[:120]})")
    return results


def benchmark_xum_binary(
    label: str,
    bin_path: Path,
    commit_hint: str,
    fx: dict[str, Path],
    td: Path,
    ff_results: dict[str, dict[str, Any]],
    host_env: dict[str, Any],
    apple_metal_vt: bool = True,
) -> dict[str, Any]:
    print(f"\n=== Benchmarking xum [{label}] ({bin_path}) ===")
    xum_work = td / f"work_{re.sub(r'[^A-Za-z0-9_.-]', '_', label)}"
    xum_work.mkdir(parents=True, exist_ok=True)
    meta = detect_xum_meta(bin_path, label, commit_hint)
    use_apple = apple_metal_vt and meta.get("apple_metal_vt", False)
    workloads = build_workloads(fx, xum_work, xum_bin=str(bin_path), apple_metal_vt=use_apple)

    # Wire FFmpeg output paths from work_ffmpeg for side-by-side output verification
    ff_work_dir = td / "work_ffmpeg"

    records: list[dict[str, Any]] = []
    for wl in workloads:
        wid = wl["id"]
        if wl.get("out_ff"):
            ff_cand = ff_work_dir / wl["out_ff"].name
            if ff_cand.exists():
                wl["out_ff"] = ff_cand
        if wl.get("watch_cache_dir"):
            clean_path(wl["watch_cache_dir"])

        res = bench_command(
            wl["xum_cmd"],
            runs=wl["runs"],
            cleanup=wl.get("out_xum"),
            warmup=True,
            cwd=bin_path.parent,
        )
        ff_res = ff_results.get(wid)

        integrity = ""
        try:
            integrity = verify_xum_output(wl, res, ff_res)
        except Exception as exc:
            res["status"] = "VERIFY_FAIL"
            integrity = f"VERIFY_FAIL: {str(exc)[:180]}"

        entry: dict[str, Any] = {
            "id": wid,
            "category": wl["category"],
            "title": wl["title"],
            "status": res["status"],
            "runs": wl["runs"],
            "integrity": integrity,
        }
        if res["status"] == "OK":
            entry["median_ms"] = res["median_ms"]
            entry["min_ms"] = res["min_ms"]
            entry["max_ms"] = res["max_ms"]
            entry["mean_ms"] = res["mean_ms"]
            entry["samples_ms"] = res["samples_ms"]
            if wl.get("frames"):
                entry["frames"] = wl["frames"]
                entry["fps"] = round(wl["frames"] / (res["median_ms"] / 1000.0), 2)
            if wl.get("size_mib"):
                entry["size_mib"] = wl["size_mib"]
                entry["mib_s"] = round(wl["size_mib"] / (res["median_ms"] / 1000.0), 1)
        else:
            entry["error"] = res.get("error", integrity)

        if ff_res and ff_res.get("status") == "OK":
            entry["ffmpeg_median_ms"] = ff_res["median_ms"]
            entry["ffmpeg_min_ms"] = ff_res["min_ms"]
            if "fps" in ff_res:
                entry["ffmpeg_fps"] = ff_res["fps"]
            if "mib_s" in ff_res:
                entry["ffmpeg_mib_s"] = ff_res["mib_s"]
            if res["status"] == "OK" and res["median_ms"] > 0:
                entry["speedup_vs_ffmpeg"] = round(ff_res["median_ms"] / res["median_ms"], 3)

        records.append(entry)

        if res["status"] == "OK":
            sp = f"  ({entry['speedup_vs_ffmpeg']:5.2f}x vs FFmpeg)" if "speedup_vs_ffmpeg" in entry else ""
            fps_s = f" [{entry['fps']:6.1f} fps]" if "fps" in entry else ""
            print(f"  [{label:6s}] {wid:22s}: median={entry['median_ms']:8.2f} ms{fps_s}{sp} | {integrity}")
        else:
            print(f"  [{label:6s}] {wid:22s}: {res['status']} | {integrity}")

    # Compute summary stats
    vs_ff = [r["speedup_vs_ffmpeg"] for r in records if r.get("status") == "OK" and r.get("speedup_vs_ffmpeg")]
    geomean_vs_ff = round(math.exp(sum(math.log(v) for v in vs_ff) / len(vs_ff)), 3) if vs_ff else None
    wins_vs_ff = sum(1 for v in vs_ff if v >= 1.0)
    passed = sum(1 for r in records if r.get("status") == "OK")
    failed = sum(1 for r in records if r.get("status") != "OK")

    return {
        "schema_version": 1,
        "environment": host_env,
        "xum": meta,
        "summary": {
            "total_workloads": len(records),
            "passed": passed,
            "failed": failed,
            "compared_vs_ffmpeg": len(vs_ff),
            "wins_vs_ffmpeg": wins_vs_ff,
            "geomean_speedup_vs_ffmpeg": geomean_vs_ff,
        },
        "workloads": records,
    }


def fmt_ms(ms: float | None, fps: float | None = None) -> str:
    if ms is None:
        return "—"
    if ms >= 1000.0:
        s = f"{ms / 1000.0:.2f} s"
    else:
        s = f"{ms:.2f} ms"
    if fps is not None:
        s += f" ({fps:.1f} fps)"
    return s


def fmt_ratio(r: float | None, bold_win: bool = True) -> str:
    if r is None:
        return "—"
    txt = f"{r:.2f}×"
    if bold_win and r >= 1.05:
        return f"**{txt}**"
    return txt


def geomean(vals: list[float]) -> float | None:
    pos = [v for v in vals if v > 0]
    if not pos:
        return None
    return math.exp(sum(math.log(v) for v in pos) / len(pos))


def render_comparison_markdown(snapshots: list[dict[str, Any]]) -> str:
    if not snapshots:
        raise ValueError("No snapshots provided for comparison")

    latest = snapshots[-1]
    prev = snapshots[-2] if len(snapshots) >= 2 else None
    env = latest["environment"]

    # Map workload id -> snapshot results
    by_snap: list[dict[str, dict[str, Any]]] = []
    for snap in snapshots:
        by_snap.append({w["id"]: w for w in snap["workloads"]})

    # Preserve category & workload order from latest snapshot
    ordered_ids = [w["id"] for w in latest["workloads"]]
    categories: list[str] = []
    for w in latest["workloads"]:
        if w["category"] not in categories:
            categories.append(w["category"])

    lines: list[str] = []
    if prev is not None:
        lines.append("# `xum` vs `FFmpeg` 版本化性能测评对比报告")
    else:
        lines.append("# `xum` vs `FFmpeg` 等价性能测评对比报告")
    lines.append("")
    lines.append(
        "> 所有数据均由 [`bench/run_ffmpeg_benchmark.py`](../run_ffmpeg_benchmark.py) 在同一台主机、同一组确定性测试素材上实测生成（含预热与多次运行中位数），"
        "每个输出文件均通过 `ffprobe` 与 `ffmpeg -v error -f null -` 零错误解码验证，并执行像素/帧载荷/响度/指标等价性校验。"
        "性能对比统一采用 **运行效率倍率 = 对方耗时 / 我方耗时**（数值越大表示运行效率越高，即「运行效率是对方的 X 倍」）。"
    )
    lines.append("")

    sec = 1
    # 1. Test Environment & Version Matrix
    lines.append(f"## {sec}. 测评环境与版本矩阵")
    sec += 1
    lines.append("")
    lines.append(f"- **测评时间 (UTC)**：`{env.get('timestamp_utc', 'unknown')}`")
    lines.append(f"- **硬件与系统**：`{env.get('cpu', 'unknown')}` (`{env.get('cpu_cores', '?')}` 核, `{env.get('os', '')}` / `{env.get('arch', '')}`)")
    lines.append(f"- **Xu 编译器**：`{env.get('xu_version', 'unknown')}`")
    lines.append(f"- **FFmpeg 对照版本**：`FFmpeg {env.get('ffmpeg_version', 'unknown')}` (`{env.get('ffmpeg_banner', '')}`)")
    lines.append("")
    lines.append("| 版本 | Git Commit | 后端状态 | 通过用例 | 效率 ≥1.00× 占比 | 相对 FFmpeg 运行效率（几何平均） |")
    lines.append("| --- | --- | --- | ---: | ---: | ---: |")
    for snap in snapshots:
        xm = snap["xum"]
        sm = snap["summary"]
        commit = f"`{xm['commit']}`" if xm.get("commit") else "—"
        be = "Metal/VT + Portable" if xm.get("apple_metal_vt") else "Portable CPU"
        gm = fmt_ratio(sm.get("geomean_speedup_vs_ffmpeg"))
        wr = f"{sm.get('wins_vs_ffmpeg', 0)}/{sm.get('compared_vs_ffmpeg', 0)}"
        lines.append(
            f"| **`xum {xm['label']}`** | {commit} | {be} | {sm.get('passed', 0)}/{sm.get('total_workloads', 0)} | {wr} | {gm} |"
        )
    lines.append("")

    # 2. Version-over-Version Executive Summary (when 2+ versions exist)
    if prev is not None:
        prev_map = by_snap[-2]
        lat_map = by_snap[-1]
        vov_ratios: list[tuple[str, str, float, float, float]] = []
        for wid in ordered_ids:
            pw = prev_map.get(wid)
            lw = lat_map.get(wid)
            if pw and lw and pw.get("status") == "OK" and lw.get("status") == "OK":
                pm = pw["median_ms"]
                lm = lw["median_ms"]
                if lm > 0:
                    vov_ratios.append((wid, lw["title"], pm, lm, pm / lm))
        gm_vov = geomean([x[4] for x in vov_ratios])
        improved = [x for x in vov_ratios if x[4] >= 1.10]
        top_gains = sorted(vov_ratios, key=lambda x: x[4], reverse=True)[:8]

        lines.append(f"## {sec}. 版本演进对比（`{prev['xum']['label']}` → `{latest['xum']['label']}`）")
        sec += 1
        lines.append("")
        lines.append(
            f"- **全套 {len(vov_ratios)} 项负载几何平均**：`{latest['xum']['label']}` 运行效率是 `{prev['xum']['label']}` 的 {fmt_ratio(gm_vov)}（其中 **{len(improved)}** 项达到 ≥1.10×）"
        )
        lines.append(
            f"- **相对 `FFmpeg {env.get('ffmpeg_version', '')}` 几何平均运行效率**："
            f"`{prev['xum']['label']}` 为 FFmpeg 的 {fmt_ratio(prev['summary'].get('geomean_speedup_vs_ffmpeg'))} → "
            f"`{latest['xum']['label']}` 为 FFmpeg 的 {fmt_ratio(latest['summary'].get('geomean_speedup_vs_ffmpeg'))}"
        )
        lines.append("")
        lines.append("### 效率提升最显著的 Top 优化项")
        lines.append("")
        lines.append(f"| 负载 | `{prev['xum']['label']}` | `{latest['xum']['label']}` | 运行效率倍率（新/旧） |")
        lines.append("| --- | ---: | ---: | ---: |")
        for _, title, pm, lm, ratio in top_gains:
            lines.append(f"| {title} | {fmt_ms(pm)} | **{fmt_ms(lm)}** | {fmt_ratio(ratio)} |")
        lines.append("")

    # Category-level summary table
    lines.append(f"## {sec}. 分维度汇总（相对 FFmpeg 运行效率几何平均）")
    sec += 1
    lines.append("")
    if prev is not None:
        lines.append(
            f"| 类别 | 负载数 | `{prev['xum']['label']}` vs FFmpeg | `{latest['xum']['label']}` vs FFmpeg | `{latest['xum']['label']}` vs `{prev['xum']['label']}` |"
        )
        lines.append("| --- | ---: | ---: | ---: | ---: |")
    else:
        lines.append(f"| 类别 | 负载数 | `xum {latest['xum']['label']}` 运行效率倍率（vs FFmpeg） |")
        lines.append("| --- | ---: | ---: |")

    for cat in categories:
        cat_ids = [w["id"] for w in latest["workloads"] if w["category"] == cat]
        lat_ff = [
            by_snap[-1][i]["speedup_vs_ffmpeg"]
            for i in cat_ids
            if by_snap[-1][i].get("speedup_vs_ffmpeg")
        ]
        if prev is not None:
            prev_ff = [
                by_snap[-2][i]["speedup_vs_ffmpeg"]
                for i in cat_ids
                if i in by_snap[-2] and by_snap[-2][i].get("speedup_vs_ffmpeg")
            ]
            vov = [
                by_snap[-2][i]["median_ms"] / by_snap[-1][i]["median_ms"]
                for i in cat_ids
                if i in by_snap[-2]
                and by_snap[-2][i].get("status") == "OK"
                and by_snap[-1][i].get("status") == "OK"
                and by_snap[-1][i]["median_ms"] > 0
            ]
            lines.append(
                f"| {cat} | {len(cat_ids)} | {fmt_ratio(geomean(prev_ff))} | {fmt_ratio(geomean(lat_ff))} | {fmt_ratio(geomean(vov))} |"
            )
        else:
            lines.append(f"| {cat} | {len(cat_ids)} | {fmt_ratio(geomean(lat_ff))} |")
    lines.append("")

    # Detailed per-category benchmark tables
    lines.append(f"## {sec}. 全量分项实测明细（Wall Time 中位数）")
    sec += 1
    lines.append("")
    for cat in categories:
        lines.append(f"### {cat}")
        lines.append("")
        hdr = ["负载", f"FFmpeg {env.get('ffmpeg_version', '')}"]
        align = ["---", "---:"]
        for snap in snapshots:
            hdr.append(f"`xum {snap['xum']['label']}`")
            align.append("---:")
        if prev is not None:
            hdr.append(f"`{latest['xum']['label']}` vs `{prev['xum']['label']}`")
            align.append("---:")
        hdr.append(f"运行效率倍率（vs FFmpeg）")
        align.append("---:")
        hdr.append("校验与精度")
        align.append("---")
        lines.append("| " + " | ".join(hdr) + " |")
        lines.append("| " + " | ".join(align) + " |")

        for w in latest["workloads"]:
            if w["category"] != cat:
                continue
            wid = w["id"]
            ff_ms = w.get("ffmpeg_median_ms")
            ff_fps = w.get("ffmpeg_fps")
            row = [w["title"], fmt_ms(ff_ms, ff_fps) if ff_ms is not None else "N/A"]
            for s_idx, snap_map in enumerate(by_snap):
                sw = snap_map.get(wid)
                if sw and sw.get("status") == "OK":
                    cell = fmt_ms(sw["median_ms"], sw.get("fps"))
                    if s_idx == len(by_snap) - 1:
                        cell = f"**{cell}**"
                    row.append(cell)
                else:
                    row.append(sw.get("status", "—") if sw else "—")
            if prev is not None:
                pw = by_snap[-2].get(wid)
                if pw and pw.get("status") == "OK" and w.get("status") == "OK" and w["median_ms"] > 0:
                    row.append(fmt_ratio(pw["median_ms"] / w["median_ms"]))
                else:
                    row.append("—")
            row.append(fmt_ratio(w.get("speedup_vs_ffmpeg")))
            row.append(w.get("integrity", ""))
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")

    # Reproducibility
    lines.append(f"## {sec}. 复现方法")
    lines.append("")
    lines.append("```sh")
    lines.append(f"python3 bench/run_ffmpeg_benchmark.py --binary {latest['xum']['label']}=./xum --with-ffmpeg --reports-dir bench/reports")
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def parse_binary_arg(raw: str) -> tuple[str, Path, str]:
    # Format: label=path[@commit]
    if "=" not in raw:
        raise argparse.ArgumentTypeError(f"Expected label=path, got: {raw}")
    label, rest = raw.split("=", 1)
    commit = ""
    if "@" in rest:
        path_s, commit = rest.rsplit("@", 1)
    else:
        path_s = rest
    return label.strip(), Path(path_s).resolve(), commit.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--binary",
        action="append",
        default=[],
        help="xum binary to benchmark in `label=path[@commit]` format (repeatable)",
    )
    parser.add_argument("--with-ffmpeg", action="store_true", help="Also benchmark local FFmpeg/ffprobe on the same fixtures")
    parser.add_argument("--portable-only", action="store_true", help="Run cross-platform portable suite only (skip Apple Metal/VT GPU workloads)")
    parser.add_argument("--reports-dir", type=Path, default=ROOT / "bench" / "reports", help="Directory to save JSON & Markdown reports")
    parser.add_argument("--compare", nargs="+", type=Path, help="Generate comparison Markdown from existing JSON snapshot files")
    parser.add_argument("--md-out", type=Path, help="Output Markdown path (default: <reports-dir>/ffmpeg_comparison.md)")
    args = parser.parse_args()

    if args.compare:
        snaps = [json.loads(p.read_text(encoding="utf-8")) for p in args.compare]
        md = render_comparison_markdown(snaps)
        out_md = args.md_out or (args.reports_dir / "ffmpeg_comparison.md")
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(md, encoding="utf-8")
        print(f"Wrote comparison report: {out_md}")
        return 0

    if not args.binary:
        default_bin = ROOT / ("xum.exe" if os.name == "nt" else "xum")
        if not default_bin.is_file():
            raise SystemExit(f"Missing binary {default_bin}; pass --binary label=path or run `make build`")
        ver_out = subprocess.check_output([str(default_bin), "--version"], text=True).strip()
        m = re.search(r"xum\s+([^\s]+)", ver_out)
        lbl = f"v{m.group(1)}" if m else "v0.1.0"
        binaries = [(lbl, default_bin.resolve(), "")]
    else:
        binaries = [parse_binary_arg(b) for b in args.binary]

    for label, bpath, _ in binaries:
        if not bpath.is_file():
            raise SystemExit(f"Binary for {label} not found: {bpath}")

    args.reports_dir.mkdir(parents=True, exist_ok=True)
    host_env = detect_host_env()
    apple_metal_vt = (
        platform.system() == "Darwin"
        and not args.portable_only
        and os.environ.get("XUM_FORCE_PORTABLE") != "1"
    )

    with tempfile.TemporaryDirectory(prefix="xum-ffmpeg-bench-") as tmp_s:
        td = Path(tmp_s)
        fx = generate_fixtures(td, include_hdr4k=apple_metal_vt)
        ff_results = benchmark_ffmpeg(fx, td, apple_metal_vt=apple_metal_vt) if args.with_ffmpeg else {}

        snapshots: list[dict[str, Any]] = []
        for label, bpath, commit_hint in binaries:
            snap = benchmark_xum_binary(
                label, bpath, commit_hint, fx, td, ff_results, host_env, apple_metal_vt=apple_metal_vt
            )
            snapshots.append(snap)
            safe_label = re.sub(r"[^A-Za-z0-9_.-]", "_", label)
            out_json = args.reports_dir / f"ffmpeg_bench_{safe_label}.json"
            out_json.write_text(json.dumps(snap, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"Saved snapshot: {out_json}")

        md = render_comparison_markdown(snapshots)
        out_md = args.md_out or (args.reports_dir / "ffmpeg_comparison.md")
        out_md.write_text(md, encoding="utf-8")
        print(f"\nWrote comparison report: {out_md}")

    for snap in snapshots:
        sm = snap.get("summary", {})
        lbl = snap.get("xum", {}).get("label", "unknown")
        if sm.get("total_workloads", 0) <= 0 or sm.get("passed", 0) <= 0 or sm.get("failed", 0) > 0:
            bad = [f"{r['id']}={r.get('status')}:{r.get('error', '')}" for r in snap.get("workloads", []) if r.get("status") != "OK"]
            print(
                f"ERROR: Benchmark verification failed for [{lbl}]: "
                f"passed={sm.get('passed', 0)}/{sm.get('total_workloads', 0)}, failed={sm.get('failed', 0)} -> {bad}",
                file=sys.stderr,
            )
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
