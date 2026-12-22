#!/usr/bin/env python3
"""
Phase 3 End-to-End Cross-Repo Digital Human (`XuHead`) Live Broadcast Verification Suite:
  [1/5] Cross-repo `.xuhead` binary + `packages/avatar_drive` `nexus.xuhead_params` v1 JSON interop
  [2/5] `xum live` Avatar -> local MP4 (H.264 + AAC) + visual non-flat & animation delta check
  [3/5] Live broadcast `xum live` (Avatar, green chroma-key) -> `xum serve` (RTMP + SRT + LL-HLS)
  [4/5] Multi-rendition ABR LL-HLS ladder (`--abr`) with `master.m3u8` + init/m4s segments
  [5/5] MCP 2.0 `xum_live` stdio JSON-RPC + strict tool count parity (`full == 173`)
"""
from __future__ import annotations

import json
import math
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XUM = os.path.join(ROOT, "xum")
WORKSPACE = os.path.dirname(ROOT)
NEXUS_XUHEAD = os.path.join(WORKSPACE, "nexus", "build", "xuhead_native_template.xuhead")
PACKAGES_DIR = os.path.join(WORKSPACE, "packages")
PACKAGES_SUITE = os.path.join(PACKAGES_DIR, "tests", "v164_avatar_drive_suite.xu")
XU_LATEST = os.path.join(WORKSPACE, "xu", "bin", "xu")
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"


def run_cmd(cmd, label="", cwd=ROOT, check=True, timeout=120, input_text=None):
    t0 = time.perf_counter()
    p = subprocess.run(
        cmd,
        cwd=cwd,
        input=input_text,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if check and p.returncode != 0:
        raise AssertionError(
            f"[{label}] rc={p.returncode}\nCMD: {' '.join(cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
        )
    return p, dt_ms


def free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_tcp_ready(host: str, port: int, timeout_s: float = 5.0):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.3):
                return
        except OSError:
            time.sleep(0.1)
    raise AssertionError(f"Timed out waiting for {host}:{port}")


def gen_speech_wav(path: str, duration_s: float = 2.5, sr: int = 48000):
    n = int(duration_s * sr)
    frames = bytearray()
    for i in range(n):
        t = i / sr
        env = max(0.0, 0.35 + 0.65 * math.sin(2.0 * math.pi * 1.9 * t))
        sig = env * (
            0.45 * math.sin(2.0 * math.pi * 420.0 * t)
            + 0.25 * math.sin(2.0 * math.pi * 1200.0 * t)
            + 0.15 * math.sin(2.0 * math.pi * 2800.0 * t)
        )
        val = max(-32767, min(32767, int(sig * 28000.0)))
        frames += struct.pack("<hh", val, val)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(frames))


