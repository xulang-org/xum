#!/usr/bin/env python3
"""
Milestone 36 (`v3.7.0`) Verification & Apple M4 Benchmark Suite:
  [1/6] ANE Multilingual OCR (`xum ocr`) & AI Smart Hero Thumbnail (`xum smart-thumb`)
  [2/6] Zero-Copy AI Auto-Reframe (`xum auto-reframe` 16:9 -> 9:16) & Dynamic Auto-Redact (`xum auto-redact`)
  [3/6] Zero-Copy ANE Person Segmentation & Background Matte (`xum bg-matte`: bokeh/remove/noir-bg) + HDR10 `P010` Auto-Preserve
  [4/6] Apple ANE `SoundAnalysis.framework` 300-Class Audio Event Detection (`xum audio-events`)
  [5/6] Multimodal AI Context Packet (`xum digest` + contact sheet + <32 KiB token budget)
  [6/6] MCP 2.0 Dual-Profile Server (`--profile core` vs `--profile full` 140 Tools) + System Readiness (`xum doctor` v3.7.0 & `xum selftest` 7/7)
"""
import json
import os
import shutil
import subprocess
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XUM = os.path.join(ROOT, "xum")
FFMPEG = "/opt/homebrew/bin/ffmpeg"
FFPROBE = "/opt/homebrew/bin/ffprobe"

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
        raise RuntimeError(f"Command failed ({p.returncode}): {' '.join(cmd)}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}")
    return p, dt_ms


def ffprobe_video(path):
    p, _ = run([FFPROBE, "-v", "error", "-show_streams", "-of", "json", path])
    js = json.loads(p.stdout)
    vs = [s for s in js["streams"] if s["codec_type"] == "video"]
    assert len(vs) >= 1, f"No video stream in {path}"
    return vs[0]


def verify_hdr10(path, label):
    v = ffprobe_video(path)
    assert v.get("pix_fmt") == "yuv420p10le", f"{label}: expected yuv420p10le, got {v.get('pix_fmt')}"
    assert v.get("color_transfer") == "smpte2084", f"{label}: expected smpte2084, got {v.get('color_transfer')}"
    assert v.get("color_primaries") == "bt2020", f"{label}: expected bt2020, got {v.get('color_primaries')}"
    return v


def verify_png(path, label, min_bytes=1000):
    assert os.path.exists(path), f"{label}: missing PNG file {path}"
    size = os.path.getsize(path)
    assert size > min_bytes, f"{label}: expected >{min_bytes} bytes, got {size}"
    with open(path, "rb") as f:
        hdr = f.read(8)
    assert hdr[:4] == b"\x89PNG", f"{label}: invalid PNG magic {hdr!r}"
    return size


def verify_srt(path, label):
    assert os.path.exists(path), f"{label}: missing SRT file {path}"
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    assert len(content.strip()) > 0, f"{label}: SRT file is empty"
    assert "-->" in content, f"{label}: SRT missing timestamp cue '-->':\n{content[:300]}"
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
    for key in ("segments", "entries", "items", "texts", "lines", "results", "detections", "ocr", "unique"):
        val = jocr.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, str):
                    texts.append(item)
                elif isinstance(item, dict):
                    for tk in ("text", "content", "value", "line"):
                        if isinstance(item.get(tk), str):
                            texts.append(item[tk])
                    if isinstance(item.get("texts"), list):
                        for s in item["texts"]:
                            if isinstance(s, str):
                                texts.append(s)
                            elif isinstance(s, dict) and isinstance(s.get("text"), str):
                                texts.append(s["text"])
    return texts


def make_harmonic_audio_expr():
    # Rich harmonic chord arpeggio + chime overtones (reliably triggers SoundAnalysis music/synthesizer/keyboard_musical)
    return (
        "0.28*exp(-4.5*mod(t,0.5))*(sin(2*PI*261.63*t)+0.55*sin(2*PI*523.25*t)"
        "+0.35*sin(2*PI*783.99*t)+0.25*sin(2*PI*329.63*t)+0.20*sin(2*PI*392.00*t))"
        "+0.18*exp(-7.0*mod(t+0.25,0.5))*(sin(2*PI*659.25*t)+0.5*sin(2*PI*1318.5*t)+0.3*sin(2*PI*1975.5*t))"
        "+0.12*sin(2*PI*130.81*t)*exp(-2.0*mod(t,1.0))"
    )


