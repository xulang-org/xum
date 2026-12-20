#!/usr/bin/env python3
"""
Phase 5 Linux ARM64 Docker E2E verification suite for xum.

Cross-compiles `xum` to `linux-arm64`, runs 10 pure-Xu compat & CLI workflows
inside `arm64v8/ubuntu:22.04` Docker (no host libraries), and validates all
generated media artifacts on the host using `ffprobe` and `ffmpeg`.
"""

import json
import os
import shutil
import subprocess
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XU_BIN = "/Users/dmy/work/xulang-org/xu/bin/xu"
XU_ROOT = "/Users/dmy/work/xulang-org/xu"
XU_STDLIB_ROOT = "/Users/dmy/work/xulang-org/xu/src"
DOCKER_IMAGE = "arm64v8/ubuntu:22.04"


def run_host(cmd, label=""):
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        raise AssertionError(
            f"[{label}] host cmd failed ({proc.returncode})\nCMD: {' '.join(cmd)}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc


def run_docker(work_dir, args, label=""):
    cmd = [
        "docker", "run", "--rm", "--platform", "linux/arm64",
        "-v", f"{work_dir}:/work",
        DOCKER_IMAGE,
        "/work/xum-linux-arm64",
    ] + args
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        raise AssertionError(
            f"[{label}] docker cmd failed ({proc.returncode})\nCMD: {' '.join(cmd)}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc


def ffmpeg_decode_check(path):
    proc = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "null", "-"], capture_output=True, text=True)
    if proc.returncode != 0 or proc.stderr.strip():
        raise AssertionError(f"ffmpeg decode failed for {path}: rc={proc.returncode}, stderr={proc.stderr}")


def ffprobe_json(path, extra=None):
    cmd = ["ffprobe", "-v", "error", "-show_format", "-show_streams"]
    if extra:
        cmd.extend(extra)
    cmd.extend(["-of", "json", path])
    return json.loads(subprocess.check_output(cmd, text=True))


