// Modular 100% Zero-Copy Apple Neural Engine (ANE) Vision + Metal GPU Video Engine (`xum_metal_vision.m`):
//   1. `XumVisionAnalyzer`: VideoToolbox HW Decode -> Zero-Copy ANE Vision (Faces, Attention Saliency,
//      Multilingual OCR zh-Hans/en-US/ja-JP/ko-KR, Hero Sharpness+Exposure scoring) + Bilinear RGB24 export.
//   2. `XumVisionPipe`: VideoToolbox HW Decode (NV12 BT.709 / 10-bit P010 BT.2020 PQ/HLG)
//      -> Optional Zero-Copy ANE Person Segmentation Matte (CVMetalTextureCache R8Unorm)
//      -> Cached Single-Pass Fused Metal Compute Kernel (Auto-Reframe, Auto-Redact, Portrait Bokeh,
//         Background Removal, Background VFX)
//      -> 6-in-flight Async Metal -> Serial VideoToolbox HW Encode.

#import <Vision/Vision.h>
#include "xum_apple_internal.h"
#include "xum_vision_abi.h"

// ===================== Shared Zero-Copy VideoToolbox Decoder Slot =====================

typedef struct {
    CMVideoFormatDescriptionRef fmt;
    VTDecompressionSessionRef session;
    ReorderFrame *q;
    int q_len;
    int q_cap;
    int reorder_depth;
    int flushed;
    int inflight_held;
    int initialized;
    pthread_mutex_t lock;
    pthread_cond_t cond;
    dispatch_semaphore_t sem;
} XumVisDecSlot;

static void vis_dec_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                       VTDecodeInfoFlags infoFlags, CVImageBufferRef imageBuffer,
                       CMTime pts, CMTime duration) {
    (void)sourceFrameRefCon; (void)infoFlags;
    XumVisDecSlot *s = (XumVisDecSlot *)refCon;
    if (!s) return;
    if (status != noErr || !imageBuffer) {
        pthread_mutex_lock(&s->lock);
        if (s->inflight_held > 0) s->inflight_held--;
        pthread_mutex_unlock(&s->lock);
        dispatch_semaphore_signal(s->sem);
        return;
    }
    CVPixelBufferRef pb = (CVPixelBufferRef)imageBuffer;
    CVPixelBufferRetain(pb);
    int64_t pts_v = CMTIME_IS_VALID(pts) ? pts.value : 0;
    int64_t dur_v = CMTIME_IS_VALID(duration) ? duration.value : 0;

    pthread_mutex_lock(&s->lock);
    if (s->q_len >= s->q_cap) {
        int ncap = (s->q_cap == 0) ? 32 : (s->q_cap * 2);
        ReorderFrame *nq = (ReorderFrame *)realloc(s->q, (size_t)ncap * sizeof(ReorderFrame));
        if (nq) {
            s->q = nq;
            s->q_cap = ncap;
        }
    }
    if (s->q_len < s->q_cap) {
        s->q[s->q_len++] = (ReorderFrame){ .pb = pb, .pts = pts_v, .duration = dur_v };
        pthread_cond_signal(&s->cond);
        pthread_mutex_unlock(&s->lock);
    } else {
        CVPixelBufferRelease(pb);
        if (s->inflight_held > 0) s->inflight_held--;
        pthread_mutex_unlock(&s->lock);
        dispatch_semaphore_signal(s->sem);
    }
}