def synthesize_ocr_and_hero_clip(tmp, out_mp4):
    """Build a 3.5s 720p H.264+AAC clip: crisp EN+ZH text card -> dark/blurry lull -> sharp testsrc2."""
    latin_font, cjk_font = pick_fonts()
    audio_expr = make_harmonic_audio_expr()

    # Segment 1 (0.0-1.6s): crisp dark title card with bold English + Chinese text.
    # Prefer Pillow PNG card (immune to Homebrew FFmpeg builds without libfreetype/drawtext),
    # with clean fallbacks to FFmpeg drawtext or ImageMagick.
    card_png = os.path.join(tmp, "title_card_720p.png")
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
            "-loop", "1", "-framerate", "30", "-t", "1.6", "-i", card_png,
            "-f", "lavfi", "-i", "color=c=#080808:size=1280x720:rate=30:duration=0.7,"
                                 "drawbox=x=500:y=280:w=280:h=160:color=#1c1c1c:t=fill,boxblur=20:2",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=1.2",
            "-f", "lavfi", "-i", f"aevalsrc='{audio_expr}|{audio_expr}':s=48000:d=3.5",
            "-filter_complex",
            "[0:v]format=yuv420p[v0];[1:v]format=yuv420p[v1];[2:v]format=yuv420p[v2];"
            "[v0][v1][v2]concat=n=3:v=1:a=0[v]",
            "-map", "[v]", "-map", "3:a",
            "-c:v", "h264_videotoolbox", "-b:v", "6M", "-pix_fmt", "yuv420p", "-c:a", "aac", out_mp4,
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
            "-f", "lavfi", "-i", f"color=c=#0f172a:size=1280x720:rate=30:duration=1.6,{','.join(dt_filters)}",
            "-f", "lavfi", "-i", "color=c=#080808:size=1280x720:rate=30:duration=0.7,"
                                 "drawbox=x=500:y=280:w=280:h=160:color=#1c1c1c:t=fill,boxblur=20:2",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=1.2",
            "-f", "lavfi", "-i", f"aevalsrc='{audio_expr}|{audio_expr}':s=48000:d=3.5",
            "-filter_complex",
            "[0:v]format=yuv420p[v0];[1:v]format=yuv420p[v1];[2:v]format=yuv420p[v2];"
            "[v0][v1][v2]concat=n=3:v=1:a=0[v]",
            "-map", "[v]", "-map", "3:a",
            "-c:v", "h264_videotoolbox", "-b:v", "6M", "-pix_fmt", "yuv420p", "-c:a", "aac", out_mp4,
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
            "-loop", "1", "-framerate", "30", "-t", "1.6", "-i", card_png,
            "-f", "lavfi", "-i", "color=c=#080808:size=1280x720:rate=30:duration=0.7,boxblur=20:2",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=1.2",
            "-f", "lavfi", "-i", f"aevalsrc='{audio_expr}|{audio_expr}':s=48000:d=3.5",
            "-filter_complex",
            "[0:v]format=yuv420p[v0];[1:v]format=yuv420p[v1];[2:v]format=yuv420p[v2];"
            "[v0][v1][v2]concat=n=3:v=1:a=0[v]",
            "-map", "[v]", "-map", "3:a",
            "-c:v", "h264_videotoolbox", "-b:v", "6M", "-pix_fmt", "yuv420p", "-c:a", "aac", out_mp4,
        ])
        return cjk_font is not None

    raise RuntimeError("Cannot synthesize OCR title card: Pillow, FFmpeg drawtext, and ImageMagick all unavailable")


