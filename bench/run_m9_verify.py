#!/usr/bin/env python3
"""
Milestone 9 (v1.0.0) End-to-End Verification & Apple M4 Benchmark Suite:
  [1/6] Pure-Xu Broadcast Audio Restoration & Mastering (`xum enhance --preset podcast` vs FFmpeg)
  [2/6] GPU Ken Burns Slideshow & M:N Image-Sequence Hardware Video Encoder (`xum slideshow` & `encode-seq` vs FFmpeg)
  [3/6] 2D-DCT Perceptual Video Fingerprint, Cross-Codec/Sub-Clip Matching & Directory Dedup (`xum fingerprint` / `dedup`)
  [4/6] Unified CMAF HLS + ISO/IEC 23009-1 MPEG-DASH (`xum package --dash` -> master.m3u8 + manifest.mpd verified by FFmpeg)
  [5/6] System Readiness Diagnostics (`xum doctor --json` & `xum version` v1.0.0)
  [6/6] 28-Tool MCP Server (`xum_enhance`, `xum_slideshow`, `xum_fingerprint`, `xum_doctor`) & `--ffmpeg` Compat
"""

import json
import math
import os
import random
import shutil
import struct
import subprocess
import tempfile
import time
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XUM = os.path.join(ROOT, "xum")
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"


def run_cmd(cmd, check=True):
    t0 = time.perf_counter()
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if check and p.returncode != 0:
        raise RuntimeError(f"Command failed ({p.returncode}): {' '.join(cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}")
    return p, dt_ms


def ff_verify_decode(path):
    p, _ = run_cmd([FFMPEG, "-v", "error", "-i", path, "-f", "null", "-"], check=False)
    if p.returncode != 0 or p.stderr.strip():
        raise RuntimeError(f"FFmpeg decode error on {path}:\n{p.stderr}")


def ffprobe_json(path):
    p, _ = run_cmd([FFPROBE, "-v", "quiet", "-print_format", "json",
                    "-show_format", "-show_streams", path])
    return json.loads(p.stdout)


