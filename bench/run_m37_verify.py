#!/usr/bin/env python3
"""
Milestone 37 (`v3.8.0`) Verification & Apple M4 Benchmark Suite:
  [1/6] Zero-Copy Generic CoreML Custom Neural Video Engine (`xum coreml`) + HDR10 `P010` Auto-Preserve
  [2/6] M36 OCR Language Filter (`xum ocr --langs en` & `--langs zh,en`)
  [3/6] Local Offline Word-Level Speech-to-Text (`xum transcribe`) + One-Command Karaoke `--burn`
  [4/6] Transcript-Driven Video Editing (`xum text-edit`)
  [5/6] AI Closed-Loop Post-Edit Verifier (`xum verify-edit` — PASS & RETRY + Repair Hints)
  [6/6] MCP 2.0 (`core` 32 / `full` 145 Tools) + System Readiness (`xum doctor` v3.8.0 & `xum selftest` 7/7)
"""
import json
import os
import shutil
import struct
import subprocess
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XUM = os.path.join(ROOT, "xum")
FFMPEG = "/opt/homebrew/bin/ffmpeg"
FFPROBE = "/opt/homebrew/bin/ffprobe"
SAY = "/usr/bin/say"

CJK_FONT_CANDIDATES = (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/System/Library/Fonts/Songti.ttc",
)
LATIN_FONT_CANDIDATES = (
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
)


def run(cmd, check=True, timeout=180):
    t0 = time.perf_counter()
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if check and p.returncode != 0:
        raise RuntimeError(
            f"Command failed ({p.returncode}): {' '.join(cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
        )
    return p, dt_ms


def ffprobe_video(path):
    p, _ = run([FFPROBE, "-v", "error", "-show_streams", "-of", "json", path])
    js = json.loads(p.stdout)
    vs = [s for s in js["streams"] if s["codec_type"] == "video"]
    assert len(vs) >= 1, f"No video stream in {path}"
    return vs[0]


def ffprobe_duration(path):
    p, _ = run([FFPROBE, "-v", "error", "-show_format", "-of", "json", path])
    js = json.loads(p.stdout)
    return float(js["format"]["duration"])


def verify_hdr10(path, label):
    v = ffprobe_video(path)
    assert v.get("pix_fmt") == "yuv420p10le", f"{label}: expected yuv420p10le, got {v.get('pix_fmt')}"
    assert v.get("color_transfer") == "smpte2084", f"{label}: expected smpte2084, got {v.get('color_transfer')}"
    assert v.get("color_primaries") == "bt2020", f"{label}: expected bt2020, got {v.get('color_primaries')}"
    return v


def verify_srt(path, label):
    assert os.path.exists(path), f"{label}: missing SRT file {path}"
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    assert len(content.strip()) > 0, f"{label}: SRT file is empty"
    assert "-->" in content, f"{label}: SRT missing timestamp cue '-->':\n{content[:300]}"
    return content


def verify_vtt(path, label):
    assert os.path.exists(path), f"{label}: missing VTT file {path}"
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    assert len(content.strip()) > 0, f"{label}: VTT file is empty"
    assert "WEBVTT" in content, f"{label}: VTT missing 'WEBVTT' header:\n{content[:300]}"
    assert "-->" in content, f"{label}: VTT missing timestamp cue '-->':\n{content[:300]}"
    return content


def get_fps(j):
    return float(j.get("fps", j.get("encode_fps", 0.0)))


def pick_fonts():
    cjk_font = next((p for p in CJK_FONT_CANDIDATES if os.path.exists(p)), None)
    latin_font = next((p for p in LATIN_FONT_CANDIDATES if os.path.exists(p)), None)
    if latin_font is None:
        latin_font = cjk_font
    return latin_font, cjk_font


