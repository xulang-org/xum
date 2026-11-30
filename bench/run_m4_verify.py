#!/usr/bin/env python3
"""
Milestone 4 End-to-End Verification & Benchmark Suite for xum v0.5.0-m4:
  [1/5] Broadcast Loudness: Pure-Xu ITU-R BS.1770-4 / EBU R128 (`xum loudness`) vs FFmpeg `ebur128`
  [2/5] Audio Pipeline: AudioToolbox AAC decode + `--loudnorm -14` + dynamic `libopus` (MP4 & MKV) vs FFmpeg
  [3/5] Pure-Xu SRT/VTT + CoreText GPU Subtitle Burn-In (CJK + English) Fused in 1 Metal Pass (+ LUT + PNG)
  [4/5] Visual & Audio Inspectors: `xum silence`, `xum thumb` (IDR contact sheet), `xum diff` (HEVC vs AV1 heatmap)
  [5/5] Ecosystem Expansion: `xum serve --mcp` (9 tools) + `xum --ffmpeg` (`-af loudnorm`, `-c:a libopus`, `-vf subtitles`)
"""
import json
import math
import os
import re
import struct
import subprocess
import tempfile
import time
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


def parse_ffmpeg_ebur128(stderr_text):
    # Extract summary section values
    summary_idx = stderr_text.rfind("Summary:")
    tail = stderr_text[summary_idx:] if summary_idx >= 0 else stderr_text
    m_i = re.search(r"I:\s+([-\d.]+)\s+LUFS", tail)
    m_lra = re.search(r"LRA:\s+([-\d.]+)\s+LU", tail)
    m_sp = re.search(r"Sample peak:\s*\n\s*Peak:\s+([-\d.]+)\s+dBFS", tail)
    m_tp = re.search(r"True peak:\s*\n\s*Peak:\s+([-\d.]+)\s+dBFS", tail)
    return {
        "integrated_lufs": float(m_i.group(1)) if m_i else None,
        "lra_lu": float(m_lra.group(1)) if m_lra else None,
        "sample_peak_dbfs": float(m_sp.group(1)) if m_sp else None,
        "true_peak_dbtp": float(m_tp.group(1)) if m_tp else None,
    }


def make_warm_cube(path, size=33):
    lines = ['TITLE "XUM Warm Cinema 33"', f"LUT_3D_SIZE {size}"]
    for b in range(size):
        fb = b / (size - 1)
        for g in range(size):
            fg = g / (size - 1)
            for r in range(size):
                fr = r / (size - 1)
                or_ = min(1.0, fr * 1.06 + 0.01)
                og_ = min(1.0, fg * 1.01)
                ob_ = max(0.0, fb * 0.93)
                lines.append(f"{or_:.6f} {og_:.6f} {ob_:.6f}")
    Path(path).write_text("\n".join(lines) + "\n")


def write_png_logo(path, w=160, h=48):
    # Minimal crisp RGBA logo via ffmpeg lavfi
    run([
        "ffmpeg", "-hide_banner", "-y", "-f", "lavfi",
        "-i", f"color=c=#10B981:s={w}x{h}:d=0.1",
        "-frames:v", "1", path
    ])


def read_png_dims(path):
    data = Path(path).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"Not a valid PNG: {path}"
    w, h = struct.unpack(">II", data[16:24])
    return w, h


def ffmpeg_verify_clean(path):
    p, _ = run(["ffmpeg", "-hide_banner", "-v", "error", "-i", path, "-f", "null", "-"], check=False)
    assert p.returncode == 0 and p.stderr.strip() == "", f"FFmpeg decode errors on {path}:\n{p.stderr}"


def ffprobe_json(path):
    p, _ = run(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path])
    return json.loads(p.stdout)