static int vis_dec_init(XumVisDecSlot *s, int32_t codec, int32_t w, int32_t h,
                        const uint8_t *ed, int32_t ed_len, int32_t has_bf, int p010) {
    pthread_mutex_init(&s->lock, NULL);
    pthread_cond_init(&s->cond, NULL);
    s->sem = dispatch_semaphore_create(12);
    s->reorder_depth = has_bf ? 5 : 0;
    s->initialized = 1;

    s->fmt = make_format_desc(codec, w, h, ed, ed_len);
    if (!s->fmt) return -1;

    NSDictionary *spec = @{
        (__bridge NSString *)kVTVideoDecoderSpecification_EnableHardwareAcceleratedVideoDecoder : @YES
    };
    OSType pf = p010
        ? kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange
        : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
    NSDictionary *dst = @{
        (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(pf),
        (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
        (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
    };
    VTDecompressionOutputCallbackRecord cb = { vis_dec_cb, s };
    OSStatus st = VTDecompressionSessionCreate(
        kCFAllocatorDefault, s->fmt, (__bridge CFDictionaryRef)spec,
        (__bridge CFDictionaryRef)dst, &cb, &s->session);
    if (st != noErr || !s->session) {
        CFRelease(s->fmt);
        s->fmt = NULL;
        return -2;
    }
    VTSessionSetProperty(s->session, kVTDecompressionPropertyKey_RealTime, kCFBooleanFalse);
    return 0;
}

static int64_t vis_dec_feed(XumVisDecSlot *s, const uint8_t *pkt, int64_t sz,
                            int64_t pts, int64_t dts, int64_t dur, int64_t ts) {
    if (!s || !s->session || !pkt || sz <= 0) return -1;
    dispatch_semaphore_wait(s->sem, DISPATCH_TIME_FOREVER);
    pthread_mutex_lock(&s->lock);
    s->inflight_held++;
    pthread_mutex_unlock(&s->lock);

    @autoreleasepool {
        CMBlockBufferRef bb = NULL;
        OSStatus st = CMBlockBufferCreateWithMemoryBlock(
            kCFAllocatorDefault, NULL, (size_t)sz, kCFAllocatorDefault,
            NULL, 0, (size_t)sz, 0, &bb);
        if (st != kCMBlockBufferNoErr || !bb) {
            pthread_mutex_lock(&s->lock);
            if (s->inflight_held > 0) s->inflight_held--;
            pthread_mutex_unlock(&s->lock);
            dispatch_semaphore_signal(s->sem);
            return -2;
        }
        st = CMBlockBufferReplaceDataBytes(pkt, bb, 0, (size_t)sz);
        if (st != kCMBlockBufferNoErr) {
            CFRelease(bb);
            pthread_mutex_lock(&s->lock);
            if (s->inflight_held > 0) s->inflight_held--;
            pthread_mutex_unlock(&s->lock);
            dispatch_semaphore_signal(s->sem);
            return -2;
        }
        int32_t tscale = (ts > 0) ? (int32_t)ts : 90000;
        CMSampleTimingInfo ti = {
            .duration = (dur > 0) ? CMTimeMake(dur, tscale) : kCMTimeInvalid,
            .presentationTimeStamp = CMTimeMake(pts, tscale),
            .decodeTimeStamp = CMTimeMake(dts, tscale)
        };
        size_t ssz = (size_t)sz;
        CMSampleBufferRef sb = NULL;
        st = CMSampleBufferCreateReady(kCFAllocatorDefault, bb, s->fmt, 1, 1, &ti, 1, &ssz, &sb);
        CFRelease(bb);
        if (st != noErr || !sb) {
            pthread_mutex_lock(&s->lock);
            if (s->inflight_held > 0) s->inflight_held--;
            pthread_mutex_unlock(&s->lock);
            dispatch_semaphore_signal(s->sem);
            return -3;
        }
        VTDecodeFrameFlags fl = kVTDecodeFrame_EnableAsynchronousDecompression |
                                kVTDecodeFrame_EnableTemporalProcessing;
        VTDecodeInfoFlags ofl = 0;
        st = VTDecompressionSessionDecodeFrame(s->session, sb, fl, NULL, &ofl);
        CFRelease(sb);
        if (st != noErr) {
            pthread_mutex_lock(&s->lock);
            if (s->inflight_held > 0) s->inflight_held--;
            pthread_mutex_unlock(&s->lock);
            dispatch_semaphore_signal(s->sem);
        }
        return (int64_t)st;
    }
}

static int64_t vis_dec_flush(XumVisDecSlot *s) {
    if (!s || !s->initialized) return -1;
    if (s->session) VTDecompressionSessionWaitForAsynchronousFrames(s->session);
    pthread_mutex_lock(&s->lock);
    s->reorder_depth = 0;
    s->flushed = 1;
    pthread_cond_broadcast(&s->cond);
    pthread_mutex_unlock(&s->lock);
    return 0;
}

static CVPixelBufferRef vis_dec_pop(XumVisDecSlot *s) {
    pthread_mutex_lock(&s->lock);
    while (s->q_len <= s->reorder_depth && !s->flushed) {
        pthread_cond_wait(&s->cond, &s->lock);
    }
    if (s->q_len == 0) {
        pthread_mutex_unlock(&s->lock);
        return NULL;
    }
    int best = 0;
    for (int i = 1; i < s->q_len; i++) {
        if (s->q[i].pts < s->q[best].pts) best = i;
    }
    CVPixelBufferRef pb = s->q[best].pb;
    for (int i = best; i + 1 < s->q_len; i++) {
        s->q[i] = s->q[i + 1];
    }
    s->q_len--;
    if (s->inflight_held > 0) s->inflight_held--;
    pthread_mutex_unlock(&s->lock);
    dispatch_semaphore_signal(s->sem);
    return pb;
}

static void vis_dec_destroy(XumVisDecSlot *s) {
    if (!s || !s->initialized) return;
    if (s->session) {
        VTDecompressionSessionWaitForAsynchronousFrames(s->session);
        VTDecompressionSessionInvalidate(s->session);
        CFRelease(s->session);
        s->session = NULL;
    }
    if (s->fmt) {
        CFRelease(s->fmt);
        s->fmt = NULL;
    }
    pthread_mutex_lock(&s->lock);
    for (int i = 0; i < s->q_len; i++) {
        if (s->q[i].pb) CVPixelBufferRelease(s->q[i].pb);
    }
    free(s->q);
    s->q = NULL;
    s->q_len = 0;
    s->q_cap = 0;
    while (s->inflight_held > 0) {
        s->inflight_held--;
        if (s->sem) dispatch_semaphore_signal(s->sem);
    }
    pthread_mutex_unlock(&s->lock);
    pthread_cond_destroy(&s->cond);
    pthread_mutex_destroy(&s->lock);
    s->sem = nil;
    s->initialized = 0;
}

// ===================== 1. Availability Check =====================

int64_t xum_vision_available(void) {
    @autoreleasepool {
        id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
        if (!dev) return 0;
        if ([VNImageRequestHandler class] == Nil) return 0;
        return 1;
    }
}

// ===================== 2. XumVisionAnalyzer (Zero-Copy ANE Analysis) =====================

typedef struct {
    XumVisDecSlot dec;
    int32_t w;
    int32_t h;
    int src_p010;
    CVPixelBufferRef last_pb;
    VNDetectFaceRectanglesRequest *face_req;
    VNGenerateAttentionBasedSaliencyImageRequest *sal_req;
    VNRecognizeTextRequest *ocr_acc_req;
    VNRecognizeTextRequest *ocr_fast_req;
    char ocr_langs_csv[128];
} XumVisionAnalyzer;

static NSArray<NSString *> *vis_parse_ocr_langs(const char *csv) {
    if (!csv || !csv[0]) {
        return @[@"zh-Hans", @"en-US"];
    }
    NSMutableArray<NSString *> *out = [NSMutableArray arrayWithCapacity:4];
    NSString *raw = [NSString stringWithUTF8String:csv];
    for (NSString *part in [raw componentsSeparatedByString:@","]) {
        NSString *t = [part stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
        if (t.length == 0) continue;
        NSString *lo = [t lowercaseString];
        if ([lo isEqualToString:@"zh"] || [lo isEqualToString:@"cn"] || [lo isEqualToString:@"zh-cn"] || [lo isEqualToString:@"zh-hans"]) {
            [out addObject:@"zh-Hans"];
        } else if ([lo isEqualToString:@"zh-tw"] || [lo isEqualToString:@"zh-hant"]) {
            [out addObject:@"zh-Hant"];
        } else if ([lo isEqualToString:@"en"] || [lo isEqualToString:@"en-us"]) {
            [out addObject:@"en-US"];
        } else if ([lo isEqualToString:@"ja"] || [lo isEqualToString:@"jp"] || [lo isEqualToString:@"ja-jp"]) {
            [out addObject:@"ja-JP"];
        } else if ([lo isEqualToString:@"ko"] || [lo isEqualToString:@"kr"] || [lo isEqualToString:@"ko-kr"]) {
            [out addObject:@"ko-KR"];
        } else {
            [out addObject:t];
        }
    }
    if (out.count == 0) return @[@"zh-Hans", @"en-US"];
    return out;
}

static inline float vis_clampf(float v, float lo, float hi) {
    return (v < lo) ? lo : ((v > hi) ? hi : v);
}

static inline void vis_norm_box_tl(CGRect bb, float *ox, float *oy, float *ow, float *oh) {
    float x = (float)bb.origin.x;
    float w = (float)bb.size.width;
    float h = (float)bb.size.height;
    float y = 1.0f - (float)bb.origin.y - h;
    if (x < 0.0f) { w += x; x = 0.0f; }
    if (y < 0.0f) { h += y; y = 0.0f; }
    if (x > 1.0f) x = 1.0f;
    if (y > 1.0f) y = 1.0f;
    if (w < 0.0f) w = 0.0f;
    if (h < 0.0f) h = 0.0f;
    if (x + w > 1.0f) w = 1.0f - x;
    if (y + h > 1.0f) h = 1.0f - y;
    *ox = x;
    *oy = y;
    *ow = w;
    *oh = h;
}

static inline int vis_is_p010_pb(CVPixelBufferRef pb, int hint) {
    OSType pf = CVPixelBufferGetPixelFormatType(pb);
    if (pf == kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange ||
        pf == kCVPixelFormatType_420YpCbCr10BiPlanarFullRange) {
        return 1;
    }
    if (pf == kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange ||
        pf == kCVPixelFormatType_420YpCbCr8BiPlanarFullRange) {
        return 0;
    }
    return hint ? 1 : 0;
}

// Compute synthetic saliency bounding box from saliency heatmap CVPixelBuffer when salientObjects is empty.
static int vis_saliency_from_heatmap(CVPixelBufferRef spb, float *bx, float *by, float *bw,
                                     float *bh, float *conf, float *cx_out, float *cy_out) {
    if (!spb) return 0;
    if (CVPixelBufferLockBaseAddress(spb, kCVPixelBufferLock_ReadOnly) != kCVReturnSuccess) return 0;
    size_t sw = CVPixelBufferGetWidth(spb);
    size_t sh = CVPixelBufferGetHeight(spb);
    size_t stride = CVPixelBufferGetBytesPerRow(spb);
    const uint8_t *base = (const uint8_t *)CVPixelBufferGetBaseAddress(spb);
    OSType pf = CVPixelBufferGetPixelFormatType(spb);

    int ok = 0;
    if (base && sw > 0 && sh > 0) {
        int is_f32 = (pf == kCVPixelFormatType_OneComponent32Float);
        int is_u8  = (pf == kCVPixelFormatType_OneComponent8);
        if (is_f32 || is_u8) {
            float max_v = 0.0f;
            for (size_t y = 0; y < sh; y++) {
                if (is_f32) {
                    const float *row = (const float *)(base + y * stride);
                    for (size_t x = 0; x < sw; x++) {
                        if (row[x] > max_v) max_v = row[x];
                    }
                } else {
                    const uint8_t *row = base + y * stride;
                    for (size_t x = 0; x < sw; x++) {
                        float v = (float)row[x] * (1.0f / 255.0f);
                        if (v > max_v) max_v = v;
                    }
                }
            }
            if (max_v > 1e-4f) {
                float thr = max_v * 0.35f;
                double wsum = 0.0, wx = 0.0, wy = 0.0, wx2 = 0.0, wy2 = 0.0;
                double inv_w = 1.0 / (double)sw;
                double inv_h = 1.0 / (double)sh;
                for (size_t y = 0; y < sh; y++) {
                    double ny = ((double)y + 0.5) * inv_h;
                    if (is_f32) {
                        const float *row = (const float *)(base + y * stride);
                        for (size_t x = 0; x < sw; x++) {
                            float v = row[x];
                            if (v >= thr) {
                                double nx = ((double)x + 0.5) * inv_w;
                                double wt = (double)v;
                                wsum += wt;
                                wx += nx * wt;
                                wy += ny * wt;
                                wx2 += nx * nx * wt;
                                wy2 += ny * ny * wt;
                            }
                        }
                    } else {
                        const uint8_t *row = base + y * stride;
                        for (size_t x = 0; x < sw; x++) {
                            float v = (float)row[x] * (1.0f / 255.0f);
                            if (v >= thr) {
                                double nx = ((double)x + 0.5) * inv_w;
                                double wt = (double)v;
                                wsum += wt;
                                wx += nx * wt;
                                wy += ny * wt;
                                wx2 += nx * nx * wt;
                                wy2 += ny * ny * wt;
                            }
                        }
                    }
                }
                if (wsum > 1e-6) {
                    float cx = vis_clampf((float)(wx / wsum), 0.0f, 1.0f);
                    float cy = vis_clampf((float)(wy / wsum), 0.0f, 1.0f);
                    double vx = wx2 / wsum - (double)cx * (double)cx;
                    double vy = wy2 / wsum - (double)cy * (double)cy;
                    float sx = (vx > 0.0) ? (float)sqrt(vx) : 0.10f;
                    float sy = (vy > 0.0) ? (float)sqrt(vy) : 0.10f;
                    float w = vis_clampf(sx * 2.8f, 0.16f, 0.85f);
                    float h = vis_clampf(sy * 2.8f, 0.16f, 0.85f);
                    float x = vis_clampf(cx - 0.5f * w, 0.0f, 1.0f - w);
                    float y = vis_clampf(cy - 0.5f * h, 0.0f, 1.0f - h);
                    *bx = x;
                    *by = y;
                    *bw = w;
                    *bh = h;
                    *conf = vis_clampf(max_v, 0.0f, 1.0f);
                    *cx_out = cx;
                    *cy_out = cy;
                    ok = 1;
                }
            }
        }
    }
    CVPixelBufferUnlockBaseAddress(spb, kCVPixelBufferLock_ReadOnly);
    return ok;
}

static void vis_compute_hero_metrics(CVPixelBufferRef pb, int p010_hint,
                                     float *out_luma, float *out_sharpness) {
    *out_luma = 0.0f;
    *out_sharpness = 0.0f;
    if (!pb) return;
    if (CVPixelBufferLockBaseAddress(pb, kCVPixelBufferLock_ReadOnly) != kCVReturnSuccess) return;

    size_t pw = CVPixelBufferGetWidthOfPlane(pb, 0);
    size_t ph = CVPixelBufferGetHeightOfPlane(pb, 0);
    size_t stride = CVPixelBufferGetBytesPerRowOfPlane(pb, 0);
    const uint8_t *base = (const uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 0);
    int is_p010 = vis_is_p010_pb(pb, p010_hint);

    if (base && pw >= 3 && ph >= 3) {
        size_t step = (pw >= 24 && ph >= 24) ? 8 : 1;
        size_t y_start = (step > 1) ? step : 1;
        size_t x_start = (step > 1) ? step : 1;
        size_t y_end = (step > 1) ? (ph - 1) : (ph - 1);
        size_t x_end = (step > 1) ? (pw - 1) : (pw - 1);

        double luma_sum = 0.0;
        double lap_sum = 0.0;
        double lap_sq_sum = 0.0;
        int64_t count = 0;

        if (is_p010) {
            for (size_t y = y_start; y < y_end; y += step) {
                const uint16_t *r_prev = (const uint16_t *)(base + (y - 1) * stride);
                const uint16_t *r_curr = (const uint16_t *)(base + y * stride);
                const uint16_t *r_next = (const uint16_t *)(base + (y + 1) * stride);
                for (size_t x = x_start; x < x_end; x += step) {
                    int c  = (int)(r_curr[x] >> 8);
                    int l  = (int)(r_curr[x - 1] >> 8);
                    int r  = (int)(r_curr[x + 1] >> 8);
                    int u  = (int)(r_prev[x] >> 8);
                    int d  = (int)(r_next[x] >> 8);
                    double lv = ((double)c - 16.0) / 219.0;
                    if (lv < 0.0) lv = 0.0;
                    if (lv > 1.0) lv = 1.0;
                    luma_sum += lv;
                    double lap = (double)(l + r + u + d - 4 * c);
                    lap_sum += lap;
                    lap_sq_sum += lap * lap;
                    count++;
                }
            }
        } else {
            for (size_t y = y_start; y < y_end; y += step) {
                const uint8_t *r_prev = base + (y - 1) * stride;
                const uint8_t *r_curr = base + y * stride;
                const uint8_t *r_next = base + (y + 1) * stride;
                for (size_t x = x_start; x < x_end; x += step) {
                    int c  = (int)r_curr[x];
                    int l  = (int)r_curr[x - 1];
                    int r  = (int)r_curr[x + 1];
                    int u  = (int)r_prev[x];
                    int d  = (int)r_next[x];
                    double lv = ((double)c - 16.0) / 219.0;
                    if (lv < 0.0) lv = 0.0;
                    if (lv > 1.0) lv = 1.0;
                    luma_sum += lv;
                    double lap = (double)(l + r + u + d - 4 * c);
                    lap_sum += lap;
                    lap_sq_sum += lap * lap;
                    count++;
                }
            }
        }

        if (count > 0) {
            double inv_n = 1.0 / (double)count;
            double mean_luma = luma_sum * inv_n;
            double mean_lap = lap_sum * inv_n;
            double var_lap = lap_sq_sum * inv_n - mean_lap * mean_lap;
            if (var_lap < 0.0) var_lap = 0.0;
            // Smooth monotonic mapping of 4-neighbor Laplacian stddev -> [0..100]
            double sharp = 100.0 * (1.0 - exp(-sqrt(var_lap) / 14.0));
            *out_luma = vis_clampf((float)mean_luma, 0.0f, 1.0f);
            *out_sharpness = vis_clampf((float)sharp, 0.0f, 100.0f);
        }
    }
    CVPixelBufferUnlockBaseAddress(pb, kCVPixelBufferLock_ReadOnly);
}

void *xum_vis_ai_open(int64_t codec, int64_t w, int64_t h,
                      const uint8_t *ed, int64_t ed_len, int64_t has_bf) {
    if (w <= 0 || h <= 0) return NULL;
    @autoreleasepool {
        XumVisionAnalyzer *a = (XumVisionAnalyzer *)calloc(1, sizeof(XumVisionAnalyzer));
        if (!a) return NULL;
        a->w = (int32_t)w;
        a->h = (int32_t)h;
        a->src_p010 = (int)((codec >> 8) & 1);
        int32_t raw_codec = (int32_t)(codec & 0xFF);
        if (vis_dec_init(&a->dec, raw_codec, a->w, a->h, ed, (int32_t)ed_len,
                         (int32_t)has_bf, a->src_p010) != 0) {
            vis_dec_destroy(&a->dec);
            free(a);
            return NULL;
        }
        return (void *)a;
    }
}

int64_t xum_vis_ai_feed(void *h, const uint8_t *pkt, int64_t sz,
                        int64_t pts, int64_t dts, int64_t dur, int64_t ts) {
    XumVisionAnalyzer *a = (XumVisionAnalyzer *)h;
    if (!a) return -1;
    return vis_dec_feed(&a->dec, pkt, sz, pts, dts, dur, ts);
}

int64_t xum_vis_ai_set_langs(void *h, const char *langs_csv) {
    XumVisionAnalyzer *a = (XumVisionAnalyzer *)h;
    if (!a) return -1;
    if (langs_csv && langs_csv[0]) {
        strncpy(a->ocr_langs_csv, langs_csv, sizeof(a->ocr_langs_csv) - 1);
        a->ocr_langs_csv[sizeof(a->ocr_langs_csv) - 1] = '\0';
    } else {
        a->ocr_langs_csv[0] = '\0';
    }
    // Reset cached OCR requests so the updated language list takes effect immediately.
    a->ocr_acc_req = nil;
    a->ocr_fast_req = nil;
    return 0;
}

int64_t xum_vis_ai_flush(void *h) {
    XumVisionAnalyzer *a = (XumVisionAnalyzer *)h;
    if (!a) return -1;
    return vis_dec_flush(&a->dec);
}

int64_t xum_vis_ai_pop_step(void *h, int64_t flags,
                            float *out_boxes, int64_t max_boxes,
                            char *out_text, int64_t text_cap,
                            float *out_meta) {
    XumVisionAnalyzer *a = (XumVisionAnalyzer *)h;
    if (out_meta) {
        for (int i = 0; i < 8; i++) out_meta[i] = 0.0f;
    }
    if (out_text && text_cap > 0) {
        out_text[0] = '\0';
    }
    if (!a) return -1;

    CVPixelBufferRef pb = vis_dec_pop(&a->dec);
    if (!pb) return 0; // clean EOF

    if (a->last_pb) CVPixelBufferRelease(a->last_pb);
    a->last_pb = pb;

    if (flags & XUM_VIS_FLAG_SKIP) {
        return 1;
    }

    @autoreleasepool {
        int64_t box_count = 0;
        int64_t face_count = 0;
        float face_cx_sum = 0.0f;
        float face_cy_sum = 0.0f;
        int has_sal_center = 0;
        float sal_cx = 0.5f;
        float sal_cy = 0.5f;
        float sharpness = 0.0f;
        float luma = 0.0f;
        float hero_score = 0.0f;
        int64_t text_written = 0;

        int do_faces = (flags & XUM_VIS_FLAG_FACES) != 0;
        int do_sal   = (flags & XUM_VIS_FLAG_SALIENCY) != 0;
        int do_ocr   = (flags & XUM_VIS_FLAG_OCR) != 0;
        int ocr_fast = (flags & XUM_VIS_FLAG_OCR_FAST) != 0;
        int do_hero  = (flags & XUM_VIS_FLAG_HERO) != 0;

        int ran_sal = 0;
        VNRecognizeTextRequest *active_ocr = nil;
        if (do_faces && do_sal && !do_ocr) {
            if (!a->face_req) a->face_req = [[VNDetectFaceRectanglesRequest alloc] init];
            if (!a->sal_req) a->sal_req = [[VNGenerateAttentionBasedSaliencyImageRequest alloc] init];
            VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithCVPixelBuffer:pb options:@{}];
            NSError *verr = nil;
            [handler performRequests:@[a->face_req] error:&verr];
            if (!a->face_req.results || a->face_req.results.count == 0) {
                NSError *serr = nil;
                [handler performRequests:@[a->sal_req] error:&serr];
                ran_sal = 1;
            }
        } else {
            NSMutableArray<VNRequest *> *reqs = [NSMutableArray arrayWithCapacity:3];
            if (do_faces) {
                if (!a->face_req) a->face_req = [[VNDetectFaceRectanglesRequest alloc] init];
                [reqs addObject:a->face_req];
            }
            if (do_sal) {
                if (!a->sal_req) a->sal_req = [[VNGenerateAttentionBasedSaliencyImageRequest alloc] init];
                [reqs addObject:a->sal_req];
                ran_sal = 1;
            }
            if (do_ocr) {
                if (ocr_fast) {
                    if (!a->ocr_fast_req) {
                        a->ocr_fast_req = [[VNRecognizeTextRequest alloc] init];
                        a->ocr_fast_req.recognitionLanguages = vis_parse_ocr_langs(a->ocr_langs_csv);
                        a->ocr_fast_req.usesLanguageCorrection = YES;
                        a->ocr_fast_req.recognitionLevel = VNRequestTextRecognitionLevelFast;
                    }
                    active_ocr = a->ocr_fast_req;
                } else {
                    if (!a->ocr_acc_req) {
                        a->ocr_acc_req = [[VNRecognizeTextRequest alloc] init];
                        a->ocr_acc_req.recognitionLanguages = vis_parse_ocr_langs(a->ocr_langs_csv);
                        a->ocr_acc_req.usesLanguageCorrection = YES;
                        a->ocr_acc_req.recognitionLevel = VNRequestTextRecognitionLevelAccurate;
                    }
                    active_ocr = a->ocr_acc_req;
                }
                [reqs addObject:active_ocr];
            }

            if (reqs.count > 0) {
                VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithCVPixelBuffer:pb options:@{}];
                NSError *verr = nil;
                BOOL ok = [handler performRequests:reqs error:&verr];
                if (!ok && reqs.count > 1) {
                    // Resilient per-request fallback if one request failed in the shared batch.
                    for (VNRequest *r in reqs) {
                        NSError *sub_err = nil;
                        [handler performRequests:@[r] error:&sub_err];
                    }
                }
            }
        }

        if (do_faces && a->face_req && a->face_req.results) {
            for (VNFaceObservation *obs in a->face_req.results) {
                float bx = 0.0f, by = 0.0f, bw = 0.0f, bh = 0.0f;
                vis_norm_box_tl(obs.boundingBox, &bx, &by, &bw, &bh);
                float conf = vis_clampf(obs.confidence, 0.0f, 1.0f);
                face_cx_sum += bx + 0.5f * bw;
                face_cy_sum += by + 0.5f * bh;
                face_count++;
                if (out_boxes && box_count < max_boxes) {
                    float *dst = out_boxes + box_count * 6;
                    dst[0] = bx;
                    dst[1] = by;
                    dst[2] = bw;
                    dst[3] = bh;
                    dst[4] = conf;
                    dst[5] = 1.0f;
                    box_count++;
                }
            }
        }

        if (ran_sal && a->sal_req && a->sal_req.results.count > 0) {
            VNSaliencyImageObservation *sal = (VNSaliencyImageObservation *)a->sal_req.results.firstObject;
            NSArray<VNRectangleObservation *> *objs = sal ? sal.salientObjects : nil;
            if (objs && objs.count > 0) {
                for (VNRectangleObservation *o in objs) {
                    float bx = 0.0f, by = 0.0f, bw = 0.0f, bh = 0.0f;
                    vis_norm_box_tl(o.boundingBox, &bx, &by, &bw, &bh);
                    float conf = vis_clampf(o.confidence, 0.0f, 1.0f);
                    if (!has_sal_center) {
                        sal_cx = bx + 0.5f * bw;
                        sal_cy = by + 0.5f * bh;
                        has_sal_center = 1;
                    }
                    if (out_boxes && box_count < max_boxes) {
                        float *dst = out_boxes + box_count * 6;
                        dst[0] = bx;
                        dst[1] = by;
                        dst[2] = bw;
                        dst[3] = bh;
                        dst[4] = conf;
                        dst[5] = 0.0f;
                        box_count++;
                    }
                }
            } else if (sal && sal.pixelBuffer) {
                float bx = 0.0f, by = 0.0f, bw = 0.0f, bh = 0.0f;
                float conf = 0.0f, hcx = 0.5f, hcy = 0.5f;
                if (vis_saliency_from_heatmap(sal.pixelBuffer, &bx, &by, &bw, &bh, &conf, &hcx, &hcy)) {
                    sal_cx = hcx;
                    sal_cy = hcy;
                    has_sal_center = 1;
                    if (out_boxes && box_count < max_boxes) {
                        float *dst = out_boxes + box_count * 6;
                        dst[0] = bx;
                        dst[1] = by;
                        dst[2] = bw;
                        dst[3] = bh;
                        dst[4] = conf;
                        dst[5] = 0.0f;
                        box_count++;
                    }
                }
            }
        }

        if (do_ocr && active_ocr && active_ocr.results && out_text && text_cap > 1) {
            for (VNRecognizedTextObservation *obs in active_ocr.results) {
                VNRecognizedText *cand = [obs topCandidates:1].firstObject;
                if (!cand || cand.string.length == 0) continue;
                const char *utf8 = [cand.string UTF8String];
                if (!utf8 || !utf8[0]) continue;

                size_t slen = strlen(utf8);
                char stack_s[512];
                char *clean = (slen < sizeof(stack_s)) ? stack_s : (char *)malloc(slen + 1);
                if (!clean) continue;
                for (size_t i = 0; i < slen; i++) {
                    char c = utf8[i];
                    clean[i] = (c == '\t' || c == '\n' || c == '\r') ? ' ' : c;
                }
                clean[slen] = '\0';

                float bx = 0.0f, by = 0.0f, bw = 0.0f, bh = 0.0f;
                vis_norm_box_tl(obs.boundingBox, &bx, &by, &bw, &bh);
                float conf = vis_clampf(cand.confidence, 0.0f, 1.0f);

                int64_t rem = text_cap - 1 - text_written;
                if (rem > 0) {
                    int n = snprintf(out_text + text_written, (size_t)rem + 1,
                                     "%s\t%.4f\t%.4f\t%.4f\t%.4f\t%.4f\n",
                                     clean, conf, bx, by, bw, bh);
                    if (n > 0 && n <= rem) {
                        text_written += n;
                    } else {
                        // Do not leave a partial line
                        out_text[text_written] = '\0';
                        if (clean != stack_s) free(clean);
                        break;
                    }
                }
                if (clean != stack_s) free(clean);
            }
            out_text[text_written] = '\0';
        }

        if (do_hero) {
            vis_compute_hero_metrics(pb, a->src_p010, &luma, &sharpness);
            double hs = (double)sharpness * 0.65
                      + (1.0 - fabs((double)luma - 0.52) * 1.8) * 20.0
                      + (face_count > 0 ? 15.0 : 0.0);
            if (hs < 0.0) hs = 0.0;
            if (hs > 100.0) hs = 100.0;
            hero_score = (float)hs;
        }

        float subj_cx = 0.5f;
        float subj_cy = 0.5f;
        if (face_count > 0) {
            subj_cx = vis_clampf(face_cx_sum / (float)face_count, 0.0f, 1.0f);
            subj_cy = vis_clampf(face_cy_sum / (float)face_count, 0.0f, 1.0f);
        } else if (has_sal_center) {
            subj_cx = vis_clampf(sal_cx, 0.0f, 1.0f);
            subj_cy = vis_clampf(sal_cy, 0.0f, 1.0f);
        }

        if (out_meta) {
            out_meta[0] = (float)box_count;
            out_meta[1] = (float)face_count;
            out_meta[2] = subj_cx;
            out_meta[3] = subj_cy;
            out_meta[4] = sharpness;
            out_meta[5] = luma;
            out_meta[6] = hero_score;
            out_meta[7] = (float)text_written;
        }
        return 1;
    }
}

static inline uint8_t vis_f2u8(float v) {
    if (v <= 0.0f) return 0;
    if (v >= 1.0f) return 255;
    return (uint8_t)(v * 255.0f + 0.5f);
}

int64_t xum_vis_ai_copy_last_rgb24(void *h, uint8_t *dst_rgb, int64_t dst_w, int64_t dst_h) {
    XumVisionAnalyzer *a = (XumVisionAnalyzer *)h;
    if (!a || !a->last_pb || !dst_rgb || dst_w <= 0 || dst_h <= 0) return -1;

    CVPixelBufferRef pb = a->last_pb;
    if (CVPixelBufferLockBaseAddress(pb, kCVPixelBufferLock_ReadOnly) != kCVReturnSuccess) return -2;

    size_t sw = CVPixelBufferGetWidthOfPlane(pb, 0);
    size_t sh = CVPixelBufferGetHeightOfPlane(pb, 0);
    size_t y_stride = CVPixelBufferGetBytesPerRowOfPlane(pb, 0);
    size_t uv_w = CVPixelBufferGetWidthOfPlane(pb, 1);
    size_t uv_h = CVPixelBufferGetHeightOfPlane(pb, 1);
    size_t uv_stride = CVPixelBufferGetBytesPerRowOfPlane(pb, 1);
    const uint8_t *y_base = (const uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 0);
    const uint8_t *uv_base = (const uint8_t *)CVPixelBufferGetBaseAddressOfPlane(pb, 1);

    if (!y_base || !uv_base || sw == 0 || sh == 0 || uv_w == 0 || uv_h == 0) {
        CVPixelBufferUnlockBaseAddress(pb, kCVPixelBufferLock_ReadOnly);
        return -3;
    }

    int is_p010 = vis_is_p010_pb(pb, a->src_p010);
    size_t dw = (size_t)dst_w;
    size_t dh = (size_t)dst_h;

    // Precompute horizontal bilinear sample tables for Y and UV planes.
    size_t *yx0 = (size_t *)malloc(dw * sizeof(size_t));
    size_t *yx1 = (size_t *)malloc(dw * sizeof(size_t));
    float  *yfx = (float  *)malloc(dw * sizeof(float));
    size_t *ux0 = (size_t *)malloc(dw * sizeof(size_t));
    size_t *ux1 = (size_t *)malloc(dw * sizeof(size_t));
    float  *ufx = (float  *)malloc(dw * sizeof(float));
    if (!yx0 || !yx1 || !yfx || !ux0 || !ux1 || !ufx) {
        free(yx0); free(yx1); free(yfx);
        free(ux0); free(ux1); free(ufx);
        CVPixelBufferUnlockBaseAddress(pb, kCVPixelBufferLock_ReadOnly);
        return -4;
    }

    float scale_yx = (float)sw / (float)dw;
    float scale_yy = (float)sh / (float)dh;
    float scale_ux = (float)uv_w / (float)dw;
    float scale_uy = (float)uv_h / (float)dh;

    for (size_t dx = 0; dx < dw; dx++) {
        float sx = ((float)dx + 0.5f) * scale_yx - 0.5f;
        if (sx < 0.0f) sx = 0.0f;
        if (sx > (float)(sw - 1)) sx = (float)(sw - 1);
        size_t i0 = (size_t)sx;
        size_t i1 = (i0 + 1 < sw) ? (i0 + 1) : i0;
        yx0[dx] = i0;
        yx1[dx] = i1;
        yfx[dx] = sx - (float)i0;

        float su = ((float)dx + 0.5f) * scale_ux - 0.5f;
        if (su < 0.0f) su = 0.0f;
        if (su > (float)(uv_w - 1)) su = (float)(uv_w - 1);
        size_t u0 = (size_t)su;
        size_t u1 = (u0 + 1 < uv_w) ? (u0 + 1) : u0;
        ux0[dx] = u0;
        ux1[dx] = u1;
        ufx[dx] = su - (float)u0;
    }

    for (size_t dy = 0; dy < dh; dy++) {
        float sy = ((float)dy + 0.5f) * scale_yy - 0.5f;
        if (sy < 0.0f) sy = 0.0f;
        if (sy > (float)(sh - 1)) sy = (float)(sh - 1);
        size_t iy0 = (size_t)sy;
        size_t iy1 = (iy0 + 1 < sh) ? (iy0 + 1) : iy0;
        float fy = sy - (float)iy0;
        float ofy = 1.0f - fy;

        float sv = ((float)dy + 0.5f) * scale_uy - 0.5f;
        if (sv < 0.0f) sv = 0.0f;
        if (sv > (float)(uv_h - 1)) sv = (float)(uv_h - 1);
        size_t iv0 = (size_t)sv;
        size_t iv1 = (iv0 + 1 < uv_h) ? (iv0 + 1) : iv0;
        float fv = sv - (float)iv0;
        float ofv = 1.0f - fv;

        uint8_t *out_row = dst_rgb + dy * dw * 3;

        if (is_p010) {
            const uint16_t *yr0 = (const uint16_t *)(y_base + iy0 * y_stride);
            const uint16_t *yr1 = (const uint16_t *)(y_base + iy1 * y_stride);
            const uint16_t *vr0 = (const uint16_t *)(uv_base + iv0 * uv_stride);
            const uint16_t *vr1 = (const uint16_t *)(uv_base + iv1 * uv_stride);
            for (size_t dx = 0; dx < dw; dx++) {
                size_t x0 = yx0[dx], x1 = yx1[dx];
                float fx = yfx[dx], ofx = 1.0f - fx;
                float y00 = (float)(yr0[x0] >> 6);
                float y10 = (float)(yr0[x1] >> 6);
                float y01 = (float)(yr1[x0] >> 6);
                float y11 = (float)(yr1[x1] >> 6);
                float y_10 = (y00 * ofx + y10 * fx) * ofy + (y01 * ofx + y11 * fx) * fy;

                size_t u0 = ux0[dx] * 2, u1 = ux1[dx] * 2;
                float fu = ufx[dx], ofu = 1.0f - fu;
                float cb_10 = ((float)(vr0[u0] >> 6) * ofu + (float)(vr0[u1] >> 6) * fu) * ofv
                            + ((float)(vr1[u0] >> 6) * ofu + (float)(vr1[u1] >> 6) * fu) * fv;
                float cr_10 = ((float)(vr0[u0 + 1] >> 6) * ofu + (float)(vr0[u1 + 1] >> 6) * fu) * ofv
                            + ((float)(vr1[u0 + 1] >> 6) * ofu + (float)(vr1[u1 + 1] >> 6) * fu) * fv;

                float fy_n = (y_10 - 64.0f) * (1.0f / 876.0f);
                float cb   = (cb_10 - 512.0f) * (1.0f / 896.0f);
                float cr   = (cr_10 - 512.0f) * (1.0f / 896.0f);
                // BT.2020 NCL
                float r = fy_n + 1.474600f * cr;
                float g = fy_n - 0.164553f * cb - 0.571353f * cr;
                float b = fy_n + 1.881400f * cb;
                out_row[dx * 3 + 0] = vis_f2u8(r);
                out_row[dx * 3 + 1] = vis_f2u8(g);
                out_row[dx * 3 + 2] = vis_f2u8(b);
            }
        } else {
            const uint8_t *yr0 = y_base + iy0 * y_stride;
            const uint8_t *yr1 = y_base + iy1 * y_stride;
            const uint8_t *vr0 = uv_base + iv0 * uv_stride;
            const uint8_t *vr1 = uv_base + iv1 * uv_stride;
            for (size_t dx = 0; dx < dw; dx++) {
                size_t x0 = yx0[dx], x1 = yx1[dx];
                float fx = yfx[dx], ofx = 1.0f - fx;
                float y_8 = ((float)yr0[x0] * ofx + (float)yr0[x1] * fx) * ofy
                          + ((float)yr1[x0] * ofx + (float)yr1[x1] * fx) * fy;

                size_t u0 = ux0[dx] * 2, u1 = ux1[dx] * 2;
                float fu = ufx[dx], ofu = 1.0f - fu;
                float cb_8 = ((float)vr0[u0] * ofu + (float)vr0[u1] * fu) * ofv
                           + ((float)vr1[u0] * ofu + (float)vr1[u1] * fu) * fv;
                float cr_8 = ((float)vr0[u0 + 1] * ofu + (float)vr0[u1 + 1] * fu) * ofv
                           + ((float)vr1[u0 + 1] * ofu + (float)vr1[u1 + 1] * fu) * fv;

                float fy_n = (y_8 - 16.0f) * (1.0f / 219.0f);
                float cb   = (cb_8 - 128.0f) * (1.0f / 224.0f);
                float cr   = (cr_8 - 128.0f) * (1.0f / 224.0f);
                // BT.709
                float r = fy_n + 1.574800f * cr;
                float g = fy_n - 0.187324f * cb - 0.468124f * cr;
                float b = fy_n + 1.855600f * cb;
                out_row[dx * 3 + 0] = vis_f2u8(r);
                out_row[dx * 3 + 1] = vis_f2u8(g);
                out_row[dx * 3 + 2] = vis_f2u8(b);
            }
        }
    }

    free(yx0); free(yx1); free(yfx);
    free(ux0); free(ux1); free(ufx);
    CVPixelBufferUnlockBaseAddress(pb, kCVPixelBufferLock_ReadOnly);
    return dst_w * dst_h * 3;
}

void xum_vis_ai_destroy(void *h) {
    XumVisionAnalyzer *a = (XumVisionAnalyzer *)h;
    if (!a) return;
    @autoreleasepool {
        vis_dec_destroy(&a->dec);
        if (a->last_pb) {
            CVPixelBufferRelease(a->last_pb);
            a->last_pb = NULL;
        }
        a->face_req = nil;
        a->sal_req = nil;
        a->ocr_acc_req = nil;
        a->ocr_fast_req = nil;
        free(a);
    }
}

// ===================== 3. XumVisionPipe (Zero-Copy ANE + Metal + VT Encode) =====================

typedef struct {
    uint32_t src_w;
    uint32_t src_h;
    uint32_t dst_w;
    uint32_t dst_h;
    uint32_t mode;       // 0=reframe, 1=redact, 2=bokeh, 3=bg_remove, 4=bg_fx
    uint32_t hdr_flags;  // bit0=src2020, bit1=dst2020
    uint32_t num_boxes;  // 0..16
    uint32_t has_matte;  // 0 or 1
    float    p0;
    float    p1;
    float    p2;
    float    p3;
    float    boxes[16][4];
} XumVisPipeUni;

_Static_assert(sizeof(XumVisPipeUni) == 304, "XumVisPipeUni must match Metal VisPipeUni (304 bytes)");

static const char *XUM_VISION_PIPE_MSL =
"#include <metal_stdlib>\n"
"using namespace metal;\n"
"\n"
"struct VisPipeUni {\n"
"    uint src_w, src_h, dst_w, dst_h;\n"
"    uint mode, hdr_flags, num_boxes, has_matte;\n"
"    float p0, p1, p2, p3;\n"
"    float4 boxes[16];\n"
"};\n"
"\n"
"static inline float3 vp_sample_yuv(texture2d<float, access::sample> tY,\n"
"                                   texture2d<float, access::sample> tUV,\n"
"                                   sampler samp, float2 uv, bool is2020) {\n"
"    uv = clamp(uv, 0.0f, 1.0f);\n"
"    float fy = (tY.sample(samp, uv).r - (16.0f / 255.0f)) * (255.0f / 219.0f);\n"
"    float2 c = tUV.sample(samp, uv).rg;\n"
"    float cb = (c.x - (128.0f / 255.0f)) * (255.0f / 224.0f);\n"
"    float cr = (c.y - (128.0f / 255.0f)) * (255.0f / 224.0f);\n"
"    if (is2020) {\n"
"        return clamp(float3(fy + 1.474600f * cr,\n"
"                            fy - 0.164553f * cb - 0.571353f * cr,\n"
"                            fy + 1.881400f * cb), 0.0f, 1.0f);\n"
"    }\n"
"    return clamp(float3(fy + 1.574800f * cr,\n"
"                        fy - 0.187324f * cb - 0.468124f * cr,\n"
"                        fy + 1.855600f * cb), 0.0f, 1.0f);\n"
"}\n"
"\n"
"static inline float3 vp_rgb_to_yuv(float3 rgb, bool is2020) {\n"
"    rgb = clamp(rgb, 0.0f, 1.0f);\n"
"    float y, cb, cr;\n"
"    if (is2020) {\n"
"        y  =  0.262700f * rgb.r + 0.678000f * rgb.g + 0.059300f * rgb.b;\n"
"        cb = -0.139630f * rgb.r - 0.360370f * rgb.g + 0.500000f * rgb.b;\n"
"        cr =  0.500000f * rgb.r - 0.459786f * rgb.g - 0.040214f * rgb.b;\n"
"    } else {\n"
"        y  =  0.212600f * rgb.r + 0.715200f * rgb.g + 0.072200f * rgb.b;\n"
"        cb = -0.114572f * rgb.r - 0.385428f * rgb.g + 0.500000f * rgb.b;\n"
"        cr =  0.500000f * rgb.r - 0.454153f * rgb.g - 0.045847f * rgb.b;\n"
"    }\n"
"    return float3(y * (219.0f / 255.0f) + (16.0f / 255.0f),\n"
"                  cb * (224.0f / 255.0f) + (128.0f / 255.0f),\n"
"                  cr * (224.0f / 255.0f) + (128.0f / 255.0f));\n"
"}\n"
"\n"
"// 13-tap Golden-Angle spiral blur (Gaussian for redact, foreground-aware disc for portrait bokeh)\n"
"static inline float3 vp_golden_blur(texture2d<float, access::sample> srcY,\n"
"                                    texture2d<float, access::sample> srcUV,\n"
"                                    texture2d<float, access::sample> matteTex,\n"
"                                    sampler samp, float2 uv, float radius_px,\n"
"                                    float2 inv_sz, bool is2020, bool use_gauss, bool matte_aware) {\n"
"    constexpr float GA = 2.39996323f;\n"
"    float3 acc = vp_sample_yuv(srcY, srcUV, samp, uv, is2020);\n"
"    float wsum = 1.0f;\n"
"    for (int k = 1; k <= 12; ++k) {\n"
"        float r = sqrt((float(k) - 0.5f) / 12.0f);\n"
"        float ang = float(k) * GA;\n"
"        float2 off = float2(cos(ang), sin(ang)) * (r * radius_px) * inv_sz;\n"
"        float2 suv = clamp(uv + off, 0.0f, 1.0f);\n"
"        float w = use_gauss ? exp(-2.2f * r * r) : (1.0f - 0.25f * r * r);\n"
"        if (matte_aware) {\n"
"            float tm = matteTex.sample(samp, suv).r;\n"
"            w *= (1.0f - smoothstep(0.45f, 0.85f, tm) * 0.85f);\n"
"        }\n"
"        acc += vp_sample_yuv(srcY, srcUV, samp, suv, is2020) * w;\n"
"        wsum += w;\n"
"    }\n"
"    return acc / max(wsum, 1e-4f);\n"
"}\n"
"\n"
"static inline float3 vp_eval_px(uint px, uint py,\n"
"                                texture2d<float, access::sample> srcY,\n"
"                                texture2d<float, access::sample> srcUV,\n"
"                                texture2d<float, access::sample> matteTex,\n"
"                                sampler samp, constant VisPipeUni &u) {\n"
"    float2 dst_sz = float2(float(max(1u, u.dst_w)), float(max(1u, u.dst_h)));\n"
"    float2 uv = (float2(float(px), float(py)) + 0.5f) / dst_sz;\n"
"    bool src2020 = ((u.hdr_flags & 1u) != 0u);\n"
"    bool dst2020 = ((u.hdr_flags & 2u) != 0u);\n"
"    float3 rgb;\n"
"\n"
"    if (u.mode == 0u) {\n"
"        // Mode 0: XUM_VPIPE_AUTO_REFRAME (aspect-preserving cover crop centered at (p0, p1), zoom=max(1,p2))\n"
"        float src_ar = float(max(1u, u.src_w)) / float(max(1u, u.src_h));\n"
"        float dst_ar = dst_sz.x / dst_sz.y;\n"
"        float zoom = max(1.0f, u.p2);\n"
"        float win_w, win_h;\n"
"        if (src_ar > dst_ar) {\n"
"            win_h = 1.0f / zoom;\n"
"            win_w = (dst_ar / src_ar) / zoom;\n"
"        } else {\n"
"            win_w = 1.0f / zoom;\n"
"            win_h = (src_ar / dst_ar) / zoom;\n"
"        }\n"
"        win_w = clamp(win_w, 0.01f, 1.0f);\n"
"        win_h = clamp(win_h, 0.01f, 1.0f);\n"
"        float hw = 0.5f * win_w;\n"
"        float hh = 0.5f * win_h;\n"
"        float cx = clamp(u.p0, hw, 1.0f - hw);\n"
"        float cy = clamp(u.p1, hh, 1.0f - hh);\n"
"        float2 suv = float2(cx - hw + uv.x * win_w, cy - hh + uv.y * win_h);\n"
"        rgb = vp_sample_yuv(srcY, srcUV, samp, suv, src2020);\n"
"    } else if (u.mode == 1u) {\n"
"        // Mode 1: XUM_VPIPE_AUTO_REDACT (multi-box mosaic / 13-tap Gaussian blur / solid dark slate)\n"
"        float pad = max(0.0f, u.p2);\n"
"        bool hit = false;\n"
"        uint nb = min(u.num_boxes, 16u);\n"
"        for (uint i = 0u; i < nb; ++i) {\n"
"            float4 b = u.boxes[i];\n"
"            if (b.z <= 0.0f || b.w <= 0.0f) continue;\n"
"            if (uv.x >= (b.x - pad) && uv.x <= (b.x + b.z + pad) &&\n"
"                uv.y >= (b.y - pad) && uv.y <= (b.y + b.w + pad)) {\n"
"                hit = true;\n"
"                break;\n"
"            }\n"
"        }\n"
"        if (!hit) {\n"
"            rgb = vp_sample_yuv(srcY, srcUV, samp, uv, src2020);\n"
"        } else if (u.p0 < 0.5f) {\n"
"            float blk = max(6.0f, u.p1);\n"
"            float2 q_px = (floor((uv * dst_sz) / blk) + 0.5f) * blk;\n"
"            float2 q_uv = clamp(q_px / dst_sz, 0.0f, 1.0f);\n"
"            rgb = vp_sample_yuv(srcY, srcUV, samp, q_uv, src2020);\n"
"        } else if (u.p0 < 1.5f) {\n"
"            float rad = max(4.0f, u.p1);\n"
"            rgb = vp_golden_blur(srcY, srcUV, matteTex, samp, uv, rad, 1.0f / dst_sz, src2020, true, false);\n"
"        } else {\n"
"            rgb = float3(0.06f, 0.07f, 0.09f);\n"
"        }\n"
"    } else if (u.mode == 2u) {\n"
"        // Mode 2: XUM_VPIPE_BOKEH (ANE person matte -> crisp foreground + 13-tap Golden-Angle bokeh dimmed bg)\n"
"        float3 fg = vp_sample_yuv(srcY, srcUV, samp, uv, src2020);\n"
"        float m_raw = (u.has_matte != 0u) ? matteTex.sample(samp, uv).r : 1.0f;\n"
"        float alpha = smoothstep(0.25f, 0.75f, m_raw);\n"
"        if (alpha >= 0.99f) {\n"
"            rgb = fg;\n"
"        } else {\n"
"            float rad = (u.p0 > 0.5f) ? clamp(u.p0, 1.0f, 64.0f) : 12.0f;\n"
"            float dim = clamp(u.p2, 0.0f, 0.85f);\n"
"            float3 bg = vp_golden_blur(srcY, srcUV, matteTex, samp, uv, rad, 1.0f / dst_sz,\n"
"                                       src2020, false, (u.has_matte != 0u));\n"
"            bg *= (1.0f - dim);\n"
"            rgb = mix(bg, fg, alpha);\n"
"        }\n"
"    } else if (u.mode == 3u) {\n"
"        // Mode 3: XUM_VPIPE_BG_REMOVE (ANE person matte -> dark-studio radial gradient or solid RGB)\n"
"        float3 fg = vp_sample_yuv(srcY, srcUV, samp, uv, src2020);\n"
"        float m_raw = (u.has_matte != 0u) ? matteTex.sample(samp, uv).r : 1.0f;\n"
"        float alpha = smoothstep(0.22f, 0.78f, m_raw);\n"
"        float3 bg;\n"
"        if (u.p0 < 0.0f) {\n"
"            float2 d = (uv - float2(0.5f, 0.45f)) * float2(1.15f, 1.0f);\n"
"            float dist = clamp(length(d) * 1.35f, 0.0f, 1.0f);\n"
"            bg = mix(float3(0.14f, 0.17f, 0.23f), float3(0.03f, 0.04f, 0.06f), dist * dist);\n"
"        } else {\n"
"            float3 col = float3(u.p0, u.p1, u.p2);\n"
"            if (max(col.r, max(col.g, col.b)) > 1.05f) col *= (1.0f / 255.0f);\n"
"            bg = clamp(col, 0.0f, 1.0f);\n"
"        }\n"
"        rgb = mix(bg, fg, alpha);\n"
"    } else {\n"
"        // Mode 4: XUM_VPIPE_BG_FX (ANE person matte -> noir / cyber / warm cinema background VFX)\n"
"        float3 fg = vp_sample_yuv(srcY, srcUV, samp, uv, src2020);\n"
"        float m_raw = (u.has_matte != 0u) ? matteTex.sample(samp, uv).r : 1.0f;\n"
"        float alpha = smoothstep(0.25f, 0.75f, m_raw);\n"
"        if (alpha >= 0.99f) {\n"
"            rgb = fg;\n"
"        } else {\n"
"            float str = (u.p1 > 0.001f) ? clamp(u.p1, 0.0f, 1.0f) : 0.85f;\n"
"            float lum = dot(fg, float3(0.2126f, 0.7152f, 0.0722f));\n"
"            float3 fx_bg;\n"
"            if (u.p0 < 0.5f) {\n"
"                // Style 0: Noir monochrome B&W background (color-pop subject)\n"
"                float noir = clamp((lum - 0.5f) * 1.18f + 0.46f, 0.0f, 1.0f);\n"
"                fx_bg = float3(noir * 0.96f, noir * 0.98f, noir * 1.02f) * 0.88f;\n"
"            } else if (u.p0 < 1.5f) {\n"
"                // Style 1: Neon cyberpunk cyan/magenta background tint\n"
"                float grad = clamp(uv.x * 0.65f + (1.0f - uv.y) * 0.35f, 0.0f, 1.0f);\n"
"                float3 cyber = mix(float3(0.05f, 0.82f, 0.98f), float3(0.96f, 0.14f, 0.74f), grad);\n"
"                fx_bg = clamp(mix(fg * 0.35f, cyber * (0.25f + 1.05f * lum), 0.78f), 0.0f, 1.0f);\n"
"            } else {\n"
"                // Style 2: Warm cinema dim studio backdrop\n"
"                float2 dv = uv - 0.5f;\n"
"                float vig = clamp(1.0f - dot(dv, dv) * 1.1f, 0.45f, 1.0f);\n"
"                float3 warm = clamp(float3(fg.r * 1.15f + 0.04f, fg.g * 0.94f + 0.015f, fg.b * 0.68f), 0.0f, 1.0f);\n"
"                fx_bg = warm * (0.52f * vig);\n"
"            }\n"
"            float3 bg = mix(fg, fx_bg, str);\n"
"            rgb = mix(bg, fg, alpha);\n"
"        }\n"
"    }\n"
"    return vp_rgb_to_yuv(rgb, dst2020);\n"
"}\n"
"\n"
"kernel void xum_vision_pipe_kernel(\n"
"    texture2d<float, access::sample> srcY     [[texture(0)]],\n"
"    texture2d<float, access::sample> srcUV    [[texture(1)]],\n"
"    texture2d<float, access::sample> matteTex [[texture(2)]],\n"
"    texture2d<float, access::write>  dstY     [[texture(3)]],\n"
"    texture2d<float, access::write>  dstUV    [[texture(4)]],\n"
"    constant VisPipeUni &u [[buffer(0)]],\n"
"    uint2 gid [[thread_position_in_grid]]) {\n"
"    uint x0 = gid.x * 2u, y0 = gid.y * 2u;\n"
"    if (x0 >= u.dst_w || y0 >= u.dst_h) return;\n"
"    constexpr sampler samp(coord::normalized, address::clamp_to_edge, filter::linear);\n"
"    uint x1 = min(x0 + 1u, u.dst_w - 1u);\n"
"    uint y1 = min(y0 + 1u, u.dst_h - 1u);\n"
"    float3 p00, p10, p01, p11;\n"
"    if (u.mode == 2u) {\n"
"        float2 dst_sz = float2(float(max(1u, u.dst_w)), float(max(1u, u.dst_h)));\n"
"        float2 inv_sz = 1.0f / dst_sz;\n"
"        bool src2020 = ((u.hdr_flags & 1u) != 0u);\n"
"        bool dst2020 = ((u.hdr_flags & 2u) != 0u);\n"
"        float2 uv00 = (float2(float(x0), float(y0)) + 0.5f) * inv_sz;\n"
"        float2 uv10 = (float2(float(x1), float(y0)) + 0.5f) * inv_sz;\n"
"        float2 uv01 = (float2(float(x0), float(y1)) + 0.5f) * inv_sz;\n"
"        float2 uv11 = (float2(float(x1), float(y1)) + 0.5f) * inv_sz;\n"
"        float3 fg00 = vp_sample_yuv(srcY, srcUV, samp, uv00, src2020);\n"
"        float3 fg10 = vp_sample_yuv(srcY, srcUV, samp, uv10, src2020);\n"
"        float3 fg01 = vp_sample_yuv(srcY, srcUV, samp, uv01, src2020);\n"
"        float3 fg11 = vp_sample_yuv(srcY, srcUV, samp, uv11, src2020);\n"
"        float a00 = (u.has_matte != 0u) ? smoothstep(0.25f, 0.75f, matteTex.sample(samp, uv00).r) : 1.0f;\n"
"        float a10 = (u.has_matte != 0u) ? smoothstep(0.25f, 0.75f, matteTex.sample(samp, uv10).r) : 1.0f;\n"
"        float a01 = (u.has_matte != 0u) ? smoothstep(0.25f, 0.75f, matteTex.sample(samp, uv01).r) : 1.0f;\n"
"        float a11 = (u.has_matte != 0u) ? smoothstep(0.25f, 0.75f, matteTex.sample(samp, uv11).r) : 1.0f;\n"
"        float3 rgb00 = fg00, rgb10 = fg10, rgb01 = fg01, rgb11 = fg11;\n"
"        if (min(min(a00, a10), min(a01, a11)) < 0.99f) {\n"
"            float rad = (u.p0 > 0.5f) ? clamp(u.p0, 1.0f, 64.0f) : 12.0f;\n"
"            float dim = clamp(u.p2, 0.0f, 0.85f);\n"
"            float2 uv_mid = float2(float(x0 + 1u), float(y0 + 1u)) / dst_sz;\n"
"            float3 bg_shared = vp_golden_blur(srcY, srcUV, matteTex, samp, uv_mid, rad, inv_sz,\n"
"                                              src2020, false, (u.has_matte != 0u)) * (1.0f - dim);\n"
"            rgb00 = mix(bg_shared, fg00, a00);\n"
"            rgb10 = mix(bg_shared, fg10, a10);\n"
"            rgb01 = mix(bg_shared, fg01, a01);\n"
"            rgb11 = mix(bg_shared, fg11, a11);\n"
"        }\n"
"        p00 = vp_rgb_to_yuv(rgb00, dst2020);\n"
"        p10 = vp_rgb_to_yuv(rgb10, dst2020);\n"
"        p01 = vp_rgb_to_yuv(rgb01, dst2020);\n"
"        p11 = vp_rgb_to_yuv(rgb11, dst2020);\n"
"    } else {\n"
"        p00 = vp_eval_px(x0, y0, srcY, srcUV, matteTex, samp, u);\n"
"        p10 = vp_eval_px(x1, y0, srcY, srcUV, matteTex, samp, u);\n"
"        p01 = vp_eval_px(x0, y1, srcY, srcUV, matteTex, samp, u);\n"
"        p11 = vp_eval_px(x1, y1, srcY, srcUV, matteTex, samp, u);\n"
"    }\n"
"    dstY.write(float4(p00.x, 0.0f, 0.0f, 1.0f), uint2(x0, y0));\n"
"    if (x0 + 1u < u.dst_w) dstY.write(float4(p10.x, 0.0f, 0.0f, 1.0f), uint2(x1, y0));\n"
"    if (y0 + 1u < u.dst_h) dstY.write(float4(p01.x, 0.0f, 0.0f, 1.0f), uint2(x0, y1));\n"
"    if (x0 + 1u < u.dst_w && y0 + 1u < u.dst_h) dstY.write(float4(p11.x, 0.0f, 0.0f, 1.0f), uint2(x1, y1));\n"
"    float2 avg_uv = (p00.yz + p10.yz + p01.yz + p11.yz) * 0.25f;\n"
"    dstUV.write(float4(avg_uv.x, avg_uv.y, 0.0f, 1.0f), gid);\n"
"}\n";

typedef struct {
    int32_t src_codec;
    int32_t dst_codec;
    int32_t src_w;
    int32_t src_h;
    int32_t dst_w;
    int32_t dst_h;
    int32_t mode;
    int32_t timescale;
    int32_t bitrate_bps;
    int32_t gop;
    float   quality;
    int     src_p010;
    int     dst_hdr; // 0=SDR BT.709 NV12, 1=HDR10 PQ BT.2020 P010, 2=HLG BT.2020 P010

    XumVisDecSlot dec;

    // 2-slot concurrent ANE person segmentation pipeline (modes 2, 3, 4)
    VNGeneratePersonSegmentationRequest *seg_reqs[2] API_AVAILABLE(macos(12.0));
    int seg_slot_busy[2];
    dispatch_queue_t ane_q;
    dispatch_group_t ane_group;
    dispatch_semaphore_t ane_sem;
    pthread_mutex_t submit_lock;
    pthread_cond_t submit_cond;
    int submit_lock_init;
    uint64_t next_seq_issue;
    uint64_t next_seq_submit;

    // Metal GPU state
    id<MTLDevice> mtl_device;
    id<MTLCommandQueue> mtl_queue;
    id<MTLComputePipelineState> mtl_pso;
    id<MTLTexture> dummy_matte;
    CVMetalTextureCacheRef tex_cache;
    CVPixelBufferPoolRef dst_pool;

    // VideoToolbox encoder & 6-in-flight async pipeline
    VTCompressionSessionRef enc_session;
    dispatch_queue_t enc_serial_q;
    dispatch_semaphore_t in_flight_sem;

    FILE *out_fp;
    int64_t out_offset;
    uint8_t *extradata;
    int32_t extradata_len;
    XumEncodedSample *samples;
    int64_t sample_count;
    int64_t sample_cap;
    pthread_mutex_t out_lock;
    int out_lock_init;

    int64_t frames_processed;
    int64_t zero_copy_frames;
    int64_t ane_frames;
    int32_t last_err;
} XumVisionPipe;

static void vpipe_enc_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                         VTEncodeInfoFlags infoFlags, CMSampleBufferRef sbuf) {
    (void)sourceFrameRefCon; (void)infoFlags;
    XumVisionPipe *vp = (XumVisionPipe *)refCon;
    if (!vp) return;
    if (status != noErr || !sbuf) {
        if (status != noErr) vp->last_err = (int32_t)status;
        return;
    }
    if (!CMSampleBufferDataIsReady(sbuf)) return;
    CMFormatDescriptionRef fmt = CMSampleBufferGetFormatDescription(sbuf);
    CMBlockBufferRef bb = CMSampleBufferGetDataBuffer(sbuf);
    if (!bb) return;
    size_t total_len = CMBlockBufferGetDataLength(bb);
    if (total_len == 0) return;

    CMTime pts_t = CMSampleBufferGetPresentationTimeStamp(sbuf);
    CMTime dts_t = CMSampleBufferGetDecodeTimeStamp(sbuf);
    CMTime dur_t = CMSampleBufferGetDuration(sbuf);
    int64_t pts = CMTIME_IS_VALID(pts_t) ? pts_t.value : 0;
    int64_t dts = CMTIME_IS_VALID(dts_t) ? dts_t.value : pts;
    int64_t dur = CMTIME_IS_VALID(dur_t) ? dur_t.value : 0;

    int64_t is_key = 1;
    CFArrayRef atts = CMSampleBufferGetSampleAttachmentsArray(sbuf, false);
    if (atts && CFArrayGetCount(atts) > 0) {
        CFDictionaryRef dict = (CFDictionaryRef)CFArrayGetValueAtIndex(atts, 0);
        if (dict) {
            CFBooleanRef ns = (CFBooleanRef)CFDictionaryGetValue(dict, kCMSampleAttachmentKey_NotSync);
            if (ns == kCFBooleanTrue) is_key = 0;
        }
    }

    pthread_mutex_lock(&vp->out_lock);
    if (fmt && vp->extradata == NULL && vp->dst_codec != XUM_CODEC_PRORES) {
        CFDictionaryRef atoms = (CFDictionaryRef)CMFormatDescriptionGetExtension(
            fmt, kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms);
        if (atoms) {
            CFStringRef key = (vp->dst_codec == XUM_CODEC_HEVC) ? CFSTR("hvcC") : CFSTR("avcC");
            CFDataRef data = (CFDataRef)CFDictionaryGetValue(atoms, key);
            if (data) {
                CFIndex len = CFDataGetLength(data);
                if (len > 0) {
                    vp->extradata = (uint8_t *)malloc((size_t)len);
                    if (vp->extradata) {
                        memcpy(vp->extradata, CFDataGetBytePtr(data), (size_t)len);
                        vp->extradata_len = (int32_t)len;
                    }
                }
            }
        }
    }

    if (vp->out_fp) {
        int64_t start_off = vp->out_offset;
        size_t written = 0;
        char *dp = NULL;
        size_t at_len = 0;
        OSStatus bst = CMBlockBufferGetDataPointer(bb, 0, &at_len, &total_len, &dp);
        if (bst == kCMBlockBufferNoErr && dp && at_len == total_len) {
            written = fwrite(dp, 1, total_len, vp->out_fp);
        } else {
            uint8_t *tmp = (uint8_t *)malloc(total_len);
            if (tmp) {
                if (CMBlockBufferCopyDataBytes(bb, 0, total_len, tmp) == kCMBlockBufferNoErr) {
                    written = fwrite(tmp, 1, total_len, vp->out_fp);
                }
                free(tmp);
            }
        }
        if (written == total_len) {
            vp->out_offset += (int64_t)total_len;
            if (vp->sample_count >= vp->sample_cap) {
                int64_t ncap = (vp->sample_cap == 0) ? 1024 : (vp->sample_cap * 2);
                XumEncodedSample *ns = (XumEncodedSample *)realloc(
                    vp->samples, (size_t)ncap * sizeof(XumEncodedSample));
                if (ns) {
                    vp->samples = ns;
                    vp->sample_cap = ncap;
                }
            }
            if (vp->sample_count < vp->sample_cap) {
                vp->samples[vp->sample_count++] = (XumEncodedSample){
                    .offset = start_off,
                    .size = (int64_t)total_len,
                    .pts = pts,
                    .dts = dts,
                    .duration = dur,
                    .is_key = is_key
                };
            }
        }
    }
    pthread_mutex_unlock(&vp->out_lock);
}

void *xum_vpipe_create(int64_t src_codec, int64_t dst_codec,
                       int64_t src_w, int64_t src_h, int64_t dst_w, int64_t dst_h,
                       const uint8_t *ed, int64_t ed_len, int64_t has_bf, int64_t mode,
                       int64_t timescale, int64_t bitrate_bps, int64_t gop,
                       float quality, const char *out_vdat_path) {
    if (src_w <= 0 || src_h <= 0 || dst_w <= 0 || dst_h <= 0) return NULL;
    if (!out_vdat_path || !out_vdat_path[0]) return NULL;

    @autoreleasepool {
        id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
        if (!dev) return NULL;

        XumVisionPipe *vp = (XumVisionPipe *)calloc(1, sizeof(XumVisionPipe));
        if (!vp) return NULL;

        vp->src_p010 = (int)((src_codec >> 8) & 1);
        vp->dst_hdr  = (int)((dst_codec >> 8) & 3);
        vp->src_codec = (int32_t)(src_codec & 0xFF);
        vp->dst_codec = (int32_t)(dst_codec & 0xFF);
        vp->src_w = (int32_t)src_w;
        vp->src_h = (int32_t)src_h;
        vp->dst_w = (int32_t)dst_w;
        vp->dst_h = (int32_t)dst_h;
        vp->mode  = (int32_t)mode;
        vp->timescale = (timescale > 0) ? (int32_t)timescale : 30000;
        vp->bitrate_bps = (int32_t)bitrate_bps;
        vp->gop = (gop > 0) ? (int32_t)gop : 60;
        vp->quality = quality;

        pthread_mutex_init(&vp->out_lock, NULL);
        vp->out_lock_init = 1;

        vp->out_fp = fopen(out_vdat_path, "wb");
        if (!vp->out_fp) {
            xum_vpipe_destroy(vp);
            return NULL;
        }
        setvbuf(vp->out_fp, NULL, _IOFBF, 1024 * 1024);

        vp->mtl_device = dev;
        vp->mtl_queue = [dev newCommandQueue];
        if (!vp->mtl_queue) {
            xum_vpipe_destroy(vp);
            return NULL;
        }

        char err_buf[256] = {0};
        vp->mtl_pso = xum_compile_cached_pso(dev, XUM_VISION_PIPE_MSL,
                                             (int64_t)strlen(XUM_VISION_PIPE_MSL),
                                             "xum_vision_pipe_kernel", err_buf, sizeof(err_buf));
        if (!vp->mtl_pso) {
            xum_vpipe_destroy(vp);
            return NULL;
        }

        // 2x2 dummy R8Unorm matte texture (all foreground=255) used when matte is unused/unavailable
        MTLTextureDescriptor *md = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatR8Unorm
                                                                                      width:2 height:2 mipmapped:NO];
        md.usage = MTLTextureUsageShaderRead;
        md.storageMode = MTLStorageModeShared;
        vp->dummy_matte = [dev newTextureWithDescriptor:md];
        if (!vp->dummy_matte) {
            xum_vpipe_destroy(vp);
            return NULL;
        }
        uint8_t dm[4] = {255, 255, 255, 255};
        [vp->dummy_matte replaceRegion:MTLRegionMake2D(0, 0, 2, 2) mipmapLevel:0 withBytes:dm bytesPerRow:2];

        if (CVMetalTextureCacheCreate(kCFAllocatorDefault, NULL, dev, NULL, &vp->tex_cache) != kCVReturnSuccess ||
            !vp->tex_cache) {
            xum_vpipe_destroy(vp);
            return NULL;
        }

        NSDictionary *poolAttrs = @{ (__bridge NSString *)kCVPixelBufferPoolMinimumBufferCountKey : @8 };
        OSType dst_pf = (vp->dst_hdr > 0)
            ? kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange
            : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
        NSDictionary *pbAttrs = @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(dst_pf),
            (__bridge NSString *)kCVPixelBufferWidthKey : @(vp->dst_w),
            (__bridge NSString *)kCVPixelBufferHeightKey : @(vp->dst_h),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
            (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
        };
        if (CVPixelBufferPoolCreate(kCFAllocatorDefault, (__bridge CFDictionaryRef)poolAttrs,
                                    (__bridge CFDictionaryRef)pbAttrs, &vp->dst_pool) != kCVReturnSuccess ||
            !vp->dst_pool) {
            xum_vpipe_destroy(vp);
            return NULL;
        }

        if (vis_dec_init(&vp->dec, vp->src_codec, vp->src_w, vp->src_h, ed, (int32_t)ed_len,
                         (int32_t)has_bf, vp->src_p010) != 0) {
            xum_vpipe_destroy(vp);
            return NULL;
        }

        CMVideoCodecType enc_ct = kCMVideoCodecType_HEVC;
        if (vp->dst_codec == XUM_CODEC_H264) enc_ct = kCMVideoCodecType_H264;
        else if (vp->dst_codec == XUM_CODEC_PRORES) enc_ct = kCMVideoCodecType_AppleProRes422;

        NSDictionary *encSpec = @{
            (__bridge NSString *)kVTVideoEncoderSpecification_EnableHardwareAcceleratedVideoEncoder : @YES
        };
        OSStatus est = VTCompressionSessionCreate(
            kCFAllocatorDefault, vp->dst_w, vp->dst_h, enc_ct,
            (__bridge CFDictionaryRef)encSpec, NULL, kCFAllocatorDefault,
            vpipe_enc_cb, vp, &vp->enc_session);
        if (est != noErr || !vp->enc_session) {
            xum_vpipe_destroy(vp);
            return NULL;
        }

        VTSessionSetProperty(vp->enc_session, kVTCompressionPropertyKey_RealTime, kCFBooleanFalse);
        VTSessionSetProperty(vp->enc_session, kVTCompressionPropertyKey_AllowFrameReordering, kCFBooleanFalse);
        VTSessionSetProperty(vp->enc_session, kVTCompressionPropertyKey_MaxKeyFrameInterval,
                             (__bridge CFTypeRef)@(vp->gop));
        if (vp->dst_codec != XUM_CODEC_PRORES) {
            if (vp->bitrate_bps > 0) {
                VTSessionSetProperty(vp->enc_session, kVTCompressionPropertyKey_AverageBitRate,
                                     (__bridge CFTypeRef)@(vp->bitrate_bps));
            } else {
                float q = (vp->quality > 0.01f && vp->quality <= 1.0f) ? vp->quality : 0.70f;
                VTSessionSetProperty(vp->enc_session, kVTCompressionPropertyKey_Quality,
                                     (__bridge CFTypeRef)@(q));
            }
        }
        if (vp->dst_hdr > 0) {
            if (vp->dst_codec == XUM_CODEC_HEVC) {
                VTSessionSetProperty(vp->enc_session, kVTCompressionPropertyKey_ProfileLevel,
                                     kVTProfileLevel_HEVC_Main10_AutoLevel);
            }
            VTSessionSetProperty(vp->enc_session, kVTCompressionPropertyKey_ColorPrimaries,
                                 kCVImageBufferColorPrimaries_ITU_R_2020);
            VTSessionSetProperty(vp->enc_session, kVTCompressionPropertyKey_TransferFunction,
                                 (vp->dst_hdr == 2) ? kCVImageBufferTransferFunction_ITU_R_2100_HLG
                                                    : kCVImageBufferTransferFunction_SMPTE_ST_2084_PQ);
            VTSessionSetProperty(vp->enc_session, kVTCompressionPropertyKey_YCbCrMatrix,
                                 kCVImageBufferYCbCrMatrix_ITU_R_2020);
        } else {
            VTSessionSetProperty(vp->enc_session, kVTCompressionPropertyKey_ColorPrimaries,
                                 kCVImageBufferColorPrimaries_ITU_R_709_2);
            VTSessionSetProperty(vp->enc_session, kVTCompressionPropertyKey_TransferFunction,
                                 kCVImageBufferTransferFunction_ITU_R_709_2);
            VTSessionSetProperty(vp->enc_session, kVTCompressionPropertyKey_YCbCrMatrix,
                                 kCVImageBufferYCbCrMatrix_ITU_R_709_2);
        }
        VTCompressionSessionPrepareToEncodeFrames(vp->enc_session);

        vp->enc_serial_q = dispatch_queue_create("xum.vpipe.enc", DISPATCH_QUEUE_SERIAL);
        vp->in_flight_sem = dispatch_semaphore_create(6);

        pthread_mutex_init(&vp->submit_lock, NULL);
        pthread_cond_init(&vp->submit_cond, NULL);
        vp->submit_lock_init = 1;
        vp->ane_q = dispatch_queue_create("xum.vpipe.ane", DISPATCH_QUEUE_CONCURRENT);
        vp->ane_group = dispatch_group_create();
        vp->ane_sem = dispatch_semaphore_create(2);
        if (!vp->ane_q || !vp->ane_group || !vp->ane_sem) {
            xum_vpipe_destroy(vp);
            return NULL;
        }
        if (@available(macOS 12.0, *)) {
            if (vp->mode == XUM_VPIPE_BOKEH || vp->mode == XUM_VPIPE_BG_REMOVE || vp->mode == XUM_VPIPE_BG_FX) {
                for (int i = 0; i < 2; i++) {
                    vp->seg_reqs[i] = [[VNGeneratePersonSegmentationRequest alloc] init];
                    vp->seg_reqs[i].outputPixelFormat = kCVPixelFormatType_OneComponent8;
                }
            }
        }
        return (void *)vp;
    }
}