def ffmpeg_has_filter(name):
    p = subprocess.run([FFMPEG, "-hide_banner", "-filters"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return f" {name} " in p.stdout


def extract_ocr_texts(jocr):
    texts = []
    if isinstance(jocr.get("text"), str):
        texts.append(jocr["text"])
    for key in ("segments", "entries", "items", "texts", "lines", "results", "detections", "ocr", "unique", "frames"):
        val = jocr.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, str):
                    texts.append(item)
                elif isinstance(item, dict):
                    for tk in ("text", "content", "value", "line"):
                        if isinstance(item.get(tk), str):
                            texts.append(item[tk])
                    for subk in ("texts", "lines", "entries"):
                        if isinstance(item.get(subk), list):
                            for s in item[subk]:
                                if isinstance(s, str):
                                    texts.append(s)
                                elif isinstance(s, dict) and isinstance(s.get("text"), str):
                                    texts.append(s["text"])
    return texts


def decode_frame_rgb24(path, frame_idx=15):
    p = subprocess.run(
        [
            FFMPEG, "-v", "error", "-i", path,
            "-vf", f"select=eq(n\\,{frame_idx})", "-fps_mode", "vfr",
            "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=60,
    )
    return p.stdout


def mean_abs_pixel_diff(buf_a, buf_b):
    assert len(buf_a) > 0 and len(buf_a) == len(buf_b), (
        f"Frame buffer size mismatch: {len(buf_a)} vs {len(buf_b)}"
    )
    return sum(abs(a - b) for a, b in zip(buf_a, buf_b)) / len(buf_a)


# ---------------------------------------------------------------------------
# Pure Python stdlib Protobuf wire encoder for CoreML 3x3 Sharpening CNN
# (Zero third-party imports — avoids coremltools / NumPy ABI conflicts)
# ---------------------------------------------------------------------------
def _pb_varint_bytes(n):
    if n < 0:
        n &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_varint(field_num, value):
    return _pb_varint_bytes((field_num << 3) | 0) + _pb_varint_bytes(value)


def _pb_float(field_num, value):
    return _pb_varint_bytes((field_num << 3) | 5) + struct.pack("<f", value)


def _pb_double(field_num, value):
    return _pb_varint_bytes((field_num << 3) | 1) + struct.pack("<d", value)


def _pb_bytes(field_num, data):
    return _pb_varint_bytes((field_num << 3) | 2) + _pb_varint_bytes(len(data)) + data


def _pb_str(field_num, s):
    return _pb_bytes(field_num, s.encode("utf-8"))


def _pb_packed_varints(field_num, vals):
    return _pb_bytes(field_num, b"".join(_pb_varint_bytes(v) for v in vals))


def _pb_packed_floats(field_num, vals):
    return _pb_bytes(field_num, struct.pack(f"<{len(vals)}f", *vals))


def synthesize_sharpen_mlmodelc(tmp_dir, width=640, height=360):
    """Build a real 640x360 RGB 3x3 sharpening CNN .mlmodel via stdlib protobuf and compile to .mlmodelc."""
    # ImageFeatureType: width=1, height=2, colorSpace=3 (20 = RGB)
    img_type = _pb_varint(1, width) + _pb_varint(2, height) + _pb_varint(3, 20)
    feat_type = _pb_bytes(4, img_type)
    in_desc = _pb_str(1, "image") + _pb_bytes(3, feat_type)
    out_desc = _pb_str(1, "output_image") + _pb_bytes(3, feat_type)
    model_desc = _pb_bytes(1, in_desc) + _pb_bytes(10, out_desc)

    # Per-channel 3x3 sharpening convolution weights [outC=3, inC=3, kH=3, kW=3] = 81 floats
    k3x3 = [0.0, -0.20, 0.0, -0.20, 1.80, -0.20, 0.0, -0.20, 0.0]
    weights = []
    for oc in range(3):
        for ic in range(3):
            if oc == ic:
                weights.extend(k3x3)
            else:
                weights.extend([0.0] * 9)
    assert len(weights) == 81

    weight_params = _pb_packed_floats(1, weights)
    conv_params = (
        _pb_varint(1, 3) +                    # outputChannels = 3
        _pb_varint(2, 3) +                    # kernelChannels = 3
        _pb_varint(10, 1) +                   # nGroups = 1
        _pb_packed_varints(20, [3, 3]) +      # kernelSize = [3, 3]
        _pb_packed_varints(30, [1, 1]) +      # stride = [1, 1]
        _pb_bytes(51, b"") +                  # same (SamePadding)
        _pb_bytes(90, weight_params)          # weights
    )
    layer = (
        _pb_str(1, "sharpen_conv3x3") +
        _pb_str(2, "image") +
        _pb_str(3, "output_image") +
        _pb_bytes(100, conv_params)
    )
    # NeuralNetworkImageScaler: channelScale is field 10 (float32, wire type 5)
    scaler = _pb_float(10, 1.0)
    preproc = _pb_str(1, "image") + _pb_bytes(10, scaler)
    nn = _pb_bytes(1, layer) + _pb_bytes(2, preproc)

    model_pb = (
        _pb_varint(1, 4) +                    # specificationVersion = 4
        _pb_bytes(2, model_desc) +            # description
        _pb_bytes(500, nn)                    # neuralNetwork
    )

    mlmodel_path = os.path.join(tmp_dir, "sharpen_3x3.mlmodel")
    with open(mlmodel_path, "wb") as f:
        f.write(model_pb)

    _, compile_ms = run(["xcrun", "coremlcompiler", "compile", mlmodel_path, tmp_dir])
    mlmodelc_path = os.path.join(tmp_dir, "sharpen_3x3.mlmodelc")
    assert os.path.isdir(mlmodelc_path), f"coremlcompiler did not create {mlmodelc_path}"
    return mlmodelc_path, compile_ms


def synthesize_ocr_title_card(tmp_dir, out_mp4, duration_sec=2.5):
    """Build a 2.5s 720p H.264+AAC title card with crisp EN ('XUM AI ENGINE 2026') + ZH ('智能零拷贝')."""
    latin_font, cjk_font = pick_fonts()
    card_png = os.path.join(tmp_dir, "ocr_card_720p.png")
    rendered_card = False

    try:
        from PIL import Image, ImageDraw, ImageFont

        img = Image.new("RGB", (1280, 720), (15, 23, 42))
        draw = ImageDraw.Draw(img)
        draw.rectangle([72, 84, 1208, 636], fill=(24, 34, 58), outline=(56, 189, 248), width=4)
        f_en = ImageFont.truetype(latin_font, 82) if latin_font else ImageFont.load_default()
        draw.text((150, 200), "XUM AI ENGINE 2026", fill=(255, 255, 255), font=f_en)
        if cjk_font:
            f_zh = ImageFont.truetype(cjk_font, 68)
            draw.text((390, 380), "智能零拷贝", fill=(56, 189, 248), font=f_zh)
        img.save(card_png)
        rendered_card = True
    except Exception:
        rendered_card = False

    if rendered_card:
        run([
            FFMPEG, "-y", "-v", "error",
            "-loop", "1", "-framerate", "30", "-t", f"{duration_sec:.2f}", "-i", card_png,
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duration_sec:.2f}",
            "-c:v", "h264_videotoolbox", "-b:v", "6M", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", out_mp4,
        ])
        return cjk_font is not None

    if ffmpeg_has_filter("drawtext") and (latin_font or cjk_font):
        en_f = latin_font or cjk_font
        dt_filters = [
            f"drawtext=fontfile='{en_f}':text='XUM AI ENGINE 2026':fontcolor=white:fontsize=78:x=(w-text_w)/2:y=210"
        ]
        if cjk_font:
            dt_filters.append(
                f"drawtext=fontfile='{cjk_font}':text='智能零拷贝':fontcolor=#38bdf8:fontsize=66:x=(w-text_w)/2:y=380"
            )
        run([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i",
            f"color=c=#0f172a:size=1280x720:rate=30:duration={duration_sec:.2f},{','.join(dt_filters)}",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duration_sec:.2f}",
            "-c:v", "h264_videotoolbox", "-b:v", "6M", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", out_mp4,
        ])
        return cjk_font is not None

    magick = shutil.which("magick")
    if magick and (latin_font or cjk_font):
        cmd = [
            magick, "-size", "1280x720", "xc:#0f172a",
            "-fill", "#ffffff", "-font", latin_font or cjk_font, "-pointsize", "78",
            "-gravity", "North", "-annotate", "+0+200", "XUM AI ENGINE 2026",
        ]
        if cjk_font:
            cmd += ["-fill", "#38bdf8", "-font", cjk_font, "-pointsize", "66", "-annotate", "+0+380", "智能零拷贝"]
        cmd.append(card_png)
        run(cmd)
        run([
            FFMPEG, "-y", "-v", "error",
            "-loop", "1", "-framerate", "30", "-t", f"{duration_sec:.2f}", "-i", card_png,
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duration_sec:.2f}",
            "-c:v", "h264_videotoolbox", "-b:v", "6M", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", out_mp4,
        ])
        return cjk_font is not None

    raise RuntimeError("Cannot synthesize OCR title card: Pillow, FFmpeg drawtext, and ImageMagick all unavailable")