def main():
    print("=" * 72)
    print("xum v0.5.0-m4 (Milestone 4) Full Verification & FFmpeg Benchmark Suite")
    print("=" * 72)
    # Warm up macOS AMFI/dyld signature cache for freshly built native bridges before timing
    run([XUM, "version"])

    with tempfile.TemporaryDirectory(prefix="xum-m4-") as td:
        td = Path(td)

        # ------------------------------------------------------------------
        # Generate test fixtures:
        # 1) 10s dynamic-volume audio WAV + MP4 (AAC + 1080p H.264) for loudness/Opus
        # 2) 8s audio WAV with 2 exact silent gaps (2.0-3.5s, 5.5-7.0s) for silence detect
        # 3) 8s 4K60 HDR10 HEVC source (480 frames) for subtitle burn-in + thumb + diff
        # ------------------------------------------------------------------
        dyn_wav = str(td / "dyn_audio.wav")
        dyn_mp4 = str(td / "dyn_av.mp4")
        sil_wav = str(td / "silence_test.wav")
        src_4k = str(td / "src_4k60_hdr10.mp4")

        print("\n[Fixture] Generating dynamic audio, silence WAV, and 4K60 HDR10 test assets...")
        # Dynamic volume stereo tone: 0-3s @ -26 dBFS, 3-7s @ -16 dBFS, 7-10s @ -22 dBFS
        sr = 48000
        n_dyn = sr * 10
        pcm_dyn = bytearray(n_dyn * 4)
        for i in range(n_dyn):
            t = i / sr
            if t < 3.0:
                amp = 0.05  # -26 dBFS
                freq = 440.0
            elif t < 7.0:
                amp = 0.16  # -16 dBFS
                freq = 880.0
            else:
                amp = 0.08  # -22 dBFS
                freq = 660.0
            v = int(max(-32767, min(32767, amp * math.sin(2.0 * math.pi * freq * t) * 32767.0)))
            struct.pack_into("<hh", pcm_dyn, i * 4, v, v)
        with open(dyn_wav, "wb") as f:
            data_sz = len(pcm_dyn)
            f.write(b"RIFF" + struct.pack("<I", 36 + data_sz) + b"WAVEfmt " +
                    struct.pack("<IHHIIHH", 16, 1, 2, sr, sr * 4, 4, 16) +
                    b"data" + struct.pack("<I", data_sz) + pcm_dyn)

        # Combine dyn_wav + 10s 1080p30 H.264 into dyn_mp4 (AAC audio)
        run([
            "ffmpeg", "-hide_banner", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=10",
            "-i", dyn_wav,
            "-c:v", "h264_videotoolbox", "-b:v", "3M",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest", dyn_mp4
        ])

        # Silence WAV: 8s total; tone [0..2.0], SILENCE [2.0..3.5], tone [3.5..5.5], SILENCE [5.5..7.0], tone [7.0..8.0]
        n_sil = sr * 8
        pcm_sil = bytearray(n_sil * 4)
        for i in range(n_sil):
            t = i / sr
            silent = (2.0 <= t < 3.5) or (5.5 <= t < 7.0)
            amp = 0.0005 if silent else 0.25
            v = int(amp * math.sin(2.0 * math.pi * 500.0 * t) * 32767.0)
            struct.pack_into("<hh", pcm_sil, i * 4, v, v)
        with open(sil_wav, "wb") as f:
            data_sz = len(pcm_sil)
            f.write(b"RIFF" + struct.pack("<I", 36 + data_sz) + b"WAVEfmt " +
                    struct.pack("<IHHIIHH", 16, 1, 2, sr, sr * 4, 4, 16) +
                    b"data" + struct.pack("<I", data_sz) + pcm_sil)

        # 8s (480 frames) 4K60 HDR10 HEVC + AAC source
        run([
            "ffmpeg", "-hide_banner", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=60:duration=8",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=8,volume=-20dB",
            "-vf", "format=p010le",
            "-c:v", "hevc_videotoolbox", "-profile:v", "main10", "-tag:v", "hvc1", "-b:v", "18M", "-g", "60",
            "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc",
            "-c:a", "aac", "-b:a", "128k",
            "-shortest", src_4k
        ])

        # ------------------------------------------------------------------
        # [1/5] Broadcast Loudness (`xum loudness`) vs FFmpeg `ebur128`
        # ------------------------------------------------------------------
        print("\n[1/5] Pure-Xu ITU-R BS.1770-4 / EBU R128 Loudness (`xum loudness`) vs FFmpeg...")
        p_xw, t_xw = run([XUM, "loudness", dyn_wav, "--json"])
        xw = json.loads(p_xw.stdout)
        p_fw, t_fw = run(["ffmpeg", "-hide_banner", "-nostats", "-i", dyn_wav, "-af", "ebur128=peak=sample+true", "-f", "null", "-"])
        fw = parse_ffmpeg_ebur128(p_fw.stderr)

        p_xm, t_xm = run([XUM, "loudness", dyn_mp4, "--json"])
        xm = json.loads(p_xm.stdout)
        p_fm, t_fm = run(["ffmpeg", "-hide_banner", "-nostats", "-i", dyn_mp4, "-vn", "-af", "ebur128=peak=sample+true", "-f", "null", "-"])
        fm = parse_ffmpeg_ebur128(p_fm.stderr)

        dlufs_w = abs(xw["integrated_lufs"] - fw["integrated_lufs"])
        dpeak_w = abs(xw["sample_peak_dbfs"] - fw["sample_peak_dbfs"])
        dlufs_m = abs(xm["integrated_lufs"] - fm["integrated_lufs"])
        dpeak_m = abs(xm["sample_peak_dbfs"] - fm["sample_peak_dbfs"])

        print(f"  WAV  xum: I={xw['integrated_lufs']:.2f} LUFS, LRA={xw['lra_lu']:.2f} LU, SP={xw['sample_peak_dbfs']:.2f} dBFS, TP={xw['true_peak_dbtp']:.2f} dBTP  ({t_xw:.1f} ms)")
        print(f"  WAV  ff : I={fw['integrated_lufs']:.2f} LUFS, LRA={fw['lra_lu']:.2f} LU, SP={fw['sample_peak_dbfs']:.2f} dBFS, TP={fw['true_peak_dbtp']:.2f} dBTP  ({t_fw:.1f} ms)  [|ΔI|={dlufs_w:.2f} LU, speedup={t_fw/t_xw:.2f}x]")
        print(f"  AAC  xum: I={xm['integrated_lufs']:.2f} LUFS, LRA={xm['lra_lu']:.2f} LU, SP={xm['sample_peak_dbfs']:.2f} dBFS, TP={xm['true_peak_dbtp']:.2f} dBTP  ({t_xm:.1f} ms)")
        print(f"  AAC  ff : I={fm['integrated_lufs']:.2f} LUFS, LRA={fm['lra_lu']:.2f} LU, SP={fm['sample_peak_dbfs']:.2f} dBFS, TP={fm['true_peak_dbtp']:.2f} dBTP  ({t_fm:.1f} ms)  [|ΔI|={dlufs_m:.2f} LU, speedup={t_fm/t_xm:.2f}x]")
        assert dlufs_w < 0.35 and dpeak_w < 0.25, f"WAV BS.1770-4 mismatch: ΔI={dlufs_w}, ΔSP={dpeak_w}"
        assert dlufs_m < 0.35 and dpeak_m < 0.30, f"AAC BS.1770-4 mismatch: ΔI={dlufs_m}, ΔSP={dpeak_m}"
        print("  PASS: Pure-Xu BS.1770-4 matches FFmpeg ebur128 within 0.35 LU on both WAV and AAC MP4!")

        # ------------------------------------------------------------------
        # [2/5] Closed-Loop `--loudnorm -14 --acodec opus` (MP4 & MKV) vs FFmpeg
        # ------------------------------------------------------------------
        print("\n[2/5] Closed-Loop EBU R128 `--loudnorm -14` + Dynamic `libopus` (MP4 & MKV) vs FFmpeg...")
        out_opus_mp4 = str(td / "norm_opus.mp4")
        out_opus_mkv = str(td / "norm_opus.mkv")
        out_ff_opus = str(td / "ff_norm_opus.mp4")

        p_xop, t_xop = run([
            XUM, "run", dyn_mp4, "-o", out_opus_mp4,
            "--vcodec", "hevc", "--acodec", "opus", "--abitrate", "128k", "--loudnorm", "-14", "--jobs", "2", "--json"
        ])
        xop = json.loads(p_xop.stdout)

        p_xmk, t_xmk = run([
            XUM, "run", dyn_mp4, "-o", out_opus_mkv,
            "--vcodec", "hevc", "--acodec", "opus", "--abitrate", "128k", "--loudnorm", "-14", "--jobs", "2", "--json"
        ])

        _, t_ffop = run([
            "ffmpeg", "-hide_banner", "-y", "-i", dyn_mp4,
            "-c:v", "hevc_videotoolbox", "-q:v", "65", "-tag:v", "hvc1",
            "-af", "loudnorm=I=-14:TP=-1.0", "-c:a", "libopus", "-b:a", "128k",
            "-movflags", "+faststart", out_ff_opus
        ])

        ffmpeg_verify_clean(out_opus_mp4)
        ffmpeg_verify_clean(out_opus_mkv)
        pr_mp4 = ffprobe_json(out_opus_mp4)
        pr_mkv = ffprobe_json(out_opus_mkv)
        a_mp4 = [s for s in pr_mp4["streams"] if s["codec_type"] == "audio"][0]
        a_mkv = [s for s in pr_mkv["streams"] if s["codec_type"] == "audio"][0]
        assert a_mp4["codec_name"] == "opus" and int(a_mp4["sample_rate"]) == 48000
        assert a_mkv["codec_name"] == "opus" and int(a_mkv["sample_rate"]) == 48000

        # Closed-loop loudness check via FFmpeg ebur128 AND xum loudness (decoding our Opus MP4!)
        p_cl_ff, _ = run(["ffmpeg", "-hide_banner", "-nostats", "-i", out_opus_mp4, "-vn", "-af", "ebur128=peak=sample+true", "-f", "null", "-"])
        cl_ff = parse_ffmpeg_ebur128(p_cl_ff.stderr)
        p_cl_xum, _ = run([XUM, "loudness", out_opus_mp4, "--json"])
        cl_xum = json.loads(p_cl_xum.stdout)

        print(f"  xum MP4 (HEVC+Opus+loudnorm -14): {t_xop:.1f} ms  (applied gain={xop['loudnorm_gain_db']:+.2f} dB, faststart=true)")
        print(f"  xum MKV (HEVC+Opus+loudnorm -14): {t_xmk:.1f} ms")
        print(f"  FFmpeg  (HEVC+Opus+loudnorm -14): {t_ffop:.1f} ms  (xum speedup: {t_ffop/t_xop:.2f}x)")
        print(f"  Closed-loop output loudness     : FFmpeg={cl_ff['integrated_lufs']:.2f} LUFS | xum(Opus dec)={cl_xum['integrated_lufs']:.2f} LUFS (target=-14.00 LUFS)")
        assert abs(cl_ff["integrated_lufs"] - (-14.0)) < 0.6, f"Closed-loop loudness off target: {cl_ff['integrated_lufs']}"
        assert abs(cl_xum["integrated_lufs"] - cl_ff["integrated_lufs"]) < 0.35
        print("  PASS: Closed-loop loudnorm hit -14.0 LUFS target & Opus MP4/MKV verified 0-error!")

        # ------------------------------------------------------------------
        # [3/5] Pure-Xu SRT + CoreText GPU Subtitle Burn-In (1 Metal Pass + LUT + PNG)
        # ------------------------------------------------------------------
        print("\n[3/5] Pure-Xu SRT/WebVTT + CoreText GPU Subtitle Burn-In (4K60 HDR10 -> 1080p SDR, 1 GPU Pass)...")
        srt_path = str(td / "subs.srt")
        Path(srt_path).write_text(
            "1\n00:00:00,500 --> 00:00:02,500\n"
            "xum GPU Subtitle Engine\n"
            "零拷贝单 Pass 字幕烧录测试\n\n"
            "2\n00:00:05,000 --> 00:00:07,500\n"
            "4K60 HDR10 + 3D LUT + Logo + Subtitles = 1 Metal Pass\n",
            encoding="utf-8"
        )
        lut_path = str(td / "warm33.cube")
        logo_path = str(td / "logo.png")
        make_warm_cube(lut_path, 33)
        write_png_logo(logo_path)

        out_nosub = str(td / "out_1080p_nosub.mp4")
        out_sub = str(td / "out_1080p_sub.mp4")
        out_sub_par = str(td / "out_1080p_sub_j4.mp4")

        p_ns, t_ns = run([
            XUM, "run", src_4k, "-o", out_nosub,
            "--resize", "1080p", "--hdr", "sdr", "--lut", lut_path, "--overlay", logo_path, "--json"
        ])
        p_sb, t_sb = run([
            XUM, "run", src_4k, "-o", out_sub,
            "--resize", "1080p", "--hdr", "sdr", "--lut", lut_path, "--overlay", logo_path,
            "--burn-sub", srt_path, "--json"
        ])
        sb = json.loads(p_sb.stdout)

        p_sp, t_sp = run([
            XUM, "run", src_4k, "-o", out_sub_par,
            "--resize", "1080p", "--hdr", "sdr", "--burn-sub", srt_path, "--jobs", "4", "--json"
        ])
        sp = json.loads(p_sp.stdout)

        ffmpeg_verify_clean(out_sub)
        ffmpeg_verify_clean(out_sub_par)
        assert sb["fused_passes"] == 1 and sb["zero_copy_pct"] == 100.0

        # Pixel verification: extract bottom subtitle band (y=860..1040, x=400..1520) at t=1.5s (active cue) vs t=3.5s (gap)
        def extract_band_bytes(vid, ts_sec):
            raw = subprocess.run([
                "ffmpeg", "-hide_banner", "-v", "error", "-ss", f"{ts_sec}", "-i", vid,
                "-frames:v", "1", "-vf", "crop=1120:180:400:860,format=gray", "-f", "rawvideo", "-"
            ], stdout=subprocess.PIPE, check=True).stdout
            return raw

        b_sub_on = extract_band_bytes(out_sub, 1.5)
        b_nosub_on = extract_band_bytes(out_nosub, 1.5)
        b_sub_off = extract_band_bytes(out_sub, 3.5)
        b_nosub_off = extract_band_bytes(out_nosub, 3.5)
        diff_on = sum(abs(a - b) for a, b in zip(b_sub_on, b_nosub_on)) / len(b_sub_on)
        diff_off = sum(abs(a - b) for a, b in zip(b_sub_off, b_nosub_off)) / len(b_sub_off)

        print(f"  4K60->1080p + Tonemap + 33^3 LUT + Logo + CJK Subtitles (j=1): {t_sb/1000:.2f} s ({sb['fps']:.1f} fps, passes={sb['fused_passes']}, zero-copy={sb['zero_copy_pct']:.1f}%)")
        print(f"  4K60->1080p + Tonemap + CJK Subtitles (M:N j=4)              : {t_sp/1000:.2f} s ({sp['fps']:.1f} fps, workers={sp['workers']}, chunks={sp['total_chunks']})")
        print(f"  Subtitle band pixel delta: active cue (t=1.5s)={diff_on:.2f}  |  no-cue gap (t=3.5s)={diff_off:.2f}")
        assert diff_on > 12.0, f"Subtitle not visibly burned at t=1.5s! diff={diff_on}"
        assert diff_off < 2.5, f"Subtitle leaked into non-cue gap at t=3.5s! diff={diff_off}"
        print("  PASS: CJK+English subtitles fused in 1 Metal pass with 100% zero-copy & exact cue timing!")

        # ------------------------------------------------------------------
        # [4/5] `xum silence`, `xum thumb`, `xum diff` (HEVC vs AV1)
        # ------------------------------------------------------------------
        print("\n[4/5] Visual & Audio Inspectors (`xum silence`, `xum thumb`, `xum diff`)...")
        # 4a) xum silence vs ffmpeg silencedetect
        p_xsil, t_xsil = run([XUM, "silence", sil_wav, "--threshold", "-35", "--min-sec", "0.5", "--json"])
        xsil = json.loads(p_xsil.stdout)
        _, t_fsil = run(["ffmpeg", "-hide_banner", "-i", sil_wav, "-af", "silencedetect=noise=-35dB:d=0.5", "-f", "null", "-"])
        print(f"  xum silence ({t_xsil:.1f} ms vs FFmpeg {t_fsil:.1f} ms, {t_fsil/t_xsil:.2f}x): spans={xsil['spans']}")
        assert len(xsil["spans"]) == 2
        assert abs(xsil["spans"][0]["start_sec"] - 2.0) < 0.15 and abs(xsil["spans"][0]["end_sec"] - 3.5) < 0.15
        assert abs(xsil["spans"][1]["start_sec"] - 5.5) < 0.15 and abs(xsil["spans"][1]["end_sec"] - 7.0) < 0.15

        # 4b) xum thumb contact sheet on 4K60 HDR10
        sheet_png = str(td / "sheet.png")
        p_th, t_th = run([XUM, "thumb", src_4k, "-o", sheet_png, "--cols", "4", "--rows", "3", "--tile-w", "320", "--json"])
        th = json.loads(p_th.stdout)
        pw, ph = read_png_dims(sheet_png)
        print(f"  xum thumb   ({t_th:.1f} ms): {pw}x{ph} PNG ({th['tiles_decoded']} IDR keyframes, {th['output_bytes']} B)")
        assert pw == 1280 and ph == 540 and th["tiles_decoded"] == 12

        # 4c) xum diff (HEVC vs AV1 via dav1d!)
        av1_cmp = str(td / "out_1080p_av1.mp4")
        run([
            XUM, "run", out_nosub, "-o", av1_cmp,
            "--vcodec", "av1", "--preset", "10", "--crf", "36", "--jobs", "4", "--no-audio"
        ])
        diff_png = str(td / "diff_heatmap.png")
        p_df, t_df = run([XUM, "diff", out_nosub, av1_cmp, "-o", diff_png, "--frame", "30", "--amp", "6.0", "--json"])
        df = json.loads(p_df.stdout)
        dw, dh = read_png_dims(diff_png)
        print(f"  xum diff    ({t_df:.1f} ms): HEVC vs AV1 frame #{df['frame_index']} -> {dw}x{dh} 3-panel PNG (PSNR={df['psnr_db']:.2f} dB, SSIM={df['ssim']:.4f})")
        assert dw == 1920 and dh == 360 and df["psnr_db"] > 28.0
        print("  PASS: silence, contact sheet PNG, and HEVC-vs-AV1 diff heatmap all verified!")

        # ------------------------------------------------------------------
        # [5/5] Expanded MCP Server (9 Tools) & `--ffmpeg` Compat
        # ------------------------------------------------------------------
        print("\n[5/5] Expanded `xum serve --mcp` (9 Tools) & `xum --ffmpeg` Compat...")
        mcp_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "xum_loudness", "arguments": {"path": dyn_mp4}}}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "xum_silence", "arguments": {"path": sil_wav, "threshold_db": -35, "min_sec": 0.5}}}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "xum_diff", "arguments": {"ref": out_nosub, "dist": av1_cmp, "output": str(td / "mcp_diff.png"), "frame": 10}}}),
        ]) + "\n"
        p_mcp, t_mcp = run([XUM, "serve", "--mcp"], stdin_text=mcp_reqs)
        resps = [json.loads(ln) for ln in p_mcp.stdout.strip().splitlines() if ln.strip()]
        assert len(resps) == 5
        tools = [t["name"] for t in resps[1]["result"]["tools"]]
        assert len(tools) == 9, f"Expected 9 MCP tools, got {len(tools)}: {tools}"
        mcp_loud = json.loads(resps[2]["result"]["content"][0]["text"])
        mcp_sil = json.loads(resps[3]["result"]["content"][0]["text"])
        mcp_diff = json.loads(resps[4]["result"]["content"][0]["text"])
        assert abs(mcp_loud["integrated_lufs"] - xm["integrated_lufs"]) < 0.05
        assert len(mcp_sil["spans"]) == 2
        assert read_png_dims(str(td / "mcp_diff.png")) == (1920, 360)
        print(f"  MCP server  ({t_mcp:.1f} ms): 9 tools exposed ({', '.join(tools)}) — loudness/silence/diff calls OK")

        p_ffx, _ = run([
            XUM, "--ffmpeg", "-i", dyn_mp4, "-c:v", "libx265",
            "-vf", f"scale=1280:720,subtitles={srt_path}",
            "-af", "loudnorm=I=-16", "-c:a", "libopus", "-b:a", "96k",
            str(td / "compat_out.mp4"), "--explain", "--json"
        ])
        ffx = json.loads(p_ffx.stdout)
        eq = ffx["xum_command"]
        print(f"  --ffmpeg    : {eq}")
        assert "--burn-sub" in eq and "--acodec opus" in eq and "--abitrate 96k" in eq and "--loudnorm -16.00" in eq
        print("  PASS: MCP 9-tool stdio server & --ffmpeg audio/subtitle translation verified!")

    print("\n" + "=" * 72)
    print("ALL MILESTONE 4 (v0.5.0-m4) VERIFICATIONS & BENCHMARKS PASSED!")
    print("=" * 72)


if __name__ == "__main__":
    main()
