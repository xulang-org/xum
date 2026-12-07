#!/usr/bin/env python3
"""
End-to-end verification & head-to-head speed benchmark suite for `xum --ffmpeg`
and `#flag`-based CLI subcommands (Groups 1..42).
"""

import base64
import http.client
import http.server
import json
import os
import shutil
import socket
import socketserver
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
import wave


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XUM = os.path.join(ROOT, "xum")


def run_cmd(cmd, expect_rc=0, label=""):
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if proc.returncode != expect_rc:
        raise AssertionError(
            f"[{label}] expected exit {expect_rc}, got {proc.returncode}\n"
            f"CMD: {' '.join(cmd)}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc, dt_ms


def ffprobe_dims_and_streams(path):
    cmd = [
        "ffprobe",
        "-v", "error",
        "-show_entries", "stream=codec_type,codec_name,width,height:format=duration",
        "-of", "json",
        path,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


def ffmpeg_decode_check(path):
    cmd = ["ffmpeg", "-v", "error", "-i", path, "-f", "null", "-"]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or proc.stderr.strip():
        raise AssertionError(
            f"ffmpeg decode failed for {path}: rc={proc.returncode}, stderr={proc.stderr}"
        )


def png_dims(path):
    with open(path, "rb") as f:
        hdr = f.read(24)
    if len(hdr) < 24 or hdr[:8] != b"\x89PNG\r\n\x1a\n" or hdr[12:16] != b"IHDR":
        raise AssertionError(f"not a valid PNG: {path}")
    return struct.unpack(">II", hdr[16:24])


def can_bind_loopback():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
        return True
    except OSError:
        return False


def main():
    if not os.path.exists(XUM):
        raise SystemExit(f"missing binary: {XUM}; run `make build` first")
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        raise SystemExit("ffmpeg/ffprobe required for bench/run_compat_verify.py")
    has_loopback = can_bind_loopback()

    passed = 0
    with tempfile.TemporaryDirectory(prefix="xum_compat_verify_") as tmp:
        clip_a = os.path.join(tmp, "clip_a.mp4")
        clip_b = os.path.join(tmp, "clip_b.mp4")
        clip_1080 = os.path.join(tmp, "clip_1080p.mp4")
        audio_m4a = os.path.join(tmp, "audio.m4a")
        in_png = os.path.join(tmp, "in.png")
        logo_png = os.path.join(tmp, "logo.png")
        sub_srt = os.path.join(tmp, "sub.srt")

        # Generate deterministic synthetic media fixtures
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc=duration=2.5:size=640x360:rate=30",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2.5",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
            clip_a,
        ], check=True)
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "smptebars=duration=2.5:size=640x360:rate=30",
            "-f", "lavfi", "-i", "sine=frequency=660:duration=2.5",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
            clip_b,
        ], check=True)
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=duration=3.0:size=1920x1080:rate=30",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=3.0",
            "-c:v", "libx264", "-preset", "veryfast", "-g", "30", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            clip_1080,
        ], check=True)
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "sine=frequency=880:duration=2.0",
            "-c:a", "aac", "-b:a", "128k",
            audio_m4a,
        ], check=True)
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc=duration=0.1:size=640x360:rate=10",
            "-vframes", "1",
            in_png,
        ], check=True)
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=red:duration=0.1:size=96x48",
            "-vframes", "1",
            logo_png,
        ], check=True)
        with open(sub_srt, "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,100 --> 00:00:01,500\nXUM Compat Test\n")

        # 1. Remux with colon specifier & B-frame-safe trim
        out_remux = os.path.join(tmp, "out_remux.mp4")
        run_cmd([XUM, "--ffmpeg", "-ss", "0.5", "-t", "1.0", "-i", clip_a, "-c:v:0", "copy", "-c:a", "copy", out_remux], label="1-remux")
        ffmpeg_decode_check(out_remux)
        passed += 1

        # 2. Single-pass trimmed re-encode + numeric filters + -2 aspect
        out_run = os.path.join(tmp, "out_run.mp4")
        run_cmd([XUM, "--ffmpeg", "-ss", "0.2", "-t", "1.0", "-i", clip_a, "-vf", "scale=320:-2,gblur=sigma=1.5,hflip", "-c:v", "libx264", out_run], label="2-run-filters")
        ffmpeg_decode_check(out_run)
        info = ffprobe_dims_and_streams(out_run)
        vstreams = [s for s in info["streams"] if s["codec_type"] == "video"]
        assert vstreams and vstreams[0]["width"] == 320 and vstreams[0]["height"] == 180, vstreams
        passed += 1

        # 3. Deferred scale=iw/2:ih/2 + unsharp + vignette
        out_half = os.path.join(tmp, "out_half.mp4")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", "scale=iw/2:ih/2,unsharp=5:5:0.5,vignette", out_half], label="3-deferred-scale")
        ffmpeg_decode_check(out_half)
        info = ffprobe_dims_and_streams(out_half)
        vstreams = [s for s in info["streams"] if s["codec_type"] == "video"]
        assert vstreams and vstreams[0]["width"] == 320 and vstreams[0]["height"] == 180, vstreams
        passed += 1

        # 4. Dual-input hstack
        out_hstack = os.path.join(tmp, "out_hstack.mp4")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-i", clip_b, "-filter_complex", "hstack", out_hstack], label="4-hstack")
        ffmpeg_decode_check(out_hstack)
        info = ffprobe_dims_and_streams(out_hstack)
        vstreams = [s for s in info["streams"] if s["codec_type"] == "video"]
        assert vstreams and vstreams[0]["width"] >= 1280, vstreams
        passed += 1

        # 5. Speed (atempo), reverse, and -stream_loop 1
        out_speed = os.path.join(tmp, "out_speed.mp4")
        out_rev = os.path.join(tmp, "out_rev.mp4")
        out_loop = os.path.join(tmp, "out_loop.mp4")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-af", "atempo=2.0", out_speed], label="5a-speed")
        ffmpeg_decode_check(out_speed)
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", "reverse", out_rev], label="5b-reverse")
        ffmpeg_decode_check(out_rev)
        run_cmd([XUM, "--ffmpeg", "-stream_loop", "1", "-i", clip_a, "-c", "copy", out_loop], label="5c-loop")
        ffmpeg_decode_check(out_loop)
        passed += 1

        # 6. GIF output, audio extract (-vn out.wav), and -f concat
        out_gif = os.path.join(tmp, "out.gif")
        out_wav = os.path.join(tmp, "out.wav")
        list_txt = os.path.join(tmp, "list.txt")
        out_concat = os.path.join(tmp, "out_concat.mp4")
        with open(list_txt, "w", encoding="utf-8") as f:
            f.write(f"file '{clip_a}'\nfile '{clip_b}'\n")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-t", "1.0", out_gif], label="6a-gif")
        assert os.path.getsize(out_gif) > 100
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vn", out_wav], label="6b-extract-wav")
        ffmpeg_decode_check(out_wav)
        run_cmd([XUM, "--ffmpeg", "-f", "concat", "-safe", "0", "-i", list_txt, "-c", "copy", out_concat], label="6c-concat")
        ffmpeg_decode_check(out_concat)
        passed += 1

        # 7. Dual-input mux (-map + -shortest) & metadata tagging
        out_mux = os.path.join(tmp, "out_mux.mp4")
        out_tag = os.path.join(tmp, "out_tag.mp4")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-i", audio_m4a, "-map", "0:v", "-map", "1:a", "-c", "copy", "-shortest", out_mux], label="7a-mux")
        ffmpeg_decode_check(out_mux)
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-c", "copy", "-metadata", "title=XumTest", out_tag], label="7b-tag")
        ffmpeg_decode_check(out_tag)
        passed += 1

        # 8. Instant hardware single-frame extract (-vframes 1 PNG + JPG) & image-to-image imgfx
        thumb_png = os.path.join(tmp, "thumb.png")
        thumb_jpg = os.path.join(tmp, "thumb.jpg")
        out_img = os.path.join(tmp, "out_img.png")
        run_cmd([XUM, "--ffmpeg", "-ss", "0.3", "-i", clip_a, "-vframes", "1", thumb_png], label="8a-vframes-png")
        with open(thumb_png, "rb") as tf:
            assert tf.read(8) == b"\x89PNG\r\n\x1a\n", "thumb.png missing PNG magic header"
        tw, th = png_dims(thumb_png)
        assert tw > 0 and th > 0, (tw, th)
        run_cmd([XUM, "--ffmpeg", "-ss", "0.3", "-i", clip_a, "-vframes", "1", thumb_jpg], label="8a-vframes-jpg")
        with open(thumb_jpg, "rb") as jf:
            assert jf.read(3) == b"\xff\xd8\xff", "thumb.jpg missing JPEG SOI/APP magic header"
        j_streams = ffprobe_dims_and_streams(thumb_jpg)["streams"]
        assert j_streams and j_streams[0]["codec_name"] in ("mjpeg", "jpeg") and j_streams[0]["width"] == tw and j_streams[0]["height"] == th, j_streams
        thumb_hq = os.path.join(tmp, "thumb_hq.jpg")
        thumb_lq = os.path.join(tmp, "thumb_lq.jpg")
        run_cmd([XUM, "--ffmpeg", "-ss", "0.3", "-i", clip_a, "-vframes", "1", "-q:v", "2", thumb_hq], label="8a-vframes-jpg-hq")
        run_cmd([XUM, "--ffmpeg", "-ss", "0.3", "-i", clip_a, "-vframes", "1", "-q:v", "25", thumb_lq], label="8a-vframes-jpg-lq")
        assert open(thumb_hq, "rb").read(3) == b"\xff\xd8\xff" and open(thumb_lq, "rb").read(3) == b"\xff\xd8\xff"
        assert os.path.getsize(thumb_hq) > os.path.getsize(thumb_lq), (os.path.getsize(thumb_hq), os.path.getsize(thumb_lq))
        p_fp_png, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", thumb_png], label="8c-ffprobe-png")
        j_fp_png = json.loads(p_fp_png.stdout)
        assert j_fp_png["streams"][0]["codec_name"] == "png" and j_fp_png["streams"][0]["width"] == tw, j_fp_png
        p_fp_jpg, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", thumb_jpg], label="8d-ffprobe-jpg")
        j_fp_jpg = json.loads(p_fp_jpg.stdout)
        assert j_fp_jpg["streams"][0]["codec_name"] == "mjpeg" and j_fp_jpg["streams"][0]["width"] == tw, j_fp_jpg
        run_cmd([XUM, "--ffmpeg", "-i", in_png, "-vf", "scale=320:-2,eq=contrast=1.2", out_img], label="8b-imgfx")
        iw, ih = png_dims(out_img)
        assert iw == 320 and ih == 180, (iw, ih)
        passed += 1

        # 9. Null inspection modes: ebur128, cropdetect, blackdetect+freezedetect
        p_ebur, _ = run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-af", "ebur128", "-f", "null", "-"], label="9a-ebur128")
        assert "loudness" in p_ebur.stdout, p_ebur.stdout
        p_crop, _ = run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", "cropdetect", "-f", "null", "-"], label="9b-cropdetect")
        assert "cropdetect" in p_crop.stdout, p_crop.stdout
        p_anom, _ = run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", "blackdetect,freezedetect", "-f", "null", "-"], label="9c-anomalies")
        assert "anomalies" in p_anom.stdout, p_anom.stdout
        passed += 1

        # 10. Unknown flag warning on stderr, --strict exit code 2, and --explain --json
        out_warn = os.path.join(tmp, "out_warn.mp4")
        p_warn, _ = run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-bogus_flag", "123", "-c", "copy", out_warn], label="10a-warn")
        assert "unsupported flag: -bogus_flag" in p_warn.stderr, p_warn.stderr
        p_strict, _ = run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-bogus_flag", "123", "--strict", "-c", "copy", out_warn], expect_rc=2, label="10b-strict")
        assert "aborted due to --strict" in p_strict.stderr, p_strict.stderr
        p_exp, _ = run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", "scale=320:-2", out_warn, "--explain", "--json"], label="10c-explain-json")
        ej = json.loads(p_exp.stdout)
        assert ej["executable"] is True and ej["mode"] == "run" and ej["output_count"] == 1, ej
        passed += 1

        # 11. Migrated #flag CLI subcommands including negative float value
        p_sil, _ = run_cmd([XUM, "silence", clip_a, "--threshold", "-35", "--json"], label="11a-silence-neg-flag")
        assert json.loads(p_sil.stdout) is not None
        p_prb, _ = run_cmd([XUM, "probe", clip_a, "--json"], label="11b-probe-json")
        assert json.loads(p_prb.stdout) is not None
        p_lou, _ = run_cmd([XUM, "loudness", clip_a, "--json"], label="11c-loudness-json")
        assert json.loads(p_lou.stdout) is not None
        passed += 1

        # 12. Multi-output 1-decode GPU fan-out
        out_f720 = os.path.join(tmp, "fan_720.mp4")
        out_f360 = os.path.join(tmp, "fan_360.mp4")
        run_cmd([
            XUM, "--ffmpeg", "-i", clip_1080,
            "-c:v", "libx264", "-s", "1280x720", "-b:v", "3000k", out_f720,
            "-c:v", "libx264", "-s", "640x360", "-b:v", "1000k", out_f360,
        ], label="12-multi-output-fanout")
        ffmpeg_decode_check(out_f720)
        ffmpeg_decode_check(out_f360)
        vs720 = [s for s in ffprobe_dims_and_streams(out_f720)["streams"] if s["codec_type"] == "video"]
        vs360 = [s for s in ffprobe_dims_and_streams(out_f360)["streams"] if s["codec_type"] == "video"]
        assert vs720[0]["width"] == 1280 and vs720[0]["height"] == 720, vs720
        assert vs360[0]["width"] == 640 and vs360[0]["height"] == 360, vs360
        passed += 1

        # 13. PNG watermark overlay + 1-pass GPU VFX & drawtext
        out_wm = os.path.join(tmp, "out_wm.mp4")
        out_vfx = os.path.join(tmp, "out_vfx.mp4")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-i", logo_png, "-filter_complex", "overlay=W-w-20:20", out_wm], label="13a-png-overlay")
        ffmpeg_decode_check(out_wm)
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", "negate,drawbox=x=10:y=10:w=80:h=40,drawtext=text='XUM'", out_vfx], label="13b-vfx-drawtext")
        ffmpeg_decode_check(out_vfx)
        passed += 1

        # 14. HLS CMAF/m3u8 packaging
        hls_dir = os.path.join(tmp, "out_hls")
        hls_idx = os.path.join(hls_dir, "index.m3u8")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-f", "hls", "-hls_time", "1", hls_idx], label="14-hls")
        assert os.path.exists(hls_idx) and os.path.exists(os.path.join(hls_dir, "v0", "media.m3u8"))
        passed += 1

        # 15. Audio mixing (amix) + audio DSP (volume + afade -> wav)
        out_mix = os.path.join(tmp, "out_mix.mp4")
        out_vol = os.path.join(tmp, "out_vol.wav")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-i", audio_m4a, "-filter_complex", "amix=inputs=2", out_mix], label="15a-amix")
        ffmpeg_decode_check(out_mix)
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vn", "-af", "volume=-6dB,afade=t=in:d=0.2", out_vol], label="15b-audio-dsp-wav")
        ffmpeg_decode_check(out_vol)
        passed += 1

        # 16. Multi-track 3-input copy + filter_complex concat
        out_tr = os.path.join(tmp, "out_tracks.mp4")
        out_fc_cat = os.path.join(tmp, "out_fc_cat.mp4")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-i", audio_m4a, "-i", sub_srt, "-c", "copy", out_tr], label="16a-tracks")
        ffmpeg_decode_check(out_tr)
        tr_streams = ffprobe_dims_and_streams(out_tr)["streams"]
        assert len([s for s in tr_streams if s["codec_type"] == "audio"]) >= 2, tr_streams
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-i", clip_b, "-filter_complex", "concat=n=2:v=1:a=1", out_fc_cat], label="16b-fc-concat")
        ffmpeg_decode_check(out_fc_cat)
        passed += 1

        # 17. Metrics PSNR/SSIM & scene detect
        p_psnr, _ = run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-i", clip_b, "-lavfi", "psnr", "-f", "null", "-"], label="17a-psnr")
        assert "PSNR=" in p_psnr.stdout, p_psnr.stdout
        p_sc, _ = run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", "select='gt(scene,0.3)'", "-f", "null", "-"], label="17b-scenes")
        assert "scenes" in p_sc.stdout, p_sc.stdout
        passed += 1

        # 18. Head-to-head real 1080p speed benchmark: xum --ffmpeg vs native ffmpeg
        ff_trim = os.path.join(tmp, "bench_ff_trim.mp4")
        xm_trim = os.path.join(tmp, "bench_xm_trim.mp4")
        _, ff_trim_ms = run_cmd([
            "ffmpeg", "-y", "-v", "error", "-ss", "0.5", "-t", "1.5", "-i", clip_1080,
            "-vf", "scale=1280:720", "-c:v", "libx264", ff_trim,
        ], label="18a-ff-trim")
        _, xm_trim_ms = run_cmd([
            XUM, "--ffmpeg", "-ss", "0.5", "-t", "1.5", "-i", clip_1080,
            "-vf", "scale=1280:720", "-c:v", "libx264", xm_trim,
        ], label="18a-xm-trim")
        ffmpeg_decode_check(xm_trim)

        ff_m0 = os.path.join(tmp, "bench_ff_720.mp4")
        ff_m1 = os.path.join(tmp, "bench_ff_360.mp4")
        xm_m0 = os.path.join(tmp, "bench_xm_720.mp4")
        xm_m1 = os.path.join(tmp, "bench_xm_360.mp4")
        _, ff_fan_ms = run_cmd([
            "ffmpeg", "-y", "-v", "error", "-i", clip_1080,
            "-c:v", "libx264", "-s", "1280x720", "-b:v", "3000k", ff_m0,
            "-c:v", "libx264", "-s", "640x360", "-b:v", "1000k", ff_m1,
        ], label="18b-ff-fan")
        _, xm_fan_ms = run_cmd([
            XUM, "--ffmpeg", "-i", clip_1080,
            "-c:v", "libx264", "-s", "1280x720", "-b:v", "3000k", xm_m0,
            "-c:v", "libx264", "-s", "640x360", "-b:v", "1000k", xm_m1,
        ], label="18b-xm-fan")
        ffmpeg_decode_check(xm_m0)
        ffmpeg_decode_check(xm_m1)

        ff_png = os.path.join(tmp, "bench_ff_grab.png")
        xm_png = os.path.join(tmp, "bench_xm_grab.png")
        _, ff_grab_ms = run_cmd([
            "ffmpeg", "-y", "-v", "error", "-ss", "1.0", "-i", clip_1080,
            "-vframes", "1", "-vf", "scale=640:-2", ff_png,
        ], label="18c-ff-grab")
        _, xm_grab_ms = run_cmd([
            XUM, "--ffmpeg", "-ss", "1.0", "-i", clip_1080,
            "-vframes", "1", "-vf", "scale=640:-2", xm_png,
        ], label="18c-xm-grab")
        assert png_dims(xm_png) == (640, 360)

        print(
            f"[Benchmark 1080p] 1-pass trimmed 1080p->720p: xum={xm_trim_ms:.1f}ms vs ffmpeg={ff_trim_ms:.1f}ms ({ff_trim_ms / xm_trim_ms:.2f}x)"
        )
        print(
            f"[Benchmark 1080p] 2-output 720p+360p fan-out: xum={xm_fan_ms:.1f}ms vs ffmpeg={ff_fan_ms:.1f}ms ({ff_fan_ms / xm_fan_ms:.2f}x)"
        )
        print(
            f"[Benchmark 1080p] -vframes 1 PNG grab@1.0s:   xum={xm_grab_ms:.1f}ms vs ffmpeg={ff_grab_ms:.1f}ms ({ff_grab_ms / xm_grab_ms:.2f}x)"
        )
        passed += 1

        # 19. Audio codecs & standalone roundtrips (MP3, FLAC, ALAC, AC3, Vorbis)
        out_mp3 = os.path.join(tmp, "out19.mp3")
        rt_mp3 = os.path.join(tmp, "rt19_mp3.wav")
        out_flac = os.path.join(tmp, "out19.flac")
        rt_flac = os.path.join(tmp, "rt19_flac.wav")
        out_alac = os.path.join(tmp, "out19_alac.m4a")
        rt_alac = os.path.join(tmp, "rt19_alac.wav")
        out_ac3 = os.path.join(tmp, "out19_ac3.mkv")
        out_vorb = os.path.join(tmp, "out19_vorbis.mkv")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vn", "-c:a", "libmp3lame", out_mp3], label="19a-mp3")
        ffmpeg_decode_check(out_mp3)
        assert [s["codec_name"] for s in ffprobe_dims_and_streams(out_mp3)["streams"] if s["codec_type"] == "audio"] == ["mp3"]
        p_fp_mp3, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", out_mp3], label="19a-ffprobe-mp3")
        j_fp_mp3 = json.loads(p_fp_mp3.stdout)
        assert j_fp_mp3["format"]["format_name"] == "mp3" and j_fp_mp3["streams"][0]["codec_name"] == "mp3", j_fp_mp3
        run_cmd([XUM, "--ffmpeg", "-i", out_mp3, rt_mp3], label="19a-mp3-rt")
        p_fp_wav, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", rt_mp3], label="19a-ffprobe-wav")
        j_fp_wav = json.loads(p_fp_wav.stdout)
        assert j_fp_wav["format"]["format_name"] == "wav" and j_fp_wav["streams"][0]["codec_name"] == "pcm", j_fp_wav
        ffmpeg_decode_check(rt_mp3)

        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vn", "-c:a", "flac", out_flac], label="19b-flac")
        ffmpeg_decode_check(out_flac)
        assert [s["codec_name"] for s in ffprobe_dims_and_streams(out_flac)["streams"] if s["codec_type"] == "audio"] == ["flac"]
        p_fp_flac, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", out_flac], label="19b-ffprobe-flac")
        j_fp_flac = json.loads(p_fp_flac.stdout)
        assert j_fp_flac["format"]["format_name"] == "flac" and j_fp_flac["streams"][0]["codec_name"] == "flac", j_fp_flac
        run_cmd([XUM, "--ffmpeg", "-i", out_flac, rt_flac], label="19b-flac-rt")
        ffmpeg_decode_check(rt_flac)

        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vn", "-c:a", "alac", out_alac], label="19c-alac")
        ffmpeg_decode_check(out_alac)
        assert [s["codec_name"] for s in ffprobe_dims_and_streams(out_alac)["streams"] if s["codec_type"] == "audio"] == ["alac"]
        run_cmd([XUM, "--ffmpeg", "-i", out_alac, rt_alac], label="19c-alac-rt")
        ffmpeg_decode_check(rt_alac)

        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vn", "-c:a", "ac3", out_ac3], label="19d-ac3")
        ffmpeg_decode_check(out_ac3)
        assert [s["codec_name"] for s in ffprobe_dims_and_streams(out_ac3)["streams"] if s["codec_type"] == "audio"] == ["ac3"]

        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vn", "-c:a", "libvorbis", out_vorb], label="19e-vorbis")
        ffmpeg_decode_check(out_vorb)
        assert [s["codec_name"] for s in ffprobe_dims_and_streams(out_vorb)["streams"] if s["codec_type"] == "audio"] == ["vorbis"]
        passed += 1

        # 20. Video codecs: VP9 (.webm & .mp4), VP8 (.webm), MPEG-2 (.mkv & .ts)
        out_vp9_w = os.path.join(tmp, "out20.webm")
        out_vp9_m = os.path.join(tmp, "out20_vp9.mp4")
        out_vp8_w = os.path.join(tmp, "out20_vp8.webm")
        out_mp2_k = os.path.join(tmp, "out20_mpg2.mkv")
        out_mp2_t = os.path.join(tmp, "out20_mpg2.ts")
        run_cmd([XUM, "--ffmpeg", "-t", "1.0", "-i", clip_a, "-c:v", "libvpx-vp9", out_vp9_w], label="20a-vp9-webm")
        ffmpeg_decode_check(out_vp9_w)
        assert [s["codec_name"] for s in ffprobe_dims_and_streams(out_vp9_w)["streams"] if s["codec_type"] == "video"] == ["vp9"]

        run_cmd([XUM, "--ffmpeg", "-t", "1.0", "-i", clip_a, "-c:v", "libvpx-vp9", out_vp9_m], label="20b-vp9-mp4")
        ffmpeg_decode_check(out_vp9_m)
        assert [s["codec_name"] for s in ffprobe_dims_and_streams(out_vp9_m)["streams"] if s["codec_type"] == "video"] == ["vp9"]

        run_cmd([XUM, "--ffmpeg", "-t", "1.0", "-i", clip_a, "-c:v", "libvpx", out_vp8_w], label="20c-vp8-webm")
        ffmpeg_decode_check(out_vp8_w)
        assert [s["codec_name"] for s in ffprobe_dims_and_streams(out_vp8_w)["streams"] if s["codec_type"] == "video"] == ["vp8"]

        run_cmd([XUM, "--ffmpeg", "-t", "1.0", "-i", clip_a, "-c:v", "mpeg2video", out_mp2_k], label="20d-mpg2-mkv")
        ffmpeg_decode_check(out_mp2_k)
        assert [s["codec_name"] for s in ffprobe_dims_and_streams(out_mp2_k)["streams"] if s["codec_type"] == "video"] == ["mpeg2video"]

        run_cmd([XUM, "--ffmpeg", "-t", "1.0", "-i", clip_a, "-c:v", "mpeg2video", out_mp2_t], label="20e-mpg2-ts")
        ffmpeg_decode_check(out_mp2_t)
        assert [s["codec_name"] for s in ffprobe_dims_and_streams(out_mp2_t)["streams"] if s["codec_type"] == "video"] == ["mpeg2video"]
        passed += 1

        # 21. Stdio pipe:0 / pipe:1 (binary stdout, diagnostic logs on stderr)
        with open(clip_a, "rb") as f:
            clip_a_bytes = f.read()
        p_pipe_mp4 = subprocess.run(
            [XUM, "--ffmpeg", "-i", "pipe:0", "-t", "0.8", "-vf", "scale=320:-2", "-f", "mp4", "pipe:1"],
            input=clip_a_bytes, cwd=ROOT, capture_output=True
        )
        assert p_pipe_mp4.returncode == 0, p_pipe_mp4.stderr.decode("utf-8", errors="replace")
        assert b"xum --ffmpeg" not in p_pipe_mp4.stdout and len(p_pipe_mp4.stdout) > 1000
        pipe_mp4_path = os.path.join(tmp, "pipe_out21.mp4")
        with open(pipe_mp4_path, "wb") as f:
            f.write(p_pipe_mp4.stdout)
        ffmpeg_decode_check(pipe_mp4_path)

        p_pipe_flac = subprocess.run(
            [XUM, "--ffmpeg", "-i", "pipe:0", "-vn", "-c:a", "flac", "-f", "flac", "pipe:1"],
            input=clip_a_bytes, cwd=ROOT, capture_output=True
        )
        assert p_pipe_flac.returncode == 0, p_pipe_flac.stderr.decode("utf-8", errors="replace")
        assert p_pipe_flac.stdout[:4] == b"fLaC", p_pipe_flac.stdout[:16]
        pipe_flac_path = os.path.join(tmp, "pipe_out21.flac")
        with open(pipe_flac_path, "wb") as f:
            f.write(p_pipe_flac.stdout)
        ffmpeg_decode_check(pipe_flac_path)
        passed += 1

        # 22. Pure-Xu #net/http pull + HLS master/media .m3u8 + .ts pull
        srv_dir = os.path.join(tmp, "http_srv")
        os.makedirs(srv_dir, exist_ok=True)
        shutil.copyfile(clip_a, os.path.join(srv_dir, "clip_a.mp4"))
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-i", clip_a, "-c", "copy",
            "-f", "hls", "-hls_time", "1", "-hls_list_size", "0",
            "-hls_segment_filename", os.path.join(srv_dir, "seg_%03d.ts"),
            os.path.join(srv_dir, "media.m3u8"),
        ], check=True)
        with open(os.path.join(srv_dir, "master.m3u8"), "w", encoding="utf-8") as f:
            f.write("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000\nmedia.m3u8\n")

        class QuietHandler(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=srv_dir, **kwargs)
            def log_message(self, format, *args):
                pass

        if has_loopback:
            with socketserver.ThreadingTCPServer(("127.0.0.1", 0), QuietHandler) as httpd:
                port = httpd.server_address[1]
                t_srv = threading.Thread(target=httpd.serve_forever, daemon=True)
                t_srv.start()
                try:
                    out_http_mp4 = os.path.join(tmp, "out22_http.mp4")
                    out_hls_mp4 = os.path.join(tmp, "out22_hls.mp4")
                    run_cmd([XUM, "--ffmpeg", "-i", f"http://127.0.0.1:{port}/clip_a.mp4", "-vf", "scale=320:-2", out_http_mp4], label="22a-http-mp4")
                    ffmpeg_decode_check(out_http_mp4)
                    run_cmd([XUM, "--ffmpeg", "-i", f"http://127.0.0.1:{port}/master.m3u8", "-c", "copy", out_hls_mp4], label="22b-hls-pull")
                    ffmpeg_decode_check(out_hls_mp4)
                finally:
                    httpd.shutdown()
        else:
            out_hls_mp4 = os.path.join(tmp, "out22_hls_local.mp4")
            run_cmd([XUM, "--ffmpeg", "-i", os.path.join(srv_dir, "master.m3u8"), "-c", "copy", out_hls_mp4], label="22b-hls-local")
            ffmpeg_decode_check(out_hls_mp4)
        passed += 1

        # 23. Labeled -filter_complex DAG: split fan-out + pre-filtered dual-input hstack
        out_dag_a = os.path.join(tmp, "out23_v0.mp4")
        out_dag_b = os.path.join(tmp, "out23_v1.mp4")
        run_cmd([
            XUM, "--ffmpeg", "-i", clip_a, "-filter_complex",
            "[0:v]split=2[a][b];[a]scale=640:-2[v0];[b]scale=320:-2[v1]",
            "-map", "[v0]", out_dag_a, "-map", "[v1]", out_dag_b,
        ], label="23a-dag-split")
        ffmpeg_decode_check(out_dag_a)
        ffmpeg_decode_check(out_dag_b)
        vs_da = [s for s in ffprobe_dims_and_streams(out_dag_a)["streams"] if s["codec_type"] == "video"]
        vs_db = [s for s in ffprobe_dims_and_streams(out_dag_b)["streams"] if s["codec_type"] == "video"]
        assert vs_da[0]["width"] == 640 and vs_db[0]["width"] == 320, (vs_da, vs_db)

        out_dag_hs = os.path.join(tmp, "out23_hstack.mp4")
        run_cmd([
            XUM, "--ffmpeg", "-i", clip_a, "-i", clip_b, "-filter_complex",
            "[0:v]scale=320:180[v0];[1:v]scale=320:180[v1];[v0][v1]hstack[v]",
            "-map", "[v]", out_dag_hs,
        ], label="23b-dag-hstack")
        ffmpeg_decode_check(out_dag_hs)
        vs_hs = [s for s in ffprobe_dims_and_streams(out_dag_hs)["streams"] if s["codec_type"] == "video"]
        assert vs_hs[0]["width"] == 640 and vs_hs[0]["height"] == 180, vs_hs
        passed += 1

        # 24. Dynamic arithmetic expressions & enable='between(t,S,E)'
        out_crop_e = os.path.join(tmp, "out24_crop.mp4")
        out_ov_e = os.path.join(tmp, "out24_ov.mp4")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", "crop=iw/2:ih/2:(iw-ow)/2:(ih-oh)/2", out_crop_e], label="24a-crop-expr")
        ffmpeg_decode_check(out_crop_e)
        vs_ce = [s for s in ffprobe_dims_and_streams(out_crop_e)["streams"] if s["codec_type"] == "video"]
        assert vs_ce[0]["width"] == 320 and vs_ce[0]["height"] == 180, vs_ce

        run_cmd([
            XUM, "--ffmpeg", "-i", clip_a, "-i", logo_png,
            "-filter_complex", "overlay=(W-w)/2:(H-h)/2,drawtext=text='XUM':enable='between(t,0.3,1.2)'",
            out_ov_e,
        ], label="24b-ov-expr-between")
        ffmpeg_decode_check(out_ov_e)
        passed += 1

        # 25. Cross-input -map & multi-audio ordinal -map
        out_xmap = os.path.join(tmp, "out25_xmap.mp4")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-i", clip_b, "-map", "1:v:0", "-map", "0:a:0", "-c", "copy", out_xmap], label="25a-xmap")
        ffmpeg_decode_check(out_xmap)
        xm_st = ffprobe_dims_and_streams(out_xmap)["streams"]
        assert len([s for s in xm_st if s["codec_type"] == "video"]) == 1 and len([s for s in xm_st if s["codec_type"] == "audio"]) == 1, xm_st

        dual_a = os.path.join(tmp, "dual_a.mp4")
        out_omap = os.path.join(tmp, "out25_omap.mp4")
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-i", clip_a, "-i", audio_m4a,
            "-map", "0:v:0", "-map", "0:a:0", "-map", "1:a:0", "-c", "copy", "-shortest", dual_a,
        ], check=True)
        run_cmd([XUM, "--ffmpeg", "-i", dual_a, "-map", "0:v:0", "-map", "0:a:1", "-c", "copy", out_omap], label="25b-omap")
        ffmpeg_decode_check(out_omap)
        om_st = ffprobe_dims_and_streams(out_omap)["streams"]
        assert len([s for s in om_st if s["codec_type"] == "video"]) == 1 and len([s for s in om_st if s["codec_type"] == "audio"]) == 1, om_st
        passed += 1

        # 26. Encoder tuning knobs & two-pass (-pass 1 / -pass 2)
        out_t_h264 = os.path.join(tmp, "out26_h264.mp4")
        out_t_vp9 = os.path.join(tmp, "out26_vp9.webm")
        p2_log = os.path.join(tmp, "p2_stats")
        out_2p = os.path.join(tmp, "out26_2p.mp4")
        run_cmd([
            XUM, "--ffmpeg", "-t", "1.0", "-i", clip_a, "-c:v", "libx264",
            "-profile:v", "high", "-level", "4.1", "-refs", "3", "-bufsize", "4000k",
            "-x264-params", "keyint=30", out_t_h264,
        ], label="26a-tune-h264")
        ffmpeg_decode_check(out_t_h264)
        run_cmd([
            XUM, "--ffmpeg", "-t", "1.0", "-i", clip_a, "-c:v", "libvpx-vp9",
            "-cpu-used", "4", "-row-mt", "1", out_t_vp9,
        ], label="26b-tune-vp9")
        ffmpeg_decode_check(out_t_vp9)
        run_cmd([XUM, "--ffmpeg", "-t", "1.0", "-i", clip_a, "-c:v", "libx264", "-pass", "1", "-passlogfile", p2_log, "-f", "null", "/dev/null"], label="26c-pass1")
        run_cmd([XUM, "--ffmpeg", "-t", "1.0", "-i", clip_a, "-c:v", "libx264", "-pass", "2", "-passlogfile", p2_log, out_2p], label="26c-pass2")
        ffmpeg_decode_check(out_2p)
        passed += 1

        # 27. Expanded A/V filters (silenceremove, adelay+pan=mono, yadif+colorbalance+fade)
        sil_wav = os.path.join(tmp, "sil27.wav")
        sil_trim_wav = os.path.join(tmp, "sil27_trimmed.wav")
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=1.0",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.2",
            "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1",
            sil_wav,
        ], check=True)
        run_cmd([XUM, "--ffmpeg", "-i", sil_wav, "-af", "silenceremove=start_periods=1:start_threshold=-40dB", sil_trim_wav], label="27a-silenceremove")
        ffmpeg_decode_check(sil_trim_wav)
        in_dur = float(ffprobe_dims_and_streams(sil_wav)["format"]["duration"])
        out_dur = float(ffprobe_dims_and_streams(sil_trim_wav)["format"]["duration"])
        assert out_dur < in_dur - 0.3, (in_dur, out_dur)

        out_pan = os.path.join(tmp, "out27_pan.wav")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vn", "-af", "adelay=200|200,pan=mono", out_pan], label="27b-adelay-pan")
        ffmpeg_decode_check(out_pan)
        pan_info = json.loads(subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=channels", "-of", "json", out_pan],
            capture_output=True, text=True, check=True,
        ).stdout)
        assert pan_info["streams"][0]["channels"] == 1, pan_info

        out_vfx2 = os.path.join(tmp, "out27_vfx2.mp4")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", "yadif,colorbalance=rs=0.1,fade=t=in:d=0.3", out_vfx2], label="27c-yadif-fade")
        ffmpeg_decode_check(out_vfx2)
        passed += 1

        # 28. Capture device discovery flag
        p_cap, _ = run_cmd([XUM, "--ffmpeg", "-f", "avfoundation", "-list_devices", "true", "-i", ""], label="28-capture-list")
        assert "avfoundation" in p_cap.stdout and "capture backends" in p_cap.stdout, p_cap.stdout
        passed += 1

        # 29. FLV bidirectional zero-copy remux + probe + FLV transcode
        out_flv = os.path.join(tmp, "out29.flv")
        out_flv_back = os.path.join(tmp, "out29_back.mp4")
        out_flv_dec = os.path.join(tmp, "out29_dec.mp4")
        out_flv_enc = os.path.join(tmp, "out29_enc.flv")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-c", "copy", out_flv], label="29a-mp4-to-flv")
        ffmpeg_decode_check(out_flv)
        flv_probe = json.loads(run_cmd([XUM, "probe", out_flv, "--json"], label="29b-probe-flv")[0].stdout)
        assert flv_probe.get("format") == "flv", flv_probe
        run_cmd([XUM, "--ffmpeg", "-i", out_flv, "-c", "copy", out_flv_back], label="29c-flv-to-mp4")
        ffmpeg_decode_check(out_flv_back)
        run_cmd([XUM, "--ffmpeg", "-i", out_flv, "-vf", "scale=320:-2", out_flv_dec], label="29d-flv-transcode-mp4")
        ffmpeg_decode_check(out_flv_dec)
        v29d = [s for s in ffprobe_dims_and_streams(out_flv_dec)["streams"] if s["codec_type"] == "video"]
        assert v29d[0]["width"] == 320 and v29d[0]["height"] == 180, v29d
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", "scale=320:-2", "-c:v", "libx264", "-c:a", "aac", out_flv_enc], label="29e-mp4-transcode-flv")
        ffmpeg_decode_check(out_flv_enc)
        v29e = [s for s in ffprobe_dims_and_streams(out_flv_enc)["streams"] if s["codec_type"] == "video"]
        assert v29e[0]["width"] == 320 and v29e[0]["height"] == 180, v29e
        passed += 1

        # 30. WebM end-to-end (VP9 + Opus -> WebM -> MKV remux)
        out_webm = os.path.join(tmp, "out30.webm")
        out_webm_mkv = os.path.join(tmp, "out30_remux.mkv")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-c:v", "libvpx-vp9", "-c:a", "libopus", out_webm], label="30a-mp4-to-webm")
        ffmpeg_decode_check(out_webm)
        run_cmd([XUM, "--ffmpeg", "-i", out_webm, "-c", "copy", out_webm_mkv], label="30b-webm-to-mkv")
        ffmpeg_decode_check(out_webm_mkv)
        passed += 1

        # 31. Subtitle transcoding (SRT -> VTT -> ASS -> SRT) under --strict + ASS burn-in
        sub_vtt = os.path.join(tmp, "sub31.vtt")
        sub_ass = os.path.join(tmp, "sub31.ass")
        sub_srt2 = os.path.join(tmp, "sub31_roundtrip.srt")
        run_cmd([XUM, "--ffmpeg", "--strict", "-i", sub_srt, "-c:s", "webvtt", sub_vtt], label="31a-srt-to-vtt")
        run_cmd([XUM, "--ffmpeg", "--strict", "-i", sub_vtt, "-c:s", "ass", sub_ass], label="31b-vtt-to-ass")
        run_cmd([XUM, "--ffmpeg", "--strict", "-i", sub_ass, "-c:s", "srt", sub_srt2], label="31c-ass-to-srt")
        with open(sub_srt2, "r", encoding="utf-8") as f:
            assert "XUM Compat Test" in f.read()
        out_ass_burn = os.path.join(tmp, "out31_ass_burn.mp4")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", f"ass={sub_ass}", out_ass_burn], label="31d-ass-burnin")
        ffmpeg_decode_check(out_ass_burn)
        passed += 1

        # 32. Multi-stage combined special modes
        out_m1 = os.path.join(tmp, "out32_scale_rev.mp4")
        out_m2 = os.path.join(tmp, "out32_speed_scale_loud.mp4")
        out_m3 = os.path.join(tmp, "out32_rev_fade.mp4")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", "scale=320:-2,reverse", out_m1], label="32a-scale-reverse")
        ffmpeg_decode_check(out_m1)
        v32a = [s for s in ffprobe_dims_and_streams(out_m1)["streams"] if s["codec_type"] == "video"]
        assert v32a[0]["width"] == 320 and v32a[0]["height"] == 180, v32a
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", "setpts=0.5*PTS,scale=320:-2", "-af", "atempo=2.0,loudnorm", out_m2], label="32b-speed-scale-loudnorm")
        ffmpeg_decode_check(out_m2)
        p32b = ffprobe_dims_and_streams(out_m2)
        v32b = [s for s in p32b["streams"] if s["codec_type"] == "video"]
        dur_a = float(ffprobe_dims_and_streams(clip_a)["format"]["duration"])
        assert v32b[0]["width"] == 320 and 0.40 * dur_a <= float(p32b["format"]["duration"]) <= 0.65 * dur_a, (dur_a, p32b)
        out_m2_speed = os.path.join(tmp, "out32_setpts_atempo.mp4")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", "setpts=0.5*PTS", "-af", "atempo=2.0", out_m2_speed], label="32b2-setpts-atempo")
        ffmpeg_decode_check(out_m2_speed)
        p32b2 = ffprobe_dims_and_streams(out_m2_speed)
        assert 0.40 * dur_a <= float(p32b2["format"]["duration"]) <= 0.65 * dur_a, (dur_a, p32b2)
        out_m2_vn = os.path.join(tmp, "out32_vn_atempo.mp4")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vn", "-af", "atempo=2.0", out_m2_vn], label="32b3-vn-atempo")
        ffmpeg_decode_check(out_m2_vn)
        p32b3 = ffprobe_dims_and_streams(out_m2_vn)
        assert len([s for s in p32b3["streams"] if s["codec_type"] == "video"]) == 0, p32b3
        assert len([s for s in p32b3["streams"] if s["codec_type"] == "audio"]) == 1, p32b3
        assert 0.40 * dur_a <= float(p32b3["format"]["duration"]) <= 0.65 * dur_a, (dur_a, p32b3)

        # Standalone FLAC duration metadata + B-frame/ELST frame-exactness
        import math
        wav32 = os.path.join(tmp, "in32.wav")
        flac32 = os.path.join(tmp, "out32.flac")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2.0", wav32], check=True)
        run_cmd([XUM, "--ffmpeg", "-i", wav32, "-c:a", "flac", flac32], label="32d-wav-to-flac")
        ffmpeg_decode_check(flac32)
        p_flac = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", flac32], text=True))
        assert 1.8 <= float(p_flac["format"]["duration"]) <= 2.2, p_flac

        bf3_clip = os.path.join(tmp, "clip32_bf3.mp4")
        elst_clip = os.path.join(tmp, "clip32_elst.mp4")
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=3",
            "-c:v", "libx264", "-preset", "fast", "-bf", "3", "-g", "60", "-pix_fmt", "yuv420p", bf3_clip,
        ], check=True)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "0.4", "-i", bf3_clip, "-c", "copy", elst_clip], check=True)
        for tag, src_c in [("bf3", bf3_clip), ("elst", elst_clip)]:
            xp = os.path.join(tmp, f"exact_{tag}_x.png")
            fp = os.path.join(tmp, f"exact_{tag}_f.png")
            run_cmd([XUM, "--ffmpeg", "-y", "-ss", "0.5", "-i", src_c, "-vframes", "1", xp], label=f"32e-{tag}-xum")
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "0.5", "-i", src_c, "-vframes", "1", fp], check=True)
            rx = subprocess.check_output(["ffmpeg", "-v", "error", "-i", xp, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
            rf = subprocess.check_output(["ffmpeg", "-v", "error", "-i", fp, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
            assert len(rx) == len(rf) and len(rx) > 0
            s_abs = 0
            s_sq = 0
            cnt = 0
            for idx_b in range(0, len(rx), 9):
                diff_b = rx[idx_b] - rf[idx_b]
                s_abs += -diff_b if diff_b < 0 else diff_b
                s_sq += diff_b * diff_b
                cnt += 1
            mad_b = s_abs / cnt
            psnr_b = 99.9 if s_sq == 0 else 10.0 * math.log10((255.0 * 255.0) / (s_sq / cnt))
            assert mad_b < 2.0 and psnr_b > 35.0, (tag, mad_b, psnr_b)
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", "reverse,fade=t=in:d=0.3", out_m3], label="32c-reverse-fade")
        ffmpeg_decode_check(out_m3)
        passed += 1

        # 33. Nested multi-hop & post-merge -filter_complex DAG
        out_dag_grid = os.path.join(tmp, "out33_nested_2x2.mp4")
        out_dag_post = os.path.join(tmp, "out33_post_merge.mp4")
        run_cmd([
            XUM, "--ffmpeg",
            "-i", clip_a, "-i", clip_b, "-i", clip_b, "-i", clip_a,
            "-filter_complex", "[0:v][1:v]hstack[top];[2:v][3:v]hstack[bot];[top][bot]vstack[out]",
            "-map", "[out]", out_dag_grid,
        ], label="33a-nested-2x2-dag")
        ffmpeg_decode_check(out_dag_grid)
        v33a = [s for s in ffprobe_dims_and_streams(out_dag_grid)["streams"] if s["codec_type"] == "video"]
        assert v33a[0]["width"] == 1280 and v33a[0]["height"] == 720, v33a
        run_cmd([
            XUM, "--ffmpeg",
            "-i", clip_a, "-i", clip_b,
            "-filter_complex", "[0:v][1:v]hstack[m];[m]scale=320:-2,eq=brightness=0.05[out]",
            "-map", "[out]", out_dag_post,
        ], label="33b-post-merge-dag")
        ffmpeg_decode_check(out_dag_post)
        v33b = [s for s in ffprobe_dims_and_streams(out_dag_post)["streams"] if s["codec_type"] == "video"]
        assert v33b[0]["width"] == 320 and v33b[0]["height"] == 90, v33b
        passed += 1

        # 34. Advanced expressions & scale aspect flags
        out_asp = os.path.join(tmp, "out34_aspect.mp4")
        out_crp = os.path.join(tmp, "out34_crop_expr.mp4")
        out_ov = os.path.join(tmp, "out34_overlay_expr.mp4")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", "scale=320:320:force_original_aspect_ratio=decrease:force_divisible_by=2", out_asp], label="34a-scale-aspect")
        ffmpeg_decode_check(out_asp)
        v34a = [s for s in ffprobe_dims_and_streams(out_asp)["streams"] if s["codec_type"] == "video"]
        assert v34a[0]["width"] == 320 and v34a[0]["height"] == 180, v34a
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-vf", "crop=min(iw,ih):min(iw,ih):(iw-ow)/2:(ih-oh)/2", out_crp], label="34b-crop-expr")
        ffmpeg_decode_check(out_crp)
        v34b = [s for s in ffprobe_dims_and_streams(out_crp)["streams"] if s["codec_type"] == "video"]
        assert v34b[0]["width"] == 360 and v34b[0]["height"] == 360, v34b
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-i", logo_png, "-filter_complex", "overlay=W-w-10:H-h-10", out_ov], label="34c-overlay-expr")
        ffmpeg_decode_check(out_ov)
        passed += 1

        # 35. file:// URI + lavfi testsrc2 + pan=mono w/ video + -c:s mov_text --strict
        out_lavfi2 = os.path.join(tmp, "out35_testsrc2.mp4")
        out_file_mono = os.path.join(tmp, "out35_uri_mono.mp4")
        out_softsub = os.path.join(tmp, "out35_softsub.mp4")
        run_cmd([XUM, "--ffmpeg", "-f", "lavfi", "-i", "testsrc2=duration=1.2:size=320x180", out_lavfi2], label="35a-lavfi-testsrc2")
        ffmpeg_decode_check(out_lavfi2)
        run_cmd([XUM, "--ffmpeg", "-i", "file://" + clip_a, "-vf", "scale=320:-2", "-af", "pan=mono", out_file_mono], label="35b-uri-video-mono")
        ffmpeg_decode_check(out_file_mono)
        mono_info = json.loads(subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,channels", "-of", "json", out_file_mono],
            capture_output=True, text=True, check=True,
        ).stdout)
        aud35 = [s for s in mono_info["streams"] if s["codec_type"] == "audio"]
        assert aud35 and aud35[0]["channels"] == 1, mono_info
        run_cmd([XUM, "--ffmpeg", "--strict", "-i", clip_a, "-i", sub_srt, "-c", "copy", "-c:s", "mov_text", out_softsub], label="35c-softsub-strict")
        ffmpeg_decode_check(out_softsub)
        passed += 1

        # 36. --emit-workflow | xum workflow - round-trip with .flv + multi-stage filter
        out_wf_flv = os.path.join(tmp, "out36_wf.flv")
        p_emit36, _ = run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-t", "1.2", "-vf", "scale=320:-2,reverse", out_wf_flv, "--emit-workflow"], label="36a-emit-wf")
        wf36_run = subprocess.run([XUM, "workflow", "-", "--json"], cwd=ROOT, input=p_emit36.stdout, capture_output=True, text=True)
        assert wf36_run.returncode == 0, wf36_run.stderr
        assert json.loads(wf36_run.stdout)["ok"] is True, wf36_run.stdout
        ffmpeg_decode_check(out_wf_flv)
        v36 = [s for s in ffprobe_dims_and_streams(out_wf_flv)["streams"] if s["codec_type"] == "video"]
        assert v36[0]["width"] == 320 and v36[0]["height"] == 180, v36
        passed += 1

        # 37. xum --ffprobe parity against real ffprobe
        p_fp_json, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height:format=duration", "-of", "json", clip_a], label="37a-ffprobe-json")
        j37 = json.loads(p_fp_json.stdout)
        v37 = [s for s in j37["streams"] if s.get("codec_type") == "video"]
        assert v37 and v37[0]["width"] == 640 and v37[0]["height"] == 360 and float(j37["format"]["duration"]) > 1.5, j37
        p_fp_raw, _ = run_cmd([XUM, "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width", "-of", "default=noprint_wrappers=1:nokey=1", clip_a], label="37b-ffprobe-raw")
        assert p_fp_raw.stdout.strip() == "640", repr(p_fp_raw.stdout)
        p_fp_csv, _ = run_cmd([XUM, "--ffprobe", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", clip_a], label="37c-ffprobe-csv")
        assert p_fp_csv.stdout.strip() == "640,360", repr(p_fp_csv.stdout)
        passed += 1

        # 38. AVI bidirectional remux, Ogg/Opus output, and Fragmented MP4 (-movflags +frag_keyframe+empty_moov)
        clip_nobf = os.path.join(tmp, "clip_nobf.mp4")
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc=duration=1.2:size=320x180:rate=30",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.2",
            "-c:v", "libx264", "-bf", "0", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
            clip_nobf,
        ], check=True)
        out_avi = os.path.join(tmp, "out38.avi")
        out_avi_nb = os.path.join(tmp, "out38_nb.avi")
        out_avi_mp4 = os.path.join(tmp, "out38_back.mp4")
        out_avi_trans = os.path.join(tmp, "out38_trans.mp4")
        run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-c", "copy", out_avi], label="38a-mp4-to-avi")
        ffmpeg_decode_check(out_avi)
        avi_probe = json.loads(run_cmd([XUM, "probe", out_avi, "--json"], label="38b-probe-avi")[0].stdout)
        assert avi_probe.get("format") == "avi", avi_probe
        run_cmd([XUM, "--ffmpeg", "-i", clip_nobf, "-c", "copy", out_avi_nb], label="38c1-nobf-to-avi")
        run_cmd([XUM, "--ffmpeg", "-i", out_avi_nb, "-c", "copy", out_avi_mp4], label="38c2-avi-to-mp4")
        ffmpeg_decode_check(out_avi_mp4)
        run_cmd([XUM, "--ffmpeg", "-i", out_avi, "-vf", "scale=320:-2", out_avi_trans], label="38c3-avi-transcode")
        ffmpeg_decode_check(out_avi_trans)

        out_ogg = os.path.join(tmp, "out38.ogg")
        run_cmd([XUM, "--ffmpeg", "--strict", "-i", clip_a, "-vn", "-c:a", "libopus", out_ogg], label="38d-mp4-to-ogg")
        ffmpeg_decode_check(out_ogg)
        ogg_probe = json.loads(run_cmd([XUM, "probe", out_ogg, "--json"], label="38e-probe-ogg")[0].stdout)
        assert ogg_probe.get("format") == "ogg", ogg_probe

        out_fmp4 = os.path.join(tmp, "out38_fmp4.mp4")
        run_cmd([XUM, "--ffmpeg", "--strict", "-i", clip_a, "-c", "copy", "-movflags", "+frag_keyframe+empty_moov", out_fmp4], label="38f-fmp4")
        ffmpeg_decode_check(out_fmp4)
        with open(out_fmp4, "rb") as f:
            fbytes = f.read()
            assert b"moof" in fbytes and b"mvex" in fbytes, "missing moof/mvex in fmp4"
        passed += 1

        # 39. Dual-pad [v]+[a] -filter_complex + 3-segment pre-filtered concat
        out_dual = os.path.join(tmp, "out39_dual.mp4")
        run_cmd([
            XUM, "--ffmpeg", "-i", clip_a,
            "-filter_complex", "[0:v]scale=320:-2,eq=brightness=0.05[v];[0:a]volume=-3dB,pan=mono[a]",
            "-map", "[v]", "-map", "[a]", out_dual,
        ], label="39a-dual-pad")
        ffmpeg_decode_check(out_dual)
        p39a = json.loads(subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,channels", "-of", "json", out_dual],
            capture_output=True, text=True, check=True,
        ).stdout)
        vs39 = [s for s in p39a["streams"] if s["codec_type"] == "video"]
        as39 = [s for s in p39a["streams"] if s["codec_type"] == "audio"]
        assert vs39 and vs39[0]["width"] == 320 and vs39[0]["height"] == 180, p39a
        assert as39 and as39[0]["channels"] == 1, p39a

        out_cat3 = os.path.join(tmp, "out39_cat3.mp4")
        run_cmd([
            XUM, "--ffmpeg", "-i", clip_a, "-i", clip_b, "-i", clip_a,
            "-filter_complex", "[0:v]scale=320:180[v0];[1:v]scale=320:180[v1];[2:v]scale=320:180[v2];[v0][v1][v2]concat=n=3:v=1:a=0[out]",
            "-map", "[out]", out_cat3,
        ], label="39b-concat3")
        ffmpeg_decode_check(out_cat3)
        v39b = [s for s in ffprobe_dims_and_streams(out_cat3)["streams"] if s["codec_type"] == "video"]
        assert v39b[0]["width"] == 320 and v39b[0]["height"] == 180, v39b

        # Phase 1 semantic ground-truth assertions
        # 1. -n refuses overwrite
        no_over = os.path.join(tmp, "p1_no_overwrite.mp4")
        with open(no_over, "wb") as f:
            f.write(b"EXISTING")
        run_cmd([XUM, "--ffmpeg", "-n", "-i", clip_a, "-c", "copy", no_over], expect_rc=2, label="p1-no-clobber-n")
        with open(no_over, "rb") as f:
            assert f.read() == b"EXISTING"

        # 2. -r 15 downsamples frames
        out_r15 = os.path.join(tmp, "p1_r15.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-r", "15", out_r15], label="p1-r15")
        ffmpeg_decode_check(out_r15)
        r15_probe = json.loads(subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=nb_frames,r_frame_rate", "-of", "json", out_r15],
            text=True,
        ))
        r15_info = r15_probe["streams"][0]
        dur_a_p1 = float(ffprobe_dims_and_streams(clip_a)["format"]["duration"])
        nb_r15 = int(r15_info.get("nb_frames", 0))
        assert int(dur_a_p1 * 12) <= nb_r15 <= int(dur_a_p1 * 18) + 2, r15_info
        assert r15_info.get("r_frame_rate") == "15/1", r15_info

        # 3. -ar 44100 -ac 2 mono->stereo upmix
        mono_w = os.path.join(tmp, "p1_mono.wav")
        up_m4a = os.path.join(tmp, "p1_upmix.m4a")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1.5", "-ac", "1", mono_w], check=True)
        run_cmd([XUM, "--ffmpeg", "-y", "-i", mono_w, "-ar", "44100", "-ac", "2", "-b:a", "96k", up_m4a], label="p1-upmix")
        ffmpeg_decode_check(up_m4a)
        up_probe = json.loads(subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate,channels", "-of", "json", up_m4a],
            text=True,
        ))
        up_st = up_probe["streams"][0]
        assert str(up_st.get("sample_rate")) == "44100" and up_st.get("channels") == 2, up_st

        # 4. -c:v prores_ks -profile:v 2
        out_prks = os.path.join(tmp, "p1_prores_ks.mov")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-t", "0.5", "-c:v", "prores_ks", "-profile:v", "2", out_prks], label="p1-prores-ks")
        ffmpeg_decode_check(out_prks)
        assert ffprobe_dims_and_streams(out_prks)["streams"][0]["codec_name"] == "prores"

        # 5. Wave 7/10 .avif, -vf perspective & VP9 WebM alpha succeed; --strict rejects unsupported filter & non-alpha codec yuva420p
        out_avif = os.path.join(tmp, "p1_out.avif")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-vframes", "1", out_avif], label="p1-avif-still")
        with open(out_avif, "rb") as af:
            avif_hdr = af.read(32)
            assert b"ftypavif" in avif_hdr, avif_hdr
        out_persp = os.path.join(tmp, "p1_persp.mp4")
        run_cmd([XUM, "--ffmpeg", "--strict", "-y", "-i", clip_a, "-t", "0.5", "-vf", "perspective=0:0:640:0:0:360:640:360", out_persp], label="p1-persp-vf")
        ffmpeg_decode_check(out_persp)
        out_vp9_alpha = os.path.join(tmp, "p1_vp9_alpha.webm")
        run_cmd([XUM, "--ffmpeg", "--strict", "-y", "-i", clip_a, "-t", "0.5", "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", out_vp9_alpha], label="p1-vp9-alpha")
        ffmpeg_decode_check(out_vp9_alpha)
        run_cmd([XUM, "--ffmpeg", "--strict", "-y", "-i", clip_a, "-vf", "nonexistent_vf_xyz=1", os.path.join(tmp, "bad_vf.mp4")], expect_rc=2, label="p1-strict-unsup-vf")
        run_cmd([XUM, "--ffmpeg", "--strict", "-y", "-i", clip_a, "-c:v", "libx264", "-pix_fmt", "yuva420p", os.path.join(tmp, "bad_alpha.mp4")], expect_rc=2, label="p1-strict-alpha")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-crf", "bad_num", os.path.join(tmp, "bad_crf.mp4")], expect_rc=2, label="p1-invalid-crf")

        # 6. Spectral RMS ground-truth check for highpass, lowpass & acompressor
        def wav_rms(wpath):
            raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", wpath, "-f", "s16le", "-ac", "1", "-ar", "48000", "-"])
            n = len(raw) // 2
            s = sum((struct.unpack_from("<h", raw, i * 2)[0] / 32768.0) ** 2 for i in range(0, n, 4))
            return (s / max(1, n // 4)) ** 0.5

        s100 = os.path.join(tmp, "p1_s100.wav")
        s100_hp = os.path.join(tmp, "p1_s100_hp.wav")
        s3k = os.path.join(tmp, "p1_s3k.wav")
        s3k_lp = os.path.join(tmp, "p1_s3k_lp.wav")
        s_comp = os.path.join(tmp, "p1_comp.wav")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=100:duration=1.2", s100], check=True)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=3000:duration=1.2", s3k], check=True)
        run_cmd([XUM, "--ffmpeg", "-y", "-i", s100, "-af", "highpass=f=1000", s100_hp], label="p1-highpass-1000")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", s3k, "-af", "lowpass=f=300", s3k_lp], label="p1-lowpass-300")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", s100, "-af", "acompressor", s_comp], label="p1-acompressor")
        ffmpeg_decode_check(s_comp)
        assert wav_rms(s100_hp) < wav_rms(s100) * 0.05, (wav_rms(s100), wav_rms(s100_hp))
        assert wav_rms(s3k_lp) < wav_rms(s3k) * 0.05, (wav_rms(s3k), wav_rms(s3k_lp))

        # 7. -fs 100K budget solver
        out_fs = os.path.join(tmp, "p1_fs100k.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-fs", "100K", out_fs], label="p1-fs-100k")
        ffmpeg_decode_check(out_fs)
        assert os.path.getsize(out_fs) <= 140 * 1024, os.path.getsize(out_fs)
        passed += 1

        # 40. Live RTSP/1.0 TCP Interleaved Pull E2E
        h264_annexb = subprocess.run([
            "ffmpeg", "-v", "error", "-i", clip_a, "-t", "1.2",
            "-c:v", "copy", "-bsf:v", "h264_mp4toannexb", "-f", "h264", "pipe:1",
        ], capture_output=True, check=True).stdout
        raw_nals = [n for n in h264_annexb.split(b"\x00\x00\x00\x01") if n]
        sps_b64 = ""
        pps_b64 = ""
        frames_nals = []
        cur_au = []
        for nal in raw_nals:
            ntype = nal[0] & 0x1F
            if ntype == 7:
                sps_b64 = base64.b64encode(nal).decode("ascii")
            elif ntype == 8:
                pps_b64 = base64.b64encode(nal).decode("ascii")
            elif ntype in (1, 5):
                frames_nals.append(nal)

        if has_loopback:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as rs:
                rs.bind(("127.0.0.1", 0))
                rs.listen(4)
                rtsp_port = rs.getsockname()[1]

                def rtsp_server():
                    try:
                        conn, _ = rs.accept()
                    except OSError:
                        return
                    with conn:
                        conn.settimeout(5.0)
                        sdp_body = (
                            "v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=xum-rtsp-test\r\n"
                            "c=IN IP4 127.0.0.1\r\nt=0 0\r\n"
                            "m=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\n"
                            f"a=fmtp:96 packetization-mode=1; sprop-parameter-sets={sps_b64},{pps_b64}\r\n"
                            "a=control:trackID=0\r\n"
                        ).encode("ascii")
                        buf = b""
                        while True:
                            while b"\r\n\r\n" not in buf:
                                chunk = conn.recv(4096)
                                if not chunk:
                                    return
                                buf += chunk
                            hdr_end = buf.index(b"\r\n\r\n") + 4
                            req_txt = buf[:hdr_end].decode("ascii", errors="replace")
                            buf = buf[hdr_end:]
                            lines = req_txt.splitlines()
                            method = lines[0].split(" ")[0]
                            cseq = "1"
                            for ln in lines[1:]:
                                if ln.lower().startswith("cseq:"):
                                    cseq = ln.split(":", 1)[1].strip()
                            if method == "OPTIONS":
                                conn.sendall(f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\nPublic: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN\r\n\r\n".encode("ascii"))
                            elif method == "DESCRIBE":
                                conn.sendall((
                                    f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n"
                                    f"Content-Base: rtsp://127.0.0.1:{rtsp_port}/live/\r\n"
                                    f"Content-Type: application/sdp\r\nContent-Length: {len(sdp_body)}\r\n\r\n"
                                ).encode("ascii") + sdp_body)
                            elif method == "SETUP":
                                conn.sendall((
                                    f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n"
                                    "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\nSession: XUMTEST\r\n\r\n"
                                ).encode("ascii"))
                            elif method == "PLAY":
                                conn.sendall(f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\nSession: XUMTEST\r\nRange: npt=0.000-\r\n\r\n".encode("ascii"))
                                seq = 1
                                ts = 0
                                for nal in frames_nals[:30]:
                                    if len(nal) <= 1300:
                                        rtp_hdr = struct.pack(">BBHII", 0x80, 0x80 | 96, seq, ts, 0x12345678)
                                        pkt = rtp_hdr + nal
                                        conn.sendall(struct.pack(">BBH", 0x24, 0, len(pkt)) + pkt)
                                        seq = (seq + 1) & 0xFFFF
                                    else:
                                        nal_hdr = nal[0]
                                        f_nri = nal_hdr & 0xE0
                                        ntype = nal_hdr & 0x1F
                                        payload = nal[1:]
                                        off = 0
                                        while off < len(payload):
                                            end = min(off + 1200, len(payload))
                                            is_start = 0x80 if off == 0 else 0
                                            is_end = 0x40 if end == len(payload) else 0
                                            fu_ind = f_nri | 28
                                            fu_hdr = is_start | is_end | ntype
                                            marker = 0x80 if end == len(payload) else 0
                                            rtp_hdr = struct.pack(">BBHII", 0x80, marker | 96, seq, ts, 0x12345678)
                                            pkt = rtp_hdr + bytes([fu_ind, fu_hdr]) + payload[off:end]
                                            conn.sendall(struct.pack(">BBH", 0x24, 0, len(pkt)) + pkt)
                                            seq = (seq + 1) & 0xFFFF
                                            off = end
                                    ts += 3000
                                break
                            elif method == "TEARDOWN":
                                conn.sendall(f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n\r\n".encode("ascii"))
                                return

                t_srv = threading.Thread(target=rtsp_server, daemon=True)
                t_srv.start()
                out_rtsp = os.path.join(tmp, "out40_rtsp.mp4")
                run_cmd([XUM, "--ffmpeg", "-i", f"rtsp://127.0.0.1:{rtsp_port}/live", "-c", "copy", "-t", "1.0", out_rtsp], label="40-rtsp-pull")
                t_srv.join(timeout=3.0)
                ffmpeg_decode_check(out_rtsp)
                v40 = [s for s in ffprobe_dims_and_streams(out_rtsp)["streams"] if s["codec_type"] == "video"]
                assert v40 and v40[0]["width"] == 640 and v40[0]["height"] == 360, v40
        else:
            run_cmd([XUM, "--ffmpeg", "-i", "rtsp://127.0.0.1:8554/live", "-c", "copy", "-t", "1.0", os.path.join(tmp, "out40_dry.mp4"), "--dry-run"], label="40-rtsp-dry")
        passed += 1

        # 41. Explicit Color Metadata (-color_primaries bt709 -color_trc bt709 -colorspace bt709)
        out_col = os.path.join(tmp, "out41_bt709.mp4")
        run_cmd([
            XUM, "--ffmpeg", "--strict", "-i", clip_a, "-c", "copy",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv",
            out_col,
        ], label="41-color-bt709")
        ffmpeg_decode_check(out_col)
        cinfo = json.loads(subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=color_primaries,color_transfer,color_space", "-select_streams", "v:0", "-of", "json", out_col],
            capture_output=True, text=True, check=True,
        ).stdout)["streams"][0]
        assert cinfo.get("color_primaries") == "bt709" and cinfo.get("color_transfer") == "bt709" and cinfo.get("color_space") == "bt709", cinfo
        passed += 1

        # 42. Persistent Warm-Context Streamable HTTP MCP Throughput Sanity Check
        if has_loopback:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as ps:
                ps.bind(("127.0.0.1", 0))
                mcp_port = ps.getsockname()[1]
            http_p = subprocess.Popen(
                [XUM, "serve", "--mcp-http", f"127.0.0.1:{mcp_port}", "--profile", "agent"],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            try:
                for _ in range(40):
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{mcp_port}/health", timeout=0.5) as r:
                            if r.status == 200:
                                break
                    except Exception:
                        time.sleep(0.05)
                for idx in range(5):
                    pl = json.dumps({"jsonrpc": "2.0", "id": idx + 1, "method": "tools/call", "params": {"name": "xum_ffprobe", "arguments": {"input": clip_a}}}).encode("utf-8")
                    rq = urllib.request.Request(f"http://127.0.0.1:{mcp_port}/mcp", data=pl, headers={"Content-Type": "application/json"}, method="POST")
                    with urllib.request.urlopen(rq, timeout=5) as r:
                        assert r.status == 200
                        rj = json.loads(r.read().decode("utf-8"))
                        assert "streams" in rj["result"]["content"][0]["text"], rj
            finally:
                http_p.terminate()
                http_p.wait(timeout=5)
        else:
            stdio_lines = "\n".join(
                json.dumps({"jsonrpc": "2.0", "id": idx + 1, "method": "tools/call", "params": {"name": "xum_ffprobe", "arguments": {"input": clip_a}}})
                for idx in range(3)
            ) + "\n"
            sp_mcp = subprocess.run([XUM, "serve", "--mcp", "--profile", "agent"], cwd=ROOT, input=stdio_lines, capture_output=True, text=True, check=True)
            for ln in sp_mcp.stdout.strip().splitlines():
                rj = json.loads(ln)
                assert "streams" in rj["result"]["content"][0]["text"], rj
        passed += 1

        # 43. Phase 2 Semantic Ground-Truth Suite
        import xml.etree.ElementTree as ET

        # 43.1 Image sequence output (PNG & JPEG) with -vf fps=2 -start_number 10
        seq_pat = os.path.join(tmp, "p2_seq_%03d.png")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-vf", "fps=2", "-start_number", "10", seq_pat], label="p2-seq-out-png")
        assert os.path.exists(os.path.join(tmp, "p2_seq_010.png")) and os.path.exists(os.path.join(tmp, "p2_seq_011.png"))
        assert png_dims(os.path.join(tmp, "p2_seq_010.png")) == (640, 360)

        jseq_pat = os.path.join(tmp, "p2_jseq_%04d.jpg")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-vf", "fps=2", "-vframes", "3", jseq_pat], label="p2-seq-out-jpg")
        assert all(os.path.exists(os.path.join(tmp, f"p2_jseq_000{k}.jpg")) for k in (1, 2, 3))

        # 43.2 Image sequence input -> MP4
        seq_mp4 = os.path.join(tmp, "p2_from_seq.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-framerate", "10", "-start_number", "10", "-i", seq_pat, "-c:v", "libx264", seq_mp4], label="p2-seq-in")
        ffmpeg_decode_check(seq_mp4)
        sp_info = json.loads(subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,nb_frames,r_frame_rate", "-of", "json", seq_mp4],
            text=True,
        ))["streams"][0]
        seq_cnt = len([fn for fn in os.listdir(tmp) if fn.startswith("p2_seq_") and fn.endswith(".png")])
        assert sp_info["codec_name"] == "h264" and sp_info["r_frame_rate"] == "10/1" and int(sp_info["nb_frames"]) == seq_cnt, (sp_info, seq_cnt)

        # 43.3 -loop 1 static image + audio & -t duration
        p2_aud = os.path.join(tmp, "p2_bgm.wav")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=520:duration=1.4", p2_aud], check=True)
        still_mp4 = os.path.join(tmp, "p2_still_audio.mp4")
        run_cmd([
            XUM, "--ffmpeg", "-y", "-loop", "1", "-framerate", "15",
            "-i", os.path.join(tmp, "p2_seq_010.png"), "-i", p2_aud,
            "-c:v", "libx264", "-c:a", "aac", "-shortest", still_mp4,
        ], label="p2-still-loop-audio")
        ffmpeg_decode_check(still_mp4)
        st_pr = json.loads(subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name:format=duration", "-of", "json", still_mp4],
            text=True,
        ))
        assert [s["codec_name"] for s in st_pr["streams"]] == ["h264", "aac"], st_pr
        assert abs(float(st_pr["format"]["duration"]) - 1.4) <= 0.35, st_pr

        still_t1 = os.path.join(tmp, "p2_still_t1.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-loop", "1", "-i", os.path.join(tmp, "p2_seq_010.png"), "-t", "1.0", still_t1], label="p2-still-t1")
        ffmpeg_decode_check(still_t1)

        # 43.4 rawvideo out & in (rgb24 + yuv420p) via pipes
        raw_rgb_p = subprocess.run(
            [XUM, "--ffmpeg", "-y", "-i", clip_a, "-vf", "scale=160:90", "-vframes", "5", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
            capture_output=True, check=True,
        )
        assert len(raw_rgb_p.stdout) == 5 * 160 * 90 * 3, len(raw_rgb_p.stdout)
        assert len(set(raw_rgb_p.stdout[:1024])) > 4

        raw_yuv_p = subprocess.run(
            [XUM, "--ffmpeg", "-y", "-i", clip_a, "-vf", "scale=160:90", "-vframes", "5", "-f", "rawvideo", "-pix_fmt", "yuv420p", "pipe:1"],
            capture_output=True, check=True,
        )
        assert len(raw_yuv_p.stdout) == 5 * 160 * 90 * 3 // 2, len(raw_yuv_p.stdout)

        from_raw = os.path.join(tmp, "p2_from_raw.mp4")
        subprocess.run(
            [XUM, "--ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "160x90", "-r", "10", "-i", "pipe:0", "-c:v", "libx264", from_raw],
            input=raw_rgb_p.stdout, capture_output=True, check=True,
        )
        ffmpeg_decode_check(from_raw)
        fr_st = json.loads(subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,nb_frames,r_frame_rate", "-of", "json", from_raw],
            text=True,
        ))["streams"][0]
        assert fr_st["width"] == 160 and fr_st["height"] == 90 and int(fr_st["nb_frames"]) == 5 and fr_st["r_frame_rate"] == "10/1", fr_st

        # 43.5 image2pipe out & in via pipe
        i2p_png = subprocess.run(
            [XUM, "--ffmpeg", "-y", "-i", clip_a, "-vf", "scale=160:90", "-vframes", "4", "-f", "image2pipe", "-vcodec", "png", "pipe:1"],
            capture_output=True, check=True,
        )
        assert i2p_png.stdout.startswith(b"\x89PNG") and i2p_png.stdout.count(b"IEND") == 4, len(i2p_png.stdout)

        from_i2p = os.path.join(tmp, "p2_from_i2p.mp4")
        subprocess.run(
            [XUM, "--ffmpeg", "-y", "-f", "image2pipe", "-framerate", "8", "-i", "pipe:0", "-c:v", "libx264", from_i2p],
            input=i2p_png.stdout, capture_output=True, check=True,
        )
        ffmpeg_decode_check(from_i2p)
        i2p_st = json.loads(subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,nb_frames", "-of", "json", from_i2p],
            text=True,
        ))["streams"][0]
        assert i2p_st["width"] == 160 and i2p_st["height"] == 90 and int(i2p_st["nb_frames"]) == 4, i2p_st

        # 43.6 Raw bitstream extraction (Annex-B H.264, Annex-B HEVC, ADTS AAC)
        p2_h264_mp4 = os.path.join(tmp, "p2_h264_src.mp4")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", clip_a, "-t", "0.8", "-c:v", "libx264", "-c:a", "aac", p2_h264_mp4], check=True)
        out_h264 = os.path.join(tmp, "p2_es.h264")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", p2_h264_mp4, "-c:v", "copy", "-f", "h264", out_h264], label="p2-es-h264")
        with open(out_h264, "rb") as f:
            assert f.read(4) == b"\x00\x00\x00\x01"
        ffmpeg_decode_check(out_h264)

        out_h265 = os.path.join(tmp, "p2_es.h265")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-c:v", "copy", "-bsf:v", "hevc_mp4toannexb", "-f", "hevc", out_h265], label="p2-es-h265")
        with open(out_h265, "rb") as f:
            assert f.read(4) == b"\x00\x00\x00\x01"
        ffmpeg_decode_check(out_h265)

        out_aac = os.path.join(tmp, "p2_es.aac")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", p2_h264_mp4, "-vn", "-c:a", "copy", "-f", "adts", out_aac], label="p2-es-adts")
        with open(out_aac, "rb") as f:
            hdr = f.read(2)
            assert hdr[0] == 0xFF and (hdr[1] & 0xF0) == 0xF0, hdr
        ffmpeg_decode_check(out_aac)

        # 43.7 MKV soft subtitles (S_TEXT/UTF8 & S_TEXT/ASS) + FFmpeg roundtrip extraction
        p2_srt = os.path.join(tmp, "p2_sub.srt")
        with open(p2_srt, "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,200 --> 00:00:00,900\nPhase 2 Subtitle Line\n\n2\n00:00:01,000 --> 00:00:01,500\nSecond MKV Cue\n")
        subbed_mkv = os.path.join(tmp, "p2_subbed.mkv")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-i", p2_srt, "-c", "copy", "-c:s", "srt", subbed_mkv], label="p2-mkv-srt")
        ffmpeg_decode_check(subbed_mkv)
        mkv_sinfo = json.loads(subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name", "-of", "json", subbed_mkv],
            text=True,
        ))["streams"]
        assert any(s["codec_type"] == "subtitle" and s["codec_name"] == "subrip" for s in mkv_sinfo), mkv_sinfo
        ext_srt = os.path.join(tmp, "p2_extracted.srt")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", subbed_mkv, "-map", "0:s:0", ext_srt], check=True)
        with open(ext_srt, "r", encoding="utf-8") as f:
            ext_txt = f.read()
        assert "Phase 2 Subtitle Line" in ext_txt and "Second MKV Cue" in ext_txt, ext_txt

        subbed_ass_mkv = os.path.join(tmp, "p2_subbed_ass.mkv")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-i", p2_srt, "-c", "copy", "-c:s", "ass", subbed_ass_mkv], label="p2-mkv-ass")
        ffmpeg_decode_check(subbed_ass_mkv)

        # 43.8 -progress pipe:1 stdout key=value contract
        prog_mp4 = os.path.join(tmp, "p2_prog.mp4")
        prog_run = subprocess.run(
            [XUM, "--ffmpeg", "-y", "-progress", "pipe:1", "-i", clip_a, "-c:v", "libx264", "-t", "0.8", prog_mp4],
            capture_output=True, text=True, check=True,
        )
        prog_lines = [ln.strip() for ln in prog_run.stdout.splitlines() if ln.strip()]
        assert all("=" in ln for ln in prog_lines), prog_lines
        assert prog_lines[-1] == "progress=end", prog_lines
        kv = dict(ln.split("=", 1) for ln in prog_lines if "=" in ln)
        assert int(kv["total_size"]) == os.path.getsize(prog_mp4) and int(kv["frame"]) > 0, kv

        # 43.9 ffprobe -show_packets, -show_frames, -count_packets/-count_frames, -of xml
        pkts_j = json.loads(subprocess.check_output(
            [XUM, "--ffprobe", "-v", "error", "-show_packets", "-select_streams", "v:0", "-read_intervals", "%+#5", "-of", "json", clip_a],
            text=True,
        ))
        assert len(pkts_j.get("packets", [])) == 5 and pkts_j["packets"][0]["flags"] == "K_", pkts_j

        frms_j = json.loads(subprocess.check_output(
            [XUM, "--ffprobe", "-v", "error", "-show_frames", "-select_streams", "v:0", "-read_intervals", "%+#5", "-of", "json", clip_a],
            text=True,
        ))
        frms = frms_j.get("frames", [])
        assert len(frms) == 5 and frms[0]["key_frame"] == 1 and frms[0]["pict_type"] == "I", frms
        assert all(frms[i]["pts"] <= frms[i + 1]["pts"] for i in range(len(frms) - 1)), frms

        xml_out = subprocess.check_output(
            [XUM, "--ffprobe", "-v", "error", "-show_streams", "-show_format", "-count_packets", "-count_frames", "-of", "xml", clip_a],
            text=True,
        )
        root = ET.fromstring(xml_out)
        assert root.tag == "ffprobe" and root.find("streams/stream") is not None and root.find("format") is not None
        assert "nb_read_packets" in root.find("streams/stream").attrib

        xml_pkts = subprocess.check_output(
            [XUM, "--ffprobe", "-v", "error", "-show_packets", "-read_intervals", "%+#3", "-of", "xml", clip_a],
            text=True,
        )
        root_p = ET.fromstring(xml_pkts)
        assert len(root_p.findall("packets/packet")) == 3
        passed += 1

        # Group 44 (Phase 3): -fs hard cap, -itsoffset, local HLS, -pattern_type glob,
        # arbitrary GPU rotate=PI/4, parametric EQ + acrossfade, zoompan, and real-world fixtures
        import math as _math

        # 44.1 -fs byte cap on both -c copy and transcode
        fs_copy = os.path.join(tmp, "p3_fs_copy.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-c", "copy", "-fs", "40K", fs_copy], label="p3-fs-copy")
        assert 0 < os.path.getsize(fs_copy) <= 40 * 1024, os.path.getsize(fs_copy)
        ffmpeg_decode_check(fs_copy)

        fs_trans = os.path.join(tmp, "p3_fs_trans.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_1080, "-t", "1.5", "-c:v", "libx264", "-fs", "80K", fs_trans], label="p3-fs-trans")
        assert 0 < os.path.getsize(fs_trans) <= 80 * 1024, os.path.getsize(fs_trans)
        ffmpeg_decode_check(fs_trans)

        # 44.2 -itsoffset on single-input copy and 2-input A/V mux
        its_single = os.path.join(tmp, "p3_its1.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-itsoffset", "0.5", "-i", clip_a, "-t", "0.8", "-c", "copy", its_single], label="p3-its-single")
        ffmpeg_decode_check(its_single)
        for tool_bin in ("ffprobe", XUM):
            cmd = [tool_bin] + (["--ffprobe"] if tool_bin == XUM else []) + ["-v", "error", "-show_streams", "-of", "json", its_single]
            st_l = json.loads(subprocess.check_output(cmd, text=True))["streams"]
            assert abs(float(st_l[0]["start_time"]) - 0.5) < 0.08, (tool_bin, st_l[0])

        its_mux = os.path.join(tmp, "p3_its_mux.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-itsoffset", "0.4", "-i", audio_m4a, "-map", "0:v", "-map", "1:a", "-c", "copy", "-shortest", its_mux], label="p3-its-mux")
        ffmpeg_decode_check(its_mux)
        its_mux_st = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", its_mux], text=True))["streams"]
        ast_m = [s for s in its_mux_st if s["codec_type"] == "audio"][0]
        assert abs(float(ast_m["start_time"]) - 0.4) < 0.08, ast_m

        # 44.3 Local HLS .m3u8 input (master -> variant -> .ts segments)
        hls_dir = os.path.join(tmp, "p3_hls_in")
        os.makedirs(hls_dir, exist_ok=True)
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-i", clip_a, "-c", "copy",
            "-hls_time", "0.6", "-hls_list_size", "0",
            "-hls_segment_filename", os.path.join(hls_dir, "seg_%03d.ts"),
            os.path.join(hls_dir, "stream.m3u8"),
        ], check=True)
        master_m3u8 = os.path.join(hls_dir, "master.m3u8")
        with open(master_m3u8, "w", encoding="utf-8") as mf:
            mf.write("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000\nstream.m3u8\n")
        hls_mp4 = os.path.join(tmp, "p3_hls_out.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", master_m3u8, "-c", "copy", hls_mp4], label="p3-local-hls")
        ffmpeg_decode_check(hls_mp4)
        hls_info = ffprobe_dims_and_streams(hls_mp4)
        assert hls_info["streams"][0]["width"] == 640 and float(hls_info["format"]["duration"]) > 1.5, hls_info

        # 44.4 -pattern_type glob image sequence input
        glob_dir = os.path.join(tmp, "p3_glob")
        os.makedirs(glob_dir, exist_ok=True)
        for gi in range(1, 6):
            shutil.copyfile(in_png, os.path.join(glob_dir, f"g_{gi:02d}.png"))
        glob_mp4 = os.path.join(tmp, "p3_glob.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-framerate", "10", "-pattern_type", "glob", "-i", os.path.join(glob_dir, "g_*.png"), glob_mp4], label="p3-glob-seq")
        ffmpeg_decode_check(glob_mp4)
        g_st = json.loads(subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-select_streams", "v:0", "-of", "json", glob_mp4], text=True
        ))["streams"][0]
        assert int(g_st["nb_frames"]) == 5 and g_st["r_frame_rate"] == "10/1", g_st

        # 44.5 Arbitrary-angle GPU -vf rotate=PI/4 with --strict & pixel-truth verification
        rot_src_png = os.path.join(tmp, "p3_half_wb.png")
        rot_src_mp4 = os.path.join(tmp, "p3_half_wb.mp4")
        W_r, H_r = 160, 160
        raw_wb = (b"\xff\xff\xff" * (W_r * (H_r // 2))) + (b"\x00\x00\x00" * (W_r * (H_r // 2)))
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W_r}x{H_r}", "-i", "-", rot_src_png], input=raw_wb, check=True)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", rot_src_png, "-t", "0.4", "-r", "10", "-pix_fmt", "yuv420p", rot_src_mp4], check=True)
        rot_out_mp4 = os.path.join(tmp, "p3_rot45.mp4")
        run_cmd([XUM, "--ffmpeg", "--strict", "-y", "-i", rot_src_mp4, "-vf", "rotate=PI/4", rot_out_mp4], label="p3-rot45")
        ffmpeg_decode_check(rot_out_mp4)
        rot_frm = subprocess.check_output(["ffmpeg", "-v", "error", "-i", rot_out_mp4, "-vframes", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
        assert len(rot_frm) >= W_r * H_r * 3
        def patch_luma(buf, w, px, py):
            vals = []
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    o = ((py + dy) * w + (px + dx)) * 3
                    vals.append((buf[o] + buf[o + 1] + buf[o + 2]) / 3.0)
            return sum(vals) / len(vals)
        corner_tl = patch_luma(rot_frm, W_r, 4, 4)
        quad_ur = patch_luma(rot_frm, W_r, 120, 40)
        quad_ll = patch_luma(rot_frm, W_r, 40, 120)
        assert corner_tl < 35.0, f"expected black rotated corner, got {corner_tl}"
        assert quad_ur > 180.0 and quad_ll < 45.0, f"expected 45deg CW white->UR ({quad_ur}), black->LL ({quad_ll})"

        # 44.6 Parametric Audio DSP (equalizer, bandpass) & acrossfade
        sr_t = 48000
        dur_t = 1.0
        n_t = int(sr_t * dur_t)
        dual_pcm = bytearray()
        for si in range(n_t):
            tt = si / sr_t
            val = 0.35 * _math.sin(2.0 * _math.pi * 200.0 * tt) + 0.35 * _math.sin(2.0 * _math.pi * 2000.0 * tt)
            iv = max(-32767, min(32767, int(val * 32767.0)))
            dual_pcm += struct.pack("<h", iv)
        dual_wav = os.path.join(tmp, "p3_dual.wav")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "s16le", "-ar", str(sr_t), "-ac", "1", "-i", "-", dual_wav], input=bytes(dual_pcm), check=True)

        def goertzel_db(wpath, target_hz):
            raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", wpath, "-f", "s16le", "-ar", str(sr_t), "-ac", "1", "-"])
            samps = [struct.unpack_from("<h", raw, i * 2)[0] / 32768.0 for i in range(len(raw) // 2)]
            # Skip initial 0.15s filter transient
            samps = samps[int(sr_t * 0.15):]
            w = 2.0 * _math.pi * target_hz / sr_t
            coeff = 2.0 * _math.cos(w)
            q1 = q2 = 0.0
            for x in samps:
                q0 = coeff * q1 - q2 + x
                q2, q1 = q1, q0
            mag2 = max(1e-12, (q1 * q1 + q2 * q2 - q1 * q2 * coeff) / (len(samps) * len(samps)))
            return 10.0 * _math.log10(mag2)

        e200_src = goertzel_db(dual_wav, 200.0)
        e2k_src = goertzel_db(dual_wav, 2000.0)
        eq_wav = os.path.join(tmp, "p3_eq.wav")
        bp_wav = os.path.join(tmp, "p3_bp.wav")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", dual_wav, "-af", "equalizer=f=2000:t=q:w=2:g=-18", eq_wav], label="p3-eq-cut")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", dual_wav, "-af", "bandpass=f=2000:t=h:w=300", bp_wav], label="p3-bandpass")
        e200_eq = goertzel_db(eq_wav, 200.0)
        e2k_eq = goertzel_db(eq_wav, 2000.0)
        assert (e2k_src - e2k_eq) > 12.0 and abs(e200_eq - e200_src) < 2.5, (e200_src, e200_eq, e2k_src, e2k_eq)
        e200_bp = goertzel_db(bp_wav, 200.0)
        e2k_bp = goertzel_db(bp_wav, 2000.0)
        assert (e2k_bp - e200_bp) > 14.0, (e200_bp, e2k_bp)

        xf_a = os.path.join(tmp, "p3_xfa.wav")
        xf_b = os.path.join(tmp, "p3_xfb.wav")
        xf_out = os.path.join(tmp, "p3_xfout.wav")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1.0", xf_a], check=True)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=660:duration=1.0", xf_b], check=True)
        run_cmd([XUM, "--ffmpeg", "-y", "-i", xf_a, "-i", xf_b, "-filter_complex", "[0:a][1:a]acrossfade=d=0.4", xf_out], label="p3-acrossfade")
        ffmpeg_decode_check(xf_out)
        xf_dur = float(ffprobe_dims_and_streams(xf_out)["format"]["duration"])
        assert abs(xf_dur - 1.6) < 0.08, xf_dur

        # 44.7 Static-image zoompan
        zp_out = os.path.join(tmp, "p3_zp.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", in_png, "-vf", "zoompan=z='min(zoom+0.02,1.4)':d=16:s=320x180:fps=8", zp_out], label="p3-zoompan")
        ffmpeg_decode_check(zp_out)
        zp_st = json.loads(subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-select_streams", "v:0", "-of", "json", zp_out], text=True
        ))["streams"][0]
        assert zp_st["width"] == 320 and zp_st["height"] == 180 and int(zp_st["nb_frames"]) == 16 and zp_st["r_frame_rate"] == "8/1", zp_st
        zp_raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", zp_out, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
        fbytes = 320 * 180 * 3
        zp_diff = sum(abs(zp_raw[k] - zp_raw[15 * fbytes + k]) for k in range(0, fbytes, 37))
        assert zp_diff > 5000, f"expected zoom change between frame 0 and 15, got diff={zp_diff}"

        # 44.8 Complex real-world fixtures: tkhd 90deg rotate, VFR MP4, multi-track/chapter MKV, non-zero PTS TS
        tk_rot_in = os.path.join(tmp, "p3_tk90.mp4")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-display_rotation:v:0", "-90", "-i", clip_a, "-t", "0.6", "-c", "copy", tk_rot_in], check=True)
        tk_copy = os.path.join(tmp, "p3_tk90_copy.mp4")
        tk_auto = os.path.join(tmp, "p3_tk90_auto.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", tk_rot_in, "-c", "copy", tk_copy], label="p3-tk90-copy")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", tk_rot_in, tk_auto], label="p3-tk90-autorot")
        ffmpeg_decode_check(tk_copy)
        ffmpeg_decode_check(tk_auto)
        for tb in ("ffprobe", XUM):
            cmd = [tb] + (["--ffprobe"] if tb == XUM else []) + ["-v", "error", "-show_streams", "-select_streams", "v:0", "-of", "json", tk_copy]
            vst_c = json.loads(subprocess.check_output(cmd, text=True))["streams"][0]
            assert any(sd.get("rotation") == -90 for sd in vst_c.get("side_data_list", [])), (tb, vst_c)
        vst_a = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-select_streams", "v:0", "-of", "json", tk_auto], text=True))["streams"][0]
        assert vst_a["width"] == 360 and vst_a["height"] == 640 and not vst_a.get("side_data_list"), vst_a
        tk_noauto = os.path.join(tmp, "p3_tk90_noauto.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-noautorotate", "-i", tk_rot_in, tk_noauto], label="p3-tk90-noautorot")
        ffmpeg_decode_check(tk_noauto)
        vst_na = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-select_streams", "v:0", "-of", "json", tk_noauto], text=True))["streams"][0]
        assert vst_na["width"] == 640 and vst_na["height"] == 360, vst_na

        vfr_in = os.path.join(tmp, "p3_vfr.mp4")
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-i", clip_a, "-t", "0.8",
            "-vf", "setpts='N*0.03+0.02*sin(N)'", "-fps_mode", "vfr", "-an", vfr_in,
        ], check=True)
        vfr_out = os.path.join(tmp, "p3_vfr_out.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", vfr_in, "-c:v", "libx264", vfr_out], label="p3-vfr")
        ffmpeg_decode_check(vfr_out)

        ffmeta = os.path.join(tmp, "p3_chap.ffmeta")
        with open(ffmeta, "w", encoding="utf-8") as mf:
            mf.write(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=600\ntitle=Intro\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=600\nEND=1400\ntitle=Main\n")
        c_srt2 = os.path.join(tmp, "p3_sub2.srt")
        with open(c_srt2, "w", encoding="utf-8") as sf:
            sf.write("1\n00:00:00,100 --> 00:00:00,800\nTrack Two\n")
        complex_mkv = os.path.join(tmp, "p3_complex.mkv")
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-i", clip_a, "-i", audio_m4a, "-i", p2_srt, "-i", c_srt2, "-i", ffmeta, "-map_metadata", "4",
            "-map", "0:v", "-map", "0:a", "-map", "1:a", "-map", "2:s", "-map", "3:s", "-c", "copy", "-t", "1.4",
            complex_mkv,
        ], check=True)
        xp_c = json.loads(subprocess.check_output(
            [XUM, "--ffprobe", "-v", "error", "-show_streams", "-show_chapters", "-of", "json", complex_mkv], text=True
        ))
        assert len(xp_c["streams"]) == 5 and len(xp_c["chapters"]) == 2, xp_c
        complex_copy = os.path.join(tmp, "p3_complex_copy.mkv")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", complex_mkv, "-c", "copy", complex_copy], label="p3-complex-mkv")
        ffmpeg_decode_check(complex_copy)
        ff_cc = json.loads(subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-show_chapters", "-of", "json", complex_copy], text=True
        ))
        assert len(ff_cc["streams"]) == 5 and len(ff_cc["chapters"]) == 2, ff_cc

        nz_ts = os.path.join(tmp, "p3_nz.ts")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", clip_a, "-t", "1.2", "-c", "copy", "-output_ts_offset", "15", nz_ts], check=True)
        nz_mp4 = os.path.join(tmp, "p3_nz.mp4")
        nz_trim = os.path.join(tmp, "p3_nz_trim.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", nz_ts, "-c", "copy", nz_mp4], label="p3-nz-ts-copy")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", nz_ts, "-ss", "0.3", "-t", "0.6", "-c", "copy", nz_trim], label="p3-nz-ts-trim")
        ffmpeg_decode_check(nz_mp4)
        ffmpeg_decode_check(nz_trim)
        passed += 1

        # 45. Phase 4 Frontier Parity Suite (WebP/APNG + Alpha, Per-Frame Dyn Expr, DASH Pull, UDP TS Push/Pull, 10-min Long Stream)
        # 45.1 WebP (still & animated), APNG, and RGBA Alpha preservation under --strict
        import zlib
        wp_anim = os.path.join(tmp, "p4_anim.webp")
        wp_still = os.path.join(tmp, "p4_still.webp")
        ap_anim = os.path.join(tmp, "p4_anim.apng")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-t", "0.5", "-vf", "fps=6,scale=160:-2", wp_anim], label="p4-webp-anim")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-vframes", "1", "-vf", "scale=160:-2", wp_still], label="p4-webp-still")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-t", "0.5", "-vf", "fps=6,scale=160:-2", ap_anim], label="p4-apng-anim")

        wp_probe_ff = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", wp_anim], text=True))
        wp_probe_xm = json.loads(subprocess.check_output([XUM, "--ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", wp_anim], text=True))
        assert wp_probe_ff["format"]["format_name"] == "webp_anim", wp_probe_ff
        assert wp_probe_xm["streams"][0]["codec_name"] == "webp" and wp_probe_xm["streams"][0]["width"] == 160, wp_probe_xm
        wp_raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", wp_anim, "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgba", "-"])
        assert len(wp_raw) >= 3 * 160 * 90 * 4, len(wp_raw)

        ws_probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", wp_still], text=True))
        assert ws_probe["streams"][0]["codec_name"] == "webp" and ws_probe["streams"][0]["width"] == 160, ws_probe
        subprocess.run(["ffmpeg", "-v", "error", "-i", wp_still, "-f", "null", "-"], check=True)

        ap_probe_ff = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", ap_anim], text=True))
        ap_probe_xm = json.loads(subprocess.check_output([XUM, "--ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", ap_anim], text=True))
        assert ap_probe_ff["format"]["format_name"] == "apng", ap_probe_ff
        assert ap_probe_xm["streams"][0]["codec_name"] == "apng" and ap_probe_xm["streams"][0]["width"] == 160, ap_probe_xm
        ap_raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", ap_anim, "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgba", "-"])
        assert len(ap_raw) >= 3 * 160 * 90 * 4, len(ap_raw)

        def write_rgba_png(path, w, h, top_rgb, bot_rgb):
            def pchk(tag, body):
                return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)
            rows = bytearray()
            for y in range(h):
                rows.append(0)
                r, g, b, a = (top_rgb if y < h // 2 else bot_rgb)
                rows.extend(bytes([r, g, b, a]) * w)
            ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
            with open(path, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\n" + pchk(b"IHDR", ihdr) + pchk(b"IDAT", zlib.compress(bytes(rows))) + pchk(b"IEND", b""))

        aw, ah = 32, 24
        write_rgba_png(os.path.join(tmp, "p4_a_01.png"), aw, ah, (220, 20, 20, 0), (220, 20, 20, 255))
        write_rgba_png(os.path.join(tmp, "p4_a_02.png"), aw, ah, (20, 200, 20, 0), (20, 200, 20, 255))
        wp_alpha = os.path.join(tmp, "p4_alpha.webp")
        ap_alpha = os.path.join(tmp, "p4_alpha.apng")
        run_cmd([XUM, "--ffmpeg", "--strict", "-y", "-framerate", "4", "-i", os.path.join(tmp, "p4_a_%02d.png"), "-pix_fmt", "rgba", wp_alpha], label="p4-webp-alpha")
        run_cmd([XUM, "--ffmpeg", "--strict", "-y", "-framerate", "4", "-i", os.path.join(tmp, "p4_a_%02d.png"), "-pix_fmt", "rgba", ap_alpha], label="p4-apng-alpha")
        for alpha_out in (wp_alpha, ap_alpha):
            raw_al = subprocess.check_output(["ffmpeg", "-v", "error", "-i", alpha_out, "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgba", "-"])
            fbytes = aw * ah * 4
            assert len(raw_al) == 2 * fbytes, (alpha_out, len(raw_al))
            for f_i in (0, 1):
                top_a = raw_al[f_i * fbytes + (2 * aw + aw // 2) * 4 + 3]
                bot_a = raw_al[f_i * fbytes + ((ah - 3) * aw + aw // 2) * 4 + 3]
                assert top_a == 0 and bot_a == 255, (alpha_out, f_i, top_a, bot_a)

        # 45.2 Per-frame dynamic expressions: dynamic crop(t), dynamic overlay(t) + enable=between(t,...), dynamic rotate(t)
        split_vid = os.path.join(tmp, "p4_split.mp4")
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=#f01414:s=160x180:d=0.6:r=25",
            "-f", "lavfi", "-i", "color=c=#1414f0:s=160x180:d=0.6:r=25",
            "-filter_complex", "hstack", "-c:v", "libx264", "-pix_fmt", "yuv420p", split_vid,
        ], check=True)
        dyn_crop = os.path.join(tmp, "p4_dyn_crop.mp4")
        run_cmd([XUM, "--ffmpeg", "--strict", "-y", "-i", split_vid, "-vf", "crop=w=160:h=180:x='(in_w-out_w)*t/0.5':y=0", dyn_crop], label="p4-dyn-crop")
        ffmpeg_decode_check(dyn_crop)
        dc_raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", dyn_crop, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
        dc_fb = 160 * 180 * 3
        dc_nf = len(dc_raw) // dc_fb
        assert dc_nf >= 10, dc_nf
        c_mid = (90 * 160 + 80) * 3
        r0, b0 = dc_raw[c_mid], dc_raw[c_mid + 2]
        last_off = (dc_nf - 2) * dc_fb + c_mid
        rl, bl = dc_raw[last_off], dc_raw[last_off + 2]
        assert r0 > b0 + 80 and bl > rl + 80, f"expected dynamic crop pan red->blue, got f0=({r0},{b0}) fl=({rl},{bl})"

        dark_vid = os.path.join(tmp, "p4_dark.mp4")
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=320x180:d=0.6:r=25",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", dark_vid,
        ], check=True)
        white_ov = os.path.join(tmp, "p4_white_ov.png")
        write_rgba_png(white_ov, 40, 40, (250, 250, 250, 255), (250, 250, 250, 255))
        dyn_ov = os.path.join(tmp, "p4_dyn_ov.mp4")
        run_cmd([
            XUM, "--ffmpeg", "--strict", "-y", "-i", dark_vid, "-i", white_ov,
            "-filter_complex", "overlay=x='10+300*t':y=20:enable='between(t,0.18,0.55)'", dyn_ov,
        ], label="p4-dyn-overlay")
        ffmpeg_decode_check(dyn_ov)
        ov_raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", dyn_ov, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
        ov_fb = 320 * 180 * 3
        def px_luma(buf, fi, x, y):
            p = fi * ov_fb + (y * 320 + x) * 3
            return int(buf[p])
        # t=0.0s (fi=0) disabled -> dark everywhere; t=0.24s (fi=6) x=82 bright; t=0.48s (fi=12) x=154 bright
        assert px_luma(ov_raw, 0, 25, 35) < 40 and px_luma(ov_raw, 0, 95, 35) < 40, "overlay appeared before enable window"
        assert px_luma(ov_raw, 6, 95, 35) > 200 and px_luma(ov_raw, 6, 200, 35) < 40, px_luma(ov_raw, 6, 95, 35)
        assert px_luma(ov_raw, 12, 165, 35) > 200 and px_luma(ov_raw, 12, 30, 35) < 40, px_luma(ov_raw, 12, 165, 35)

        dyn_rot = os.path.join(tmp, "p4_dyn_rot.mp4")
        run_cmd([XUM, "--ffmpeg", "--strict", "-y", "-i", split_vid, "-vf", "rotate='t*PI'", dyn_rot], label="p4-dyn-rotate")
        ffmpeg_decode_check(dyn_rot)
        dr_raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", dyn_rot, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
        dr_fb = 320 * 180 * 3
        dr_nf = len(dr_raw) // dr_fb
        # f0: left(40,90) red, right(280,90) blue; mid (~t=0.5s, PI/2 clockwise): top(160,30) blue or red, bottom(160,150) opposite
        f0_l = (90 * 320 + 40) * 3
        f0_r = (90 * 320 + 280) * 3
        assert dr_raw[f0_l] > dr_raw[f0_l + 2] + 80 and dr_raw[f0_r + 2] > dr_raw[f0_r] + 80
        mid_fi = min(dr_nf - 1, 12)
        fm_top = mid_fi * dr_fb + (30 * 320 + 160) * 3
        fm_bot = mid_fi * dr_fb + (150 * 320 + 160) * 3
        assert abs((int(dr_raw[fm_top]) - int(dr_raw[fm_top + 2])) - (int(dr_raw[fm_bot]) - int(dr_raw[fm_bot + 2]))) > 120, (
            dr_raw[fm_top:fm_top+3], dr_raw[fm_bot:fm_bot+3]
        )

        # 45.3 MPEG-DASH .mpd input pull (local & HTTP)
        dash_dir = os.path.join(tmp, "p4_dash")
        os.makedirs(dash_dir, exist_ok=True)
        mpd_path = os.path.join(dash_dir, "manifest.mpd")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-f", "dash", mpd_path], label="p4-dash-pkg")
        xp_mpd = json.loads(subprocess.check_output([XUM, "--ffprobe", "-v", "error", "-show_streams", "-of", "json", mpd_path], text=True))
        assert any(s["codec_type"] == "video" for s in xp_mpd["streams"]) and any(s["codec_type"] == "audio" for s in xp_mpd["streams"]), xp_mpd
        dash_local = os.path.join(tmp, "p4_dash_local.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", mpd_path, "-c", "copy", dash_local], label="p4-dash-local")
        ffmpeg_decode_check(dash_local)
        dl_st = ffprobe_dims_and_streams(dash_local)["streams"]
        assert any(s["codec_type"] == "video" for s in dl_st) and any(s["codec_type"] == "audio" for s in dl_st), dl_st

        if has_loopback:
            class DashHandler(http.server.SimpleHTTPRequestHandler):
                def __init__(self, *args, **kwargs):
                    super().__init__(*args, directory=dash_dir, **kwargs)
                def log_message(self, format, *args):
                    pass
            with socketserver.TCPServer(("127.0.0.1", 0), DashHandler) as httpd:
                port = httpd.server_address[1]
                t_srv = threading.Thread(target=httpd.serve_forever, daemon=True)
                t_srv.start()
                try:
                    dash_http = os.path.join(tmp, "p4_dash_http.mp4")
                    run_cmd([XUM, "--ffmpeg", "-y", "-i", f"http://127.0.0.1:{port}/manifest.mpd", "-c", "copy", dash_http], label="p4-dash-http")
                    ffmpeg_decode_check(dash_http)
                    dh_st = ffprobe_dims_and_streams(dash_http)["streams"]
                    assert any(s["codec_type"] == "video" for s in dh_st) and any(s["codec_type"] == "audio" for s in dh_st), dh_st
                finally:
                    httpd.shutdown()

            # 45.4 UDP MPEG-TS loopback push & pull
            def pick_udp_port():
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.bind(("127.0.0.1", 0))
                    return s.getsockname()[1]

            u_port1 = pick_udp_port()
            udp_in_mp4 = os.path.join(tmp, "p4_udp_in.mp4")
            p_xpull = subprocess.Popen(
                [XUM, "--ffmpeg", "-y", "-i", f"udp://127.0.0.1:{u_port1}?timeout=4000000", "-t", "1.0", "-c", "copy", udp_in_mp4],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            time.sleep(0.25)
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-re", "-i", clip_a, "-t", "0.7", "-c", "copy", "-f", "mpegts", f"udp://127.0.0.1:{u_port1}?pkt_size=1316"], check=True)
            out_xp, err_xp = p_xpull.communicate(timeout=15)
            assert p_xpull.returncode == 0, f"udp pull failed: {out_xp}\n{err_xp}"
            ffmpeg_decode_check(udp_in_mp4)

            u_port2 = pick_udp_port()
            udp_out_mp4 = os.path.join(tmp, "p4_udp_out.mp4")
            p_fpull = subprocess.Popen(
                ["ffmpeg", "-y", "-v", "error", "-i", f"udp://127.0.0.1:{u_port2}?timeout=4000000", "-t", "0.5", "-c", "copy", udp_out_mp4],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            time.sleep(0.25)
            run_cmd([XUM, "--ffmpeg", "-y", "-re", "-i", clip_a, "-t", "1.1", "-c", "copy", "-f", "mpegts", f"udp://127.0.0.1:{u_port2}"], label="p4-udp-push")
            out_fp, err_fp = p_fpull.communicate(timeout=15)
            assert p_fpull.returncode == 0, f"ffmpeg udp pull failed: {out_fp}\n{err_fp}"
            ffmpeg_decode_check(udp_out_mp4)

        # 45.5 >10-minute (600s) long-stream memory & temp-disk peak regression
        long_in = os.path.join(tmp, "p4_long_10min.mp4")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-stream_loop", "299", "-i", clip_a, "-t", "600", "-c", "copy", long_in], check=True)
        sys_tmp = tempfile.gettempdir()
        before_tmp = set(n for n in os.listdir(sys_tmp) if n.startswith("xum_ff"))
        lp_info = json.loads(subprocess.check_output([XUM, "--ffprobe", "-v", "error", "-show_format", "-of", "json", long_in], text=True))
        assert float(lp_info["format"]["duration"]) >= 590.0, lp_info
        long_copy = os.path.join(tmp, "p4_long_copy.mp4")
        time_proc = subprocess.run(["/usr/bin/time", "-l", XUM, "--ffmpeg", "-y", "-i", long_in, "-c", "copy", long_copy], cwd=ROOT, capture_output=True, text=True)
        assert time_proc.returncode == 0, time_proc.stderr
        rss_bytes = 0
        for ln in time_proc.stderr.splitlines():
            if "maximum resident set size" in ln:
                rss_bytes = int(ln.strip().split()[0])
                break
        assert 0 < rss_bytes < 256 * 1024 * 1024, f"unexpected peak RSS: {rss_bytes} bytes"
        lc_info = ffprobe_dims_and_streams(long_copy)
        assert float(lc_info["format"]["duration"]) >= 590.0, lc_info
        long_mid = os.path.join(tmp, "p4_long_mid.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-ss", "300", "-t", "5", "-i", long_in, "-c", "copy", long_mid], label="p4-long-mid-seek")
        ffmpeg_decode_check(long_mid)
        assert float(ffprobe_dims_and_streams(long_mid)["format"]["duration"]) >= 3.5
        after_tmp = set(n for n in os.listdir(sys_tmp) if n.startswith("xum_ff"))
        assert after_tmp == before_tmp, f"leaked temp entries: {after_tmp - before_tmp}"
        passed += 1

        # Group 46: Wave 5 (x264 PTS, ProRes 4444 Alpha & Profiles, Metadata/Chapter Strip, tpad, apad, zoompan & compose trim)
        # 46.1 libx264 -x264-params keyint=25 PTS/duration regression
        out_264 = os.path.join(tmp, "p5_x264_pts.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-c:v", "libx264", "-x264-params", "keyint=25", "-c:a", "copy", out_264], label="p5-x264-pts")
        ffmpeg_decode_check(out_264)
        dur_264 = float(ffprobe_dims_and_streams(out_264)["format"]["duration"])
        assert 2.0 <= dur_264 <= 3.0, f"unexpected x264 duration: {dur_264}"

        # 46.2 ProRes 4444 (ap4h) w/ alpha, ProRes HQ (apch), and -reset_timestamps 1
        green_box = os.path.join(tmp, "p5_green_box.mp4")
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=0x00ff00:size=320x180:duration=0.8:rate=25,drawbox=x=80:y=40:w=160:h=100:color=blue@1:t=fill",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            green_box,
        ], check=True)
        out_4444 = os.path.join(tmp, "p5_prores4444.mov")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", green_box, "-vf", "chromakey=0x00ff00:0.25:0.08", "-c:v", "prores_ks", "-profile:v", "4", "-pix_fmt", "yuva444p10le", "-an", out_4444], label="p5-prores-4444")
        ffmpeg_decode_check(out_4444)
        p4_probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,codec_tag_string,pix_fmt", "-of", "json", out_4444], text=True))
        vs_4444 = p4_probe["streams"][0]
        assert vs_4444["codec_name"] == "prores" and vs_4444["codec_tag_string"] == "ap4h", vs_4444
        assert vs_4444["pix_fmt"] in ("yuva444p10le", "yuva444p12le"), vs_4444
        x_probe_4444 = json.loads(subprocess.check_output([XUM, "--ffprobe", "-v", "error", "-show_entries", "stream=codec_name,codec_tag_string,pix_fmt", "-of", "json", out_4444], text=True))
        assert x_probe_4444["streams"][0]["pix_fmt"] == "yuva444p10le", x_probe_4444

        out_hq = os.path.join(tmp, "p5_prores_hq.mov")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.8", "-c:v", "prores", "-profile:v", "3", "-an", out_hq], label="p5-prores-hq")
        ffmpeg_decode_check(out_hq)
        hq_probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,codec_tag_string", "-of", "json", out_hq], text=True))
        assert hq_probe["streams"][0]["codec_name"] == "prores" and hq_probe["streams"][0]["codec_tag_string"] == "apch", hq_probe

        seg_pat = os.path.join(tmp, "p5_seg_%03d.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-c", "copy", "-f", "segment", "-segment_time", "1", "-reset_timestamps", "1", seg_pat], label="p5-seg-reset")
        seg0 = os.path.join(tmp, "p5_seg_001.mp4")
        assert os.path.exists(seg0)
        ffmpeg_decode_check(seg0)

        # 46.3 -map_metadata -1, -map_chapters -1, and -metadata:s:a:0 title=EnglishAudio
        ffmeta = os.path.join(tmp, "p5_meta.txt")
        with open(ffmeta, "w", encoding="utf-8") as mf:
            mf.write(";FFMETADATA1\ntitle=OldTitle\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=1000\ntitle=Ch1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=1000\nEND=2000\ntitle=Ch2\n")
        meta_in = os.path.join(tmp, "p5_meta_in.mp4")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", clip_a, "-i", ffmeta, "-map_metadata", "1", "-map_chapters", "1", "-c", "copy", meta_in], check=True)
        out_stripped = os.path.join(tmp, "p5_stripped.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", meta_in, "-c", "copy", "-map_metadata", "-1", "-map_chapters", "-1", out_stripped], label="p5-strip-meta-ch")
        st_probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_format", "-show_chapters", "-of", "json", out_stripped], text=True))
        assert "title" not in st_probe.get("format", {}).get("tags", {}), st_probe
        assert len(st_probe.get("chapters", [])) == 0, st_probe

        out_stag = os.path.join(tmp, "p5_stag.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-c", "copy", "-metadata:s:a:0", "title=EnglishAudio", out_stag], label="p5-stream-tag")
        stag_probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", out_stag], text=True))
        a_tags = [s.get("tags", {}) for s in stag_probe["streams"] if s.get("codec_type") == "audio"][0]
        assert a_tags.get("name") == "EnglishAudio" or a_tags.get("title") == "EnglishAudio", stag_probe

        # 46.4 Real tpad frame padding
        out_tpad = os.path.join(tmp, "p5_tpad.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-vf", "tpad=start_duration=0.4:stop_duration=0.8:stop_mode=clone", "-an", out_tpad], label="p5-tpad")
        ffmpeg_decode_check(out_tpad)
        dur_tp = float(ffprobe_dims_and_streams(out_tpad)["format"]["duration"])
        assert 3.3 <= dur_tp <= 4.1, f"unexpected tpad duration: {dur_tp}"

        # 46.5 Real apad silence padding
        out_apad_wav = os.path.join(tmp, "p5_apad_dur.wav")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", audio_m4a, "-af", "apad=pad_dur=0.6", out_apad_wav], label="p5-apad-dur")
        dur_ap1 = float(ffprobe_dims_and_streams(out_apad_wav)["format"]["duration"])
        assert 2.4 <= dur_ap1 <= 2.8, f"unexpected apad pad_dur duration: {dur_ap1}"

        out_apad_whole = os.path.join(tmp, "p5_apad_whole.wav")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", audio_m4a, "-af", "apad=whole_dur=3.2", out_apad_whole], label="p5-apad-whole")
        dur_ap2 = float(ffprobe_dims_and_streams(out_apad_whole)["format"]["duration"])
        assert 3.0 <= dur_ap2 <= 3.4, f"unexpected apad whole_dur duration: {dur_ap2}"

        # 46.6 Video-input zoompan + compose -t trim
        out_zp = os.path.join(tmp, "p5_video_zoompan.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "1.0", "-vf", "zoompan=z=1.3:d=30:s=320x180", out_zp], label="p5-video-zoompan")
        ffmpeg_decode_check(out_zp)
        zp_info = ffprobe_dims_and_streams(out_zp)
        zp_vs = [s for s in zp_info["streams"] if s["codec_type"] == "video"][0]
        assert zp_vs["width"] == 320 and zp_vs["height"] == 180, zp_vs
        assert 0.8 <= float(zp_info["format"]["duration"]) <= 1.3, zp_info

        out_comp_trim = os.path.join(tmp, "p5_comp_trim.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-i", clip_b, "-filter_complex", "[0:v][1:v]hstack=inputs=2", "-t", "1.0", out_comp_trim], label="p5-compose-trim")
        ffmpeg_decode_check(out_comp_trim)
        ct_info = ffprobe_dims_and_streams(out_comp_trim)
        ct_vs = [s for s in ct_info["streams"] if s["codec_type"] == "video"][0]
        assert ct_vs["width"] == 1280 and ct_vs["height"] == 360, ct_vs
        assert 0.8 <= float(ct_info["format"]["duration"]) <= 1.3, ct_info
        passed += 1

        # Group 47: Waves 6..23 Containers (AIFF/CAF/M2TS), BSFs, Tee/Concat, Wave 9 Filters, Introspection & Live Engine
        # 47.1 AIFF, CAF, M2TS round-trip + xum --ffprobe
        out_aiff = os.path.join(tmp, "w47.aiff")
        rt_aiff = os.path.join(tmp, "w47_aiff_rt.wav")
        out_caf = os.path.join(tmp, "w47.caf")
        rt_caf = os.path.join(tmp, "w47_caf_rt.wav")
        out_m2ts = os.path.join(tmp, "w47.m2ts")
        rt_m2ts = os.path.join(tmp, "w47_m2ts_rt.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", audio_m4a, out_aiff], label="w47-aiff-enc")
        ffmpeg_decode_check(out_aiff)
        j_aiff = json.loads(run_cmd([XUM, "--ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", out_aiff], label="w47-aiff-probe")[0].stdout)
        assert j_aiff["format"]["format_name"] == "aiff" and j_aiff["streams"][0]["codec_type"] == "audio", j_aiff
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", out_aiff, rt_aiff], label="w47-aiff-dec")
        ffmpeg_decode_check(rt_aiff)

        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", audio_m4a, out_caf], label="w47-caf-enc")
        ffmpeg_decode_check(out_caf)
        j_caf = json.loads(run_cmd([XUM, "--ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", out_caf], label="w47-caf-probe")[0].stdout)
        assert j_caf["format"]["format_name"] == "caf" and j_caf["streams"][0]["codec_type"] == "audio", j_caf
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", out_caf, rt_caf], label="w47-caf-dec")
        ffmpeg_decode_check(rt_caf)

        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "1.0", "-c", "copy", out_m2ts], label="w47-m2ts-mux")
        ffmpeg_decode_check(out_m2ts)
        j_m2ts = json.loads(run_cmd([XUM, "--ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", out_m2ts], label="w47-m2ts-probe")[0].stdout)
        assert j_m2ts["format"]["format_name"] == "m2ts", j_m2ts
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", out_m2ts, "-c", "copy", rt_m2ts], label="w47-m2ts-remux")
        ffmpeg_decode_check(rt_m2ts)

        # 47.2 Bitstream filters (h264_metadata, chomp, setts), tee muxer & concat: protocol
        out_bsf = os.path.join(tmp, "w47_bsf.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "1.0", "-c", "copy", "-bsf:v", "h264_metadata=sample_aspect_ratio=4/3,chomp", out_bsf], label="w47-bsf")
        ffmpeg_decode_check(out_bsf)

        tee_mp4 = os.path.join(tmp, "w47_tee_a.mp4")
        tee_mkv = os.path.join(tmp, "w47_tee_b.mkv")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.8", "-c", "copy", "-f", "tee", f"[f=mp4]{tee_mp4}|[f=mkv]{tee_mkv}"], label="w47-tee")
        ffmpeg_decode_check(tee_mp4)
        ffmpeg_decode_check(tee_mkv)

        ts_seg1 = os.path.join(tmp, "w47_c1.ts")
        ts_seg2 = os.path.join(tmp, "w47_c2.ts")
        out_cat_proto = os.path.join(tmp, "w47_cat_proto.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-t", "0.8", "-c", "copy", ts_seg1], label="w47-ts1")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_b, "-t", "0.8", "-c", "copy", ts_seg2], label="w47-ts2")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", f"concat:{ts_seg1}|{ts_seg2}", "-c", "copy", out_cat_proto], label="w47-concat-proto")
        ffmpeg_decode_check(out_cat_proto)

        # 47.3 Wave 9 video & audio filters + CLI introspection
        out_w9v = os.path.join(tmp, "w47_w9v.mp4")
        out_w9a = os.path.join(tmp, "w47_w9a.wav")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.6", "-vf", "lumakey=threshold=0.1:tolerance=0.1,gradfun,shear=shx=0.05", out_w9v], label="w47-wave9-vf")
        ffmpeg_decode_check(out_w9v)
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", audio_m4a, "-t", "0.8", "-af", "lowshelf=f=120:g=3,asoftclip=type=tanh,stereowiden=delay=12", out_w9a], label="w47-wave9-af")
        ffmpeg_decode_check(out_w9a)

        for qflag, needle in [("-demuxers", "aiff"), ("-muxers", "m2ts"), ("-protocols", "srt"), ("-bsfs", "h264_metadata")]:
            pq, _ = run_cmd([XUM, "--ffmpeg", qflag], label=f"w47-query{qflag}")
            assert needle in pq.stdout, (qflag, pq.stdout[:200])
        ph, _ = run_cmd([XUM, "--ffmpeg", "-h", "filter=lumakey"], label="w47-help-lumakey")
        assert "lumakey" in ph.stdout, ph.stdout

        # 47.4 Native Live Broadcast Engine (`xum live --ll-hls`) & Headless Zero-Stderr Doctor
        live_dir = os.path.join(tmp, "w47_llhls")
        live_m3u8 = os.path.join(live_dir, "index.m3u8")
        run_cmd([XUM, "live", "--in", "lavfi:testsrc2", "--size", "320x180", "--fps", "15", "--duration", "1.0", "--audio", "--ll-hls", "--out", live_m3u8], label="w47-live-llhls")
        assert os.path.exists(live_m3u8) and os.path.exists(os.path.join(live_dir, "init.mp4")), os.listdir(live_dir)
        with open(live_m3u8, "r", encoding="utf-8") as lf:
            m3u8_txt = lf.read()
        assert "#EXT-X-PART-INF" in m3u8_txt and "#EXT-X-ENDLIST" in m3u8_txt, m3u8_txt

        p_doc, _ = run_cmd([XUM, "doctor", "--json"], label="w47-doctor-stderr")
        assert p_doc.stderr == "", f"expected 0 stderr bytes on doctor, got: {p_doc.stderr!r}"
        p_gpuc, _ = run_cmd([XUM, "gpu-compute", "--json"], label="w47-gpuc-stderr")
        assert p_gpuc.stderr == "", f"expected 0 stderr bytes on gpu-compute, got: {p_gpuc.stderr!r}"
        passed += 1

        # Group 48: Multi-stream -map engine (single-input & multi-input)
        multi_in = os.path.join(tmp, "w48_multi_in.mp4")
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-i", clip_a, "-i", audio_m4a,
            "-map", "0:v:0", "-map", "0:a:0", "-map", "1:a:0",
            "-shortest", "-c", "copy",
            "-metadata:s:a:0", "language=eng",
            "-metadata:s:a:1", "language=jpn",
            multi_in,
        ], check=True)

        m48_all = os.path.join(tmp, "w48_all.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", multi_in, "-map", "0", "-c", "copy", m48_all], label="w48-map0")
        ffmpeg_decode_check(m48_all)
        j48_all = ffprobe_dims_and_streams(m48_all)
        assert len(j48_all["streams"]) == 3, j48_all

        m48_exp = os.path.join(tmp, "w48_explicit.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", multi_in, "-map", "0:v:0", "-map", "0:a:0", "-map", "0:a:1", "-c", "copy", m48_exp], label="w48-explicit")
        ffmpeg_decode_check(m48_exp)
        j48_exp = ffprobe_dims_and_streams(m48_exp)
        assert len(j48_exp["streams"]) == 3, j48_exp

        m48_neg = os.path.join(tmp, "w48_neg.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", multi_in, "-map", "0", "-map", "-0:a:1", "-c", "copy", m48_neg], label="w48-neg")
        ffmpeg_decode_check(m48_neg)
        j48_neg = ffprobe_dims_and_streams(m48_neg)
        assert [s["codec_type"] for s in j48_neg["streams"]] == ["video", "audio"], j48_neg

        m48_opt = os.path.join(tmp, "w48_opt.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", multi_in, "-map", "0:v", "-map", "0:s?", "-c", "copy", m48_opt], label="w48-opt")
        ffmpeg_decode_check(m48_opt)
        j48_opt = ffprobe_dims_and_streams(m48_opt)
        assert [s["codec_type"] for s in j48_opt["streams"]] == ["video"], j48_opt

        m48_lang = os.path.join(tmp, "w48_lang.m4a")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", multi_in, "-map", "0:m:language:eng", "-c", "copy", m48_lang], label="w48-lang")
        ffmpeg_decode_check(m48_lang)
        j48_lang = ffprobe_dims_and_streams(m48_lang)
        assert [s["codec_type"] for s in j48_lang["streams"]] == ["audio"], j48_lang

        m48_3in = os.path.join(tmp, "w48_3in.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-i", audio_m4a, "-i", clip_b, "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c", "copy", m48_3in], label="w48-3in")
        ffmpeg_decode_check(m48_3in)
        j48_3in = ffprobe_dims_and_streams(m48_3in)
        assert [s["codec_type"] for s in j48_3in["streams"]] == ["video", "audio", "audio"], j48_3in
        passed += 1

        # Group 49: Drop-in CLI entrypoints & --ffprobe upgrades
        p_sub_ff, _ = run_cmd([XUM, "ffmpeg", "-version"], label="w49-subcmd-ffmpeg")
        assert len(p_sub_ff.stdout.strip()) > 0, p_sub_ff.stdout

        ff_link = os.path.join(tmp, "ffmpeg")
        fp_link = os.path.join(tmp, "ffprobe")
        os.symlink(XUM, ff_link)
        os.symlink(XUM, fp_link)
        p_sym_ff = subprocess.run([ff_link, "-version"], cwd=ROOT, capture_output=True, text=True, check=True)
        assert len(p_sym_ff.stdout.strip()) > 0, p_sym_ff.stdout
        p_sym_fp = subprocess.run([fp_link, "-v", "error", "-show_format", "-of", "json", clip_a], cwd=ROOT, capture_output=True, text=True, check=True)
        assert "format" in json.loads(p_sym_fp.stdout), p_sym_fp.stdout

        with open(clip_a, "rb") as f_in:
            clip_bytes = f_in.read()
        p_fp_pipe = subprocess.run([XUM, "--ffprobe", "-v", "error", "-show_format", "-of", "json", "pipe:0"], cwd=ROOT, input=clip_bytes, capture_output=True, check=True)
        j_fp_pipe = json.loads(p_fp_pipe.stdout.decode("utf-8"))
        assert "format" in j_fp_pipe, j_fp_pipe

        ts_prog = os.path.join(tmp, "w49_prog.ts")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", clip_a, "-t", "0.6", "-c", "copy", ts_prog], check=True)
        p_prog, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_programs", "-of", "json", ts_prog], label="w49-show-programs")
        j_prog = json.loads(p_prog.stdout)
        assert "programs" in j_prog and len(j_prog["programs"]) >= 1, j_prog

        p_err = subprocess.run([XUM, "--ffprobe", "-v", "error", "-show_error", "-of", "json", os.path.join(tmp, "no_such_media.mp4")], cwd=ROOT, capture_output=True, text=True)
        assert p_err.returncode != 0
        j_err = json.loads(p_err.stdout)
        assert "error" in j_err and "string" in j_err["error"], j_err
        passed += 1

        # Group 50: Cross-platform -hwaccel & HW codec aliases
        for hw_args in [
            ["-hwaccel", "cuda", "-i", clip_a, "-y", os.path.join(tmp, "w50_exp.mp4")],
            ["-hwaccel", "vaapi", "-i", clip_a, "-y", os.path.join(tmp, "w50_exp.mp4")],
            ["-hwaccel", "auto", "-i", clip_a, "-y", os.path.join(tmp, "w50_exp.mp4")],
            ["-hwaccel", "none", "-i", clip_a, "-y", os.path.join(tmp, "w50_exp.mp4")],
            ["-hwaccel", "vaapi", "-i", clip_a, "-c:v", "h264_vaapi", "-y", os.path.join(tmp, "w50_exp.mp4")],
        ]:
            p_exp, _ = run_cmd([XUM, "--ffmpeg", "--explain", "--json"] + hw_args, label=f"w50-explain-{hw_args[1]}")
            j_exp = json.loads(p_exp.stdout)
            assert j_exp.get("ignored_flags", []) == [], (hw_args, j_exp)

        out_w50 = os.path.join(tmp, "w50_vaapi.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-hwaccel", "vaapi", "-i", clip_a, "-t", "0.5", "-c:v", "h264_vaapi", out_w50], label="w50-vaapi-encode")
        ffmpeg_decode_check(out_w50)
        passed += 1

        # Group 51: Filter fidelity (select, deband, bilateral, drawtext)
        out_sel_i = os.path.join(tmp, "w51_sel_i.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-vf", "select='eq(pict_type\\,I)'", "-an", out_sel_i], label="w51-select-i")
        ffmpeg_decode_check(out_sel_i)
        j_sel_i = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=nb_read_frames", "-of", "json", out_sel_i], capture_output=True, text=True, check=True).stdout)
        assert 1 <= int(j_sel_i["streams"][0]["nb_read_frames"]) < 75, j_sel_i

        out_sel_n = os.path.join(tmp, "w51_sel_n4.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-vf", "select='not(mod(n\\,4))'", "-an", out_sel_n], label="w51-select-mod4")
        ffmpeg_decode_check(out_sel_n)
        j_sel_n = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=nb_read_frames", "-of", "json", out_sel_n], capture_output=True, text=True, check=True).stdout)
        assert 10 <= int(j_sel_n["streams"][0]["nb_read_frames"]) <= 25, j_sel_n

        out_deb = os.path.join(tmp, "w51_deband.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.5", "-vf", "deband=1thr=0.05:range=8", out_deb], label="w51-deband")
        ffmpeg_decode_check(out_deb)

        out_bil = os.path.join(tmp, "w51_bilateral.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.5", "-vf", "bilateral=sigmaS=2:sigmaR=0.1", out_bil], label="w51-bilateral")
        ffmpeg_decode_check(out_bil)

        out_dt = os.path.join(tmp, "w51_drawtext.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.5", "-vf", "drawtext=text='F%{n} %{pts\\:hms}':x=(w-tw)/2:y=10", out_dt], label="w51-drawtext")
        ffmpeg_decode_check(out_dt)
        passed += 1

        # Group 52: True incremental stdio streaming pipes
        out_pipe_mp4 = os.path.join(tmp, "w52_pipe.mp4")
        p_prod = subprocess.Popen(
            [XUM, "--ffmpeg", "-v", "error", "-i", clip_a, "-f", "rawvideo", "-pix_fmt", "rgb24", "-vframes", "6", "pipe:1"],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        p_cons = subprocess.Popen(
            [XUM, "--ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "640x360", "-r", "30", "-i", "pipe:0", out_pipe_mp4],
            cwd=ROOT, stdin=p_prod.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        p_prod.stdout.close()
        cons_out, cons_err = p_cons.communicate()
        prod_err = p_prod.stderr.read()
        p_prod.wait()
        assert p_prod.returncode == 0, f"producer failed rc={p_prod.returncode}: {prod_err}"
        assert p_cons.returncode == 0, f"consumer failed rc={p_cons.returncode}: {cons_err}\n{cons_out}"
        ffmpeg_decode_check(out_pipe_mp4)
        j_p52 = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=nb_read_frames", "-of", "json", out_pipe_mp4], capture_output=True, text=True, check=True).stdout)
        assert int(j_p52["streams"][0]["nb_read_frames"]) == 6, j_p52

        p_y4m = subprocess.run([XUM, "--ffmpeg", "-v", "error", "-i", clip_a, "-f", "yuv4mpegpipe", "-vframes", "4", "pipe:1"], cwd=ROOT, capture_output=True, check=True)
        assert p_y4m.stdout.startswith(b"YUV4MPEG2 "), p_y4m.stdout[:64]
        assert p_y4m.stdout.count(b"FRAME\n") == 4, p_y4m.stdout.count(b"FRAME\n")
        passed += 1

        # Group 53: Phase A fixes (ffprobe `-` / `-version`, -y consumed, -copyts, force_style, multi-input -stream_loop)
        p_fp_dash = subprocess.run([XUM, "--ffprobe", "-v", "error", "-show_format", "-of", "json", "-"], cwd=ROOT, input=clip_bytes, capture_output=True, check=True)
        assert "format" in json.loads(p_fp_dash.stdout.decode("utf-8")), p_fp_dash.stdout

        p_fp_ver, _ = run_cmd([XUM, "--ffprobe", "-version"], label="w53-ffprobe-version")
        assert "ffprobe version" in p_fp_ver.stdout, p_fp_ver.stdout
        p_sym_fp_ver = subprocess.run([fp_link, "-version"], cwd=ROOT, capture_output=True, text=True, check=True)
        assert "ffprobe version" in p_sym_fp_ver.stdout, p_sym_fp_ver.stdout

        out_copyts = os.path.join(tmp, "w53_copyts.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-ss", "0.5", "-t", "0.8", "-copyts", "-c", "copy", out_copyts], label="w53-copyts")
        ffmpeg_decode_check(out_copyts)
        j_pkts = json.loads(subprocess.run(["ffprobe", "-v", "error", "-read_intervals", "%+#2", "-show_packets", "-of", "json", out_copyts], capture_output=True, text=True, check=True).stdout)
        assert float(j_pkts["packets"][0]["pts_time"]) > 0.05, j_pkts

        out_fstyle = os.path.join(tmp, "w53_sub_style.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.5", "-vf", f"subtitles={sub_srt}:force_style='FontSize=28,MarginV=40'", out_fstyle], label="w53-sub-forcestyle")
        ffmpeg_decode_check(out_fstyle)

        short_bgm = os.path.join(tmp, "w53_short_bgm.m4a")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=520:duration=0.4", "-c:a", "aac", "-b:a", "96k", short_bgm], check=True)
        out_sloop = os.path.join(tmp, "w53_sloop_bgm.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-stream_loop", "-1", "-i", short_bgm, "-map", "0:v", "-map", "1:a", "-c", "copy", "-shortest", out_sloop], label="w53-stream-loop-bgm")
        ffmpeg_decode_check(out_sloop)
        j_sl = ffprobe_dims_and_streams(out_sloop)
        assert float(j_sl["format"]["duration"]) >= 1.8, j_sl
        passed += 1

        # Group 54: Phase B DAG mixed raw -map & multi-audio-pad muxing
        out_dag_mix = os.path.join(tmp, "w54_dag_mixed_map.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-i", logo_png, "-i", clip_b,
                 "-filter_complex", "[0:v][1:v]overlay=10:10[v]", "-map", "[v]", "-map", "2:a", "-t", "0.6", out_dag_mix], label="w54-dag-mixed")
        ffmpeg_decode_check(out_dag_mix)
        j_dm = ffprobe_dims_and_streams(out_dag_mix)
        assert [s["codec_type"] for s in j_dm["streams"]] == ["video", "audio"], j_dm

        out_dag_ma = os.path.join(tmp, "w54_dag_multiaudio.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-i", audio_m4a,
                 "-filter_complex", "[0:v]scale=320:180[v];[0:a]volume=0.8[a0];[1:a]volume=0.6[a1]",
                 "-map", "[v]", "-map", "[a0]", "-map", "[a1]", "-t", "0.6", out_dag_ma], label="w54-dag-multiaudio")
        ffmpeg_decode_check(out_dag_ma)
        j_dma = ffprobe_dims_and_streams(out_dag_ma)
        assert [s["codec_type"] for s in j_dma["streams"]] == ["video", "audio", "audio"], j_dma
        passed += 1

        # Group 55: Phase C filter fidelity (drawtext border/shadow, avgblur, smartblur, aformat)
        out_dt_b = os.path.join(tmp, "w55_drawtext_border.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.5",
                 "-vf", "drawtext=text='Bdr':x=20:y=20:borderw=2:bordercolor=black:shadowx=2:shadowy=2:shadowcolor=blue@0.7",
                 out_dt_b], label="w55-drawtext-border-shadow")
        ffmpeg_decode_check(out_dt_b)

        out_avgb = os.path.join(tmp, "w55_avgblur.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.5", "-vf", "avgblur=sizeX=3:sizeY=2", out_avgb], label="w55-avgblur")
        ffmpeg_decode_check(out_avgb)

        out_smb = os.path.join(tmp, "w55_smartblur.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.5", "-vf", "smartblur=lr=2:ls=0.8:lt=20", out_smb], label="w55-smartblur")
        ffmpeg_decode_check(out_smb)

        out_afmt = os.path.join(tmp, "w55_aformat.wav")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", audio_m4a, "-t", "0.5",
                 "-af", "aformat=sample_rates=22050:channel_layouts=mono", out_afmt], label="w55-aformat")
        ffmpeg_decode_check(out_afmt)
        j_afmt = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=sample_rate,channels", "-of", "json", out_afmt], capture_output=True, text=True, check=True).stdout)
        assert int(j_afmt["streams"][0]["sample_rate"]) == 22050 and int(j_afmt["streams"][0]["channels"]) == 1, j_afmt
        passed += 1

        # Group 56: Phase D incremental stdio streaming pipes (y4m, image2pipe, raw PCM)
        out_y4m_mp4 = os.path.join(tmp, "w56_y4m_pipe.mp4")
        p_y_prod = subprocess.Popen(
            [XUM, "--ffmpeg", "-v", "error", "-i", clip_a, "-f", "yuv4mpegpipe", "-vframes", "5", "pipe:1"],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        p_y_cons = subprocess.Popen(
            [XUM, "--ffmpeg", "-y", "-v", "error", "-f", "yuv4mpegpipe", "-i", "pipe:0", out_y4m_mp4],
            cwd=ROOT, stdin=p_y_prod.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        p_y_prod.stdout.close()
        yo, ye = p_y_cons.communicate()
        ype = p_y_prod.stderr.read()
        p_y_prod.wait()
        assert p_y_prod.returncode == 0, (p_y_prod.returncode, ype)
        assert p_y_cons.returncode == 0, (p_y_cons.returncode, yo, ye)
        ffmpeg_decode_check(out_y4m_mp4)
        j_y4m = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=nb_read_frames", "-of", "json", out_y4m_mp4], capture_output=True, text=True, check=True).stdout)
        assert int(j_y4m["streams"][0]["nb_read_frames"]) == 5, j_y4m

        out_i2p_mp4 = os.path.join(tmp, "w56_i2p_pipe.mp4")
        p_i_prod = subprocess.Popen(
            [XUM, "--ffmpeg", "-v", "error", "-i", clip_a, "-f", "image2pipe", "-vcodec", "png", "-vframes", "4", "pipe:1"],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        p_i_cons = subprocess.Popen(
            [XUM, "--ffmpeg", "-y", "-v", "error", "-f", "image2pipe", "-r", "25", "-i", "pipe:0", out_i2p_mp4],
            cwd=ROOT, stdin=p_i_prod.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        p_i_prod.stdout.close()
        io_out, io_err = p_i_cons.communicate()
        ipe = p_i_prod.stderr.read()
        p_i_prod.wait()
        assert p_i_prod.returncode == 0, (p_i_prod.returncode, ipe)
        assert p_i_cons.returncode == 0, (p_i_cons.returncode, io_out, io_err)
        ffmpeg_decode_check(out_i2p_mp4)
        j_i2p = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=nb_read_frames", "-of", "json", out_i2p_mp4], capture_output=True, text=True, check=True).stdout)
        assert int(j_i2p["streams"][0]["nb_read_frames"]) == 4, j_i2p

        out_pcm_wav = os.path.join(tmp, "w56_pcm_pipe.wav")
        p_a_prod = subprocess.Popen(
            [XUM, "--ffmpeg", "-v", "error", "-i", audio_m4a, "-t", "0.5", "-f", "s16le", "-ar", "16000", "-ac", "1", "pipe:1"],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        p_a_cons = subprocess.Popen(
            [XUM, "--ffmpeg", "-y", "-v", "error", "-f", "s16le", "-ar", "16000", "-ac", "1", "-i", "pipe:0", out_pcm_wav],
            cwd=ROOT, stdin=p_a_prod.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        p_a_prod.stdout.close()
        ao, ae = p_a_cons.communicate()
        ape = p_a_prod.stderr.read()
        p_a_prod.wait()
        assert p_a_prod.returncode == 0, (p_a_prod.returncode, ape)
        assert p_a_cons.returncode == 0, (p_a_cons.returncode, ao, ae)
        ffmpeg_decode_check(out_pcm_wav)
        j_pcm = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=sample_rate,channels:format=duration", "-of", "json", out_pcm_wav], capture_output=True, text=True, check=True).stdout)
        assert int(j_pcm["streams"][0]["sample_rate"]) == 16000 and int(j_pcm["streams"][0]["channels"]) == 1 and float(j_pcm["format"]["duration"]) >= 0.4, j_pcm
        passed += 1

        # 57. Phase F: Phase-4 + audio DSP, standard vf + wave9 audio_dsp/ar, select image seq, drawtext vframes=1
        out_57a = os.path.join(tmp, "w57_p4_af.mp4")
        run_cmd([
            XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.6",
            "-vf", "avgblur=sizeX=2", "-af", "aformat=sample_rates=22050:channel_layouts=mono,volume=0.8",
            out_57a,
        ], label="w57-p4-af")
        ffmpeg_decode_check(out_57a)
        j_57a = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,sample_rate,channels", "-of", "json", out_57a], capture_output=True, text=True, check=True).stdout)
        a_57a = [s for s in j_57a["streams"] if s["codec_type"] == "audio"]
        assert a_57a and int(a_57a[0]["channels"]) == 1 and int(a_57a[0]["sample_rate"]) == 22050, j_57a

        out_57b = os.path.join(tmp, "w57_std_af.mp4")
        run_cmd([
            XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.6",
            "-vf", "scale=320:180", "-af", "lowshelf=f=120:g=3", "-ar", "22050",
            out_57b,
        ], label="w57-std-af")
        ffmpeg_decode_check(out_57b)
        j_57b = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,sample_rate", "-of", "json", out_57b], capture_output=True, text=True, check=True).stdout)
        v_57b = [s for s in j_57b["streams"] if s["codec_type"] == "video"]
        a_57b = [s for s in j_57b["streams"] if s["codec_type"] == "audio"]
        assert v_57b and int(v_57b[0]["width"]) == 320 and int(v_57b[0]["height"]) == 180, j_57b
        assert a_57b and int(a_57b[0]["sample_rate"]) == 22050, j_57b

        thumb_57_pat = os.path.join(tmp, "w57_thumb_%03d.png")
        run_cmd([
            XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a,
            "-vf", "select='eq(pict_type\\,I)'", "-vsync", "vfr", thumb_57_pat,
        ], label="w57-select-seq")
        thumb_57_first = os.path.join(tmp, "w57_thumb_001.png")
        assert os.path.isfile(thumb_57_first) and png_dims(thumb_57_first) == (640, 360), thumb_57_first

        dt_single_png = os.path.join(tmp, "w57_dt_single.png")
        run_cmd([
            XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-vframes", "1",
            "-vf", "drawtext=text='W57':x=20:y=20:borderw=2:bordercolor=black:shadowx=2:shadowy=2",
            dt_single_png,
        ], label="w57-dt-single")
        assert png_dims(dt_single_png) == (640, 360), dt_single_png
        passed += 1

        # 58. Phase G: Embedded container subtitle burn-in + ffprobe language match/disposition/pipe format hint
        sub_eng_srt = os.path.join(tmp, "w58_eng.srt")
        sub_jpn_srt = os.path.join(tmp, "w58_jpn.srt")
        with open(sub_eng_srt, "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,000 --> 00:00:00,900\nFirstTrack\n")
        with open(sub_jpn_srt, "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,000 --> 00:00:00,900\n{\\an8}SubTrack2\n")
        sub_mkv = os.path.join(tmp, "w58_sub_in.mkv")
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-t", "1.0", "-i", clip_a,
            "-f", "srt", "-i", sub_eng_srt, "-f", "srt", "-i", sub_jpn_srt,
            "-map", "0:v", "-map", "0:a", "-map", "1:0", "-map", "2:0",
            "-c:v", "copy", "-c:a", "copy", "-c:s", "ass",
            "-metadata:s:s:0", "language=eng", "-metadata:s:s:1", "language=jpn",
            sub_mkv,
        ], check=True)
        out_58_sub = os.path.join(tmp, "w58_sub_out.mp4")
        run_cmd([
            XUM, "--ffmpeg", "-y", "--strict", "-i", sub_mkv, "-t", "0.5",
            "-vf", f"subtitles={sub_mkv}:si=1", out_58_sub,
        ], label="w58-emb-sub")
        ffmpeg_decode_check(out_58_sub)

        p_58_lang, _ = run_cmd([
            XUM, "--ffprobe", "-v", "error", "-select_streams", "a:m:language:eng",
            "-show_streams", "-of", "json", multi_in,
        ], label="w58-ffprobe-lang")
        j_58_lang = json.loads(p_58_lang.stdout)
        assert len(j_58_lang.get("streams", [])) == 1, j_58_lang
        assert "disposition" in j_58_lang["streams"][0] and "default" in j_58_lang["streams"][0]["disposition"], j_58_lang

        with open(ts_prog, "rb") as tf:
            ts_bytes = tf.read()
        p_58_pipe = subprocess.run(
            [XUM, "--ffprobe", "-v", "error", "-f", "mpegts", "-show_format", "-of", "json", "pipe:0"],
            cwd=ROOT, input=ts_bytes, capture_output=True, check=True,
        )
        j_58_pipe = json.loads(p_58_pipe.stdout.decode("utf-8"))
        assert "format" in j_58_pipe and float(j_58_pipe["format"].get("duration", 0)) > 0, j_58_pipe
        passed += 1

        # 59. Phase H: 2-pass log enforcement, -vsync cfr vs vfr, raw_es incremental stdout pipe
        p59_log = os.path.join(tmp, "w59_pass.log")
        out_59_2p = os.path.join(tmp, "w59_2p.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-t", "0.6", "-i", clip_a, "-c:v", "libx264", "-b:v", "900k", "-pass", "1", "-passlogfile", p59_log, "-f", "null", "/dev/null"], label="w59-pass1")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-t", "0.6", "-i", clip_a, "-c:v", "libx264", "-pass", "2", "-passlogfile", p59_log, out_59_2p], label="w59-pass2")
        ffmpeg_decode_check(out_59_2p)
        p59_miss = subprocess.run(
            [XUM, "--ffmpeg", "-y", "--strict", "-t", "0.5", "-i", clip_a, "-c:v", "libx264", "-pass", "2", "-passlogfile", os.path.join(tmp, "w59_missing.log"), os.path.join(tmp, "w59_fail.mp4")],
            cwd=ROOT, capture_output=True, text=True, check=False,
        )
        assert p59_miss.returncode != 0, "expected missing passlogfile in pass 2 to fail"

        out_59_cfr = os.path.join(tmp, "w59_cfr.mp4")
        out_59_vfr = os.path.join(tmp, "w59_vfr.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.8", "-vf", "select='not(mod(n\\,4))'", "-vsync", "cfr", "-an", out_59_cfr], label="w59-vsync-cfr")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.8", "-vf", "select='not(mod(n\\,4))'", "-vsync", "vfr", "-an", out_59_vfr], label="w59-vsync-vfr")
        ffmpeg_decode_check(out_59_cfr)
        ffmpeg_decode_check(out_59_vfr)
        j_59_cfr = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=nb_read_frames", "-of", "json", out_59_cfr], capture_output=True, text=True, check=True).stdout)
        j_59_vfr = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=nb_read_frames", "-of", "json", out_59_vfr], capture_output=True, text=True, check=True).stdout)
        assert int(j_59_cfr["streams"][0]["nb_read_frames"]) > int(j_59_vfr["streams"][0]["nb_read_frames"]), (j_59_cfr, j_59_vfr)

        p59_h264 = subprocess.run(
            [XUM, "--ffmpeg", "-v", "error", "-i", clip_a, "-t", "0.5", "-an", "-c:v", "copy", "-f", "h264", "-bsf:v", "h264_mp4toannexb", "pipe:1"],
            cwd=ROOT, capture_output=True, check=True,
        )
        assert p59_h264.stdout[:4] == b"\x00\x00\x00\x01", p59_h264.stdout[:16]
        subprocess.run(["ffmpeg", "-v", "error", "-f", "h264", "-i", "pipe:0", "-f", "null", "-"], input=p59_h264.stdout, capture_output=True, check=True)

        p59_adts = subprocess.run(
            [XUM, "--ffmpeg", "-v", "error", "-i", audio_m4a, "-t", "0.5", "-vn", "-c:a", "copy", "-f", "adts", "pipe:1"],
            cwd=ROOT, capture_output=True, check=True,
        )
        assert len(p59_adts.stdout) > 16 and p59_adts.stdout[0] == 0xFF and (p59_adts.stdout[1] & 0xF0) == 0xF0, p59_adts.stdout[:16]
        subprocess.run(["ffmpeg", "-v", "error", "-f", "aac", "-i", "pipe:0", "-f", "null", "-"], input=p59_adts.stdout, capture_output=True, check=True)
        passed += 1

        # 60. Phase J: concurrent multi-output fanout safety, complex filter parity, -maxrate, additive -ss
        out_60a = os.path.join(tmp, "w60_multi_a.mp4")
        out_60b = os.path.join(tmp, "w60_multi_b.mp4")
        run_cmd([
            XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a,
            "-t", "0.6", "-vf", "avgblur=sizeX=2", "-af", "aformat=sample_rates=22050:channel_layouts=mono", out_60a,
            "-t", "0.6", "-vf", "scale=320:180", "-af", "lowshelf=f=120:g=3", "-ar", "16000", out_60b,
        ], label="w60-multi-out")
        ffmpeg_decode_check(out_60a)
        ffmpeg_decode_check(out_60b)
        j_60a = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,sample_rate", "-of", "json", out_60a], capture_output=True, text=True, check=True).stdout)
        j_60b = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,sample_rate", "-of", "json", out_60b], capture_output=True, text=True, check=True).stdout)
        assert [s for s in j_60a["streams"] if s["codec_type"] == "audio"][0]["sample_rate"] == "22050", j_60a
        v_60b = [s for s in j_60b["streams"] if s["codec_type"] == "video"][0]
        a_60b = [s for s in j_60b["streams"] if s["codec_type"] == "audio"][0]
        assert int(v_60b["width"]) == 320 and int(v_60b["height"]) == 180 and a_60b["sample_rate"] == "16000", j_60b

        out_60c = os.path.join(tmp, "w60_fc_parity.mp4")
        run_cmd([
            XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.5",
            "-filter_complex", "[0:v]tpad=stop_duration=0.3[v];[0:a]aformat=sample_rates=22050:channel_layouts=mono[a]",
            "-map", "[v]", "-map", "[a]", out_60c,
        ], label="w60-fc-parity")
        ffmpeg_decode_check(out_60c)
        j_60c = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,sample_rate", "-of", "json", out_60c], capture_output=True, text=True, check=True).stdout)
        assert [s for s in j_60c["streams"] if s["codec_type"] == "audio"][0]["sample_rate"] == "22050", j_60c

        out_60d = os.path.join(tmp, "w60_add_ss.mp4")
        run_cmd([
            XUM, "--ffmpeg", "-y", "--strict", "-ss", "1.0", "-i", clip_a,
            "-ss", "1.0", "-maxrate", "800k", "-bufsize", "1600k", out_60d,
        ], label="w60-add-ss-maxrate")
        ffmpeg_decode_check(out_60d)
        dur_60d = float(json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", out_60d], capture_output=True, text=True, check=True).stdout)["format"]["duration"])
        assert 0.25 <= dur_60d <= 0.85, dur_60d
        passed += 1

        # 61. Phase K: ffprobe tags/disposition entry suppression, flat/csv/xml formatting, -pretty json
        p_61_ftag, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_entries", "format_tags=title", "-of", "default=noprint_wrappers=1:nokey=1", out_tag], label="w61-format-tags")
        assert p_61_ftag.stdout.strip() == "XumTest", repr(p_61_ftag.stdout)

        p_61_stag, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream_tags=language", "-of", "csv=p=0", multi_in], label="w61-stream-tags-csv")
        assert p_61_stag.stdout.strip() == "eng", repr(p_61_stag.stdout)

        p_61_disp, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream_disposition=default", "-of", "default=noprint_wrappers=1:nokey=1", clip_a], label="w61-stream-disp")
        assert p_61_disp.stdout.strip() in ("0", "1"), repr(p_61_disp.stdout)

        p_61_def, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_streams", "-of", "default", clip_a], label="w61-default-no-json")
        assert "DISPOSITION:default=" in p_61_def.stdout and "disposition={" not in p_61_def.stdout, p_61_def.stdout

        p_61_xml, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_streams", "-of", "xml", clip_a], label="w61-xml-disp")
        root_61 = ET.fromstring(p_61_xml.stdout)
        st_el_61 = root_61.find("streams/stream")
        assert st_el_61 is not None and "disposition" not in st_el_61.attrib, p_61_xml.stdout
        disp_el_61 = st_el_61.find("disposition")
        assert disp_el_61 is not None and "default" in disp_el_61.attrib, p_61_xml.stdout

        p_61_pj, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_entries", "format=duration", "-pretty", "-of", "json", clip_a], label="w61-pretty-json")
        j_61_pj = json.loads(p_61_pj.stdout)
        assert j_61_pj["format"]["duration"].startswith("0:00:02."), j_61_pj
        passed += 1

        # 62. Phase L: Secondary input per-input -ss/-t trimming
        out_62a = os.path.join(tmp, "w62_sec_trim_mux.mp4")
        run_cmd([
            XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-ss", "0.5", "-t", "0.7", "-i", audio_m4a,
            "-map", "0:v", "-map", "1:a", "-c", "copy", "-shortest", out_62a,
        ], label="w62-sec-trim-mux")
        ffmpeg_decode_check(out_62a)
        dur_62a = float(json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", out_62a], capture_output=True, text=True, check=True).stdout)["format"]["duration"])
        assert 0.5 <= dur_62a <= 1.1, dur_62a

        out_62b = os.path.join(tmp, "w62_sec_trim_hstack.mp4")
        run_cmd([
            XUM, "--ffmpeg", "-y", "--strict", "-t", "0.6", "-i", clip_a, "-ss", "0.5", "-t", "0.6", "-i", clip_b,
            "-filter_complex", "hstack", out_62b,
        ], label="w62-sec-trim-hstack")
        ffmpeg_decode_check(out_62b)
        v_62b = [s for s in ffprobe_dims_and_streams(out_62b)["streams"] if s["codec_type"] == "video"][0]
        assert int(v_62b["width"]) >= 1280, v_62b
        passed += 1

        # 63. Phase N: Trimmed portable re-encoded audio (VP9/Opus, libx264+maxrate) & Phase-4 drawtext A/V sync
        out_63a = os.path.join(tmp, "w63_vp9_trim.webm")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-ss", "0.5", "-t", "0.7", "-i", clip_a, "-c:v", "libvpx-vp9", out_63a], label="w63-vp9-trim")
        ffmpeg_decode_check(out_63a)
        j_63a = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", out_63a], capture_output=True, text=True, check=True).stdout)
        pk_63a = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "packet=pts_time", "-of", "json", out_63a], capture_output=True, text=True, check=True).stdout)["packets"]
        dur_63a = float(j_63a["format"]["duration"])
        last_a_63a = float(pk_63a[-1]["pts_time"]) if pk_63a else 0.0
        assert 0.45 <= dur_63a <= 1.1 and 0.4 <= last_a_63a <= 1.1, (j_63a, last_a_63a)

        out_63b = os.path.join(tmp, "w63_p4_sync.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-ss", "0.8", "-t", "0.7", "-i", clip_a, "-vf", "drawtext=text='Sync63':x=10:y=10", out_63b], label="w63-p4-sync")
        ffmpeg_decode_check(out_63b)
        j_63b = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,duration", "-of", "json", out_63b], capture_output=True, text=True, check=True).stdout)
        a_63b = [s for s in j_63b["streams"] if s["codec_type"] == "audio"]
        assert 0.5 <= float(j_63b["format"]["duration"]) <= 1.0 and a_63b and 0.5 <= float(a_63b[0]["duration"]) <= 1.0, j_63b

        out_63c = os.path.join(tmp, "w63_port_aac_trim.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-ss", "0.8", "-t", "0.6", "-i", clip_a, "-c:v", "libx264", "-maxrate", "800k", "-c:a", "aac", out_63c], label="w63-port-aac-trim")
        ffmpeg_decode_check(out_63c)
        dur_63c = float(json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", out_63c], capture_output=True, text=True, check=True).stdout)["format"]["duration"])
        assert 0.4 <= dur_63c <= 0.9, dur_63c
        passed += 1

        # 64. Phase O: trim / extract / speed flag-drop fixes
        out_64a = os.path.join(tmp, "w64_trim_an.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-ss", "0.5", "-t", "0.7", "-an", out_64a], label="w64-trim-an")
        ffmpeg_decode_check(out_64a)
        j_64a = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", out_64a], capture_output=True, text=True, check=True).stdout)
        assert not [s for s in j_64a["streams"] if s["codec_type"] == "audio"] and 0.45 <= float(j_64a["format"]["duration"]) <= 1.0, j_64a

        out_64b = os.path.join(tmp, "w64_trim_ar.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-ss", "0.5", "-t", "0.7", "-ar", "22050", out_64b], label="w64-trim-ar")
        ffmpeg_decode_check(out_64b)
        j_64b = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,sample_rate", "-of", "json", out_64b], capture_output=True, text=True, check=True).stdout)
        a_64b = [s for s in j_64b["streams"] if s["codec_type"] == "audio"]
        assert a_64b and a_64b[0]["sample_rate"] == "22050" and 0.45 <= float(j_64b["format"]["duration"]) <= 1.0, j_64b

        out_64c = os.path.join(tmp, "w64_vn_trim_vol.wav")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-ss", "0.5", "-t", "0.7", "-vn", "-af", "volume=0.5", out_64c], label="w64-vn-trim-vol")
        ffmpeg_decode_check(out_64c)
        dur_64c = float(json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", out_64c], capture_output=True, text=True, check=True).stdout)["format"]["duration"])
        assert 0.5 <= dur_64c <= 0.9, dur_64c

        out_64d = os.path.join(tmp, "w64_vn_trim_speed.wav")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-ss", "0.5", "-t", "1.0", "-vn", "-af", "atempo=2.0", out_64d], label="w64-vn-trim-speed")
        ffmpeg_decode_check(out_64d)
        dur_64d = float(json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", out_64d], capture_output=True, text=True, check=True).stdout)["format"]["duration"])
        assert 0.35 <= dur_64d <= 0.7, dur_64d
        passed += 1

        # 65. Phase O: remux container tags + trim / -an, stream+container tags together, vcopy+acodec trim
        out_65a = os.path.join(tmp, "w65_trim_an_tag.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-ss", "0.5", "-t", "0.8", "-c", "copy", "-an", "-metadata", "title=TrimNoAud", out_65a], label="w65-trim-an-tag")
        ffmpeg_decode_check(out_65a)
        j_65a = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=title:stream=codec_type", "-of", "json", out_65a], capture_output=True, text=True, check=True).stdout)
        assert not [s for s in j_65a["streams"] if s["codec_type"] == "audio"] and j_65a["format"]["tags"]["title"] == "TrimNoAud", j_65a

        out_65b = os.path.join(tmp, "w65_both_tags.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-c", "copy", "-metadata", "title=BothTags", "-metadata:s:a:0", "language=fra", out_65b], label="w65-both-tags")
        ffmpeg_decode_check(out_65b)
        j_65b = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=title:stream=codec_type:stream_tags=language", "-of", "json", out_65b], capture_output=True, text=True, check=True).stdout)
        a_65b = [s for s in j_65b["streams"] if s["codec_type"] == "audio"]
        assert j_65b["format"]["tags"]["title"] == "BothTags" and a_65b and a_65b[0]["tags"]["language"] == "fra", j_65b

        out_65c = os.path.join(tmp, "w65_vcopy_acodec_trim.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-ss", "0.5", "-t", "0.7", "-c:v", "copy", "-c:a", "aac", out_65c], label="w65-vcopy-acodec-trim")
        ffmpeg_decode_check(out_65c)
        j_65c = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "json", out_65c], capture_output=True, text=True, check=True).stdout)
        a_65c = [s for s in j_65c["streams"] if s["codec_type"] == "audio"]
        assert a_65c and float(a_65c[0]["duration"]) <= 1.1, j_65c
        passed += 1

        # 66. Phase R: -ss/-to/-copyts timestamp semantics & -filter_complex DAG audio filter routing
        out_66a = os.path.join(tmp, "w66_in_ss_out_to.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-ss", "1.0", "-i", clip_a, "-to", "0.8", out_66a], label="w66-in-ss-out-to")
        ffmpeg_decode_check(out_66a)
        dur_66a = float(json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", out_66a], capture_output=True, text=True, check=True).stdout)["format"]["duration"])
        assert 0.55 <= dur_66a <= 1.05, dur_66a

        out_66b = os.path.join(tmp, "w66_copyts_to.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-ss", "1.0", "-i", clip_a, "-copyts", "-to", "1.8", out_66b], label="w66-copyts-to")
        ffmpeg_decode_check(out_66b)
        dur_66b = float(json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", out_66b], capture_output=True, text=True, check=True).stdout)["format"]["duration"])
        assert 0.55 <= dur_66b <= 1.05, dur_66b

        out_66c = os.path.join(tmp, "w66_fc_audio_w9.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-filter_complex", "[0:v]scale=320:180[v];[0:a]lowshelf=f=200:g=3,flanger[a]", "-map", "[v]", "-map", "[a]", out_66c], label="w66-fc-audio-w9")
        ffmpeg_decode_check(out_66c)
        j_66c = ffprobe_dims_and_streams(out_66c)
        v_66c = [s for s in j_66c["streams"] if s["codec_type"] == "video"]
        a_66c = [s for s in j_66c["streams"] if s["codec_type"] == "audio"]
        assert v_66c and int(v_66c[0]["width"]) == 320 and int(v_66c[0]["height"]) == 180 and a_66c, j_66c
        passed += 1

        # 67. Phase S/S0: run metadata, mux MKV/trim/metadata, concat trim/-an/metadata & concat+vf
        out_67a = os.path.join(tmp, "w67_run_meta.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-vf", "scale=320:180", "-metadata", "title=RunMeta", out_67a], label="w67-run-meta")
        ffmpeg_decode_check(out_67a)
        j_67a = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=title:stream=codec_type,width,height", "-of", "json", out_67a], capture_output=True, text=True, check=True).stdout)
        v_67a = [s for s in j_67a["streams"] if s["codec_type"] == "video"]
        assert v_67a and int(v_67a[0]["width"]) == 320 and j_67a["format"]["tags"]["title"] == "RunMeta", j_67a

        out_67b = os.path.join(tmp, "w67_mux_mkv_meta.mkv")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-i", clip_b, "-map", "0:v", "-map", "1:a", "-c", "copy", "-t", "0.8", "-metadata", "title=MuxMkv", "-metadata", "artist=XumArt", out_67b], label="w67-mux-mkv-meta")
        ffmpeg_decode_check(out_67b)
        j_67b = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name,duration:format_tags", "-of", "json", out_67b], capture_output=True, text=True, check=True).stdout)
        tags_67b = {k.lower(): v for k, v in j_67b["format"].get("tags", {}).items()}
        assert "matroska" in j_67b["format"]["format_name"] and float(j_67b["format"]["duration"]) <= 1.15, j_67b
        assert tags_67b.get("title") == "MuxMkv" and tags_67b.get("artist") == "XumArt", j_67b
        j_67b_x = json.loads(run_cmd([XUM, "--ffprobe", "-v", "error", "-show_entries", "format=format_name,duration:format_tags", "-of", "json", out_67b], label="w67-mux-mkv-xprobe")[0].stdout)
        tags_67b_x = {k.lower(): v for k, v in j_67b_x["format"].get("tags", {}).items()}
        assert tags_67b_x.get("title") == "MuxMkv" and tags_67b_x.get("artist") == "XumArt", j_67b_x

        cat_list_67 = os.path.join(tmp, "w67_cat_list.txt")
        with open(cat_list_67, "w", encoding="utf-8") as cf:
            cf.write(f"file '{clip_a}'\nfile '{clip_a}'\n")
        out_67c = os.path.join(tmp, "w67_cat_trim_an_meta.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-f", "concat", "-safe", "0", "-i", cat_list_67, "-c", "copy", "-an", "-t", "1.0", "-metadata", "title=CatMeta", out_67c], label="w67-cat-trim-an-meta")
        ffmpeg_decode_check(out_67c)
        j_67c = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:format_tags=title:stream=codec_type", "-of", "json", out_67c], capture_output=True, text=True, check=True).stdout)
        assert not [s for s in j_67c["streams"] if s["codec_type"] == "audio"] and float(j_67c["format"]["duration"]) <= 1.35 and j_67c["format"]["tags"]["title"] == "CatMeta", j_67c

        out_67d = os.path.join(tmp, "w67_cat_vf_scale.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-f", "concat", "-safe", "0", "-i", cat_list_67, "-vf", "scale=320:180", "-c:v", "libx264", out_67d], label="w67-cat-vf-scale")
        ffmpeg_decode_check(out_67d)
        j_67d = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height", "-of", "json", out_67d], capture_output=True, text=True, check=True).stdout)
        v_67d = [s for s in j_67d["streams"] if s["codec_type"] == "video"]
        assert v_67d and int(v_67d[0]["width"]) == 320 and float(j_67d["format"]["duration"]) >= 3.5, j_67d
        passed += 1

        # 68. Phase S: frames+vf, reverse/areverse trim+-an, speed trim+mkv+meta, gif output trim
        out_68a = os.path.join(tmp, "w68_frame_crop_flip.png")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-ss", "0.5", "-vf", "crop=160:90:0:0,hflip", "-vframes", "1", out_68a], label="w68-frame-crop-flip")
        j_68a = ffprobe_dims_and_streams(out_68a)
        v_68a = [s for s in j_68a["streams"] if s["codec_type"] == "video"]
        assert v_68a and int(v_68a[0]["width"]) == 160 and int(v_68a[0]["height"]) == 90, j_68a

        out_68b = os.path.join(tmp, "w68_rev_trim_an.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-ss", "0.5", "-t", "0.8", "-vf", "reverse", "-an", out_68b], label="w68-rev-trim-an")
        ffmpeg_decode_check(out_68b)
        j_68b = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", out_68b], capture_output=True, text=True, check=True).stdout)
        assert not [s for s in j_68b["streams"] if s["codec_type"] == "audio"] and 0.5 <= float(j_68b["format"]["duration"]) <= 1.1, j_68b

        out_68c = os.path.join(tmp, "w68_arev_trim.wav")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-ss", "0.5", "-t", "0.8", "-vn", "-af", "areverse", out_68c], label="w68-arev-trim")
        ffmpeg_decode_check(out_68c)
        dur_68c = float(json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", out_68c], capture_output=True, text=True, check=True).stdout)["format"]["duration"])
        assert 0.6 <= dur_68c <= 1.0, dur_68c

        out_68d = os.path.join(tmp, "w68_spd_trim_mkv_meta.mkv")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-ss", "0.5", "-t", "1.0", "-vf", "setpts=0.5*PTS", "-af", "atempo=2.0", "-metadata", "title=SpdMkv", out_68d], label="w68-spd-trim-mkv-meta")
        ffmpeg_decode_check(out_68d)
        j_68d = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name,duration:format_tags", "-of", "json", out_68d], capture_output=True, text=True, check=True).stdout)
        tags_68d = {k.lower(): v for k, v in j_68d["format"].get("tags", {}).items()}
        assert "matroska" in j_68d["format"]["format_name"] and 0.3 <= float(j_68d["format"]["duration"]) <= 0.8 and tags_68d.get("title") == "SpdMkv", j_68d

        out_68e = os.path.join(tmp, "w68_gif_out_trim.gif")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-ss", "0.5", "-t", "0.7", "-vf", "scale=240:-1,fps=10", out_68e], label="w68-gif-out-trim")
        j_68e = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width", "-of", "json", out_68e], capture_output=True, text=True, check=True).stdout)
        v_68e = [s for s in j_68e["streams"] if s["codec_type"] == "video"]
        assert v_68e and int(v_68e[0]["width"]) == 240 and float(j_68e["format"]["duration"]) <= 1.0, j_68e
        passed += 1

        # 69. Phase V: stream vs container metadata isolation, .mov tags, generate MKV+meta
        out_69a = os.path.join(tmp, "w69_meta_iso.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-c", "copy", "-metadata", "title=ContOnly", "-metadata:s:a:0", "language=deu", "-metadata:s:a:0", "title=AudName", out_69a], label="w69-meta-iso")
        ffmpeg_decode_check(out_69a)
        j_69a = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags:stream=codec_type:stream_tags=language", "-of", "json", out_69a], capture_output=True, text=True, check=True).stdout)
        a_69a = [s for s in j_69a["streams"] if s["codec_type"] == "audio"]
        assert j_69a["format"]["tags"].get("title") == "ContOnly" and "language" not in j_69a["format"]["tags"], j_69a
        assert a_69a and a_69a[0]["tags"].get("language") == "deu", j_69a

        out_69b = os.path.join(tmp, "w69_mov_tag.mov")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-c", "copy", "-metadata", "title=MovTag", out_69b], label="w69-mov-tag")
        ffmpeg_decode_check(out_69b)
        j_69b = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name:format_tags=title", "-of", "json", out_69b], capture_output=True, text=True, check=True).stdout)
        assert "mov" in j_69b["format"]["format_name"] and j_69b["format"]["tags"].get("title") == "MovTag", j_69b

        out_69c = os.path.join(tmp, "w69_gen_mkv.mkv")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-f", "lavfi", "-i", "testsrc=duration=1:size=320x180:rate=25", "-metadata", "title=GenMkv", out_69c], label="w69-gen-mkv")
        ffmpeg_decode_check(out_69c)
        j_69c = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name:format_tags=title:stream=codec_type,width,height", "-of", "json", out_69c], capture_output=True, text=True, check=True).stdout)
        v_69c = [s for s in j_69c["streams"] if s["codec_type"] == "video"]
        assert "matroska" in j_69c["format"]["format_name"] and v_69c and int(v_69c[0]["width"]) == 320 and j_69c["format"]["tags"].get("title") == "GenMkv", j_69c
        passed += 1

        # 70. Phase W: ffprobe bool flags/json=c=1/flat=s=_:h=0/file://, loop+vf+mkv, compose mkv+meta, still_loop+crop/hflip
        res_70a = run_cmd([XUM, "--ffprobe", "-v", "error", "-bitexact", "-show_entries", "format=format_name", "-of", "json=c=1", f"file://{clip_a}"], label="w70-ffprobe-cjson")[0].stdout.strip()
        assert "\n" not in res_70a and json.loads(res_70a)["format"]["format_name"], res_70a

        res_70b = run_cmd([XUM, "--ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "flat=s=_:h=0", clip_a], label="w70-ffprobe-flat-nh")[0].stdout.strip().splitlines()
        assert "width=640" in res_70b and "height=360" in res_70b and not any(ln.startswith("streams.") for ln in res_70b), res_70b

        out_70c = os.path.join(tmp, "w70_loop_scale.mkv")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-stream_loop", "1", "-i", clip_a, "-vf", "scale=320:180", "-metadata", "title=LoopScale", out_70c], label="w70-loop-scale")
        ffmpeg_decode_check(out_70c)
        j_70c = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name,duration:format_tags=title:stream=codec_type,width,height", "-of", "json", out_70c], capture_output=True, text=True, check=True).stdout)
        v_70c = [s for s in j_70c["streams"] if s["codec_type"] == "video"]
        assert "matroska" in j_70c["format"]["format_name"] and v_70c and int(v_70c[0]["width"]) == 320 and float(j_70c["format"]["duration"]) >= 3.5 and j_70c["format"]["tags"].get("title") == "LoopScale", j_70c

        out_70d = os.path.join(tmp, "w70_comp_mkv.mkv")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-i", clip_b, "-filter_complex", "hstack", "-t", "0.8", "-metadata", "title=CompMkv", out_70d], label="w70-comp-mkv")
        ffmpeg_decode_check(out_70d)
        j_70d = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name,duration:format_tags=title:stream=codec_type,width", "-of", "json", out_70d], capture_output=True, text=True, check=True).stdout)
        v_70d = [s for s in j_70d["streams"] if s["codec_type"] == "video"]
        assert "matroska" in j_70d["format"]["format_name"] and v_70d and int(v_70d[0]["width"]) >= 1280 and float(j_70d["format"]["duration"]) <= 1.15 and j_70d["format"]["tags"].get("title") == "CompMkv", j_70d

        out_70e = os.path.join(tmp, "w70_still_loop_crop.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-loop", "1", "-i", in_png, "-i", audio_m4a, "-vf", "crop=160:90:0:0,hflip", "-t", "0.8", "-shortest", out_70e], label="w70-still-loop-crop")
        ffmpeg_decode_check(out_70e)
        j_70e = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height", "-of", "json", out_70e], capture_output=True, text=True, check=True).stdout)
        v_70e = [s for s in j_70e["streams"] if s["codec_type"] == "video"]
        a_70e = [s for s in j_70e["streams"] if s["codec_type"] == "audio"]
        assert v_70e and int(v_70e[0]["width"]) == 160 and int(v_70e[0]["height"]) == 90 and a_70e and 0.55 <= float(j_70e["format"]["duration"]) <= 1.1, j_70e
        passed += 1

        # 71. Phase X: concat inpoint/outpoint + single-entry list, fps with trim+-an+mkv+meta
        cat_list_71a = os.path.join(tmp, "w71_in_out.txt")
        with open(cat_list_71a, "w", encoding="utf-8") as cf:
            cf.write(f"file '{clip_a}'\ninpoint 0.5\noutpoint 1.1\nfile '{clip_a}'\ninpoint 0.8\noutpoint 1.4\n")
        out_71a = os.path.join(tmp, "w71_cat_inout.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-f", "concat", "-safe", "0", "-i", cat_list_71a, "-c", "copy", out_71a], label="w71-cat-inout")
        ffmpeg_decode_check(out_71a)
        dur_71a = float(json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", out_71a], capture_output=True, text=True, check=True).stdout)["format"]["duration"])
        assert 0.9 <= dur_71a <= 1.6, dur_71a

        cat_list_71b = os.path.join(tmp, "w71_single.txt")
        with open(cat_list_71b, "w", encoding="utf-8") as cf:
            cf.write(f"file '{clip_a}'\ninpoint 0.5\noutpoint 1.2\n")
        out_71b = os.path.join(tmp, "w71_cat_single.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-f", "concat", "-safe", "0", "-i", cat_list_71b, "-c", "copy", out_71b], label="w71-cat-single")
        ffmpeg_decode_check(out_71b)
        dur_71b = float(json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", out_71b], capture_output=True, text=True, check=True).stdout)["format"]["duration"])
        assert 0.45 <= dur_71b <= 1.0, dur_71b

        out_71c = os.path.join(tmp, "w71_fps_mkv_an.mkv")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-ss", "0.5", "-t", "0.8", "-vf", "fps=15", "-an", "-metadata", "title=FpsMkv", out_71c], label="w71-fps-mkv-an")
        ffmpeg_decode_check(out_71c)
        j_71c = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name,duration:format_tags=title:stream=codec_type", "-of", "json", out_71c], capture_output=True, text=True, check=True).stdout)
        assert "matroska" in j_71c["format"]["format_name"] and not [s for s in j_71c["streams"] if s["codec_type"] == "audio"] and 0.5 <= float(j_71c["format"]["duration"]) <= 1.1 and j_71c["format"]["tags"].get("title") == "FpsMkv", j_71c
        passed += 1

        # 72. Phase Z: audio_dsp trim sync + container/meta post-remux, extract aiff/opus/tagged m4a, tag.run_tag mkv meta
        out_72a = os.path.join(tmp, "w72_adsp_trim_sync.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-ss", "0.5", "-t", "1.0", "-i", clip_a, "-af", "volume=-6dB", out_72a], label="w72-adsp-trim-sync")
        ffmpeg_decode_check(out_72a)
        j_72a = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration:format=duration", "-of", "json", out_72a], capture_output=True, text=True, check=True).stdout)
        v_72a = [s for s in j_72a["streams"] if s["codec_type"] == "video"]
        a_72a = [s for s in j_72a["streams"] if s["codec_type"] == "audio"]
        assert v_72a and a_72a and 0.7 <= float(v_72a[0]["duration"]) <= 1.5 and 0.7 <= float(a_72a[0]["duration"]) <= 1.5, j_72a

        out_72b = os.path.join(tmp, "w72_adsp_meta.mov")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-af", "volume=-6dB", "-metadata", "title=QuietMix", out_72b], label="w72-adsp-meta-mov")
        ffmpeg_decode_check(out_72b)
        j_72b = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=major_brand,title", "-of", "json", out_72b], capture_output=True, text=True, check=True).stdout)
        assert j_72b["format"]["tags"].get("major_brand", "").strip() == "qt" and j_72b["format"]["tags"].get("title") == "QuietMix", j_72b

        out_72c_aif = os.path.join(tmp, "w72_ext.aiff")
        out_72c_ops = os.path.join(tmp, "w72_ext.opus")
        out_72c_m4a = os.path.join(tmp, "w72_ext.m4a")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-vn", out_72c_aif], label="w72-extract-aiff")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-vn", out_72c_ops], label="w72-extract-opus")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-vn", "-metadata", "title=Track72", out_72c_m4a], label="w72-extract-m4a-tag")
        j_72_aif = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name", "-of", "json", out_72c_aif], capture_output=True, text=True, check=True).stdout)
        j_72_ops = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name:stream=codec_name", "-of", "json", out_72c_ops], capture_output=True, text=True, check=True).stdout)
        j_72_m4a = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=title", "-of", "json", out_72c_m4a], capture_output=True, text=True, check=True).stdout)
        assert "aiff" in j_72_aif["format"]["format_name"] and j_72_ops["streams"][0]["codec_name"] == "opus" and j_72_m4a["format"]["tags"].get("title") == "Track72", (j_72_aif, j_72_ops, j_72_m4a)

        out_72d = os.path.join(tmp, "w72_tag_sub.mkv")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-i", sub_srt, "-c", "copy", "-metadata", "title=MkvSubTag", out_72d], label="w72-tag-mkv")
        ffmpeg_decode_check(out_72d)
        j_72d = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name:format_tags=title:stream=codec_type", "-of", "json", out_72d], capture_output=True, text=True, check=True).stdout)
        assert "matroska" in j_72d["format"]["format_name"] and j_72d["format"]["tags"].get("title") == "MkvSubTag" and any(s["codec_type"] == "subtitle" for s in j_72d["streams"]), j_72d
        passed += 1

        # 73. Phase AA: multi-stage pipeline with dyn_expr stage_a, hue+volume, and DAG metadata
        out_73a = os.path.join(tmp, "w73_pad_speed.mkv")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-vf", "pad=720:480:40:60:black,setpts=0.5*PTS", "-metadata", "title=PadFast", out_73a], label="w73-pipe-pad-speed-meta")
        ffmpeg_decode_check(out_73a)
        j_73a = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name,duration:format_tags=title:stream=codec_type,width,height", "-of", "json", out_73a], capture_output=True, text=True, check=True).stdout)
        v_73a = [s for s in j_73a["streams"] if s["codec_type"] == "video"]
        assert "matroska" in j_73a["format"]["format_name"] and v_73a and int(v_73a[0]["width"]) == 720 and int(v_73a[0]["height"]) == 480 and 0.9 <= float(j_73a["format"]["duration"]) <= 1.6 and j_73a["format"]["tags"].get("title") == "PadFast", j_73a

        out_73b = os.path.join(tmp, "w73_hue_vol.flv")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-vf", "hue=h=90", "-af", "volume=-6dB", out_73b], label="w73-pipe-hue-vol-flv")
        ffmpeg_decode_check(out_73b)
        j_73b = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name:stream=codec_type", "-of", "json", out_73b], capture_output=True, text=True, check=True).stdout)
        assert "flv" in j_73b["format"]["format_name"] and any(s["codec_type"] == "video" for s in j_73b["streams"]) and any(s["codec_type"] == "audio" for s in j_73b["streams"]), j_73b

        out_73c = os.path.join(tmp, "w73_dag_meta.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-filter_complex", "[0:v]scale=320:180[v];[0:a]volume=-3dB[a]", "-map", "[v]", "-map", "[a]", "-metadata", "title=DagTag", out_73c], label="w73-dag-meta")
        ffmpeg_decode_check(out_73c)
        j_73c = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=title:stream=codec_type,width,height", "-of", "json", out_73c], capture_output=True, text=True, check=True).stdout)
        v_73c = [s for s in j_73c["streams"] if s["codec_type"] == "video"]
        assert v_73c and int(v_73c[0]["width"]) == 320 and int(v_73c[0]["height"]) == 180 and j_73c["format"]["tags"].get("title") == "DagTag", j_73c
        passed += 1

        # 74. Phase AB: filter/alias parity, dyn_expr mov/meta, trim mov, vcopy+acodec meta, master trim+meta
        out_74a = os.path.join(tmp, "w74_filter_fixes.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-codec:v", "libx264", "-codec:a", "aac", "-filter_threads", "2", "-vf", "crop=160:120,drawtext=text='Show timecode':fontsize=20", "-af", "volume=eval=frame:volume=-6dB,adelay=200:all=1", out_74a], label="w74-filter-fixes")
        ffmpeg_decode_check(out_74a)
        j_74a = ffprobe_dims_and_streams(out_74a)
        v_74a = [s for s in j_74a["streams"] if s["codec_type"] == "video"]
        assert v_74a and int(v_74a[0]["width"]) == 160 and int(v_74a[0]["height"]) == 120 and any(s["codec_type"] == "audio" for s in j_74a["streams"]), j_74a

        out_74b = os.path.join(tmp, "w74_dyn_box.mov")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-vf", "drawbox=x=8:y=8:w=40:h=40:color=red", "-metadata", "title=BoxMov", out_74b], label="w74-dyn-expr-meta-mov")
        ffmpeg_decode_check(out_74b)
        j_74b = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=major_brand,title", "-of", "json", out_74b], capture_output=True, text=True, check=True).stdout)
        assert j_74b["format"]["tags"].get("major_brand", "").strip() == "qt" and j_74b["format"]["tags"].get("title") == "BoxMov", j_74b

        out_74c = os.path.join(tmp, "w74_trim.mov")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-ss", "0.5", "-t", "1.0", "-i", clip_a, out_74c], label="w74-trim-mov")
        ffmpeg_decode_check(out_74c)
        j_74c = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:format_tags=major_brand", "-of", "json", out_74c], capture_output=True, text=True, check=True).stdout)
        assert j_74c["format"]["tags"].get("major_brand", "").strip() == "qt" and 0.7 <= float(j_74c["format"]["duration"]) <= 1.4, j_74c

        out_74d = os.path.join(tmp, "w74_vcopy_acodec.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-c:v", "copy", "-c:a", "aac", "-metadata", "title=VcopyAac", out_74d], label="w74-vcopy-acodec-meta")
        ffmpeg_decode_check(out_74d)
        j_74d = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=title", "-of", "json", out_74d], capture_output=True, text=True, check=True).stdout)
        assert j_74d["format"]["tags"].get("title") == "VcopyAac", j_74d

        out_74e = os.path.join(tmp, "w74_master_trim.mkv")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-ss", "0.3", "-t", "0.8", "-i", clip_a, "-af", "dynaudnorm", "-metadata", "title=MasterTrim", out_74e], label="w74-master-trim-meta")
        ffmpeg_decode_check(out_74e)
        j_74e = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name,duration:format_tags=title", "-of", "json", out_74e], capture_output=True, text=True, check=True).stdout)
        assert "matroska" in j_74e["format"]["format_name"] and 0.5 <= float(j_74e["format"]["duration"]) <= 1.2 and j_74e["format"]["tags"].get("title") == "MasterTrim", j_74e
        passed += 1

        # 75. Phase AC: MP4/MKV SAR/DAR round-trip, MKV FlagDefault/FlagForced, ffprobe multi-interval & compact tags
        out_75_mp4 = os.path.join(tmp, "w75_sar.mp4")
        out_75_mkv = os.path.join(tmp, "w75_sar.mkv")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-vf", "setsar=4/3", out_75_mp4], label="w75-sar-mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-vf", "setsar=4/3", out_75_mkv], label="w75-sar-mkv")
        p_75_mp4, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-select_streams", "v:0", "-of", "json", "-show_streams", out_75_mp4], label="w75-ffprobe-sar-mp4")
        p_75_mkv, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-select_streams", "v:0", "-of", "json", "-show_streams", out_75_mkv], label="w75-ffprobe-sar-mkv")
        s_75_mp4 = json.loads(p_75_mp4.stdout)["streams"][0]
        s_75_mkv = json.loads(p_75_mkv.stdout)["streams"][0]
        assert s_75_mp4.get("sample_aspect_ratio") == "4:3" and s_75_mp4.get("display_aspect_ratio") == "64:27", s_75_mp4
        assert s_75_mkv.get("sample_aspect_ratio") == "4:3" and s_75_mkv.get("display_aspect_ratio") == "64:27", s_75_mkv

        out_75_d0 = os.path.join(tmp, "w75_disp0.mkv")
        out_75_df = os.path.join(tmp, "w75_dispf.mkv")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-c", "copy", "-disposition:a", "0", out_75_d0], label="w75-mkv-disp0")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-c", "copy", "-disposition:a", "forced", out_75_df], label="w75-mkv-dispf")
        p_75_d0, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-select_streams", "a:0", "-of", "json", "-show_streams", out_75_d0], label="w75-ffprobe-disp0")
        p_75_df, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-select_streams", "a:0", "-of", "json", "-show_streams", out_75_df], label="w75-ffprobe-dispf")
        assert json.loads(p_75_d0.stdout)["streams"][0]["disposition"]["default"] == 0
        assert json.loads(p_75_df.stdout)["streams"][0]["disposition"]["forced"] == 1

        p_75_ri, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_packets", "-read_intervals", "00:00:00%+#2,00:00:01%+#2", "-of", "json", clip_a], label="w75-ffprobe-ri")
        assert len(json.loads(p_75_ri.stdout)["packets"]) == 4, p_75_ri.stdout
        p_75_cmp, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_format", "-of", "compact", out_74d], label="w75-ffprobe-compact-tags")
        assert "tag:title=VcopyAac" in p_75_cmp.stdout, p_75_cmp.stdout
        passed += 1

        # 76. Phase AD: MKV multi-cluster round-trip, TS split/trim, HEVC AVI, -f tee guards & aliases, --no-clobber -y
        out_76_mkv1 = os.path.join(tmp, "w76_src.mkv")
        out_76_mkv2 = os.path.join(tmp, "w76_rt.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-c", "copy", "-metadata", "title=MkvCluster", out_76_mkv1], label="w76-mkv-src")
        p_76_dur_src = float(ffprobe_dims_and_streams(clip_a)["format"]["duration"])
        p_76_probe, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_format", "-of", "json", out_76_mkv1], label="w76-mkv-probe")
        j_76_m = json.loads(p_76_probe.stdout)
        assert abs(float(j_76_m["format"]["duration"]) - p_76_dur_src) < 0.25 and j_76_m["format"]["tags"].get("title") == "MkvCluster", j_76_m
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", out_76_mkv1, "-c", "copy", out_76_mkv2], label="w76-mkv-rt")
        ffmpeg_decode_check(out_76_mkv2)
        assert abs(float(ffprobe_dims_and_streams(out_76_mkv2)["format"]["duration"]) - p_76_dur_src) < 0.25

        in_76_ts = os.path.join(tmp, "w76_in.ts")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", clip_a, "-c", "copy", in_76_ts], check=True)
        out_76_tr = os.path.join(tmp, "w76_ts_trim.mp4")
        subprocess.run([XUM, "trim", in_76_ts, "--start", "0.2", "--end", "1.2", "-o", out_76_tr], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        ffmpeg_decode_check(out_76_tr)

        in_76_h265_avi = os.path.join(tmp, "w76_hevc.avi")
        out_76_h265_mp4 = os.path.join(tmp, "w76_hevc_rt.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-c:v", "libx265", "-bf", "0", "-t", "0.8", in_76_h265_avi], label="w76-hevc-avi-mk")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", in_76_h265_avi, "-c", "copy", out_76_h265_mp4], label="w76-hevc-avi-rt")
        ffmpeg_decode_check(out_76_h265_mp4)

        g_tee = subprocess.run([XUM, "--ffmpeg", "--sandbox-dir", tmp, "--no-network", "--no-clobber", "--explain", "-i", clip_a, "-c", "copy", "-f", "tee", "[f=mp4]/tmp/xum_escape_76.mp4"], capture_output=True, text=True)
        assert g_tee.returncode == 2, g_tee.stderr
        g_nc = subprocess.run([XUM, "--ffmpeg", "--no-clobber", "-y", "--explain", "-i", clip_a, clip_a], capture_output=True, text=True)
        assert g_nc.returncode == 2, g_nc.stderr

        out_76_tmkv = os.path.join(tmp, "w76_tee.mkv")
        out_76_tmov = os.path.join(tmp, "w76_tee.mov")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-c", "copy", "-metadata", "title=TeeTag", "-f", "tee", f"[f=matroska]{out_76_tmkv}|{out_76_tmov}"], label="w76-tee-meta")
        ffmpeg_decode_check(out_76_tmkv)
        ffmpeg_decode_check(out_76_tmov)
        j_76_tm = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=major_brand,title", "-of", "json", out_76_tmov], capture_output=True, text=True, check=True).stdout)
        assert j_76_tm["format"]["tags"].get("major_brand", "").strip() == "qt" and j_76_tm["format"]["tags"].get("title") == "TeeTag", j_76_tm
        passed += 1

        # 77. Phase AE: dyn_expr webm/y4m/alpha/tblend/transpose/audio, -f null -, multi-out ts, rawvideo yuv444p, avif odd dims, mp3 extract
        out_77_webm = os.path.join(tmp, "w77_dyn.webm")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.6", "-vf", "drawbox=x=8:y=8:w=30:h=30:color=red", out_77_webm], label="w77-dyn-webm")
        ffmpeg_decode_check(out_77_webm)
        j_77_w = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name:stream=codec_name", "-of", "json", out_77_webm], capture_output=True, text=True, check=True).stdout)
        assert "webm" in j_77_w["format"]["format_name"] and any(s.get("codec_name") == "vp9" for s in j_77_w["streams"]), j_77_w

        out_77_y4m = os.path.join(tmp, "w77_dyn.y4m")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-vframes", "2", "-vf", "drawbox=x=4:y=4:w=20:h=20:color=blue", "-f", "yuv4mpegpipe", out_77_y4m], label="w77-dyn-y4m")
        with open(out_77_y4m, "rb") as fy:
            assert fy.read(9) == b"YUV4MPEG2"

        r_null = subprocess.run([XUM, "--ffmpeg", "-i", clip_a, "-c", "copy", "-f", "null", "-"], cwd=tmp, capture_output=True, text=True)
        assert r_null.returncode == 0 and not os.path.exists(os.path.join(tmp, "-")), r_null.stderr

        out_77_m1 = os.path.join(tmp, "w77_o1.mp4")
        out_77_m2 = os.path.join(tmp, "w77_o2.ts")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.6", out_77_m1, "-t", "0.6", out_77_m2], label="w77-multi-ts")
        ffmpeg_decode_check(out_77_m1)
        ffmpeg_decode_check(out_77_m2)
        with open(out_77_m2, "rb") as fts:
            assert fts.read(1) == b"\x47"

        out_77_raw = os.path.join(tmp, "w77_444.raw")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-vframes", "1", "-s", "64x64", "-f", "rawvideo", "-pix_fmt", "yuv444p", out_77_raw], label="w77-raw-444")
        assert os.path.getsize(out_77_raw) == 64 * 64 * 3

        odd_png = os.path.join(tmp, "w77_odd.png")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=green:s=101x100:d=0.1", "-vframes", "1", odd_png], check=True)
        out_77_avif = os.path.join(tmp, "w77_odd.avif")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", odd_png, out_77_avif], label="w77-odd-avif")
        ffmpeg_decode_check(out_77_avif)

        out_77_rot = os.path.join(tmp, "w77_rot.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.5", "-vf", "transpose=1,drawbox=x=4:y=4:w=16:h=16:color=red", out_77_rot], label="w77-dyn-transpose")
        ffmpeg_decode_check(out_77_rot)
        v_77_rot = [s for s in ffprobe_dims_and_streams(out_77_rot)["streams"] if s["codec_type"] == "video"][0]
        assert int(v_77_rot["width"]) == 360 and int(v_77_rot["height"]) == 640, v_77_rot

        in_77_vonly = os.path.join(tmp, "w77_vonly.mp4")
        in_77_wav = os.path.join(tmp, "w77_aud.wav")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", clip_a, "-t", "1.0", "-an", "-c:v", "copy", in_77_vonly], check=True)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1.5", in_77_wav], check=True)
        out_77_vaw = os.path.join(tmp, "w77_vaw.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", in_77_vonly, "-ss", "0.2", "-t", "0.6", "-i", in_77_wav, "-vf", "scale=320:180,tblend=all_mode=difference", out_77_vaw], label="w77-dyn-aud2-tblend")
        ffmpeg_decode_check(out_77_vaw)
        j_77_vaw = ffprobe_dims_and_streams(out_77_vaw)
        assert any(s["codec_type"] == "audio" for s in j_77_vaw["streams"]), j_77_vaw

        in_77_mp3_mkv = os.path.join(tmp, "w77_mp3.mkv")
        out_77_mp3 = os.path.join(tmp, "w77_out.mp3")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", clip_a, "-t", "0.8", "-c:v", "copy", "-c:a", "libmp3lame", in_77_mp3_mkv], check=True)
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", in_77_mp3_mkv, "-vn", "-c:a", "copy", out_77_mp3], label="w77-mp3-copy")
        ffmpeg_decode_check(out_77_mp3)
        j_77_m3 = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name", "-of", "json", out_77_mp3], capture_output=True, text=True, check=True).stdout)
        assert j_77_m3["format"]["format_name"] == "mp3", j_77_m3
        passed += 1

        # 78. Phase AF: -c copy override, stream specifiers, rational fps/bps, per-input -map, centered crop/drawtext, channelmap, volume/fade/afade/select/aresample/silencedetect
        out_78_cc = os.path.join(tmp, "w78_cc.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.5", "-c", "copy", "-c:v", "libx264", out_78_cc], label="w78-cc-override")
        ffmpeg_decode_check(out_78_cc)
        j_78_cc = ffprobe_dims_and_streams(out_78_cc)
        assert any(s.get("codec_name") == "h264" for s in j_78_cc["streams"]) and any(s.get("codec_type") == "audio" for s in j_78_cc["streams"]), j_78_cc

        out_78_c0 = os.path.join(tmp, "w78_c0.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.5", "-c:0", "libx264", "-c:1", "aac", "-profile:a", "aac_low", out_78_c0], label="w78-c0-c1")
        ffmpeg_decode_check(out_78_c0)

        out_78_rb = os.path.join(tmp, "w78_rb.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.5", "-r", "30000/1001", "-b:v", "2000000", "-b:a", "128000", out_78_rb], label="w78-rat-bps")
        ffmpeg_decode_check(out_78_rb)
        j_78_rb = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,r_frame_rate,avg_frame_rate,bit_rate", "-of", "json", out_78_rb], capture_output=True, text=True, check=True).stdout)
        v_78_rb = [s for s in j_78_rb["streams"] if s["codec_type"] == "video"][0]
        rn, rd = v_78_rb["r_frame_rate"].split("/")
        assert abs(float(rn) / float(rd) - 30000.0 / 1001.0) < 0.25, v_78_rb

        in_78_alt = os.path.join(tmp, "w78_alt.m4a")
        out_78_map = os.path.join(tmp, "w78_map.mp4")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=880:duration=0.6", "-c:a", "aac", in_78_alt], check=True)
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-i", in_78_alt, "-map", "0", "-map", "-0:a", "-map", "1:a", "-c", "copy", out_78_map], label="w78-neg-map")
        ffmpeg_decode_check(out_78_map)
        j_78_mp = ffprobe_dims_and_streams(out_78_map)
        assert len([s for s in j_78_mp["streams"] if s["codec_type"] == "video"]) == 1 and len([s for s in j_78_mp["streams"] if s["codec_type"] == "audio"]) == 1, j_78_mp

        bg_78_png = os.path.join(tmp, "w78_bg.png")
        out_78_ctr = os.path.join(tmp, "w78_ctr.png")
        out_78_rgb = os.path.join(tmp, "w78_ctr.rgb")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=navy:s=640x360:d=0.1", "-vframes", "1", bg_78_png], check=True)
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", bg_78_png, "-vf", "crop=320:180:(w-ow)/2:(h-oh)/2,drawbox=x=(w-80)/2:y=(h-40)/2:w=80:h=40:color=yellow:t=fill", out_78_ctr], label="w78-ctr-expr")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", out_78_ctr, "-f", "rawvideo", "-pix_fmt", "rgb24", out_78_rgb], check=True)
        with open(out_78_rgb, "rb") as frgb:
            rgb_data = frgb.read()
        assert len(rgb_data) == 320 * 180 * 3
        ctr_off = (90 * 320 + 160) * 3
        corner_r, corner_g, corner_b = rgb_data[0], rgb_data[1], rgb_data[2]
        ctr_r, ctr_g, ctr_b = rgb_data[ctr_off], rgb_data[ctr_off + 1], rgb_data[ctr_off + 2]
        assert ctr_r > 200 and ctr_g > 200 and ctr_b < 80, (ctr_r, ctr_g, ctr_b)
        assert corner_b > corner_r + 60, (corner_r, corner_g, corner_b)

        lr_src = os.path.join(tmp, "w78_lr_src.wav")
        lr_swp = os.path.join(tmp, "w78_lr_swp.wav")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=500:duration=0.3", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono:d=0.3", "-filter_complex", "[0:a][1:a]amerge=inputs=2[a]", "-map", "[a]", lr_src], check=True)
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", lr_src, "-af", "channelmap=FL-FR|FR-FL:channel_layout=stereo", lr_swp], label="w78-channelmap")
        with wave.open(lr_swp, "rb") as wch:
            assert wch.getnchannels() == 2
            ch_raw = wch.readframes(wch.getnframes())
        ch_samples = struct.unpack("<" + "h" * (len(ch_raw) // 2), ch_raw)
        l_energy = sum(abs(ch_samples[i]) for i in range(0, len(ch_samples), 2))
        r_energy = sum(abs(ch_samples[i]) for i in range(1, len(ch_samples), 2))
        assert r_energy > l_energy * 10 and r_energy > 1000000, (l_energy, r_energy)

        dry_w = os.path.join(tmp, "w78_dry.wav")
        vol_w = os.path.join(tmp, "w78_half.wav")
        res_w = os.path.join(tmp, "w78_48k.wav")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.4", "-ar", "44100", dry_w], check=True)
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", dry_w, "-af", "volume=1/2,afade=t=in:d=100ms,aresample=48000:async=1", res_w], label="w78-vol-afade-res")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", dry_w, "-af", "volume=1/2", vol_w], label="w78-vol-half")
        with wave.open(dry_w, "rb") as wd, wave.open(vol_w, "rb") as wv, wave.open(res_w, "rb") as wr:
            assert wr.getframerate() == 48000
            ds = struct.unpack("<" + "h" * (wd.getnframes() * wd.getnchannels()), wd.readframes(wd.getnframes()))
            vs = struct.unpack("<" + "h" * (wv.getnframes() * wv.getnchannels()), wv.readframes(wv.getnframes()))
            d_rms = (sum(x * x for x in ds) / max(1, len(ds))) ** 0.5
            v_rms = (sum(x * x for x in vs) / max(1, len(vs))) ** 0.5
            assert abs((v_rms / d_rms) - 0.5) < 0.08, (v_rms, d_rms)

        out_78_fade = os.path.join(tmp, "w78_fade_sel.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.8", "-vf", "select='e=gt(n,1)',fade=t=in:d=300ms", out_78_fade], label="w78-select-fade")
        ffmpeg_decode_check(out_78_fade)
        r_78_sil, _ = run_cmd([XUM, "--ffmpeg", "-i", dry_w, "-af", "silencedetect=n=0.001:d=100ms", "-f", "null", "-"], label="w78-silencedetect")
        assert r_78_sil.returncode == 0
        passed += 1

        # 79. Phase AG: aphaser/flanger clean zero-delay, biquad arg order, asoftclip quintic, lowshelf t=h/t=s, selectivecolor default & hue weights
        out_79_biq = os.path.join(tmp, "w79_biq.wav")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", dry_w, "-af", "biquad=1:0:0:0.5:0:0", out_79_biq], label="w79-biquad")
        with wave.open(dry_w, "rb") as wd, wave.open(out_79_biq, "rb") as wb:
            ds = struct.unpack("<" + "h" * (wd.getnframes() * wd.getnchannels()), wd.readframes(wd.getnframes()))
            bs = struct.unpack("<" + "h" * (wb.getnframes() * wb.getnchannels()), wb.readframes(wb.getnframes()))
            d_rms = (sum(x * x for x in ds) / max(1, len(ds))) ** 0.5
            b_rms = (sum(x * x for x in bs) / max(1, len(bs))) ** 0.5
            assert abs((b_rms / d_rms) - 0.5) < 0.05, (b_rms, d_rms)

        out_79_fl = os.path.join(tmp, "w79_fl.wav")
        out_79_asc = os.path.join(tmp, "w79_asc.wav")
        out_79_eq = os.path.join(tmp, "w79_eq.wav")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", dry_w, "-af", "aphaser=0.5:0.7:3:0.4:0.5:t,flanger=delay=0:depth=2", out_79_fl], label="w79-aphaser-flanger")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", dry_w, "-af", "asoftclip=type=quintic:threshold=0.5", out_79_asc], label="w79-asoftclip-quintic")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", dry_w, "-af", "lowshelf=f=200:g=6:t=h:w=100,bass=f=200:g=3:t=s:w=0.2", out_79_eq], label="w79-shelf-modes")
        for wpath in [out_79_fl, out_79_asc, out_79_eq]:
            ffmpeg_decode_check(wpath)

        grn_png = os.path.join(tmp, "w79_green.png")
        grn_sc = os.path.join(tmp, "w79_sc.png")
        grn_rgb = os.path.join(tmp, "w79_sc.rgb")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=#00ff00:s=64x64:d=0.1", "-vframes", "1", grn_png], check=True)
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", grn_png, "-vf", "selectivecolor=greens='0 0 -1 0'", grn_sc], label="w79-selectivecolor")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", grn_sc, "-f", "rawvideo", "-pix_fmt", "rgb24", grn_rgb], check=True)
        with open(grn_rgb, "rb") as fg:
            gdata = fg.read()
        sc_r, sc_g, sc_b = gdata[(32 * 64 + 32) * 3], gdata[(32 * 64 + 32) * 3 + 1], gdata[(32 * 64 + 32) * 3 + 2]
        assert sc_r < 25 and sc_g > 230 and sc_b > 230, (sc_r, sc_g, sc_b)
        passed += 1

        # 80. Phase AH: ffprobe parity, ffmetadata multiline & CLI tags, hash_muxer ordinal/-vframes, introspect muxer/demuxer/codecs, explain workflow subcmd
        p_80_emp, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_entries", "stream=", "-of", "json", clip_a], label="w80-ffp-empty")
        assert json.loads(p_80_emp.stdout) == {}, p_80_emp.stdout

        p_80_sf, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_format", "-show_entries", "stream=width", "-of", "json", clip_a], label="w80-ffp-showfmt-streamw")
        j_80_sf = json.loads(p_80_sf.stdout)
        assert "format" in j_80_sf and "filename" in j_80_sf["format"] and len(j_80_sf["streams"]) >= 1 and set(j_80_sf["streams"][0].keys()) == {"width"}, j_80_sf

        p_80_prg, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_programs", "-of", "json", clip_a], label="w80-ffp-mp4-programs")
        j_80_prg = json.loads(p_80_prg.stdout)
        assert j_80_prg == {"programs": []}, j_80_prg

        ch_mkv = os.path.join(tmp, "w80_chap.mkv")
        ch_meta_in = os.path.join(tmp, "w80_ch_in.ffmeta")
        with open(ch_meta_in, "w") as fcm:
            fcm.write(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=500\ntitle=Part|One\n")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-i", ch_meta_in, "-map_chapters", "1", "-c", "copy", "-t", "0.8", ch_mkv], label="w80-mk-chap-mkv")
        for ch_fmt, ch_needle in [
            ("default", "TAG:title=Part|One"),
            ("ini", "[chapters.chapter.0.tags]\ntitle=Part|One"),
            ("flat", 'chapters.chapter.0.tags.title="Part|One"'),
            ("compact", "tag:title=Part\\|One"),
            ("xml", '<tag key="title" value="Part|One"/>'),
        ]:
            p_80_ch, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_chapters", "-of", ch_fmt, ch_mkv], label=f"w80-chap-{ch_fmt}")
            assert ch_needle in p_80_ch.stdout, (ch_fmt, p_80_ch.stdout)
        p_80_ch_no_tag, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_entries", "chapter=id", "-of", "xml", ch_mkv], label="w80-chap-xml-notag")
        assert "<tag" not in p_80_ch_no_tag.stdout and "<chapter id=\"0\"/>" in p_80_ch_no_tag.stdout, p_80_ch_no_tag.stdout

        p_80_ini_a, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-select_streams", "a:0", "-show_streams", "-of", "flat", clip_a], label="w80-flat-a0")
        assert "streams.stream.0." in p_80_ini_a.stdout and "streams.stream.1." not in p_80_ini_a.stdout, p_80_ini_a.stdout

        p_80_pix_xml, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_pixel_formats", "-of", "xml"], label="w80-pixfmt-xml")
        assert "<?xml version=\"1.0\"" in p_80_pix_xml.stdout and "<pixel_formats>" in p_80_pix_xml.stdout and "name=\"yuv420p\"" in p_80_pix_xml.stdout, p_80_pix_xml.stdout

        p_80_sex, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_packets", "-sexagesimal", "-read_intervals", "%+#2", "-of", "json", clip_a], label="w80-sexagesimal")
        j_80_sex = json.loads(p_80_sex.stdout)
        assert len(j_80_sex["packets"]) == 2 and j_80_sex["packets"][0]["dts_time"].startswith("0:00:00."), j_80_sex

        p_80_pfx, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_entries", "format=size,bit_rate", "-prefix", "-of", "default=nw=1", clip_a], label="w80-prefix")
        assert "byte" not in p_80_pfx.stdout and "bit/s" not in p_80_pfx.stdout and " K" in p_80_pfx.stdout, p_80_pfx.stdout
        p_80_bin, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-show_entries", "format=size,bit_rate", "-unit", "-prefix", "-byte_binary_prefix", "-of", "default=nw=1", clip_a], label="w80-bin-prefix")
        assert "Kibyte" in p_80_bin.stdout and "bit/s" in p_80_bin.stdout, p_80_bin.stdout

        p_80_cnt, _ = run_cmd([XUM, "--ffprobe", "-v", "error", "-count_packets", "-read_intervals", "%+#3", "-select_streams", "v:0", "-show_entries", "stream=nb_read_packets", "-of", "json", clip_a], label="w80-cnt-ri")
        assert json.loads(p_80_cnt.stdout)["streams"][0]["nb_read_packets"] == "3", p_80_cnt.stdout

        out_80_ffm = os.path.join(tmp, "w80_out.ffmeta")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-map_metadata", "-1", "-metadata", "title=Override80", "-metadata", "comment=L1\nL2", "-f", "ffmetadata", out_80_ffm], label="w80-ffmeta-out")
        with open(out_80_ffm, "r") as ffm:
            ffm_txt = ffm.read()
        assert "title=Override80\n" in ffm_txt and "comment=L1\\\nL2\n" in ffm_txt and "major_brand=" not in ffm_txt, ffm_txt
        out_80_rt_mp4 = os.path.join(tmp, "w80_ml_rt.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-f", "ffmetadata", "-i", out_80_ffm, "-map_metadata", "1", "-c", "copy", out_80_rt_mp4], label="w80-ffmeta-rt")
        j_80_rt = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=title,comment", "-of", "json", out_80_rt_mp4], capture_output=True, text=True, check=True).stdout)
        assert j_80_rt["format"]["tags"].get("comment") == "L1\nL2" and j_80_rt["format"]["tags"].get("title") == "Override80", j_80_rt

        p_80_ha0, _ = run_cmd([XUM, "--ffmpeg", "-i", m48_3in, "-map", "0:a:0", "-f", "streamhash", "-"], label="w80-hash-a0")
        p_80_ha1, _ = run_cmd([XUM, "--ffmpeg", "-i", m48_3in, "-map", "0:a:1", "-f", "streamhash", "-"], label="w80-hash-a1")
        assert p_80_ha0.stdout.strip().startswith("0,a,SHA256=") and p_80_ha1.stdout.strip().startswith("0,a,SHA256=") and p_80_ha0.stdout.strip() != p_80_ha1.stdout.strip(), (p_80_ha0.stdout, p_80_ha1.stdout)
        p_80_fmd5, _ = run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-map", "0:v?", "-vframes", "2", "-f", "framemd5", "-"], label="w80-framemd5-vf2")
        fmd5_rows = [ln for ln in p_80_fmd5.stdout.splitlines() if ln.strip() and not ln.startswith("#")]
        assert len(fmd5_rows) == 2, fmd5_rows

        run_cmd([XUM, "--ffmpeg", "-h", "muxer=mxf"], expect_rc=1, label="w80-h-muxer-mxf-fail")
        run_cmd([XUM, "--ffmpeg", "-h", "demuxer=mxf"], expect_rc=0, label="w80-h-demuxer-mxf-ok")
        run_cmd([XUM, "--ffmpeg", "-h", "demuxer=null"], expect_rc=1, label="w80-h-demuxer-null-fail")
        run_cmd([XUM, "--ffmpeg", "-h", "muxer=tee"], expect_rc=0, label="w80-h-muxer-tee-ok")
        p_80_fmts, _ = run_cmd([XUM, "--ffmpeg", "-formats"], label="w80-formats")
        assert " tee " in p_80_fmts.stdout, p_80_fmts.stdout
        p_80_decs, _ = run_cmd([XUM, "--ffmpeg", "-decoders"], label="w80-decoders")
        assert "dnxhd" in p_80_decs.stdout and "qtrle" in p_80_decs.stdout and "eac3" in p_80_decs.stdout, p_80_decs.stdout
        p_80_wf, _ = run_cmd([XUM, "ffmpeg", "-i", clip_a, os.path.join(tmp, "w80_wf.mp4"), "--emit-workflow"], label="w80-subcmd-wf")
        j_80_wf = json.loads(p_80_wf.stdout)
        assert j_80_wf["steps"][0]["args"][0] == "-i", j_80_wf
        passed += 1

        # 81. Phase AI: AV1 RGB24 thumb + ImageIO save, AV1 RGBA filmstrip, portable pvpipe hue/duration, mono FLAC -> stereo AAC
        av1_81_mp4 = os.path.join(tmp, "w81_av1.mp4")
        av1_81_png = os.path.join(tmp, "w81_av1.png")
        av1_81_strip = os.path.join(tmp, "w81_av1_strip.png")
        av1_enc_rc = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x120:r=10:d=0.3", "-c:v", "libsvtav1", "-g", "10", av1_81_mp4],
            capture_output=True, text=True
        )
        if av1_enc_rc.returncode != 0:
            av1_enc_rc = subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x120:r=10:d=0.3", "-c:v", "libaom-av1", "-g", "10", av1_81_mp4],
                capture_output=True, text=True
            )
        assert av1_enc_rc.returncode == 0 and os.path.getsize(av1_81_mp4) > 0, av1_enc_rc.stderr
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", av1_81_mp4, "-vframes", "1", av1_81_png], label="w81-av1-png")
        assert os.path.getsize(av1_81_png) > 100
        ffmpeg_decode_check(av1_81_png)
        run_cmd([XUM, "filmstrip", av1_81_mp4, "--frames", "2", "-o", av1_81_strip], label="w81-av1-filmstrip")
        assert os.path.getsize(av1_81_strip) > 100
        ffmpeg_decode_check(av1_81_strip)

        port_env = dict(os.environ)
        port_env["XUM_FORCE_PORTABLE"] = "1"
        out_81_base = os.path.join(tmp, "w81_base.mp4")
        out_81_hue = os.path.join(tmp, "w81_hue.mp4")
        out_81_hfh = os.path.join(tmp, "w81_hf_hue.mp4")
        for args, lbl in [
            ([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.4", "-an", out_81_base], "w81-pv-base"),
            ([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.4", "-an", "-vf", "hue=h=90", out_81_hue], "w81-pv-hue"),
            ([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-t", "0.4", "-an", "-vf", "hflip,hue=h=90", out_81_hfh], "w81-pv-hflip-hue"),
        ]:
            pr = subprocess.run(args, env=port_env, capture_output=True, text=True)
            assert pr.returncode == 0, f"{lbl} failed: {pr.stderr}\n{pr.stdout}"
            ffmpeg_decode_check(args[-1])
        j_81_hue = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", out_81_hue], capture_output=True, text=True, check=True).stdout)
        assert float(j_81_hue["format"]["duration"]) > 0.25, j_81_hue
        rgb_base = subprocess.run(["ffmpeg", "-v", "error", "-i", out_81_base, "-vframes", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
        rgb_hue = subprocess.run(["ffmpeg", "-v", "error", "-i", out_81_hue, "-vframes", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
        rgb_hfh = subprocess.run(["ffmpeg", "-v", "error", "-i", out_81_hfh, "-vframes", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
        assert len(rgb_base) > 0 and rgb_base != rgb_hue and rgb_base != rgb_hfh

        mono_81_flac = os.path.join(tmp, "w81_mono.flac")
        mono_81_mp4 = os.path.join(tmp, "w81_stereo.mp4")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.4", "-ac", "1", mono_81_flac], check=True)
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", mono_81_flac, "-c:a", "aac", "-ac", "2", mono_81_mp4], label="w81-mono-flac-aac")
        ffmpeg_decode_check(mono_81_mp4)
        j_81_aud = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=channels", "-of", "json", mono_81_mp4], capture_output=True, text=True, check=True).stdout)
        assert j_81_aud["streams"][0]["channels"] == 2, j_81_aud
        passed += 1

        # 82. Phase AJ: tag chapter ':' preservation, extract .opus/.ass, TS fix/loop, remux setts & bsf, sub/sub-merge
        w82_chap_mp4 = os.path.join(tmp, "w82_chap.mp4")
        run_cmd([XUM, "tag", clip_a, "--chapters", "0.2:Part 2: Climax", "-o", w82_chap_mp4], label="w82-tag-chap-colon")
        j_82_chap = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_chapters", "-of", "json", w82_chap_mp4], capture_output=True, text=True, check=True).stdout)
        assert len(j_82_chap["chapters"]) >= 1 and j_82_chap["chapters"][0]["tags"]["title"] == "Part 2: Climax", j_82_chap

        w82_opus = os.path.join(tmp, "w82_ext.opus")
        run_cmd([XUM, "extract", clip_a, "-o", w82_opus], label="w82-extract-opus")
        j_82_op = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name:stream=codec_name", "-of", "json", w82_opus], capture_output=True, text=True, check=True).stdout)
        assert "ogg" in j_82_op["format"]["format_name"] and j_82_op["streams"][0]["codec_name"] == "opus", j_82_op

        w82_ts = os.path.join(tmp, "w82_in.ts")
        w82_fix_mp4 = os.path.join(tmp, "w82_fix.mp4")
        w82_loop_mkv = os.path.join(tmp, "w82_loop.mkv")
        run_cmd([XUM, "remux", clip_a, w82_ts], label="w82-make-ts")
        run_cmd([XUM, "fix", w82_ts, "-o", w82_fix_mp4], label="w82-fix-ts")
        ffmpeg_decode_check(w82_fix_mp4)
        run_cmd([XUM, "loop", w82_ts, "--count", "2", "-o", w82_loop_mkv], label="w82-loop-ts-mkv")
        ffmpeg_decode_check(w82_loop_mkv)

        w82_setts = os.path.join(tmp, "w82_setts.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "--strict", "-i", clip_a, "-c", "copy", "-bsf:v", "setts=pts=PTS+1000", w82_setts], label="w82-remux-setts")
        ffmpeg_decode_check(w82_setts)

        w82_srt = os.path.join(tmp, "w82_in.srt")
        w82_ass = os.path.join(tmp, "w82_out.ass")
        with open(w82_srt, "w") as f:
            f.write("1\n00:00:00,000 --> 00:00:01,000\nx < 5 {tag}\n")
        run_cmd([XUM, "sub", w82_srt, "-o", w82_ass], label="w82-sub-ass")
        with open(w82_ass, "r") as f:
            ass_s = f.read()
        assert "x < 5 \\{tag\\}" in ass_s, ass_s
        passed += 1

        # 83. Phase AK: MPEG-TS via MuxableSource across metrics/preview/graph, WAV output, and dim guards
        w83_dir_frms = os.path.join(tmp, "w83_frms")
        w83_dir_spr = os.path.join(tmp, "w83_spr")
        w83_rev = os.path.join(tmp, "w83_rev.mp4")
        w83_stab = os.path.join(tmp, "w83_stab.mp4")
        run_cmd([XUM, "scenes", w82_ts, "--json"], label="w83-scenes-ts")
        run_cmd([XUM, "anomalies", w82_ts, "--json"], label="w83-anomalies-ts")
        run_cmd([XUM, "bitrate", w82_ts, "--json"], label="w83-bitrate-ts")
        run_cmd([XUM, "fingerprint", w82_ts, "--json"], label="w83-fingerprint-ts")
        run_cmd([XUM, "frames", w82_ts, "-o", w83_dir_frms, "--fps", "2", "--max-frames", "3"], label="w83-frames-ts")
        assert any(fn.endswith(".png") for fn in os.listdir(w83_dir_frms)), os.listdir(w83_dir_frms)
        run_cmd([XUM, "sprites", w82_ts, "-o", w83_dir_spr, "--max-tiles", "4"], label="w83-sprites-ts")
        assert any(fn.endswith(".png") for fn in os.listdir(w83_dir_spr)), os.listdir(w83_dir_spr)
        run_cmd([XUM, "reverse", w82_ts, "-o", w83_rev], label="w83-reverse-ts")
        ffmpeg_decode_check(w83_rev)
        run_cmd([XUM, "stabilize", w82_ts, "-o", w83_stab], label="w83-stabilize-ts")
        ffmpeg_decode_check(w83_stab)

        w83_in_wav = os.path.join(tmp, "w83_in.wav")
        w83_enh_wav = os.path.join(tmp, "w83_enh.wav")
        w83_voice_wav = os.path.join(tmp, "w83_voice.wav")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.4", "-ac", "2", w83_in_wav], check=True)
        run_cmd([XUM, "enhance", w83_in_wav, "-o", w83_enh_wav], label="w83-enhance-wav")
        with open(w83_enh_wav, "rb") as f:
            hdr = f.read(12)
        assert hdr[:4] == b"RIFF" and hdr[8:12] == b"WAVE", hdr
        ffmpeg_decode_check(w83_enh_wav)
        run_cmd([XUM, "voice", w83_in_wav, "-o", w83_voice_wav], label="w83-voice-wav")
        with open(w83_voice_wav, "rb") as f:
            hdr2 = f.read(12)
        assert hdr2[:4] == b"RIFF" and hdr2[8:12] == b"WAVE", hdr2
        ffmpeg_decode_check(w83_voice_wav)

        w83_tiny = os.path.join(tmp, "w83_tiny.mp4")
        w83_lay = os.path.join(tmp, "w83_lay.mp4")
        run_cmd([XUM, "generate", "--resize", "8x8", "--duration", "0.2", "-o", w83_tiny], label="w83-generate-clamp")
        ffmpeg_decode_check(w83_tiny)
        j_83_gen = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "json", w83_tiny], capture_output=True, text=True, check=True).stdout)
        assert j_83_gen["streams"][0]["width"] == 16 and j_83_gen["streams"][0]["height"] == 16, j_83_gen
        run_cmd([XUM, "layout", w83_tiny, w83_tiny, "--resize", "64x64", "-o", w83_lay], label="w83-layout-clamp")
        ffmpeg_decode_check(w83_lay)
        j_83_lay = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "json", w83_lay], capture_output=True, text=True, check=True).stdout)
        assert j_83_lay["streams"][0]["width"] == 96 and j_83_lay["streams"][0]["height"] == 96, j_83_lay
        passed += 1

        # Group 84: Phase AL Protocols & Live Streaming Hardening
        # 84a: LL-HLS version 9 + PART-TARGET clamping
        w84_hls_dir = os.path.join(tmp, "w84_llhls")
        w84_m3u8 = os.path.join(w84_hls_dir, "index.m3u8")
        run_cmd([XUM, "live", "--in", "lavfi:testsrc2", "--size", "320x180", "--fps", "15", "--duration", "1.0", "--audio", "--ll-hls", "--out", w84_m3u8], label="w84-llhls")
        assert os.path.exists(w84_m3u8), w84_m3u8
        with open(w84_m3u8, "r", encoding="utf-8") as lf:
            w84_txt = lf.read()
        assert "#EXT-X-VERSION:9" in w84_txt, w84_txt
        pt_val = None
        part_durs = []
        for ln in w84_txt.splitlines():
            if ln.startswith("#EXT-X-PART-INF:"):
                for kv in ln.split(":")[1].split(","):
                    if kv.startswith("PART-TARGET="):
                        pt_val = float(kv.split("=", 1)[1])
            elif ln.startswith("#EXT-X-PART:"):
                for kv in ln.split(":")[1].split(","):
                    if kv.startswith("DURATION="):
                        part_durs.append(float(kv.split("=", 1)[1]))
        assert pt_val is not None and len(part_durs) > 0, (pt_val, part_durs)
        assert all(d <= pt_val + 0.001 for d in part_durs), (pt_val, part_durs)

        # 84b: Live HTTP-FLV server auth gating, traversal confinement & player XSS escaping
        w84_root = os.path.join(tmp, "w84_root")
        os.makedirs(w84_root, exist_ok=True)
        outside_secret = os.path.join(tmp, "secret_outside.txt")
        with open(outside_secret, "w", encoding="utf-8") as sf:
            sf.write("OUTSIDE_SECRET_TOKEN_W84")
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        w84_port = sock.getsockname()[1]
        sock.close()
        srv_proc = subprocess.Popen(
            [
                XUM, "serve",
                "--http-flv", f"127.0.0.1:{w84_port}",
                "--out-dir", w84_root,
                "--auth-token", "sec84",
                "--sign-secret", "sign84",
            ],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            ready = False
            deadline = time.time() + 5.0
            while time.time() < deadline:
                if srv_proc.poll() is not None:
                    out_s, err_s = srv_proc.communicate(timeout=1)
                    raise AssertionError(f"w84 serve exited early: {out_s} {err_s}")
                try:
                    c = http.client.HTTPConnection("127.0.0.1", w84_port, timeout=0.5)
                    c.request("GET", "/healthz")
                    r = c.getresponse()
                    r.read()
                    c.close()
                    if r.status == 200:
                        ready = True
                        break
                except Exception:
                    time.sleep(0.05)
            assert ready, "w84 HTTP-FLV server failed to become ready within 5s"

            def http_get(path_qs):
                c = http.client.HTTPConnection("127.0.0.1", w84_port, timeout=2.0)
                c.request("GET", path_qs)
                r = c.getresponse()
                body = r.read().decode("utf-8", errors="replace")
                c.close()
                return r.status, body

            st_m, _ = http_get("/metrics")
            assert st_m == 403, f"expected 403 on /metrics without token, got {st_m}"

            st_stats_noauth, _ = http_get("/api/live/stats")
            assert st_stats_noauth == 403, f"expected 403 on /api/live/stats without token, got {st_stats_noauth}"

            st_stats_ok, body_stats_ok = http_get("/api/live/stats?token=sec84")
            assert st_stats_ok == 200, (st_stats_ok, body_stats_ok)
            j_stats = json.loads(body_stats_ok)
            assert isinstance(j_stats, (dict, list)), j_stats

            st_sign_noauth, _ = http_get("/api/live/sign?key=test")
            assert st_sign_noauth == 403, f"expected 403 on /api/live/sign without token, got {st_sign_noauth}"

            st_sign_ok, body_sign_ok = http_get("/api/live/sign?key=test&token=sec84")
            assert st_sign_ok == 200, (st_sign_ok, body_sign_ok)
            j_sign = json.loads(body_sign_ok)
            assert "sig" in j_sign, j_sign

            st_trav, body_trav = http_get("/hls/%2e%2e/secret_outside.txt")
            assert st_trav in (400, 403, 404), (st_trav, body_trav)
            assert "OUTSIDE_SECRET_TOKEN_W84" not in body_trav, body_trav

            st_player, body_player = http_get("/player/%3Cscript%3Ealert(1)%3C/script%3E")
            assert st_player == 200, st_player
            assert "<script>alert(1)</script>" not in body_player, body_player
        finally:
            srv_proc.terminate()
            try:
                srv_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                srv_proc.kill()
                srv_proc.wait(timeout=2)
        passed += 1

        # Group 85: Phase AM Concat -safe 1, Pre-parse/Sidecar/Filter/Tee Guards & Heterogeneous Fanout Fallback
        sb85 = os.path.join(tmp, "sb85")
        os.makedirs(sb85, exist_ok=True)
        sb85_in = os.path.join(sb85, "in.mp4")
        shutil.copyfile(clip_a, sb85_in)
        sb85_out = os.path.join(sb85, "out.mp4")

        # 85a: -f concat enforces -safe 1 by default (rejects abs path), allows -safe 0 outside sandbox, blocks -safe 0 outside path inside sandbox
        cat_abs_list = os.path.join(sb85, "abs_concat.txt")
        with open(cat_abs_list, "w", encoding="utf-8") as cf:
            cf.write(f"file '{clip_a}'\nfile '{clip_b}'\n")
        cat_out_fail = os.path.join(sb85, "cat_fail.mp4")
        p_c1 = subprocess.run([XUM, "--ffmpeg", "-y", "-f", "concat", "-i", cat_abs_list, cat_out_fail], cwd=ROOT, capture_output=True, text=True)
        assert p_c1.returncode != 0 and not os.path.exists(cat_out_fail), (p_c1.stdout, p_c1.stderr)

        cat_out_ok = os.path.join(tmp, "cat_ok_85.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-safe", "0", "-f", "concat", "-i", cat_abs_list, cat_out_ok], expect_rc=0, label="85a-concat-safe-0")
        ffmpeg_decode_check(cat_out_ok)

        p_c_sb = subprocess.run([XUM, "--ffmpeg", "--sandbox-dir", sb85, "-y", "-safe", "0", "-f", "concat", "-i", cat_abs_list, sb85_out], cwd=ROOT, capture_output=True, text=True)
        assert p_c_sb.returncode != 0 and not os.path.exists(sb85_out), (p_c_sb.stdout, p_c_sb.stderr)

        # 85b: Pre-parse (-/vf), filter (drawtext=textfile=), sidecars (-progress, -vstats_file), and -f tee sandbox enforcement
        out85_vf = os.path.join(tmp, "outside_vf_85.txt")
        with open(out85_vf, "w", encoding="utf-8") as f:
            f.write("hflip")
        out85_dt = os.path.join(tmp, "outside_dt_85.txt")
        with open(out85_dt, "w", encoding="utf-8") as f:
            f.write("SECRET_TEXT")
        out85_prog = os.path.join(tmp, "outside_prog_85.txt")
        out85_vst = os.path.join(tmp, "outside_vst_85.txt")
        out85_tee = os.path.join(tmp, "outside_tee_85.mp4")

        for tag, extra_args in [
            ("optfile", ["-/vf", out85_vf, "-i", sb85_in, sb85_out]),
            ("drawtext", ["-i", sb85_in, "-vf", f"drawtext=textfile={out85_dt}", sb85_out]),
            ("progress", ["-i", sb85_in, "-progress", out85_prog, sb85_out]),
            ("vstats", ["-i", sb85_in, "-vstats_file", out85_vst, sb85_out]),
            ("tee", ["-i", sb85_in, "-f", "tee", f"[f=mp4]{out85_tee}"]),
        ]:
            p_g = subprocess.run([XUM, "--ffmpeg", "--sandbox-dir", sb85, "-y"] + extra_args, cwd=ROOT, capture_output=True, text=True)
            assert p_g.returncode != 0, (tag, p_g.stdout, p_g.stderr)
        assert not os.path.exists(out85_prog) and not os.path.exists(out85_vst) and not os.path.exists(out85_tee)

        # 85c: Heterogeneous multi-output fanout fallback produces valid output
        out85_hetero = os.path.join(tmp, "out85_hetero.mp4")
        run_cmd([XUM, "--ffmpeg", "-y", "-i", clip_a, "-c:v", "libx264", out85_hetero, "-f", "null", "-"], expect_rc=0, label="85c-hetero-fanout")
        ffmpeg_decode_check(out85_hetero)
        passed += 1

    print(f"compat verify suite passed: {passed}/85 groups")


if __name__ == "__main__":
    main()