int64_t xum_vpipe_feed(void *h, const uint8_t *pkt, int64_t sz,
                       int64_t pts, int64_t dts, int64_t dur, int64_t ts) {
    XumVisionPipe *vp = (XumVisionPipe *)h;
    if (!vp) return -1;
    return vis_dec_feed(&vp->dec, pkt, sz, pts, dts, dur, ts);
}

int64_t xum_vpipe_flush_dec(void *h) {
    XumVisionPipe *vp = (XumVisionPipe *)h;
    if (!vp) return -1;
    return vis_dec_flush(&vp->dec);
}

// Fallback upload ONLY if Vision ever returns a non-IOSurface matte CVPixelBuffer.
static id<MTLTexture> vpipe_upload_matte_fallback(id<MTLDevice> dev, CVPixelBufferRef pb) {
    if (!dev || !pb) return nil;
    if (CVPixelBufferLockBaseAddress(pb, kCVPixelBufferLock_ReadOnly) != kCVReturnSuccess) return nil;
    size_t mw = CVPixelBufferGetWidth(pb);
    size_t mh = CVPixelBufferGetHeight(pb);
    size_t stride = CVPixelBufferGetBytesPerRow(pb);
    const void *base = CVPixelBufferGetBaseAddress(pb);
    id<MTLTexture> tex = nil;
    if (base && mw > 0 && mh > 0) {
        MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatR8Unorm
                                                                                      width:mw height:mh mipmapped:NO];
        td.usage = MTLTextureUsageShaderRead;
        td.storageMode = MTLStorageModeShared;
        tex = [dev newTextureWithDescriptor:td];
        if (tex) {
            [tex replaceRegion:MTLRegionMake2D(0, 0, mw, mh) mipmapLevel:0 withBytes:base bytesPerRow:stride];
        }
    }
    CVPixelBufferUnlockBaseAddress(pb, kCVPixelBufferLock_ReadOnly);
    return tex;
}