def synthesize_spoken_video(tmp_dir, out_mp4, script_text):
    """Synthesize realistic English speech via /usr/bin/say -> 48kHz stereo AAC muxed with 720p30 testsrc2."""
    speech_aiff = os.path.join(tmp_dir, "speech.aiff")
    # Prefer Samantha (clear en_US) regardless of macOS UI locale; fall back to default say voice.
    p_say, _ = run([SAY, "-v", "Samantha", "-o", speech_aiff, script_text], check=False)
    if p_say.returncode != 0 or not os.path.exists(speech_aiff):
        run([SAY, "-o", speech_aiff, script_text])

    audio_dur = ffprobe_duration(speech_aiff)
    assert audio_dur >= 2.5, f"Expected synthesized speech >= 2.5s, got {audio_dur:.2f}s"

    run([
        FFMPEG, "-y", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=30:duration={audio_dur:.3f}",
        "-i", speech_aiff,
        "-c:v", "h264_videotoolbox", "-b:v", "6M", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
        "-shortest", "-movflags", "+faststart", out_mp4,
    ])
    return audio_dur


def extract_transcript_words(obj):
    """Collect normalized lowercase word tokens from Whisper/xum transcript JSON."""
    raw_words = []
    if isinstance(obj, dict):
        if isinstance(obj.get("words"), list):
            for w in obj["words"]:
                if isinstance(w, str):
                    raw_words.append(w)
                elif isinstance(w, dict):
                    for k in ("word", "text"):
                        if isinstance(w.get(k), str):
                            raw_words.append(w[k])
                            break
        if isinstance(obj.get("segments"), list):
            for seg in obj["segments"]:
                if not isinstance(seg, dict):
                    continue
                if isinstance(seg.get("words"), list):
                    for w in seg["words"]:
                        if isinstance(w, str):
                            raw_words.append(w)
                        elif isinstance(w, dict):
                            for k in ("word", "text"):
                                if isinstance(w.get(k), str):
                                    raw_words.append(w[k])
                                    break
                elif isinstance(seg.get("text"), str) and not raw_words:
                    raw_words.extend(seg["text"].split())
    cleaned = []
    for rw in raw_words:
        tok = rw.strip().strip(".,!?;:\"'()[]{}-").lower()
        if tok and any(ch.isalpha() for ch in tok):
            cleaned.append(tok)
    return cleaned