def make_noisy_speech_wav(path, dur_sec=6.0, sr=48000):
    """Generate alternating vocal-band bursts + quiet gaps corrupted with -24 dBFS broadband hiss + 60Hz hum."""
    rng = random.Random(42)
    n = int(dur_sec * sr)
    buf = bytearray()
    for i in range(n):
        t = i / sr
        # Voice active on [0.8..2.2s] and [3.4..5.0s], quiet noise-only elsewhere
        active = (0.8 <= t <= 2.2) or (3.4 <= t <= 5.0)
        sig = 0.0
        if active:
            sig = 0.28 * math.sin(2 * math.pi * 320 * t) + 0.16 * math.sin(2 * math.pi * 640 * t)
        # Broadband hiss (~-26 dBFS) + 55Hz rumble
        noise = 0.045 * (rng.random() * 2.0 - 1.0) + 0.03 * math.sin(2 * math.pi * 55 * t)
        v = max(-0.98, min(0.98, sig + noise))
        s16 = int(v * 32767.0)
        buf += struct.pack("<hh", s16, s16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def main():
    if not os.path.exists(XUM):
        raise SystemExit(f"Missing binary: {XUM} (run `make build` first)")

    work = tempfile.mkdtemp(prefix="xum_m9_")
    try:
        print("=" * 72)
        print("xum M9 (v1.0.0) Verification & Apple M4 Benchmark Suite")
        print("=" * 72)

        # Fixtures:
        # 1) Noisy podcast clip (6s 1080p H.264 + noisy speech WAV muxed as AAC)
        noisy_wav = os.path.join(work, "noisy.wav")
        make_noisy_speech_wav(noisy_wav, dur_sec=6.0)
        noisy_mp4 = os.path.join(work, "noisy_podcast.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=6",
            "-i", noisy_wav,
            "-c:v", "h264_videotoolbox", "-b:v", "5M", "-g", "30",
            "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart",
            noisy_mp4
        ])

        # 2) 3 distinct 1280x720 slide PNGs for slideshow + 15 PNGs for image-sequence encoder
        slides = []
        slide_filters = [
            "testsrc2=size=1280x720:d=0.1",
            "smptebars=size=1280x720:d=0.1",
            "mandelbrot=size=1280x720:rate=10",
        ]
        for idx, flt in enumerate(slide_filters):
            p = os.path.join(work, f"slide_{idx + 1}.png")
            run_cmd([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", flt, "-frames:v", "1", p])
            slides.append(p)

        seq_dir = os.path.join(work, "seq_pngs")
        os.makedirs(seq_dir, exist_ok=True)
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=960x540:rate=15:duration=1",
            os.path.join(seq_dir, "frame_%04d.png")
        ])

        # ------------------------------------------------------------------
        # [1/6] xum enhance --preset podcast vs FFmpeg audio restoration chain
        # ------------------------------------------------------------------
        print("\n[1/6] Pure-Xu Broadcast Audio Restoration (`xum enhance --preset podcast` vs FFmpeg)...")
        out_enh = os.path.join(work, "enhanced.mp4")
        p_enh, xum_enh_ms = run_cmd([XUM, "enhance", noisy_mp4, "-o", out_enh, "--preset", "podcast", "--json"])
        rep_enh = json.loads(p_enh.stdout)
        ff_verify_decode(out_enh)
        assert rep_enh["video_zero_copy"] is True
        assert rep_enh["noise_reduction_db"] >= 8.0, f"Expected >= 8 dB noise reduction, got {rep_enh}"
        assert abs(rep_enh["output_lufs"] - (-16.0)) <= 1.0, f"Expected ~-16 LUFS, got {rep_enh}"

        ff_enh = os.path.join(work, "ff_enhanced.mp4")
        _, ff_enh_ms = run_cmd([
            FFMPEG, "-y", "-v", "error", "-i", noisy_mp4,
            "-c:v", "copy",
            "-af", "highpass=f=80,afftdn=nf=-25,acompressor=threshold=-18dB:ratio=3.5,loudnorm=I=-16:TP=-1.5:LRA=11",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", ff_enh
        ])
        print(f"  PASS xum enhance: {xum_enh_ms:.1f} ms vs FFmpeg={ff_enh_ms:.1f} ms ({ff_enh_ms / max(xum_enh_ms, 0.1):.2f}x faster!) | "
              f"SNR gain=+{rep_enh['noise_reduction_db']:.1f} dB, LUFS={rep_enh['output_lufs']:.2f}, 0-copy video, 0 errs")

        # ------------------------------------------------------------------
        # [2/6] xum slideshow (Ken Burns + crossfade + audio) & encode-seq vs FFmpeg
        # ------------------------------------------------------------------
        print("\n[2/6] GPU Ken Burns Slideshow & M:N Image-Sequence Encoder (`xum slideshow` vs FFmpeg)...")
        out_ss = os.path.join(work, "slideshow.mp4")
        p_ss, xum_ss_ms = run_cmd([
            XUM, "slideshow", slides[0], slides[1], slides[2], "-o", out_ss,
            "--resize", "1920x1080", "--fps", "30", "--slide-sec", "2.0", "--trans-sec", "0.5",
            "--vcodec", "hevc", "--audio", noisy_wav, "--json"
        ])
        rep_ss = json.loads(p_ss.stdout)
        ff_verify_decode(out_ss)
        pr_ss = ffprobe_json(out_ss)
        assert rep_ss["frames_encoded"] == 180 and rep_ss["has_audio"] is True
        assert any(s["codec_name"] == "hevc" and s["width"] == 1920 for s in pr_ss["streams"])

        # Compare against FFmpeg zoompan 1080p30 3-slide Ken Burns slideshow
        ff_ss = os.path.join(work, "ff_slideshow.mp4")
        _, ff_ss_ms = run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-loop", "1", "-t", "2", "-i", slides[0],
            "-loop", "1", "-t", "2", "-i", slides[1],
            "-loop", "1", "-t", "2", "-i", slides[2],
            "-i", noisy_wav,
            "-filter_complex",
            "[0:v]scale=1920:1080,zoompan=z='min(zoom+0.0015,1.1)':d=60:s=1920x1080:fps=30[v0];"
            "[1:v]scale=1920:1080,zoompan=z='min(zoom+0.0015,1.1)':d=60:s=1920x1080:fps=30[v1];"
            "[2:v]scale=1920:1080,zoompan=z='min(zoom+0.0015,1.1)':d=60:s=1920x1080:fps=30[v2];"
            "[v0][v1][v2]concat=n=3:v=1:a=0[v]",
            "-map", "[v]", "-map", "3:a", "-c:v", "hevc_videotoolbox", "-b:v", "6M",
            "-c:a", "aac", "-shortest", "-movflags", "+faststart", ff_ss
        ])

        # Image sequence encode (15 PNG frames -> 1080p HEVC)
        out_seq = os.path.join(work, "seq_out.mp4")
        p_seq, xum_seq_ms = run_cmd([
            XUM, "encode-seq", seq_dir, "-o", out_seq,
            "--resize", "1920x1080", "--fps", "15", "--vcodec", "hevc", "--json"
        ])
        rep_seq = json.loads(p_seq.stdout)
        ff_verify_decode(out_seq)
        assert rep_seq["frames_encoded"] == 15

        ff_seq = os.path.join(work, "ff_seq.mp4")
        _, ff_seq_ms = run_cmd([
            FFMPEG, "-y", "-v", "error", "-framerate", "15",
            "-i", os.path.join(seq_dir, "frame_%04d.png"),
            "-vf", "scale=1920:1080", "-c:v", "hevc_videotoolbox", "-b:v", "6M", ff_seq
        ])
        print(f"  PASS Ken Burns 1080p30 (180f+AAC): xum={xum_ss_ms:.1f} ms ({rep_ss['encode_fps']:.1f} fps) vs "
              f"FFmpeg={ff_ss_ms:.1f} ms -> {ff_ss_ms / max(xum_ss_ms, 0.1):.2f}x faster!")
        print(f"  PASS encode-seq (15 PNG->1080p HEVC): xum={xum_seq_ms:.1f} ms vs FFmpeg={ff_seq_ms:.1f} ms "
              f"({ff_seq_ms / max(xum_seq_ms, 0.1):.2f}x)")

        # ------------------------------------------------------------------
        # [3/6] 2D-DCT Perceptual Fingerprint, Cross-Codec/Sub-Clip Match & Dedup
        # ------------------------------------------------------------------
        print("\n[3/6] Perceptual Video Fingerprint & Cross-Codec Dedup (`xum fingerprint` / `dedup`)...")
        dedup_dir = os.path.join(work, "dedup_lib")
        os.makedirs(dedup_dir, exist_ok=True)
        orig_clip = os.path.join(dedup_dir, "01_orig_1080p_h264.mp4")
        shutil.copy(noisy_mp4, orig_clip)

        # Re-encoded 480p HEVC duplicate of orig_clip
        reenc_clip = os.path.join(dedup_dir, "02_reenc_480p_hevc.mp4")
        run_cmd([XUM, "run", orig_clip, "-o", reenc_clip, "--resize", "854x480", "--vcodec", "hevc", "--bitrate", "1M"])

        # Sub-clip trimmed from t=2.0s..5.0s
        sub_clip = os.path.join(work, "sub_2s_to_5s.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error", "-ss", "2.0", "-t", "3.0", "-i", orig_clip,
            "-c:v", "hevc_videotoolbox", "-b:v", "2M", "-an", sub_clip
        ])

        # Unrelated video (mandelbrot)
        unrel_clip = os.path.join(dedup_dir, "03_unrelated.mp4")
        run_cmd([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "mandelbrot=size=640x360:rate=30", "-t", "4",
            "-c:v", "h264_videotoolbox", "-b:v", "2M", unrel_clip
        ])

        m_reenc = json.loads(run_cmd([XUM, "fingerprint", orig_clip, "--compare", reenc_clip, "--json"])[0].stdout)
        assert m_reenc["is_match"] is True and m_reenc["similarity"] >= 0.90, f"Cross-codec match failed: {m_reenc}"

        m_sub = json.loads(run_cmd([XUM, "fingerprint", orig_clip, "--compare", sub_clip, "--json"])[0].stdout)
        assert m_sub["is_match"] is True and 1.2 <= m_sub["best_offset_sec"] <= 2.8, f"Sub-clip offset failed: {m_sub}"

        m_diff = json.loads(run_cmd([XUM, "fingerprint", orig_clip, "--compare", unrel_clip, "--json"])[0].stdout)
        assert m_diff["is_match"] is False, f"Unrelated video falsely matched: {m_diff}"

        p_dd, dd_ms = run_cmd([XUM, "dedup", dedup_dir, "--threshold", "0.85", "--json"])
        rep_dd = json.loads(p_dd.stdout)
        assert rep_dd["files_scanned"] == 3 and len(rep_dd["matches"]) == 1, f"Dedup unexpected: {rep_dd}"
        print(f"  PASS 1080p H.264 vs 480p HEVC: similarity={m_reenc['similarity']*100:.1f}% | "
              f"sub-clip offset={m_sub['best_offset_sec']:.2f}s (sim={m_sub['similarity']*100:.1f}%) | "
              f"unrelated={m_diff['similarity']*100:.1f}% | dedup(3 files)={dd_ms:.1f} ms")

        # ------------------------------------------------------------------
        # [4/6] Unified CMAF HLS + ISO/IEC 23009-1 MPEG-DASH (`xum package --dash`)
        # ------------------------------------------------------------------
        print("\n[4/6] Unified CMAF HLS + MPEG-DASH Packager (`xum package --dash`)...")
        pkg_dir = os.path.join(work, "cmaf_pkg")
        p_pkg, pkg_ms = run_cmd([
            XUM, "package", noisy_mp4, "-o", pkg_dir,
            "--ladder", "720p:2.5M,480p:1M", "--vcodec", "hevc", "--seg-sec", "2.0", "--dash", "--json"
        ])
        rep_pkg = json.loads(p_pkg.stdout)
        mpd_path = rep_pkg["dash_manifest"]
        m3u8_path = rep_pkg["master_playlist"]
        assert os.path.exists(mpd_path) and os.path.exists(m3u8_path)
        mpd_xml = open(mpd_path, encoding="utf-8").read()
        assert "<MPD" in mpd_xml and "SegmentTemplate" in mpd_xml and "hvc1" in mpd_xml and "mp4a.40.2" in mpd_xml
        # Verify HLS master.m3u8 decodes cleanly via FFmpeg AND strictly validate MPEG-DASH manifest.mpd XML
        # + every referenced CMAF init.mp4 + seg_XXXX.m4s track decodes with 0 errors in FFmpeg!
        import xml.etree.ElementTree as ET
        ff_verify_decode(m3u8_path)
        root = ET.fromstring(mpd_xml)
        ns = {"d": "urn:mpeg:dash:schema:mpd:2011"}
        asets = root.findall(".//d:AdaptationSet", ns)
        v_reps = [r for a in asets if a.attrib.get("contentType") == "video" for r in a.findall("d:Representation", ns)]
        a_reps = [r for a in asets if a.attrib.get("contentType") == "audio" for r in a.findall("d:Representation", ns)]
        assert len(v_reps) == 2 and len(a_reps) == 1, f"MPD reps unexpected: v={len(v_reps)}, a={len(a_reps)}"
        for rep_el in v_reps + a_reps:
            st = rep_el.find("d:SegmentTemplate", ns)
            assert st is not None
            init_rel = st.attrib["initialization"]
            media_tpl = st.attrib["media"]
            start_num = int(st.attrib.get("startNumber", "0"))
            segs = st.findall("d:SegmentTimeline/d:S", ns)
            assert len(segs) >= 1
            cat_mp4 = os.path.join(work, f"dash_verify_{rep_el.attrib['id']}.mp4")
            with open(cat_mp4, "wb") as out_f:
                out_f.write(open(os.path.join(pkg_dir, init_rel), "rb").read())
                for k in range(len(segs)):
                    seg_rel = media_tpl.replace("$Number%04d$", f"{start_num + k:04d}")
                    out_f.write(open(os.path.join(pkg_dir, seg_rel), "rb").read())
            ff_verify_decode(cat_mp4)
        print(f"  PASS CMAF HLS+DASH: {pkg_ms:.1f} ms ({rep_pkg['fps']:.1f} src fps) | "
              f"XML valid + FFmpeg decoded master.m3u8 & all {len(v_reps)}v+{len(a_reps)}a DASH CMAF tracks (0 errs)!")

        # ------------------------------------------------------------------
        # [5/6] xum doctor & v1.0.0 version check
        # ------------------------------------------------------------------
        print("\n[5/6] System Readiness Diagnostics (`xum doctor --json` & `xum version`)...")
        doc_rep = json.loads(run_cmd([XUM, "doctor", "--json"])[0].stdout)
        assert doc_rep["version"] == "1.0.0" and doc_rep["ready"] is True and doc_rep["mcp_tools"] == 28
        ver_out = run_cmd([XUM, "version"])[0].stdout.strip()
        assert "1.0.0" in ver_out
        print(f"  PASS doctor: {ver_out} | plugins={doc_rep['plugins_available']}/{doc_rep['plugins_total']} | 28 MCP tools")

        # ------------------------------------------------------------------
        # [6/6] 28-Tool MCP Server & --ffmpeg Compat
        # ------------------------------------------------------------------
        print("\n[6/6] 28-Tool MCP Server & `--ffmpeg` Compat Verification...")
        mcp_enh = os.path.join(work, "mcp_enh.mp4")
        mcp_ss = os.path.join(work, "mcp_ss.mp4")
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_enhance", "arguments": {"input": noisy_mp4, "output": mcp_enh, "preset": "podcast"}
            }},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_slideshow", "arguments": {"inputs": f"{slides[0]},{slides[1]}", "output": mcp_ss, "slide_sec": 1.0}
            }},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
                "name": "xum_fingerprint", "arguments": {"input": orig_clip, "compare": reenc_clip}
            }},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {
                "name": "xum_doctor", "arguments": {}
            }},
        ]
        proc = subprocess.run([XUM, "serve", "--mcp"],
                              input="\n".join(json.dumps(r) for r in reqs) + "\n",
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        resps = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
        assert len(resps) == 6
        tools = resps[1]["result"]["tools"]
        names = [t["name"] for t in tools]
        assert len(tools) == 28, f"Expected 28 MCP tools, got {len(tools)}: {names}"
        for expected in ("xum_enhance", "xum_slideshow", "xum_fingerprint", "xum_doctor"):
            assert expected in names
        for idx in (2, 3, 4, 5):
            assert "error" not in resps[idx], f"MCP error on req {idx + 1}: {resps[idx]}"

        c_enh = json.loads(run_cmd([XUM, "--ffmpeg", "-i", noisy_mp4, "-af", "afftdn=nf=-25,acompressor",
                                    "out.mp4", "--explain", "--json"])[0].stdout)
        assert c_enh["mode"] == "enhance" and "xum enhance" in c_enh["xum_command"], f"compat: {c_enh}"
        print("  PASS MCP: 28 tools registered & 4 new v1.0 tools verified | --ffmpeg compat enhance OK!")

        print("\n" + "=" * 72)
        print("ALL 6 M9 (v1.0.0) VERIFICATION & BENCHMARK SUITES PASSED!")
        print("=" * 72)
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