def main():
    if shutil.which("docker") is None:
        raise SystemExit("docker required for bench/run_linux_arm64_verify.py")
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        raise SystemExit("ffmpeg/ffprobe required on host")

    passed = 0
    with tempfile.TemporaryDirectory(prefix="xum_linux_arm64_") as tmp:
        bin_linux = os.path.join(tmp, "xum-linux-arm64")
        env = os.environ.copy()
        env["XU_ROOT"] = XU_ROOT
        env["XU_STDLIB_ROOT"] = XU_STDLIB_ROOT
        build_proc = subprocess.run(
            [XU_BIN, "build", "--target", "linux-arm64", "-o", bin_linux, "cmd/xum/main.xu"],
            cwd=ROOT, env=env, capture_output=True, text=True,
        )
        if build_proc.returncode != 0 or not os.path.exists(bin_linux):
            raise AssertionError(f"linux-arm64 build failed:\n{build_proc.stdout}\n{build_proc.stderr}")
        os.chmod(bin_linux, 0o755)

        # Host fixtures
        clip_a = os.path.join(tmp, "clip_a.mp4")
        audio_wav = os.path.join(tmp, "audio.wav")
        sub_srt = os.path.join(tmp, "sub.srt")
        ffmeta = os.path.join(tmp, "meta.txt")
        meta_in = os.path.join(tmp, "meta_in.mp4")

        run_host([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc=duration=2.5:size=320x180:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2.5",
            "-c:v", "libx264", "-g", "25", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            clip_a,
        ], label="gen-clip-a")
        run_host([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "sine=frequency=660:duration=1.5",
            audio_wav,
        ], label="gen-wav")
        with open(sub_srt, "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,100 --> 00:00:01,500\nLinux ARM64 Subtitle\n")
        with open(ffmeta, "w", encoding="utf-8") as f:
            f.write(";FFMETADATA1\ntitle=LinuxOldTag\n")
        run_host([
            "ffmpeg", "-y", "-v", "error", "-i", clip_a, "-i", ffmeta, "-map_metadata", "1", "-c", "copy", meta_in,
        ], label="gen-meta-in")

        # 1. --version & --ffprobe
        v_proc = run_docker(tmp, ["--version"], label="linux-1-version")
        assert "0.1.0" in v_proc.stdout, v_proc.stdout
        fp_proc = run_docker(tmp, ["--ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", "/work/clip_a.mp4"], label="linux-1-ffprobe")
        fp_info = json.loads(fp_proc.stdout)
        assert len(fp_info["streams"]) == 2 and float(fp_info["format"]["duration"]) > 2.0, fp_info
        passed += 1

        # 2. -c copy MP4 -> MKV remux + -map_metadata -1 + -metadata:s:a:0 title=LinuxAudio
        run_docker(tmp, [
            "--ffmpeg", "-y", "--strict", "-i", "/work/meta_in.mp4",
            "-c", "copy", "-map_metadata", "-1", "-metadata:s:a:0", "title=LinuxAudio",
            "/work/out_remux.mkv",
        ], label="linux-2-remux-mkv")
        out_mkv = os.path.join(tmp, "out_remux.mkv")
        ffmpeg_decode_check(out_mkv)
        mkv_info = ffprobe_json(out_mkv)
        assert "title" not in mkv_info.get("format", {}).get("tags", {}), mkv_info
        a_tags = [s.get("tags", {}) for s in mkv_info["streams"] if s.get("codec_type") == "audio"][0]
        assert a_tags.get("title") == "LinuxAudio" or a_tags.get("TITLE") == "LinuxAudio", mkv_info
        passed += 1

        # 3. -c copy -ss 0.5 -t 1.2 trim remux
        run_docker(tmp, [
            "--ffmpeg", "-y", "--strict", "-ss", "0.5", "-t", "1.2", "-i", "/work/clip_a.mp4",
            "-c", "copy", "/work/out_trim.mp4",
        ], label="linux-3-trim-remux")
        out_trim = os.path.join(tmp, "out_trim.mp4")
        ffmpeg_decode_check(out_trim)
        assert 0.8 <= float(ffprobe_json(out_trim)["format"]["duration"]) <= 2.2
        passed += 1

        # 4. -f segment -segment_time 1 -reset_timestamps 1 -c copy
        run_docker(tmp, [
            "--ffmpeg", "-y", "--strict", "-i", "/work/clip_a.mp4",
            "-c", "copy", "-f", "segment", "-segment_time", "1", "-reset_timestamps", "1",
            "/work/seg_%03d.mp4",
        ], label="linux-4-segment")
        seg0 = os.path.join(tmp, "seg_001.mp4")
        assert os.path.exists(seg0)
        ffmpeg_decode_check(seg0)
        passed += 1

        # 5. Subtitle conversion SRT -> WebVTT
        run_docker(tmp, [
            "--ffmpeg", "-y", "--strict", "-i", "/work/sub.srt", "-f", "webvtt", "/work/out.vtt",
        ], label="linux-5-sub-vtt")
        with open(os.path.join(tmp, "out.vtt"), "r", encoding="utf-8") as vf:
            vtt_txt = vf.read()
        assert "WEBVTT" in vtt_txt and "Linux ARM64 Subtitle" in vtt_txt, vtt_txt
        passed += 1

        # 6. Soft-sub mux mov_text
        run_docker(tmp, [
            "--ffmpeg", "-y", "--strict", "-i", "/work/clip_a.mp4", "-i", "/work/sub.srt",
            "-c", "copy", "-c:s", "mov_text", "-metadata:s:s:0", "language=eng",
            "/work/out_sub.mp4",
        ], label="linux-6-soft-sub")
        out_sub = os.path.join(tmp, "out_sub.mp4")
        ffmpeg_decode_check(out_sub)
        sub_streams = [s for s in ffprobe_json(out_sub)["streams"] if s["codec_type"] == "subtitle"]
        assert len(sub_streams) == 1, ffprobe_json(out_sub)
        passed += 1

        # 7. Pure-Xu Audio DSP (volume + apad) on WAV inside Ubuntu
        run_docker(tmp, [
            "--ffmpeg", "-y", "--strict", "-i", "/work/audio.wav",
            "-af", "volume=-3dB,apad=pad_dur=0.5",
            "/work/out_apad.wav",
        ], label="linux-7-audio-apad")
        out_apad = os.path.join(tmp, "out_apad.wav")
        ffmpeg_decode_check(out_apad)
        dur_ap = float(ffprobe_json(out_apad)["format"]["duration"])
        assert 1.85 <= dur_ap <= 2.15, f"unexpected linux apad duration: {dur_ap}"
        passed += 1

        # 8. Fragmented MP4 (-movflags +frag_keyframe+empty_moov)
        run_docker(tmp, [
            "--ffmpeg", "-y", "--strict", "-i", "/work/clip_a.mp4",
            "-c", "copy", "-movflags", "+frag_keyframe+empty_moov",
            "/work/out_fmp4.mp4",
        ], label="linux-8-fmp4")
        out_fmp4 = os.path.join(tmp, "out_fmp4.mp4")
        ffmpeg_decode_check(out_fmp4)
        with open(out_fmp4, "rb") as ff:
            raw_f = ff.read()
        assert b"moof" in raw_f, "expected moof box in fragmented MP4"
        passed += 1

        # 9. Raw H.264 Annex-B elementary stream extract
        run_docker(tmp, [
            "--ffmpeg", "-y", "--strict", "-i", "/work/clip_a.mp4",
            "-c:v", "copy", "-an", "-f", "h264", "/work/out.h264",
        ], label="linux-9-raw-es")
        out_es = os.path.join(tmp, "out.h264")
        assert os.path.getsize(out_es) > 1000
        ffmpeg_decode_check(out_es)
        passed += 1

        # 10. --explain --json & mcp-schema check
        ex_proc = run_docker(tmp, [
            "--ffmpeg", "--explain", "--json", "-y", "-i", "/work/clip_a.mp4", "-c", "copy", "/work/exp.mkv",
        ], label="linux-10-explain")
        ex_json = json.loads(ex_proc.stdout)
        assert ex_json["mode"] == "remux", ex_json
        mcp_proc = run_docker(tmp, ["schema", "--format", "mcp"], label="linux-10-mcp")
        mcp_json = json.loads(mcp_proc.stdout)
        tools = mcp_json.get("tools", mcp_json) if isinstance(mcp_json, dict) else mcp_json
        assert len(tools) >= 29, f"unexpected mcp tools count: {len(tools)}"
        passed += 1

    print(f"linux-arm64 docker verify suite passed: {passed}/10 groups")


if __name__ == "__main__":
    main()