// Must be called in strict frame order (serialized via submit_cond when running ANE async).
static int32_t vpipe_submit_frame(XumVisionPipe *vp, CVPixelBufferRef srcPB, CVPixelBufferRef mattePB,
                                  const XumVisPipeUni *u_tmpl, int64_t out_pts, int64_t out_dur,
                                  int is_ane) {
    CVMetalTextureRef matteTexRef = NULL;
    id<MTLTexture> texMatte = vp->dummy_matte;
    id<MTLTexture> fallbackMatteTex = nil;
    uint32_t has_matte = 0u;
    int matte_zero_copy = 1;

    if (mattePB) {
        size_t mw = CVPixelBufferGetWidth(mattePB);
        size_t mh = CVPixelBufferGetHeight(mattePB);
        if (CVMetalTextureCacheCreateTextureFromImage(
                kCFAllocatorDefault, vp->tex_cache, mattePB, NULL,
                MTLPixelFormatR8Unorm, mw, mh, 0, &matteTexRef) == kCVReturnSuccess && matteTexRef) {
            texMatte = CVMetalTextureGetTexture(matteTexRef);
            has_matte = 1u;
        } else {
            fallbackMatteTex = vpipe_upload_matte_fallback(vp->mtl_device, mattePB);
            CVPixelBufferRelease(mattePB);
            mattePB = NULL;
            if (fallbackMatteTex) {
                texMatte = fallbackMatteTex;
                has_matte = 1u;
                matte_zero_copy = 0;
            }
        }
    }
    if (is_ane) {
        int64_t ane_n = __sync_add_and_fetch(&vp->ane_frames, 1);
        if ((ane_n & 31) == 0) {
            CVMetalTextureCacheFlush(vp->tex_cache, 0);
        }
    }

    // 6-in-flight async Metal -> VideoToolbox ASIC pipeline (0 CPU/GPU sync stalls)
    dispatch_semaphore_wait(vp->in_flight_sem, DISPATCH_TIME_FOREVER);

    CVPixelBufferRef dstPB = NULL;
    if (CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, vp->dst_pool, &dstPB) != kCVReturnSuccess || !dstPB) {
        if (matteTexRef) CFRelease(matteTexRef);
        if (mattePB) CVPixelBufferRelease(mattePB);
        CVPixelBufferRelease(srcPB);
        dispatch_semaphore_signal(vp->in_flight_sem);
        return -2;
    }

    CVMetalTextureRef sYRef = NULL, sUVRef = NULL, dYRef = NULL, dUVRef = NULL;
    MTLPixelFormat syf  = vp->src_p010 ? MTLPixelFormatR16Unorm  : MTLPixelFormatR8Unorm;
    MTLPixelFormat suvf = vp->src_p010 ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
    MTLPixelFormat dyf  = (vp->dst_hdr > 0) ? MTLPixelFormatR16Unorm  : MTLPixelFormatR8Unorm;
    MTLPixelFormat duvf = (vp->dst_hdr > 0) ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;

    size_t sw = CVPixelBufferGetWidthOfPlane(srcPB, 0);
    size_t sh = CVPixelBufferGetHeightOfPlane(srcPB, 0);
    size_t dw = CVPixelBufferGetWidthOfPlane(dstPB, 0);
    size_t dh = CVPixelBufferGetHeightOfPlane(dstPB, 0);

    CVReturn rc0 = CVMetalTextureCacheCreateTextureFromImage(
        kCFAllocatorDefault, vp->tex_cache, srcPB, NULL, syf, sw, sh, 0, &sYRef);
    CVReturn rc1 = CVMetalTextureCacheCreateTextureFromImage(
        kCFAllocatorDefault, vp->tex_cache, srcPB, NULL, suvf,
        CVPixelBufferGetWidthOfPlane(srcPB, 1), CVPixelBufferGetHeightOfPlane(srcPB, 1), 1, &sUVRef);
    CVReturn rc2 = CVMetalTextureCacheCreateTextureFromImage(
        kCFAllocatorDefault, vp->tex_cache, dstPB, NULL, dyf, dw, dh, 0, &dYRef);
    CVReturn rc3 = CVMetalTextureCacheCreateTextureFromImage(
        kCFAllocatorDefault, vp->tex_cache, dstPB, NULL, duvf,
        CVPixelBufferGetWidthOfPlane(dstPB, 1), CVPixelBufferGetHeightOfPlane(dstPB, 1), 1, &dUVRef);

    if (rc0 != kCVReturnSuccess || rc1 != kCVReturnSuccess ||
        rc2 != kCVReturnSuccess || rc3 != kCVReturnSuccess ||
        !sYRef || !sUVRef || !dYRef || !dUVRef) {
        if (sYRef) CFRelease(sYRef);
        if (sUVRef) CFRelease(sUVRef);
        if (dYRef) CFRelease(dYRef);
        if (dUVRef) CFRelease(dUVRef);
        if (matteTexRef) CFRelease(matteTexRef);
        if (mattePB) CVPixelBufferRelease(mattePB);
        CVPixelBufferRelease(srcPB);
        CVPixelBufferRelease(dstPB);
        dispatch_semaphore_signal(vp->in_flight_sem);
        return -3;
    }

    XumVisPipeUni u = *u_tmpl;
    u.src_w = (uint32_t)sw;
    u.src_h = (uint32_t)sh;
    u.dst_w = (uint32_t)dw;
    u.dst_h = (uint32_t)dh;
    u.has_matte = has_matte;

    id<MTLCommandBuffer> cmd = [vp->mtl_queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
    [enc setComputePipelineState:vp->mtl_pso];
    [enc setTexture:CVMetalTextureGetTexture(sYRef) atIndex:0];
    [enc setTexture:CVMetalTextureGetTexture(sUVRef) atIndex:1];
    [enc setTexture:texMatte atIndex:2];
    [enc setTexture:CVMetalTextureGetTexture(dYRef) atIndex:3];
    [enc setTexture:CVMetalTextureGetTexture(dUVRef) atIndex:4];
    [enc setBytes:&u length:sizeof(u) atIndex:0];
    MTLSize grid = MTLSizeMake((dw + 1) / 2, (dh + 1) / 2, 1);
    MTLSize tg = MTLSizeMake(16, 16, 1);
    [enc dispatchThreads:grid threadsPerThreadgroup:tg];
    [enc endEncoding];

    // Keep fallbackMatteTex alive until GPU execution finishes if used
    id<MTLTexture> holdFallback = fallbackMatteTex;
    [cmd addCompletedHandler:^(id<MTLCommandBuffer> cb) {
        (void)holdFallback;
        CFRelease(sYRef);
        CFRelease(sUVRef);
        CFRelease(dYRef);
        CFRelease(dUVRef);
        if (matteTexRef) CFRelease(matteTexRef);
        if (mattePB) CVPixelBufferRelease(mattePB);
        CVPixelBufferRelease(srcPB);

        if (cb.status != MTLCommandBufferStatusCompleted) {
            __atomic_store_n(&vp->last_err, -11, __ATOMIC_RELAXED);
            CVPixelBufferRelease(dstPB);
            dispatch_semaphore_signal(vp->in_flight_sem);
            return;
        }
        dispatch_async(vp->enc_serial_q, ^{
            __sync_fetch_and_add(&vp->frames_processed, 1);
            if (matte_zero_copy) {
                __sync_fetch_and_add(&vp->zero_copy_frames, 1);
            }
            CMTime cm_pts = CMTimeMake(out_pts, vp->timescale);
            CMTime cm_dur = (out_dur > 0) ? CMTimeMake(out_dur, vp->timescale) : kCMTimeInvalid;
            VTEncodeInfoFlags efl = 0;
            OSStatus est = VTCompressionSessionEncodeFrame(
                vp->enc_session, dstPB, cm_pts, cm_dur, NULL, NULL, &efl);
            if (est != noErr) {
                __atomic_store_n(&vp->last_err, (int32_t)est, __ATOMIC_RELAXED);
            }
            CVPixelBufferRelease(dstPB);
            dispatch_semaphore_signal(vp->in_flight_sem);
        });
    }];
    [cmd commit];
    return 0;
}

