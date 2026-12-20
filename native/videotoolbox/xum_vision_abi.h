#ifndef XUM_VISION_ABI_H
#define XUM_VISION_ABI_H

#include <stdint.h>

// Shared C ABI contract for M36 Apple Neural Engine (ANE) Vision & SoundAnalysis zero-copy bridges.
// All coordinates are normalized top-left origin [0..1]: (x, y, w, h).

// ---- Vision Analyzer Flags (bitmask for xum_vis_ai_pop_step) ----
#define XUM_VIS_FLAG_FACES     (1LL << 0) // VNDetectFaceRectanglesRequest -> boxes (kind=1.0)
#define XUM_VIS_FLAG_SALIENCY  (1LL << 1) // VNGenerateAttentionBasedSaliencyImageRequest -> boxes (kind=0.0)
#define XUM_VIS_FLAG_OCR       (1LL << 2) // VNRecognizeTextRequest (zh-Hans, en-US, ja-JP, ko-KR)
#define XUM_VIS_FLAG_HERO      (1LL << 3) // Sharpness + Exposure + Hero thumbnail score
#define XUM_VIS_FLAG_OCR_FAST  (1LL << 4) // Use VNRequestTextRecognitionLevelFast for OCR
#define XUM_VIS_FLAG_SKIP      (1LL << 5) // Drain/skip frame without running Vision ANE

// ---- Vision Metal Processing Pipe Modes (for xum_vpipe_create) ----
#define XUM_VPIPE_AUTO_REFRAME 0 // Dynamic smooth-pan aspect-preserving crop (p0=cx, p1=cy, p2=zoom)
#define XUM_VPIPE_AUTO_REDACT  1 // Dynamic per-frame multi-box mosaic/blur/solid (p0=style, p1=strength, p2=pad)
#define XUM_VPIPE_BOKEH        2 // ANE VNGeneratePersonSegmentation -> zero-copy Metal portrait bokeh (p0=blur, p1=qual, p2=dim)
#define XUM_VPIPE_BG_REMOVE    3 // ANE person matte -> studio gradient (p0<0) or solid RGB (p0,p1,p2), p3=qual
#define XUM_VPIPE_BG_FX        4 // ANE person matte -> background VFX keeping person clean (p0=style 0:noir,1:cyber,2:warm, p1=str, p2=qual)

// ---- Native ANE Vision Bridge (libxum_apple_media.dylib / xum_metal_vision.m) ----
int64_t xum_vision_available(void);

void   *xum_vis_ai_open(int64_t codec, int64_t w, int64_t h,
                        const uint8_t *ed, int64_t ed_len, int64_t has_bf);
int64_t xum_vis_ai_feed(void *h, const uint8_t *pkt, int64_t sz,
                        int64_t pts, int64_t dts, int64_t dur, int64_t ts);
int64_t xum_vis_ai_flush(void *h);
// Returns 1 if frame decoded, 0 on EOF, <0 on error.
// out_boxes: 6 floats per box [x, y, w, h, conf, kind(1=face,0=saliency)], up to max_boxes.
// out_text: newline-separated "text\tconf\tx\ty\tw\th" UTF-8 lines.
// out_meta[8]: [num_boxes, num_faces, subject_cx, subject_cy, sharpness(0..100), luma(0..1), hero_score(0..100), text_bytes].
int64_t xum_vis_ai_pop_step(void *h, int64_t flags,
                            float *out_boxes, int64_t max_boxes,
                            char *out_text, int64_t text_cap,
                            float *out_meta);
int64_t xum_vis_ai_copy_last_rgb24(void *h, uint8_t *dst_rgb, int64_t dst_w, int64_t dst_h);
int64_t xum_vis_ai_set_langs(void *h, const char *langs_csv);
void    xum_vis_ai_destroy(void *h);

void   *xum_vpipe_create(int64_t src_codec, int64_t dst_codec,
                         int64_t src_w, int64_t src_h, int64_t dst_w, int64_t dst_h,
                         const uint8_t *ed, int64_t ed_len, int64_t has_bf, int64_t mode,
                         int64_t timescale, int64_t bitrate_bps, int64_t gop,
                         float quality, const char *out_vdat_path);
int64_t xum_vpipe_feed(void *h, const uint8_t *pkt, int64_t sz,
                       int64_t pts, int64_t dts, int64_t dur, int64_t ts);
int64_t xum_vpipe_flush_dec(void *h);
// Returns 0 on frame encoded, 1 on clean EOF, <0 on error.
// boxes: num_boxes * 4 floats [x, y, w, h] in top-left normalized [0..1].
int64_t xum_vpipe_step(void *h, float p0, float p1, float p2, float p3,
                       const float *boxes, int64_t num_boxes,
                       int64_t out_pts, int64_t out_dur);
int64_t xum_vpipe_finish(void *h);
int64_t xum_vpipe_extra_len(void *h);
int64_t xum_vpipe_extra_copy(void *h, uint8_t *dst, int64_t cap);
int64_t xum_vpipe_sample_count(void *h);
int64_t xum_vpipe_sample_field(void *h, int64_t idx, int64_t field);
int64_t xum_vpipe_stat(void *h, int64_t key); // 0=frames, 1=zero_copy, 2=ane_frames, 3=last_err
void    xum_vpipe_destroy(void *h);

// ---- Native ANE SoundAnalysis Bridge (libxum_audio_bridge.dylib / xum_sound_ai.m) ----
int64_t xum_sound_ai_available(void);
// Classifies interleaved f32 PCM via SoundAnalysis SNClassifySoundRequest (300+ classes).
// Writes newline-separated "label\tstart_sec\tend_sec\tpeak_conf" lines into out_buf.
// Returns byte length written (>=0) or <0 on error.
int64_t xum_sound_ai_classify_f32(const float *pcm, int64_t num_frames,
                                  int64_t sample_rate, int64_t channels,
                                  float min_conf, float window_sec,
                                  char *out_buf, int64_t out_cap);

#endif