def extract_transcript_blob(obj):
    parts = []
    if isinstance(obj, dict):
        if isinstance(obj.get("text"), str):
            parts.append(obj["text"])
        if isinstance(obj.get("segments"), list):
            for seg in obj["segments"]:
                if isinstance(seg, dict) and isinstance(seg.get("text"), str):
                    parts.append(seg["text"])
    parts.extend(extract_transcript_words(obj))
    return " ".join(parts)


def pick_target_word(words):
    """Prefer 'mistake' or 'delete'; otherwise pick the most central non-trivial recognized word."""
    for preferred in ("mistake", "delete"):
        if preferred in words:
            return preferred
    if words:
        mid = len(words) // 2
        for min_len in (4, 3, 1):
            best = None
            best_dist = 10**9
            for idx, w in enumerate(words):
                if len(w) >= min_len:
                    dist = abs(idx - mid)
                    if dist < best_dist:
                        best_dist = dist
                        best = w
            if best is not None:
                return best
    return "mistake"


def main():
    with tempfile.TemporaryDirectory(prefix="xum_m37_") as tmp:
        print(f"=== xum v3.8.0 (Milestone 37) Verification & Apple M4 Benchmark Suite ({tmp}) ===")

        # ------------------------------------------------------------------
        # [1/6] Zero-Copy Generic CoreML Custom Neural Video Engine (`xum coreml`) + HDR10 `P010` Auto-Preserve
        # ------------------------------------------------------------------
        mlmodelc, compile_ms = synthesize_sharpen_mlmodelc(tmp, width=640, height=360)

        p_insp, dt_insp = run([XUM, "coreml", "--inspect", mlmodelc, "--json"])
        jinsp = json.loads(p_insp.stdout)
        assert jinsp.get("valid") is True, f"CoreML --inspect expected valid=True: {jinsp}"
        assert jinsp.get("in_w") == 640 and jinsp.get("in_h") == 360, f"Unexpected CoreML input dims: {jinsp}"
        assert jinsp.get("out_w") == 640 and jinsp.get("out_h") == 360, f"Unexpected CoreML output dims: {jinsp}"

        # 2.0s 720p30 H.264+AAC clip (edge-rich slightly blurred testsrc2,boxblur=2:1)
        cml_src = os.path.join(tmp, "blur_src_720p.mp4")
        run([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i",
            "testsrc2=size=1280x720:rate=30:duration=2.0,drawgrid=w=16:h=16:t=2:c=white@0.8,boxblur=2:1",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2.0",
            "-c:v", "h264_videotoolbox", "-b:v", "6M", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", cml_src,
        ])

        out_cml = os.path.join(tmp, "out_coreml_720p.mp4")
        p_cml, dt_cml = run([
            XUM, "coreml", cml_src, "--model", mlmodelc,
            "--units", "all", "--blend", "0.9", "-o", out_cml, "--json",
        ])
        jcml = json.loads(p_cml.stdout)
        assert jcml["frames_encoded"] >= 55, f"Expected frames_encoded >= 55: {jcml}"
        assert jcml["coreml_frames"] >= 55, f"Expected coreml_frames >= 55: {jcml}"
        assert jcml["audio_zero_copy"] is True, f"Expected audio_zero_copy=True: {jcml}"
        assert jcml["dst_width"] == 1280 and jcml["dst_height"] == 720, f"Unexpected dst size: {jcml}"
        v_cml = ffprobe_video(out_cml)
        assert v_cml.get("width") == 1280 and v_cml.get("height") == 720, f"ffprobe mismatch: {v_cml}"
        run([FFMPEG, "-v", "error", "-i", out_cml, "-f", "null", "-"])

        # Decode frame 15 of source & CoreML output and verify genuine sharpening (not black/corrupted!)
        src_f15 = decode_frame_rgb24(cml_src, frame_idx=15)
        out_f15 = decode_frame_rgb24(out_cml, frame_idx=15)
        pixel_mad = mean_abs_pixel_diff(src_f15, out_f15)
        mean_src = sum(src_f15) / len(src_f15)
        mean_out = sum(out_f15) / len(out_f15)
        assert jcml["zero_copy_pct"] == 100.0, f"Expected CoreML 100% zero-copy: {jcml}"
        assert 1.0 < pixel_mad < 25.0, (
            f"Expected realistic sharpening MAD in (1.0, 25.0), got {pixel_mad:.4f} (mean {mean_src:.1f}->{mean_out:.1f})"
        )
        assert abs(mean_out - mean_src) < 10.0, (
            f"Expected luminance/RGB conservation (|delta_mean| < 10.0), got {mean_src:.1f} -> {mean_out:.1f}"
        )

        # 2.0s 1080p30 10-bit HDR10 P010 auto-preserve through CoreML
        hdr_src = os.path.join(tmp, "hdr10_coreml_src.mp4")
        run([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=2.0",
            "-f", "lavfi", "-i", "sine=frequency=523:sample_rate=48000:duration=2.0",
            "-c:v", "hevc_videotoolbox", "-profile:v", "main10", "-pix_fmt", "p010le",
            "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc",
            "-b:v", "10M", "-c:a", "aac", "-ar", "48000", "-ac", "2", hdr_src,
        ])
        out_hdr_cml = os.path.join(tmp, "out_hdr10_coreml.mp4")
        p_hcml, dt_hcml = run([
            XUM, "coreml", hdr_src, "--model", mlmodelc,
            "--blend", "0.8", "-o", out_hdr_cml, "--json",
        ])
        jhcml = json.loads(p_hcml.stdout)
        assert jhcml["hdr10"] is True, f"Expected hdr10=True for HDR10 CoreML: {jhcml}"
        assert jhcml["coreml_frames"] >= 55, f"Expected coreml_frames >= 55 for HDR10 CoreML: {jhcml}"
        assert jhcml["zero_copy_pct"] == 100.0, f"Expected HDR10 CoreML 100% zero-copy: {jhcml}"
        v_hcml = verify_hdr10(out_hdr_cml, "coreml_hdr10")
        assert v_hcml.get("width") == 1920 and v_hcml.get("height") == 1080, f"HDR10 ffprobe mismatch: {v_hcml}"
        run([FFMPEG, "-v", "error", "-i", out_hdr_cml, "-f", "null", "-"])

        print(
            f"[1/6] PASS Zero-Copy CoreML Custom Neural Video Engine + HDR10 P010:\n"
            f"      model compile={compile_ms:.0f}ms | --inspect 640x360->640x360 valid=True ({dt_insp:.1f}ms)\n"
            f"      SDR 720p sharpen_3x3 (blend=0.9): {get_fps(jcml):.1f} fps, frames={jcml['coreml_frames']}, "
            f"audio_0copy=True, frame15_MAD={pixel_mad:.2f} ({dt_cml:.1f}ms)\n"
            f"      HDR10 1080p P010 (blend=0.8, yuv420p10le/bt2020/smpte2084): "
            f"{get_fps(jhcml):.1f} fps, frames={jhcml['coreml_frames']} ({dt_hcml:.1f}ms)"
        )

        # ------------------------------------------------------------------
        # [2/6] M36 OCR Language Filter (`xum ocr --langs en` & `--langs zh,en`)
        # ------------------------------------------------------------------
        ocr_card = os.path.join(tmp, "ocr_card_720p.mp4")
        has_cjk = synthesize_ocr_title_card(tmp, ocr_card, duration_sec=2.5)

        p_ocr_en, dt_ocr_en = run([XUM, "ocr", ocr_card, "--langs", "en", "--fps", "1.0", "--json"])
        jocr_en = json.loads(p_ocr_en.stdout)
        assert jocr_en["frames_analyzed"] >= 2, f"Expected frames_analyzed >= 2 for --langs en: {jocr_en}"
        en_texts = extract_ocr_texts(jocr_en)
        en_blob = "\n".join(en_texts)
        assert ("xum" in en_blob.lower()) or ("2026" in en_blob.lower()), (
            f"OCR --langs en did not recognize 'XUM' or '2026': texts={en_texts!r}"
        )

        p_ocr_zh, dt_ocr_zh = run([XUM, "ocr", ocr_card, "--langs", "zh,en", "--fps", "1.0", "--json"])
        jocr_zh = json.loads(p_ocr_zh.stdout)
        assert jocr_zh["frames_analyzed"] >= 2, f"Expected frames_analyzed >= 2 for --langs zh,en: {jocr_zh}"
        zh_texts = extract_ocr_texts(jocr_zh)
        zh_blob = "\n".join(zh_texts)
        assert ("xum" in zh_blob.lower()) or ("2026" in zh_blob.lower()), (
            f"OCR --langs zh,en did not recognize 'XUM' or '2026': texts={zh_texts!r}"
        )
        cjk_hit = ("智能" in zh_blob) or ("零拷贝" in zh_blob)
        if has_cjk:
            assert cjk_hit, f"OCR --langs zh,en did not recognize CJK ('智能'/'零拷贝'): texts={zh_texts!r}"

        print(
            f"[2/6] PASS M36 OCR Language Filter (`xum ocr --langs`):\n"
            f"      --langs en:    {jocr_en['frames_analyzed']} frames, EN='XUM/2026' ok ({dt_ocr_en:.1f}ms)\n"
            f"      --langs zh,en: {jocr_zh['frames_analyzed']} frames, EN='XUM/2026' ok, "
            f"CJK={'ok' if cjk_hit else 'n/a'} ({dt_ocr_zh:.1f}ms)"
        )

        # ------------------------------------------------------------------
        # [3/6] Local Offline Word-Level Speech-to-Text (`xum transcribe`) + One-Command Karaoke `--burn`
        # ------------------------------------------------------------------
        talk_720p = os.path.join(tmp, "talk_720p.mp4")
        speech_script = "Welcome to video studio. Delete this mistake now. Thanks for watching."
        speech_dur = synthesize_spoken_video(tmp, talk_720p, speech_script)

        tr_srt = os.path.join(tmp, "transcript.srt")
        tr_vtt = os.path.join(tmp, "transcript.vtt")
        tr_json_path = os.path.join(tmp, "transcript.json")
        burned_mp4 = os.path.join(tmp, "talk_burned_karaoke.mp4")

        p_tr, dt_tr = run(
            [
                XUM, "transcribe", talk_720p,
                "--model", "tiny", "--lang", "en",
                "--srt", tr_srt, "--vtt", tr_vtt, "--json-out", tr_json_path,
                "--burn", burned_mp4, "--json",
            ],
            timeout=240,
        )
        jtr = json.loads(p_tr.stdout)
        assert jtr["words_count"] >= 7, f"Expected words_count >= 7: {jtr}"
        assert isinstance(jtr.get("segments"), list) and len(jtr["segments"]) >= 1, (
            f"Expected len(segments) >= 1: {jtr}"
        )
        assert jtr["duration_sec"] >= 2.5, f"Expected duration_sec >= 2.5: {jtr}"

        srt_content = verify_srt(tr_srt, "transcribe_srt")
        verify_vtt(tr_vtt, "transcribe_vtt")
        assert os.path.exists(tr_json_path) and os.path.getsize(tr_json_path) > 50, (
            f"Missing or empty transcript JSON: {tr_json_path}"
        )
        with open(tr_json_path, "r", encoding="utf-8") as f:
            tr_file_data = json.load(f)

        v_burn = ffprobe_video(burned_mp4)
        assert v_burn.get("width") == 1280 and v_burn.get("height") == 720, (
            f"Burned karaoke MP4 ffprobe mismatch: {v_burn}"
        )
        run([FFMPEG, "-v", "error", "-i", burned_mp4, "-f", "null", "-"])

        tr_blob = (
            extract_transcript_blob(jtr) + " " + extract_transcript_blob(tr_file_data) + " " + srt_content
        ).lower()
        expected_keywords = ("welcome", "video", "studio", "delete", "mistake", "thanks", "watching")
        matched_kw = [kw for kw in expected_keywords if kw in tr_blob]
        assert len(matched_kw) >= 1, (
            f"Transcript did not match any expected keyword {expected_keywords}: blob={tr_blob!r}"
        )

        print(
            f"[3/6] PASS Local Offline Speech-to-Text (`xum transcribe`) + Karaoke `--burn` ({dt_tr:.1f}ms):\n"
            f"      speech={speech_dur:.2f}s | words={jtr['words_count']} | segments={len(jtr['segments'])} | "
            f"matched={matched_kw[:5]} | SRT+VTT+JSON+1280x720 burn ok"
        )

        # ------------------------------------------------------------------
        # [4/6] Transcript-Driven Video Editing (`xum text-edit`)
        # ------------------------------------------------------------------
        tr_words = extract_transcript_words(tr_file_data) or extract_transcript_words(jtr)
        target_word = pick_target_word(tr_words)
        edited_mp4 = os.path.join(tmp, "talk_edited.mp4")

        p_te, dt_te = run([
            XUM, "text-edit", talk_720p,
            "--transcript", tr_json_path,
            "--remove-words", target_word,
            "--pad", "0.08", "--accurate",
            "-o", edited_mp4, "--json",
        ])
        jte = json.loads(p_te.stdout)
        assert jte["removed_words_count"] >= 1, f"Expected removed_words_count >= 1: {jte}"
        assert jte["saved_sec"] > 0.15, f"Expected saved_sec > 0.15: {jte}"
        assert jte["output_duration_sec"] < jte["input_duration_sec"], (
            f"Expected output_duration_sec < input_duration_sec: {jte}"
        )
        assert isinstance(jte.get("kept_spans"), list) and len(jte["kept_spans"]) >= 1, (
            f"Expected len(kept_spans) >= 1: {jte}"
        )
        assert jte["output_bytes"] > 10000, f"Expected output_bytes > 10000: {jte}"
        v_ed = ffprobe_video(edited_mp4)
        assert v_ed.get("width") == 1280 and v_ed.get("height") == 720, f"Edited MP4 ffprobe mismatch: {v_ed}"
        run([FFMPEG, "-v", "error", "-i", edited_mp4, "-f", "null", "-"])

        print(
            f"[4/6] PASS Transcript-Driven Video Editing (`xum text-edit`, {dt_te:.1f}ms):\n"
            f"      removed='{target_word}' (count={jte['removed_words_count']}) | "
            f"{jte['input_duration_sec']:.2f}s -> {jte['output_duration_sec']:.2f}s "
            f"(saved={jte['saved_sec']:.2f}s, spans={len(jte['kept_spans'])}, {jte['output_bytes']}B)"
        )

        # ------------------------------------------------------------------
        # [5/6] AI Closed-Loop Post-Edit Verifier (`xum verify-edit`) — PASS & RETRY + Repair Hints
        # ------------------------------------------------------------------
        p_vp, dt_vp = run([
            XUM, "verify-edit",
            "--before", talk_720p, "--after", edited_mp4,
            "--expect-aspect", "16:9", "--expect-min-dur", "1.0", "--expect-no-black", "--json",
        ])
        jvp = json.loads(p_vp.stdout)
        assert jvp["verdict"] == "PASS", f"Expected verify-edit PASS: {jvp}"
        assert jvp["score"] >= 85, f"Expected verify-edit PASS score >= 85: {jvp}"
        assert jvp["failed_checks"] == 0, f"Expected failed_checks == 0: {jvp}"
        assert jvp["after_width"] == 1280 and jvp["after_height"] == 720, f"Unexpected after dims: {jvp}"
        assert jvp["duration_delta_sec"] < 0.0, f"Expected duration_delta_sec < 0.0: {jvp}"

        # Deliberately defective clip: pure black 1280x720 + quiet -36 dB audio, WITHOUT -movflags +faststart
        broken_mp4 = os.path.join(tmp, "broken_defective.mp4")
        run([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=#000000:size=1280x720:rate=30:duration=2.0",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2.0",
            "-af", "volume=-36dB",
            "-c:v", "h264_videotoolbox", "-b:v", "2M", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", broken_mp4,
        ])
        p_vr, dt_vr = run(
            [
                XUM, "verify-edit",
                "--after", broken_mp4,
                "--expect-aspect", "9:16", "--expect-lufs", "-14", "--expect-no-black", "--json",
            ],
            check=False,
        )
        assert p_vr.returncode in (0, 1) and p_vr.stdout.strip(), (
            f"xum verify-edit RETRY unexpected failure (rc={p_vr.returncode}):\n"
            f"STDOUT:\n{p_vr.stdout}\nSTDERR:\n{p_vr.stderr}"
        )
        jvr = json.loads(p_vr.stdout)
        assert jvr["verdict"] == "RETRY", f"Expected verify-edit RETRY on broken clip: {jvr}"
        assert jvr["failed_checks"] >= 2, f"Expected failed_checks >= 2: {jvr}"
        assert jvr["score"] <= 55, f"Expected verify-edit RETRY score <= 55: {jvr}"
        assert isinstance(jvr.get("repair_hints"), list) and len(jvr["repair_hints"]) >= 2, (
            f"Expected len(repair_hints) >= 2: {jvr}"
        )

        print(
            f"[5/6] PASS AI Closed-Loop Post-Edit Verifier (`xum verify-edit` PASS & RETRY):\n"
            f"      positive PASS:  verdict={jvp['verdict']}, score={jvp['score']}, failed={jvp['failed_checks']}, "
            f"delta={jvp['duration_delta_sec']:.2f}s ({dt_vp:.1f}ms)\n"
            f"      negative RETRY: verdict={jvr['verdict']}, score={jvr['score']}, failed={jvr['failed_checks']}, "
            f"repair_hints={len(jvr['repair_hints'])} ({dt_vr:.1f}ms)"
        )

        # ------------------------------------------------------------------
        # [6/6] MCP 2.0 (`core` 32 / `full` 145 Tools) + System Readiness (`xum doctor` v3.8.0 & `selftest` 7/7)
        # ------------------------------------------------------------------
        core_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
        ]) + "\n"
        p_core = subprocess.run(
            [XUM, "serve", "--mcp", "--profile", "core"],
            input=core_reqs, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True, timeout=60,
        )
        resps_core = [json.loads(line) for line in p_core.stdout.strip().splitlines() if line.strip()]
        assert len(resps_core) == 2, f"Expected 2 core MCP responses, got {len(resps_core)}"
        core_tools = resps_core[1]["result"]["tools"]
        assert len(core_tools) >= 32, f"Expected >=32 core MCP tools, got {len(core_tools)}"
        core_names = {t["name"] for t in core_tools}
        for req_t in ("xum_coreml", "xum_transcribe", "xum_text_edit", "xum_verify_edit", "xum_digest"):
            assert req_t in core_names, f"Missing required core MCP tool: {req_t}"
        core_schema_bytes = len(json.dumps(resps_core[1]["result"]).encode("utf-8"))

        # Schema-aware arguments for xum_verify_edit JSON-RPC call
        verify_tool = next(t for t in core_tools if t["name"] == "xum_verify_edit")
        verify_props = verify_tool.get("inputSchema", {}).get("properties", {})
        verify_args = {"after": edited_mp4}
        if "before" in verify_props:
            verify_args["before"] = talk_720p
        if "expect_aspect" in verify_props:
            verify_args["expect_aspect"] = "16:9"
        if "expect_no_black" in verify_props:
            verify_args["expect_no_black"] = True

        full_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_v38_summary", "arguments": {},
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_verify_edit", "arguments": verify_args,
            }}),
        ]) + "\n"
        p_full = subprocess.run(
            [XUM, "serve", "--mcp"],
            input=full_reqs, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True, timeout=180,
        )
        resps_full = [json.loads(line) for line in p_full.stdout.strip().splitlines() if line.strip()]
        assert len(resps_full) == 4, f"Expected 4 full MCP responses, got {len(resps_full)}"
        full_tools = resps_full[1]["result"]["tools"]
        assert len(full_tools) >= 145, f"Expected >=145 full MCP tools, got {len(full_tools)}"
        full_schema_bytes = len(json.dumps(resps_full[1]["result"]).encode("utf-8"))
        token_reduction_pct = (1.0 - (core_schema_bytes / max(full_schema_bytes, 1))) * 100.0

        assert "result" in resps_full[2], f"MCP xum_v38_summary RPC error: {resps_full[2]}"
        m_s = json.loads(resps_full[2]["result"]["content"][0]["text"])
        assert str(m_s.get("version", "")).startswith("0."), f"Unexpected summary version: {m_s}"
        assert m_s["mcp_tools"] >= 145, f"Unexpected summary mcp_tools: {m_s}"
        assert m_s["coreml_ane"] is True, f"Expected coreml_ane=True: {m_s}"
        assert m_s["native_metal_modules"] >= 9, f"Expected native_metal_modules>=9: {m_s}"

        assert "result" in resps_full[3], f"MCP xum_verify_edit RPC error: {resps_full[3]}"
        m_ve = json.loads(resps_full[3]["result"]["content"][0]["text"])
        assert m_ve["verdict"] == "PASS", f"MCP xum_verify_edit expected PASS: {m_ve}"

        p_doc, _ = run([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert str(doc.get("version", "")).startswith("0."), f"doctor version unexpected: {doc}"
        assert doc["ready"] is True, f"doctor ready != True: {doc}"
        assert doc["mcp_tools"] >= 145, f"doctor mcp_tools < 145: {doc}"
        assert doc["coreml_ane"] is True, f"doctor coreml_ane != True: {doc}"

        p_st, _ = run([XUM, "selftest", "--json"])
        st = json.loads(p_st.stdout)
        assert st["verdict"] == "PASS" and st["passed"] == 7, f"selftest failed: {st}"

        print(
            f"[6/6] PASS MCP 2.0 Dual-Profile Server & System Readiness:\n"
            f"      MCP core={len(core_tools)} tools ({core_schema_bytes}B) vs full={len(full_tools)} tools "
            f"({full_schema_bytes}B, -{token_reduction_pct:.1f}% schema tokens) | "
            f"xum_v38_summary & xum_verify_edit RPC passed\n"
            f"      xum doctor v{doc['version']} (ready={doc['ready']}, mcp_tools={doc['mcp_tools']}, "
            f"coreml_ane={doc['coreml_ane']}) & selftest {st['passed']}/{st['total']} {st['verdict']}"
        )
        print("=== ALL 6/6 MILESTONE 37 (v3.8.0) CHECKS PASSED! ===")


if __name__ == "__main__":
    main()