int64_t xum_vpipe_step(void *h, float p0, float p1, float p2, float p3,
                       const float *boxes, int64_t num_boxes,
                       int64_t out_pts, int64_t out_dur) {
    XumVisionPipe *vp = (XumVisionPipe *)h;
    if (!vp) return -1;

    @autoreleasepool {
        CVPixelBufferRef srcPB = vis_dec_pop(&vp->dec);
        if (!srcPB) return 1; // clean EOF

        XumVisPipeUni u_tmpl;
        memset(&u_tmpl, 0, sizeof(u_tmpl));
        u_tmpl.mode = (uint32_t)vp->mode;
        u_tmpl.hdr_flags = (vp->src_p010 ? 1u : 0u) | ((vp->dst_hdr > 0) ? 2u : 0u);
        u_tmpl.p0 = p0;
        u_tmpl.p1 = p1;
        u_tmpl.p2 = p2;
        u_tmpl.p3 = p3;
        if (boxes && num_boxes > 0) {
            int64_t nb = (num_boxes > 16) ? 16 : num_boxes;
            u_tmpl.num_boxes = (uint32_t)nb;
            for (int64_t i = 0; i < nb; i++) {
                u_tmpl.boxes[i][0] = boxes[i * 4 + 0];
                u_tmpl.boxes[i][1] = boxes[i * 4 + 1];
                u_tmpl.boxes[i][2] = boxes[i * 4 + 2];
                u_tmpl.boxes[i][3] = boxes[i * 4 + 3];
            }
        }

        if (vp->mode == XUM_VPIPE_BOKEH || vp->mode == XUM_VPIPE_BG_REMOVE || vp->mode == XUM_VPIPE_BG_FX) {
            if (@available(macOS 12.0, *)) {
                dispatch_semaphore_wait(vp->ane_sem, DISPATCH_TIME_FOREVER);

                pthread_mutex_lock(&vp->submit_lock);
                int slot = (vp->seg_slot_busy[0] == 0) ? 0 : 1;
                vp->seg_slot_busy[slot] = 1;
                uint64_t my_seq = vp->next_seq_issue++;
                VNGeneratePersonSegmentationRequest *req = vp->seg_reqs[slot];
                if (!req) {
                    req = [[VNGeneratePersonSegmentationRequest alloc] init];
                    req.outputPixelFormat = kCVPixelFormatType_OneComponent8;
                    vp->seg_reqs[slot] = req;
                }
                int qual = 1;
                if (vp->mode == XUM_VPIPE_BOKEH) qual = (int)lroundf(p1);
                else if (vp->mode == XUM_VPIPE_BG_REMOVE) qual = (int)lroundf(p3);
                else if (vp->mode == XUM_VPIPE_BG_FX) qual = (int)lroundf(p2);
                if (qual <= 0) {
                    req.qualityLevel = VNGeneratePersonSegmentationRequestQualityLevelFast;
                } else if (qual >= 2) {
                    req.qualityLevel = VNGeneratePersonSegmentationRequestQualityLevelAccurate;
                } else {
                    req.qualityLevel = VNGeneratePersonSegmentationRequestQualityLevelBalanced;
                }
                pthread_mutex_unlock(&vp->submit_lock);

                dispatch_group_async(vp->ane_group, vp->ane_q, ^{
                    @autoreleasepool {
                        CVPixelBufferRef mattePB = NULL;
                        VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithCVPixelBuffer:srcPB options:@{}];
                        NSError *verr = nil;
                        if ([handler performRequests:@[req] error:&verr]) {
                            VNPixelBufferObservation *obs = (VNPixelBufferObservation *)req.results.firstObject;
                            if (obs && obs.pixelBuffer) {
                                mattePB = CVPixelBufferRetain(obs.pixelBuffer);
                            }
                        }

                        pthread_mutex_lock(&vp->submit_lock);
                        vp->seg_slot_busy[slot] = 0;
                        pthread_mutex_unlock(&vp->submit_lock);
                        dispatch_semaphore_signal(vp->ane_sem);

                        pthread_mutex_lock(&vp->submit_lock);
                        while (vp->next_seq_submit != my_seq) {
                            pthread_cond_wait(&vp->submit_cond, &vp->submit_lock);
                        }
                        pthread_mutex_unlock(&vp->submit_lock);

                        int32_t sub_err = vpipe_submit_frame(vp, srcPB, mattePB, &u_tmpl, out_pts, out_dur, 1);
                        if (sub_err != 0) {
                            __atomic_store_n(&vp->last_err, sub_err, __ATOMIC_RELAXED);
                        }

                        pthread_mutex_lock(&vp->submit_lock);
                        vp->next_seq_submit++;
                        pthread_cond_broadcast(&vp->submit_cond);
                        pthread_mutex_unlock(&vp->submit_lock);
                    }
                });

                return (int64_t)__atomic_load_n(&vp->last_err, __ATOMIC_RELAXED);
            }
        }

        int32_t sub_err = vpipe_submit_frame(vp, srcPB, NULL, &u_tmpl, out_pts, out_dur, 0);
        if (sub_err != 0) return (int64_t)sub_err;
        return (int64_t)__atomic_load_n(&vp->last_err, __ATOMIC_RELAXED);
    }
}