def extract_rgb_frame(video_path: str, ts_sec: float, w: int, h: int) -> bytes:
    p = subprocess.run(
        [
            FFMPEG, "-v", "error", "-ss", f"{ts_sec:.3f}", "-i", video_path,
            "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    )
    need = w * h * 3
    if len(p.stdout) < need:
        raise AssertionError(f"Short raw frame from {video_path} at t={ts_sec}: {len(p.stdout)} < {need}")
    return p.stdout[:need]


def ffprobe_json(path: str) -> dict:
    p, _ = run_cmd(
        [
            FFPROBE, "-v", "error",
            "-show_entries", "format=format_name,duration:stream=codec_name,codec_type,width,height,sample_rate,channels",
            "-of", "json", path,
        ],
        label=f"ffprobe {os.path.basename(path)}",
    )
    return json.loads(p.stdout)


def main():
    assert os.path.isfile(XUM), f"Missing binary {XUM} (run `make build`)"
    tmp = tempfile.mkdtemp(prefix="xum_avatar_live_")
    try:
        # [1/5] Cross-repo .xuhead + packages/avatar_drive params interop
        print("[1/5] Cross-repo .xuhead + packages/avatar_drive params interop...")
        xuhead_src = NEXUS_XUHEAD if os.path.isfile(NEXUS_XUHEAD) else "native"
        speech_wav = os.path.join(tmp, "speech.wav")
        gen_speech_wav(speech_wav, duration_s=2.5, sr=48000)
        params_json = os.path.join(tmp, "drive_params.json")
        has_params = False
        if os.path.isfile(XU_LATEST) and os.path.isfile(PACKAGES_SUITE):
            run_cmd(
                [XU_LATEST, "run", PACKAGES_SUITE, "--", "--emit-params", params_json],
                label="packages avatar_drive emit-params",
                cwd=PACKAGES_DIR,
            )
            with open(params_json, "r", encoding="utf-8") as f:
                pdoc = json.load(f)
            assert pdoc.get("format") == "nexus.xuhead_params" and pdoc.get("version") == 1
            assert len(pdoc.get("openxr_weights", [])) == 68
            has_params = True
        print(f"  PASS model={xuhead_src} params_emitted={has_params}")

        # [2/5] xum live avatar -> local MP4 + visual animation delta
        print("[2/5] xum live avatar -> local MP4 + animation delta...")
        out_mp4 = os.path.join(tmp, "avatar_live.mp4")
        cmd_mp4 = [
            XUM, "live",
            "--in", f"avatar:{xuhead_src}",
            "--audio-file", speech_wav,
            "--avatar-emotion", "happy",
            "--size", "640x360",
            "--fps", "15",
            "--duration", "2.0",
            "--osd", "XUHEAD LIVE",
            "--timecode",
            "--out", out_mp4,
            "--verbose",
        ]
        if has_params:
            cmd_mp4.extend(["--avatar-params", params_json])
        p_mp4, dt_mp4 = run_cmd(cmd_mp4, label="xum live avatar mp4")
        probe = ffprobe_json(out_mp4)
        codecs = [s.get("codec_name") for s in probe.get("streams", [])]
        assert "h264" in codecs and "aac" in codecs, f"Missing h264/aac in {probe}"
        v_s = next(s for s in probe["streams"] if s.get("codec_type") == "video")
        assert v_s["width"] == 640 and v_s["height"] == 360
        run_cmd([FFMPEG, "-v", "error", "-i", out_mp4, "-f", "null", "-"], label="ffmpeg decode check")
        f0 = extract_rgb_frame(out_mp4, 0.2, 640, 360)
        f1 = extract_rgb_frame(out_mp4, 1.2, 640, 360)
        step = 12
        mean_abs_diff = sum(abs(f0[i] - f1[i]) for i in range(0, len(f0), step)) / (len(f0) / step)
        spread = max(f0[::97]) - min(f0[::97])
        assert spread > 40, f"Rendered frame looks flat: spread={spread}"
        assert mean_abs_diff > 0.5, f"No visible animation delta: mean_abs_diff={mean_abs_diff:.3f}"
        print(f"  PASS {out_mp4} ({dt_mp4:.1f} ms) h264 640x360 + aac | spread={spread} anim_diff={mean_abs_diff:.2f}")

        # [3/5] Live broadcast xum live -> xum serve (RTMP + SRT + LL-HLS)
        print("[3/5] xum live (avatar green-screen) -> xum serve (RTMP + SRT + LL-HLS)...")
        rtmp_port = free_tcp_port()
        http_port = free_tcp_port()
        srt_port = free_udp_port()
        live_dir = os.path.join(tmp, "live_out")
        os.makedirs(live_dir, exist_ok=True)
        srv = subprocess.Popen(
            [
                XUM, "serve",
                "--rtmp", f"127.0.0.1:{rtmp_port}",
                "--srt", f"127.0.0.1:{srt_port}",
                "--http-flv", f"127.0.0.1:{http_port}",
                "--ll-hls",
                "--out-dir", live_dir,
            ],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            wait_tcp_ready("127.0.0.1", rtmp_port, 5.0)
            wait_tcp_ready("127.0.0.1", http_port, 5.0)
            p_push, dt_push = run_cmd(
                [
                    XUM, "live",
                    "--in", f"avatar:{xuhead_src}",
                    "--audio-file", speech_wav,
                    "--avatar-bg", "green",
                    "--size", "320x180",
                    "--fps", "15",
                    "--duration", "2.0",
                    "--realtime",
                    "--out", f"rtmp://127.0.0.1:{rtmp_port}/live/avatar",
                    "--out", f"srt://127.0.0.1:{srt_port}?mode=caller",
                    "--verbose",
                ],
                label="xum live avatar rtmp+srt push",
            )
            p_ctl, _ = run_cmd(
                [XUM, "live", "ctl", "--server", f"127.0.0.1:{http_port}", "stats"],
                label="xum live ctl stats",
            )
            ctl_out = p_ctl.stdout.strip()
            assert "avatar" in ctl_out or "video_pkts" in ctl_out or "streams" in ctl_out, f"Unexpected ctl stats: {ctl_out}"
            all_files = []
            for root_d, _, files in os.walk(live_dir):
                for fn in files:
                    all_files.append(os.path.relpath(os.path.join(root_d, fn), live_dir))
            assert any(f.endswith(".m3u8") for f in all_files), f"No LL-HLS playlist in {live_dir}: {all_files}"
            print(f"  PASS RTMP+SRT+LL-HLS ({dt_push:.1f} ms) | files={sorted(all_files)[:6]} | ctl={ctl_out[:120]}")
        finally:
            srv.terminate()
            try:
                srv.wait(timeout=5)
            except subprocess.TimeoutExpired:
                srv.kill()
                srv.wait(timeout=5)

        # [4/5] Multi-rendition ABR LL-HLS ladder
        print("[4/5] xum live avatar --abr LL-HLS ladder...")
        abr_dir = os.path.join(tmp, "abr_out")
        os.makedirs(abr_dir, exist_ok=True)
        _, dt_abr = run_cmd(
            [
                XUM, "live",
                "--in", "avatar:native",
                "--audio-file", speech_wav,
                "--avatar-emotion", "warm",
                "--size", "640x360",
                "--fps", "15",
                "--duration", "2.0",
                "--ll-hls",
                "--abr", abr_dir,
                "--ladder", "360p:640x360:800,180p:320x180:350",
                "--verbose",
            ],
            label="xum live avatar abr",
        )
        for req in ["master.m3u8", os.path.join("360p", "live.m3u8"), os.path.join("180p", "live.m3u8")]:
            rp = os.path.join(abr_dir, req)
            assert os.path.isfile(rp) and os.path.getsize(rp) > 20, f"Missing ABR file: {rp}"
        for rend in ("360p", "180p"):
            rfiles = os.listdir(os.path.join(abr_dir, rend))
            assert "init.mp4" in rfiles and any(x.endswith(".m4s") for x in rfiles), f"Missing init/m4s in {rend}: {rfiles}"
        print(f"  PASS ABR LL-HLS ({dt_abr:.1f} ms) master + 360p + 180p init/m4s verified")

        # [5/5] MCP 2.0 xum_live stdio JSON-RPC + tool count parity (173)
        print("[5/5] MCP 2.0 xum_live + tool count parity (full == 173)...")
        mcp_mp4 = os.path.join(tmp, "mcp_avatar.mp4")
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "verify", "version": "1.0"}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "xum_live",
                    "arguments": {
                        "in": "avatar:native",
                        "avatar_emotion": "happy",
                        "avatar_bg": "green",
                        "audio": True,
                        "duration": 1.5,
                        "size": "320x180",
                        "out": mcp_mp4,
                    },
                },
            },
        ]
        stdin_data = "\n".join(json.dumps(r) for r in reqs) + "\n"
        p_mcp, dt_mcp = run_cmd([XUM, "serve", "--mcp", "--profile", "full"], label="xum mcp full", input_text=stdin_data)
        resps = [json.loads(ln) for ln in p_mcp.stdout.splitlines() if ln.strip()]
        r_list = next(r for r in resps if r.get("id") == 2)
        tools = r_list["result"]["tools"]
        assert len(tools) == 173, f"Expected 173 MCP tools, got {len(tools)}"
        r_call = next(r for r in resps if r.get("id") == 3)
        assert not r_call.get("error"), f"xum_live MCP error: {r_call}"
        payload = json.loads(r_call["result"]["content"][0]["text"])
        assert payload["video_pkts"] > 0 and payload["audio_pkts"] > 0, f"Unexpected MCP live payload: {payload}"
        mcp_probe = ffprobe_json(mcp_mp4)
        mcp_codecs = [s.get("codec_name") for s in mcp_probe.get("streams", [])]
        assert "h264" in mcp_codecs and "aac" in mcp_codecs
        print(f"  PASS MCP tools={len(tools)} xum_live ({dt_mcp:.1f} ms) v={payload['video_pkts']} a={payload['audio_pkts']}")

        print("ALL 5/5 Phase 3 Avatar Live Broadcast checks PASSED!")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