def main():
    with tempfile.TemporaryDirectory(prefix="xum_m36_") as tmp:
        print(f"=== xum v3.7.0 (Milestone 36) Verification & Apple M4 Benchmark Suite ({tmp}) ===")

        # ------------------------------------------------------------------
        # [1/6] ANE Multilingual OCR (`xum ocr`) & AI Smart Hero Thumbnail (`xum smart-thumb`)
        # ------------------------------------------------------------------
        ocr_src = os.path.join(tmp, "title_card_720p.mp4")
        has_cjk = synthesize_ocr_and_hero_clip(tmp, ocr_src)
        out_srt = os.path.join(tmp, "ocr_out.srt")
        out_cover = os.path.join(tmp, "hero_cover.png")

        p_ocr, dt_ocr = run([XUM, "ocr", ocr_src, "--fps", "1.0", "--srt", out_srt, "--json"])
        jocr = json.loads(p_ocr.stdout)
        assert jocr["frames_analyzed"] >= 2, f"Expected frames_analyzed >= 2, got {jocr}"
        assert jocr["unique_texts"] >= 1, f"Expected unique_texts >= 1, got {jocr}"
        srt_text = verify_srt(out_srt, "ocr_srt")
        ocr_lines = extract_ocr_texts(jocr)
        recognized_blob = "\n".join(ocr_lines) + "\n" + srt_text
        assert ("xum" in recognized_blob.lower()) or ("2026" in recognized_blob.lower()), (
            f"OCR did not recognize 'XUM' or '2026': json_texts={ocr_lines!r}, srt={srt_text!r}"
        )
        cjk_hit = ("智能" in recognized_blob) or ("零拷贝" in recognized_blob)

        p_th, dt_th = run([XUM, "smart-thumb", ocr_src, "-o", out_cover, "--samples", "10", "--json"])
        jth = json.loads(p_th.stdout)
        assert jth["hero_score"] > 15.0, f"Expected hero_score > 15.0, got {jth}"
        assert jth["sharpness"] > 0.0, f"Expected sharpness > 0.0, got {jth}"
        assert jth["output_bytes"] > 5000, f"Expected output_bytes > 5000, got {jth}"
        cover_bytes = verify_png(out_cover, "smart_thumb", min_bytes=5000)

        print(
            f"[1/6] PASS ANE Multilingual OCR & Smart Hero Thumbnail:\n"
            f"      xum ocr: {jocr['frames_analyzed']} frames, {jocr['unique_texts']} unique texts, "
            f"EN='XUM/2026' ok, CJK={'ok' if cjk_hit else ('avail' if has_cjk else 'n/a')} ({dt_ocr:.1f}ms)\n"
            f"      xum smart-thumb: hero_score={jth['hero_score']:.1f}, sharpness={jth['sharpness']:.1f}, "
            f"png={cover_bytes}B ({dt_th:.1f}ms)"
        )

        # ------------------------------------------------------------------
        # [2/6] Zero-Copy AI Auto-Reframe (16:9 -> 9:16) & Dynamic Auto-Redact
        # ------------------------------------------------------------------
        # Adversarial non-face moving subject: bright bordered testsrc2 sweeping left -> right on dark backdrop
        moving_src = os.path.join(tmp, "moving_subject_1080p.mp4")
        run([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=#0e1624:size=1920x1080:rate=30:duration=2.5",
            "-f", "lavfi", "-i", "testsrc2=size=360x360:rate=30:duration=2.5,pad=384:384:12:12:color=#facc15",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2.5",
            "-filter_complex", "[0:v][1:v]overlay=x='100+1300*(t/2.5)':y='348+60*sin(t*3.0)':shortest=1[v]",
            "-map", "[v]", "-map", "2:a",
            "-c:v", "h264_videotoolbox", "-b:v", "8M", "-pix_fmt", "yuv420p", "-c:a", "aac", moving_src,
        ])

        out_916 = os.path.join(tmp, "reframed_916.mp4")
        p_ar, dt_ar = run([
            XUM, "auto-reframe", moving_src, "-o", out_916,
            "--resize", "1080x1920", "--smooth", "12", "--sample-step", "5", "--json",
        ])
        jar = json.loads(p_ar.stdout)
        assert jar["zero_copy_pct"] == 100.0, f"auto-reframe zero_copy_pct != 100: {jar}"
        assert jar["dst_width"] == 1080 and jar["dst_height"] == 1920, f"Unexpected dst size: {jar}"
        assert jar["audio_zero_copy"] is True, f"Expected audio_zero_copy=True: {jar}"
        v_916 = ffprobe_video(out_916)
        assert v_916.get("width") == 1080 and v_916.get("height") == 1920, f"ffprobe mismatch: {v_916}"

        out_red = os.path.join(tmp, "redacted_saliency.mp4")
        p_rd, dt_rd = run([
            XUM, "auto-redact", moving_src, "-o", out_red,
            "--target", "saliency", "--style", "mosaic", "--strength", "20", "--sample-step", "3", "--json",
        ])
        jrd = json.loads(p_rd.stdout)
        assert jrd["zero_copy_pct"] == 100.0, f"auto-redact zero_copy_pct != 100: {jrd}"
        assert jrd["frames_with_boxes"] >= 10, f"Expected frames_with_boxes >= 10: {jrd}"
        assert jrd["total_boxes_redacted"] >= 10, f"Expected total_boxes_redacted >= 10: {jrd}"
        v_red = ffprobe_video(out_red)
        assert v_red.get("width") == 1920 and v_red.get("height") == 1080, f"ffprobe mismatch: {v_red}"
        run([FFMPEG, "-v", "error", "-i", out_red, "-f", "null", "-"])

        print(
            f"[2/6] PASS Zero-Copy AI Auto-Reframe (16:9->9:16) & Dynamic Auto-Redact (Non-Face Saliency):\n"
            f"      auto-reframe 1080x1920: {get_fps(jar):.1f} fps ({dt_ar:.1f}ms, 0-copy=100%, audio_0copy=True)\n"
            f"      auto-redact saliency mosaic: {get_fps(jrd):.1f} fps ({dt_rd:.1f}ms, "
            f"frames_with_boxes={jrd['frames_with_boxes']}, boxes={jrd['total_boxes_redacted']})"
        )

        # ------------------------------------------------------------------
        # [3/6] Zero-Copy ANE Person Segmentation (`xum bg-matte`) + HDR10 `P010` Auto-Preserve
        # ------------------------------------------------------------------
        sdr_2s = os.path.join(tmp, "sdr_matte_1080p.mp4")
        run([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=2.0",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2.0",
            "-c:v", "h264_videotoolbox", "-b:v", "8M", "-pix_fmt", "yuv420p", "-c:a", "aac", sdr_2s,
        ])
        matte_stats = []
        for mode, extra_args in [
            ("bokeh", []),
            ("remove", ["--bg-color", "#0f172a"]),
            ("noir-bg", []),
        ]:
            out_m = os.path.join(tmp, f"bg_matte_{mode}.mp4")
            pm, dtm = run([
                XUM, "bg-matte", sdr_2s, "-o", out_m,
                "--mode", mode, *extra_args, "--quality", "fast", "--json",
            ])
            jm = json.loads(pm.stdout)
            assert jm["zero_copy_pct"] == 100.0, f"bg-matte {mode} zero_copy_pct != 100: {jm}"
            assert jm["ane_frames"] >= 30, f"bg-matte {mode} expected ane_frames >= 30: {jm}"
            vm = ffprobe_video(out_m)
            assert vm.get("width") == 1920 and vm.get("height") == 1080, f"bg-matte {mode} ffprobe mismatch: {vm}"
            matte_stats.append(f"{mode}={get_fps(jm):.1f}fps(ane={jm['ane_frames']},{dtm:.0f}ms)")

        hdr_src = os.path.join(tmp, "hdr10_1080p.mp4")
        run([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=2.0",
            "-f", "lavfi", "-i", "sine=frequency=523:sample_rate=48000:duration=2.0",
            "-c:v", "hevc_videotoolbox", "-profile:v", "main10", "-pix_fmt", "p010le",
            "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc",
            "-b:v", "10M", "-c:a", "aac", hdr_src,
        ])
        out_hdr_916 = os.path.join(tmp, "hdr10_reframed_916.mp4")
        p_hr, dt_hr = run([
            XUM, "auto-reframe", hdr_src, "-o", out_hdr_916,
            "--resize", "1080x1920", "--smooth", "10", "--sample-step", "5", "--json",
        ])
        jhr = json.loads(p_hr.stdout)
        assert jhr["zero_copy_pct"] == 100.0, f"HDR10 auto-reframe zero_copy_pct != 100: {jhr}"
        assert jhr["hdr10"] is True, f"HDR10 auto-reframe expected hdr10=True: {jhr}"
        assert jhr["dst_width"] == 1080 and jhr["dst_height"] == 1920, f"HDR10 auto-reframe dst size: {jhr}"
        v_hr = verify_hdr10(out_hdr_916, "auto_reframe_hdr10")
        assert v_hr.get("width") == 1080 and v_hr.get("height") == 1920

        print(
            f"[3/6] PASS ANE Person Segmentation (`bg-matte` 3 modes) + HDR10 P010 Auto-Reframe (100% 0-copy):\n"
            f"      bg-matte: {' | '.join(matte_stats)}\n"
            f"      HDR10 auto-reframe 1080x1920 (yuv420p10le/bt2020/smpte2084): {get_fps(jhr):.1f} fps ({dt_hr:.1f}ms)"
        )

        # ------------------------------------------------------------------
        # [4/6] Apple ANE `SoundAnalysis.framework` 300-Class Audio Event Detection (`xum audio-events`)
        # ------------------------------------------------------------------
        events_wav = os.path.join(tmp, "sound_events_48k.wav")
        aexpr = make_harmonic_audio_expr()
        run([
            FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", f"aevalsrc='{aexpr}|{aexpr}':s=48000:d=4.0",
            "-c:a", "pcm_s16le", events_wav,
        ])
        p_ae, dt_ae = run([XUM, "audio-events", events_wav, "--min-conf", "0.15", "--window", "1.5", "--json"])
        jae = json.loads(p_ae.stdout)
        assert jae["duration_sec"] >= 3.5, f"Expected duration_sec >= 3.5, got {jae}"
        assert jae["events_count"] >= 1, f"Expected events_count >= 1, got {jae}"
        assert isinstance(jae["top_labels"], list) and len(jae["top_labels"]) >= 1, f"Expected top_labels: {jae}"
        events = jae.get("events", [])
        assert len(events) >= 1, f"Expected non-empty events array: {jae}"
        for ev in events:
            assert 0.0 <= ev["start_sec"] < ev["end_sec"], f"Invalid event range: {ev}"
            assert ev["confidence"] >= 0.15, f"Event confidence below threshold: {ev}"

        top_preview = ", ".join(str(x) for x in jae["top_labels"][:4])
        print(
            f"[4/6] PASS Apple ANE SoundAnalysis 300-Class Audio Events ({dt_ae:.1f}ms):\n"
            f"      duration={jae['duration_sec']:.2f}s | events={jae['events_count']} | top=[{top_preview}]"
        )

        # ------------------------------------------------------------------
        # [5/6] Multimodal AI Context Packet (`xum digest`)
        # ------------------------------------------------------------------
        sheet_png = os.path.join(tmp, "digest_sheet.png")
        p_dig, dt_dig = run([
            XUM, "digest", ocr_src, "--contact-sheet", sheet_png, "--ocr-fps", "1.0", "--json",
        ])
        dig_bytes = len(p_dig.stdout.encode("utf-8"))
        assert dig_bytes < 32768, f"Digest JSON exceeds 32 KiB AI token budget: {dig_bytes} bytes"
        jdig = json.loads(p_dig.stdout)
        assert jdig["duration_sec"] > 2.0, f"Expected duration_sec > 2.0: {jdig}"
        assert jdig["width"] == 1280 and jdig["height"] == 720, f"Expected 1280x720: {jdig}"
        assert jdig["scenes_count"] >= 1, f"Expected scenes_count >= 1: {jdig}"
        assert jdig["ocr_count"] >= 1, f"Expected ocr_count >= 1: {jdig}"
        assert jdig["hero_score"] > 0.0, f"Expected hero_score > 0: {jdig}"
        sheet_bytes = verify_png(sheet_png, "digest_contact_sheet", min_bytes=1000)

        print(
            f"[5/6] PASS Multimodal AI Context Packet (`xum digest`, {dt_dig:.1f}ms):\n"
            f"      {jdig['width']}x{jdig['height']} {jdig['duration_sec']:.2f}s | scenes={jdig['scenes_count']} | "
            f"ocr={jdig['ocr_count']} | hero={jdig['hero_score']:.1f} | json={dig_bytes}B (<32KiB) | sheet={sheet_bytes}B"
        )

        # ------------------------------------------------------------------
        # [6/6] MCP 2.0 Dual-Profile Server (`core` vs `full` 140 Tools) + System Readiness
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
        assert len(core_tools) >= 28, f"Expected >=28 core MCP tools, got {len(core_tools)}"
        core_names = {t["name"] for t in core_tools}
        for req_t in ("xum_digest", "xum_ocr", "xum_auto_reframe", "xum_bg_matte", "xum_audio_events"):
            assert req_t in core_names, f"Missing required core MCP tool: {req_t}"
        core_schema_bytes = len(json.dumps(resps_core[1]["result"]).encode("utf-8"))

        # Inspect xum_digest schema properties so our JSON-RPC call matches exact argument names
        digest_tool = next(t for t in core_tools if t["name"] == "xum_digest")
        digest_props = digest_tool.get("inputSchema", {}).get("properties", {})
        digest_args = {"path": ocr_src} if ("path" in digest_props and "input" not in digest_props) else {"input": ocr_src}
        if "ocr_fps" in digest_props:
            digest_args["ocr_fps"] = 1.0
        mcp_sheet_png = os.path.join(tmp, "mcp_digest_sheet.png")
        if "contact_sheet" in digest_props:
            digest_args["contact_sheet"] = mcp_sheet_png

        full_reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "xum_v37_summary", "arguments": {},
            }}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "xum_digest", "arguments": digest_args,
            }}),
        ]) + "\n"
        p_full = subprocess.run(
            [XUM, "serve", "--mcp"],
            input=full_reqs, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True, timeout=180,
        )
        resps_full = [json.loads(line) for line in p_full.stdout.strip().splitlines() if line.strip()]
        assert len(resps_full) == 4, f"Expected 4 full MCP responses, got {len(resps_full)}"
        full_tools = resps_full[1]["result"]["tools"]
        assert len(full_tools) >= 140, f"Expected >=140 full MCP tools, got {len(full_tools)}"
        full_schema_bytes = len(json.dumps(resps_full[1]["result"]).encode("utf-8"))
        token_reduction_pct = (1.0 - (core_schema_bytes / max(full_schema_bytes, 1))) * 100.0

        m_s = json.loads(resps_full[2]["result"]["content"][0]["text"])
        assert str(m_s.get("version", "")).startswith("0."), f"Unexpected summary version: {m_s}"
        assert m_s["mcp_tools"] >= 140, f"Unexpected summary mcp_tools: {m_s}"
        assert m_s["ane_vision"] is True, f"Expected ane_vision=True: {m_s}"
        assert m_s["sound_ai"] is True, f"Expected sound_ai=True: {m_s}"
        assert m_s["mcp_core_profile"] is True, f"Expected mcp_core_profile=True: {m_s}"

        m_dig = json.loads(resps_full[3]["result"]["content"][0]["text"])
        assert m_dig["duration_sec"] > 2.0 and m_dig["width"] == 1280 and m_dig["height"] == 720, f"MCP xum_digest failed: {m_dig}"
        assert m_dig["ocr_count"] >= 1 and m_dig["hero_score"] > 0.0, f"MCP xum_digest OCR/hero failed: {m_dig}"
        if "contact_sheet" in digest_args:
            verify_png(mcp_sheet_png, "mcp_digest_contact_sheet", min_bytes=1000)

        p_doc, _ = run([XUM, "doctor", "--json"])
        doc = json.loads(p_doc.stdout)
        assert str(doc.get("version", "")).startswith("0.") and doc["ready"] is True and doc["mcp_tools"] >= 140, f"doctor failed: {doc}"
        p_st, _ = run([XUM, "selftest", "--json"])
        st = json.loads(p_st.stdout)
        assert st["verdict"] == "PASS" and st["passed"] == 7, f"selftest failed: {st}"

        print(
            f"[6/6] PASS MCP 2.0 Dual-Profile Server & System Readiness:\n"
            f"      MCP core={len(core_tools)} tools ({core_schema_bytes}B) vs full={len(full_tools)} tools ({full_schema_bytes}B, "
            f"-{token_reduction_pct:.1f}% schema tokens) | xum_v37_summary & xum_digest RPC passed\n"
            f"      xum doctor v{doc['version']} (ready={doc['ready']}, mcp_tools={doc['mcp_tools']}) & "
            f"selftest {st['passed']}/{st['total']} {st['verdict']}"
        )
        print("=== ALL 6/6 MILESTONE 36 (v3.7.0) CHECKS PASSED! ===")


if __name__ == "__main__":
    main()