int64_t xum_vpipe_finish(void *h) {
    XumVisionPipe *vp = (XumVisionPipe *)h;
    if (!vp) return -1;
    @autoreleasepool {
        if (vp->ane_group) dispatch_group_wait(vp->ane_group, DISPATCH_TIME_FOREVER);
        if (vp->in_flight_sem) {
            for (int i = 0; i < 6; i++) dispatch_semaphore_wait(vp->in_flight_sem, DISPATCH_TIME_FOREVER);
            for (int i = 0; i < 6; i++) dispatch_semaphore_signal(vp->in_flight_sem);
        }
        if (vp->enc_serial_q) dispatch_sync(vp->enc_serial_q, ^{});
        if (vp->enc_session) VTCompressionSessionCompleteFrames(vp->enc_session, kCMTimeInvalid);
        if (vp->out_fp) {
            fflush(vp->out_fp);
            fclose(vp->out_fp);
            vp->out_fp = NULL;
        }
        if (vp->tex_cache) CVMetalTextureCacheFlush(vp->tex_cache, 0);
        return (int64_t)__atomic_load_n(&vp->last_err, __ATOMIC_RELAXED);
    }
}

int64_t xum_vpipe_extra_len(void *h) {
    XumVisionPipe *vp = (XumVisionPipe *)h;
    return vp ? (int64_t)vp->extradata_len : 0;
}

int64_t xum_vpipe_extra_copy(void *h, uint8_t *dst, int64_t cap) {
    XumVisionPipe *vp = (XumVisionPipe *)h;
    if (!vp || !dst || !vp->extradata || vp->extradata_len <= 0 || cap < vp->extradata_len) return -1;
    memcpy(dst, vp->extradata, (size_t)vp->extradata_len);
    return (int64_t)vp->extradata_len;
}

int64_t xum_vpipe_sample_count(void *h) {
    XumVisionPipe *vp = (XumVisionPipe *)h;
    return vp ? vp->sample_count : 0;
}

int64_t xum_vpipe_sample_field(void *h, int64_t idx, int64_t field) {
    XumVisionPipe *vp = (XumVisionPipe *)h;
    if (!vp || idx < 0 || idx >= vp->sample_count) return 0;
    XumEncodedSample s = vp->samples[idx];
    if (field == 0) return s.offset;
    if (field == 1) return s.size;
    if (field == 2) return s.pts;
    if (field == 3) return s.dts;
    if (field == 4) return s.duration;
    return s.is_key;
}

int64_t xum_vpipe_stat(void *h, int64_t key) {
    XumVisionPipe *vp = (XumVisionPipe *)h;
    if (!vp) return 0;
    if (key == 0) return vp->frames_processed;
    if (key == 1) return vp->zero_copy_frames;
    if (key == 2) return vp->ane_frames;
    return (int64_t)__atomic_load_n(&vp->last_err, __ATOMIC_RELAXED);
}

void xum_vpipe_destroy(void *h) {
    XumVisionPipe *vp = (XumVisionPipe *)h;
    if (!vp) return;
    @autoreleasepool {
        // Drain any in-flight ANE/GPU/encode work cleanly even if xum_vpipe_finish was not called.
        if (vp->ane_group) dispatch_group_wait(vp->ane_group, DISPATCH_TIME_FOREVER);
        if (vp->in_flight_sem) {
            for (int i = 0; i < 6; i++) dispatch_semaphore_wait(vp->in_flight_sem, DISPATCH_TIME_FOREVER);
            for (int i = 0; i < 6; i++) dispatch_semaphore_signal(vp->in_flight_sem);
        }
        if (vp->enc_serial_q) dispatch_sync(vp->enc_serial_q, ^{});

        vis_dec_destroy(&vp->dec);
        if (vp->enc_session) {
            VTCompressionSessionInvalidate(vp->enc_session);
            CFRelease(vp->enc_session);
            vp->enc_session = NULL;
        }
        if (vp->dst_pool) {
            CVPixelBufferPoolRelease(vp->dst_pool);
            vp->dst_pool = NULL;
        }
        if (vp->tex_cache) {
            CFRelease(vp->tex_cache);
            vp->tex_cache = NULL;
        }
        if (vp->out_fp) {
            fclose(vp->out_fp);
            vp->out_fp = NULL;
        }
        free(vp->extradata);
        free(vp->samples);
        if (vp->out_lock_init) {
            pthread_mutex_destroy(&vp->out_lock);
            vp->out_lock_init = 0;
        }
        if (vp->submit_lock_init) {
            pthread_cond_destroy(&vp->submit_cond);
            pthread_mutex_destroy(&vp->submit_lock);
            vp->submit_lock_init = 0;
        }
        if (@available(macOS 12.0, *)) {
            vp->seg_reqs[0] = nil;
            vp->seg_reqs[1] = nil;
        }
        vp->ane_q = nil;
        vp->ane_group = nil;
        vp->ane_sem = nil;
        vp->enc_serial_q = nil;
        vp->in_flight_sem = nil;
        vp->dummy_matte = nil;
        vp->mtl_pso = nil;
        vp->mtl_queue = nil;
        vp->mtl_device = nil;
        free(vp);
    }
}
