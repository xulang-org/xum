// Modular 100% Zero-Copy N-Camera (2..9 Streams) Apple Metal GPU Grid & 3-Cam Triptych Compositor.
// Decodes up to 9 concurrent VideoToolbox streams directly to NV12 IOSurfaces -> 1 cached Metal compute pass
// (Mode 0 = NxM studio grid with gap lines; Mode 1 = 3-panel SDF rounded triptych with accent borders & CJK title)
// -> pooled NV12 IOSurface -> VideoToolbox HEVC/H.264/ProRes hardware encode (0 CPU video pixel copies!).

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <VideoToolbox/VideoToolbox.h>
#import <CoreMedia/CoreMedia.h>
#import <CoreVideo/CoreVideo.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define XUM_GRID_MAX_CAMS 9
#define XUM_CODEC_H264   1
#define XUM_CODEC_HEVC   2
#define XUM_CODEC_PRORES 6

// Shared helpers from xum_apple_media.m (single MTLBinaryArchive cache & CTFontRef cache!)
extern CMVideoFormatDescriptionRef make_format_desc(int32_t codec, int32_t w, int32_t h,
                                                    const uint8_t *extradata, int32_t extradata_len);
extern id<MTLComputePipelineState> xum_compile_cached_pso(id<MTLDevice> dev, const char *msl_src,
                                                          int64_t msl_len, const char *fn_name,
                                                          char *err_buf, int64_t err_cap);
extern id<MTLTexture> render_dual_badge_texture(id<MTLDevice> dev, const char *utf8,
                                                int dst_h, double ar, double ag, double ab,
                                                int is_title, uint32_t *out_w, uint32_t *out_h);

typedef struct {
    int64_t offset;
    int64_t size;
    int64_t pts;
    int64_t dts;
    int64_t duration;
    int64_t is_key;
} XumGridSample;

typedef struct {
    CVPixelBufferRef pb;
    int64_t pts;
    int64_t duration;
} XumGridFrame;

typedef struct {
    CMVideoFormatDescriptionRef fmt;
    VTDecompressionSessionRef session;
    XumGridFrame *q;
    int q_len;
    int q_cap;
    int reorder_depth;
    int flushed;
    int inflight_held;
    CVPixelBufferRef last_pb;
    pthread_mutex_t lock;
    pthread_cond_t cond;
    dispatch_semaphore_t sem;
    int active;
    int p010;
} XumGridSlot;

typedef struct {
    uint32_t dst_w, dst_h;
    uint32_t mode;       // 0=grid, 1=triptych
    uint32_t n_cams;
    uint32_t cols, rows;
    uint32_t cell_w, cell_h;
    uint32_t off_x, off_y;
    uint32_t gap;
    float    radius;
    uint32_t has_title, ti_w, ti_h, fit_mode; // fit_mode: 0=stretch, 1=cover (center-crop), 2=contain (letterbox)
    float    cam_ar[12]; // per-camera aspect ratio w/h (padded to 12 for 16B Metal alignment)
    uint32_t hdr_mask, pad_h1, pad_h2, pad_h3; // bits 0..8 = cam BT.2020 P010, bit 16 = dst BT.2020 P010
} XumGridUniforms;

static const char *XUM_GRID_MSL =
"#include <metal_stdlib>\n"
"using namespace metal;\n"
"struct GridUni {\n"
"    uint dst_w, dst_h, mode, n_cams;\n"
"    uint cols, rows, cell_w, cell_h;\n"
"    uint off_x, off_y, gap;\n"
"    float radius;\n"
"    uint has_title, ti_w, ti_h, fit_mode;\n"
"    float cam_ar[12];\n"
"    uint hdr_mask, pad_h1, pad_h2, pad_h3;\n"
"};\n"
"static inline float3 g_sample_fit(texture2d<float, access::sample> tY,\n"
"                                  texture2d<float, access::sample> tUV,\n"
"                                  sampler samp, float2 cuv, float src_ar, float dst_ar, uint fit_mode, float3 bg, bool is2020) {\n"
"    float2 uv = cuv;\n"
"    if (fit_mode == 1u && src_ar > 0.01f && dst_ar > 0.01f) {\n"
"        // Cover: aspect-preserving center-crop (zero distortion, fills entire cell)\n"
"        if (src_ar > dst_ar) {\n"
"            float sc = dst_ar / src_ar;\n"
"            uv.x = (cuv.x - 0.5f) * sc + 0.5f;\n"
"        } else {\n"
"            float sc = src_ar / dst_ar;\n"
"            uv.y = (cuv.y - 0.5f) * sc + 0.5f;\n"
"        }\n"
"    } else if (fit_mode == 2u && src_ar > 0.01f && dst_ar > 0.01f) {\n"
"        // Contain: aspect-preserving letterbox/pillarbox\n"
"        if (src_ar > dst_ar) {\n"
"            float sc = src_ar / dst_ar;\n"
"            uv.y = (cuv.y - 0.5f) * sc + 0.5f;\n"
"        } else {\n"
"            float sc = dst_ar / src_ar;\n"
"            uv.x = (cuv.x - 0.5f) * sc + 0.5f;\n"
"        }\n"
"        if (uv.x < 0.0f || uv.x > 1.0f || uv.y < 0.0f || uv.y > 1.0f) return bg;\n"
"    }\n"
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
"static inline float3 g_rgb_to_nv12(float3 rgb, bool dst2020) {\n"
"    rgb = clamp(rgb, 0.0f, 1.0f);\n"
"    float y, cb, cr;\n"
"    if (dst2020) {\n"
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
"static inline float g_sd_rbox(float2 p, float2 b, float r) {\n"
"    float2 q = abs(p) - b + r;\n"
"    return length(max(q, 0.0f)) + min(max(q.x, q.y), 0.0f) - r;\n"
"}\n"
"static inline float3 eval_grid_px(uint px, uint py,\n"
"                                  array<texture2d<float, access::sample>, 9> camY,\n"
"                                  array<texture2d<float, access::sample>, 9> camUV,\n"
"                                  texture2d<float, access::sample> titleTex,\n"
"                                  sampler samp, constant GridUni &u) {\n"
"    float2 pf = float2(float(px), float(py)) + 0.5f;\n"
"    float2 uv = pf / float2(float(u.dst_w), float(u.dst_h));\n"
"    float3 rgb = float3(11.0f/255.0f, 17.0f/255.0f, 32.0f/255.0f);\n"
"    if (u.mode == 1u) {\n"
"        // Mode 1: 3-Cam Studio Triptych with Dark Radial Backdrop + 3 Glowing SDF Accent Panels\n"
"        float2 dcv = uv - 0.5f;\n"
"        float rad_g = clamp(1.0f - dot(dcv, dcv) * 1.4f, 0.0f, 1.0f);\n"
"        rgb = mix(float3(0.03f, 0.05f, 0.10f), float3(0.08f, 0.12f, 0.22f), rad_g);\n"
"        float sc = max(1.0f, float(u.dst_h) / 720.0f);\n"
"        float pad = 24.0f * sc;\n"
"        float gap = 18.0f * sc;\n"
"        float cw = (float(u.dst_w) - pad * 2.0f - gap * 2.0f) / 3.0f;\n"
"        float ch = float(u.dst_h) - pad * 2.0f;\n"
"        float cr = max(4.0f, u.radius * sc);\n"
"        float2 hsz = float2(cw, ch) * 0.5f;\n"
"        float3 bcols[3] = { float3(0.22f, 0.74f, 0.97f), float3(0.66f, 0.33f, 0.97f), float3(0.96f, 0.25f, 0.37f) };\n"
"        for (uint ci = 0u; ci < 3u && ci < u.n_cams; ++ci) {\n"
"            float x0 = pad + float(ci) * (cw + gap);\n"
"            float y0 = pad;\n"
"            float2 cen = float2(x0, y0) + hsz;\n"
"            float d = g_sd_rbox(pf - cen, hsz, cr);\n"
"            if (d < 16.0f * sc && d > 0.0f) { rgb *= (1.0f - exp(-d / (4.5f * sc)) * 0.42f); }\n"
"            if (d <= 2.5f * sc) {\n"
"                float2 cuv = clamp((pf - float2(x0, y0)) / max(float2(cw, ch), 1.0f), 0.0f, 1.0f);\n"
"                float3 cs = g_sample_fit(camY[ci], camUV[ci], samp, cuv, u.cam_ar[ci], cw / max(1.0f, ch), u.fit_mode, rgb, ((u.hdr_mask >> ci) & 1u) != 0u);\n"
"                float ba = smoothstep(-3.0f * sc, -1.0f * sc, d) * (1.0f - smoothstep(0.5f * sc, 2.5f * sc, d));\n"
"                float fa = 1.0f - smoothstep(-0.75f, 0.75f, d);\n"
"                rgb = mix(rgb, cs, fa);\n"
"                rgb = mix(rgb, bcols[ci], ba * 0.92f);\n"
"            }\n"
"        }\n"
"    } else {\n"
"        // Mode 0: Exact Centered NxM Multi-Cam Grid (2..9 VideoToolbox IOSurfaces)\n"
"        if (px >= u.off_x && py >= u.off_y) {\n"
"            uint lx = px - u.off_x;\n"
"            uint ly = py - u.off_y;\n"
"            uint sx = u.cell_w + u.gap;\n"
"            uint sy = u.cell_h + u.gap;\n"
"            uint c = lx / max(1u, sx);\n"
"            uint r = ly / max(1u, sy);\n"
"            uint rx = lx % max(1u, sx);\n"
"            uint ry = ly % max(1u, sy);\n"
"            if (c < u.cols && r < u.rows && rx < u.cell_w && ry < u.cell_h) {\n"
"                uint idx = r * u.cols + c;\n"
"                if (idx < u.n_cams && idx < 9u) {\n"
"                    float2 cuv = (float2(float(rx), float(ry)) + 0.5f) / float2(float(u.cell_w), float(u.cell_h));\n"
"                    float cell_ar = float(u.cell_w) / max(1.0f, float(u.cell_h));\n"
"                    rgb = g_sample_fit(camY[idx], camUV[idx], samp, cuv, u.cam_ar[idx], cell_ar, u.fit_mode, rgb, ((u.hdr_mask >> idx) & 1u) != 0u);\n"
"                }\n"
"            }\n"
"        }\n"
"    }\n"
"    if (u.has_title != 0u && u.ti_w > 1u && u.ti_h > 1u) {\n"
"        float sc = max(1.0f, float(u.dst_h) / 720.0f);\n"
"        float tx = (float(u.dst_w) - float(u.ti_w)) * 0.5f;\n"
"        float ty = 14.0f * sc;\n"
"        if (pf.x >= tx && pf.x < tx + float(u.ti_w) && pf.y >= ty && pf.y < ty + float(u.ti_h)) {\n"
"            float2 tuv = (pf - float2(tx, ty)) / float2(float(u.ti_w), float(u.ti_h));\n"
"            float4 tc = titleTex.sample(samp, tuv);\n"
"            rgb = clamp(rgb * (1.0f - tc.a) + tc.rgb, 0.0f, 1.0f);\n"
"        }\n"
"    }\n"
"    return g_rgb_to_nv12(rgb, ((u.hdr_mask >> 16u) & 1u) != 0u);\n"
"}\n"
"kernel void xum_grid_nv12(\n"
"    array<texture2d<float, access::sample>, 9> camY  [[texture(0)]],\n"
"    array<texture2d<float, access::sample>, 9> camUV [[texture(9)]],\n"
"    texture2d<float, access::write> dstY  [[texture(18)]],\n"
"    texture2d<float, access::write> dstUV [[texture(19)]],\n"
"    texture2d<float, access::sample> titleTex [[texture(20)]],\n"
"    constant GridUni &u [[buffer(0)]],\n"
"    uint2 gid [[thread_position_in_grid]]) {\n"
"    uint x0 = gid.x * 2u, y0 = gid.y * 2u;\n"
"    if (x0 >= u.dst_w || y0 >= u.dst_h) return;\n"
"    constexpr sampler samp(coord::normalized, address::clamp_to_edge, filter::linear);\n"
"    uint x1 = min(x0 + 1u, u.dst_w - 1u), y1 = min(y0 + 1u, u.dst_h - 1u);\n"
"    float3 p00 = eval_grid_px(x0, y0, camY, camUV, titleTex, samp, u);\n"
"    float3 p10 = eval_grid_px(x1, y0, camY, camUV, titleTex, samp, u);\n"
"    float3 p01 = eval_grid_px(x0, y1, camY, camUV, titleTex, samp, u);\n"
"    float3 p11 = eval_grid_px(x1, y1, camY, camUV, titleTex, samp, u);\n"
"    dstY.write(float4(p00.x, 0.0f, 0.0f, 1.0f), uint2(x0, y0));\n"
"    if (x0 + 1u < u.dst_w) dstY.write(float4(p10.x, 0.0f, 0.0f, 1.0f), uint2(x1, y0));\n"
"    if (y0 + 1u < u.dst_h) dstY.write(float4(p01.x, 0.0f, 0.0f, 1.0f), uint2(x0, y1));\n"
"    if (x0 + 1u < u.dst_w && y0 + 1u < u.dst_h) dstY.write(float4(p11.x, 0.0f, 0.0f, 1.0f), uint2(x1, y1));\n"
"    float2 avg = (p00.yz + p10.yz + p01.yz + p11.yz) * 0.25f;\n"
"    dstUV.write(float4(avg.x, avg.y, 0.0f, 1.0f), gid);\n"
"}\n";

typedef struct {
    int32_t dst_codec, dst_hdr, dst_w, dst_h, timescale, bitrate_bps, gop;
    float quality;
    XumGridUniforms uni;
    XumGridSlot slots[XUM_GRID_MAX_CAMS];
    int n_cams;

    id<MTLDevice> mtl_device;
    id<MTLCommandQueue> mtl_queue;
    id<MTLComputePipelineState> mtl_pso;
    id<MTLTexture> dummy_y, dummy_uv, dummy_rgba;
    id<MTLTexture> title_tex;
    CVMetalTextureCacheRef tex_cache;
    CVPixelBufferPoolRef dst_pool;
    VTCompressionSessionRef enc_session;
    dispatch_queue_t enc_serial_q;
    dispatch_semaphore_t in_flight_sem;

    FILE *out_fp;
    int64_t out_offset;
    uint8_t *extradata;
    int32_t extradata_len;
    XumGridSample *samples;
    int64_t sample_count, sample_cap;
    pthread_mutex_t out_lock;

    int64_t frames_composed;
    int64_t zero_copy_frames;
    int32_t last_err;
} XumGridPipe;

static void grid_slot_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                         VTDecodeInfoFlags infoFlags, CVImageBufferRef imageBuffer,
                         CMTime pts, CMTime duration) {
    (void)sourceFrameRefCon; (void)infoFlags;
    XumGridSlot *s = (XumGridSlot *)refCon;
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
        XumGridFrame *nq = (XumGridFrame *)realloc(s->q, (size_t)ncap * sizeof(XumGridFrame));
        if (nq) { s->q = nq; s->q_cap = ncap; }
    }
    if (s->q_len < s->q_cap) {
        s->q[s->q_len++] = (XumGridFrame){ .pb = pb, .pts = pts_v, .duration = dur_v };
        pthread_cond_signal(&s->cond);
    } else {
        CVPixelBufferRelease(pb);
        if (s->inflight_held > 0) s->inflight_held--;
        pthread_mutex_unlock(&s->lock);
        dispatch_semaphore_signal(s->sem);
        return;
    }
    pthread_mutex_unlock(&s->lock);
}

static void grid_slot_destroy(XumGridSlot *s) {
    if (!s->active) return;
    if (s->session) {
        VTDecompressionSessionWaitForAsynchronousFrames(s->session);
        VTDecompressionSessionInvalidate(s->session);
        CFRelease(s->session);
        s->session = NULL;
    }
    if (s->fmt) { CFRelease(s->fmt); s->fmt = NULL; }
    for (int i = 0; i < s->q_len; i++) {
        if (s->q[i].pb) CVPixelBufferRelease(s->q[i].pb);
    }
    free(s->q); s->q = NULL; s->q_len = 0;
    if (s->last_pb) { CVPixelBufferRelease(s->last_pb); s->last_pb = NULL; }
    while (s->inflight_held > 0) {
        dispatch_semaphore_signal(s->sem);
        s->inflight_held--;
    }
    pthread_cond_destroy(&s->cond);
    pthread_mutex_destroy(&s->lock);
    s->sem = nil;
    s->active = 0;
}

static CVPixelBufferRef grid_slot_pop(XumGridSlot *s) {
    pthread_mutex_lock(&s->lock);
    while (s->q_len <= s->reorder_depth && !s->flushed) {
        pthread_cond_wait(&s->cond, &s->lock);
    }
    if (s->q_len == 0) {
        pthread_mutex_unlock(&s->lock);
        if (s->last_pb) { CVPixelBufferRetain(s->last_pb); return s->last_pb; }
        return NULL;
    }
    int best = 0;
    for (int i = 1; i < s->q_len; i++) {
        if (s->q[i].pts < s->q[best].pts) best = i;
    }
    CVPixelBufferRef pb = s->q[best].pb;
    s->q[best] = s->q[s->q_len - 1];
    s->q_len--;
    if (s->inflight_held > 0) s->inflight_held--;
    if (s->last_pb) CVPixelBufferRelease(s->last_pb);
    s->last_pb = pb;
    CVPixelBufferRetain(s->last_pb);
    pthread_mutex_unlock(&s->lock);
    dispatch_semaphore_signal(s->sem);
    return pb;
}

static void grid_enc_cb(void *refCon, void *frameRef, OSStatus status, VTEncodeInfoFlags flags, CMSampleBufferRef sbuf) {
    (void)frameRef; (void)flags;
    XumGridPipe *g = (XumGridPipe *)refCon;
    if (!g || status != noErr || !sbuf) {
        if (g && status != noErr) g->last_err = (int32_t)status;
        return;
    }
    CMBlockBufferRef bb = CMSampleBufferGetDataBuffer(sbuf);
    if (!bb) return;
    size_t total_len = CMBlockBufferGetDataLength(bb);
    if (total_len == 0) return;

    CMTime cm_pts = CMSampleBufferGetPresentationTimeStamp(sbuf);
    CMTime cm_dts = CMSampleBufferGetDecodeTimeStamp(sbuf);
    CMTime cm_dur = CMSampleBufferGetDuration(sbuf);
    int64_t pts = CMTIME_IS_VALID(cm_pts) ? cm_pts.value : 0;
    int64_t dts = CMTIME_IS_VALID(cm_dts) ? cm_dts.value : pts;
    int64_t dur = CMTIME_IS_VALID(cm_dur) ? cm_dur.value : 0;
    int32_t is_key = 1;
    CFArrayRef atts = CMSampleBufferGetSampleAttachmentsArray(sbuf, false);
    if (atts && CFArrayGetCount(atts) > 0) {
        CFDictionaryRef dict = (CFDictionaryRef)CFArrayGetValueAtIndex(atts, 0);
        if (dict && CFDictionaryContainsKey(dict, kCMSampleAttachmentKey_NotSync)) {
            CFBooleanRef ns = (CFBooleanRef)CFDictionaryGetValue(dict, kCMSampleAttachmentKey_NotSync);
            if (ns && CFBooleanGetValue(ns)) is_key = 0;
        }
    }

    pthread_mutex_lock(&g->out_lock);
    CMFormatDescriptionRef fmt = CMSampleBufferGetFormatDescription(sbuf);
    if (fmt && g->extradata == NULL && g->dst_codec != XUM_CODEC_PRORES) {
        CFDictionaryRef atoms = (CFDictionaryRef)CMFormatDescriptionGetExtension(
            fmt, kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms);
        if (atoms) {
            CFStringRef key = (g->dst_codec == XUM_CODEC_HEVC) ? CFSTR("hvcC") : CFSTR("avcC");
            CFDataRef data = (CFDataRef)CFDictionaryGetValue(atoms, key);
            if (data) {
                CFIndex len = CFDataGetLength(data);
                if (len > 0) {
                    g->extradata = (uint8_t *)malloc((size_t)len);
                    if (g->extradata) {
                        memcpy(g->extradata, CFDataGetBytePtr(data), (size_t)len);
                        g->extradata_len = (int32_t)len;
                    }
                }
            }
        }
    }
    int64_t start_off = g->out_offset;
    char *dp = NULL;
    size_t at_len = 0;
    OSStatus bst = CMBlockBufferGetDataPointer(bb, 0, &at_len, &total_len, &dp);
    if (bst == kCMBlockBufferNoErr && dp && at_len == total_len) {
        fwrite(dp, 1, total_len, g->out_fp);
    } else {
        uint8_t *tmp = (uint8_t *)malloc(total_len);
        if (tmp) {
            CMBlockBufferCopyDataBytes(bb, 0, total_len, tmp);
            fwrite(tmp, 1, total_len, g->out_fp);
            free(tmp);
        }
    }
    g->out_offset += (int64_t)total_len;
    if (g->sample_count >= g->sample_cap) {
        int64_t ncap = (g->sample_cap == 0) ? 1024 : (g->sample_cap * 2);
        XumGridSample *ns = (XumGridSample *)realloc(g->samples, (size_t)ncap * sizeof(XumGridSample));
        if (ns) { g->samples = ns; g->sample_cap = ncap; }
    }
    if (g->sample_count < g->sample_cap) {
        g->samples[g->sample_count++] = (XumGridSample){
            .offset = start_off, .size = (int64_t)total_len,
            .pts = pts, .dts = dts, .duration = dur, .is_key = is_key
        };
    }
    pthread_mutex_unlock(&g->out_lock);
}

void *xum_grid_create(int64_t dst_codec, int64_t dst_w, int64_t dst_h,
                      int64_t mode, int64_t cols, int64_t rows,
                      int64_t cell_w, int64_t cell_h, int64_t off_x, int64_t off_y,
                      int64_t gap, float radius,
                      int64_t timescale, int64_t bitrate_bps, int64_t gop,
                      float quality, const char *out_vdat_path) {
    if (!out_vdat_path || dst_w <= 0 || dst_h <= 0) return NULL;
    @autoreleasepool {
        XumGridPipe *g = (XumGridPipe *)calloc(1, sizeof(XumGridPipe));
        if (!g) return NULL;
        g->dst_hdr = (int32_t)((dst_codec >> 8) & 3);
        g->dst_codec = (int32_t)(dst_codec & 0xFF);
        g->dst_w = (int32_t)dst_w;
        g->dst_h = (int32_t)dst_h;
        g->timescale = (int32_t)(timescale > 0 ? timescale : 30000);
        g->bitrate_bps = (int32_t)bitrate_bps;
        g->gop = (int32_t)(gop > 0 ? gop : 60);
        g->quality = quality;
        g->uni.dst_w = (uint32_t)dst_w;
        g->uni.dst_h = (uint32_t)dst_h;
        g->uni.mode = (uint32_t)(mode & 0xFF);
        g->uni.fit_mode = (uint32_t)((mode >> 8) & 3);
        if (g->dst_hdr > 0) g->uni.hdr_mask |= (1u << 16u);
        for (int i = 0; i < 12; i++) g->uni.cam_ar[i] = 16.0f / 9.0f;
        g->uni.cols = (uint32_t)(cols > 0 ? cols : 1);
        g->uni.rows = (uint32_t)(rows > 0 ? rows : 1);
        g->uni.cell_w = (uint32_t)(cell_w > 0 ? cell_w : dst_w);
        g->uni.cell_h = (uint32_t)(cell_h > 0 ? cell_h : dst_h);
        g->uni.off_x = (uint32_t)(off_x > 0 ? off_x : 0);
        g->uni.off_y = (uint32_t)(off_y > 0 ? off_y : 0);
        g->uni.gap = (uint32_t)(gap >= 0 ? gap : 0);
        g->uni.radius = radius;
        pthread_mutex_init(&g->out_lock, NULL);

        g->out_fp = fopen(out_vdat_path, "wb");
        if (!g->out_fp) { pthread_mutex_destroy(&g->out_lock); free(g); return NULL; }
        setvbuf(g->out_fp, NULL, _IOFBF, 1024 * 1024);

        g->mtl_device = MTLCreateSystemDefaultDevice();
        if (!g->mtl_device) { fclose(g->out_fp); pthread_mutex_destroy(&g->out_lock); free(g); return NULL; }
        g->mtl_queue = [g->mtl_device newCommandQueue];
        g->mtl_pso = xum_compile_cached_pso(g->mtl_device, XUM_GRID_MSL, (int64_t)strlen(XUM_GRID_MSL), "xum_grid_nv12", NULL, 0);
        if (!g->mtl_pso) { fclose(g->out_fp); pthread_mutex_destroy(&g->out_lock); free(g); return NULL; }

        MTLTextureDescriptor *dy = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatR8Unorm width:2 height:2 mipmapped:NO];
        dy.usage = MTLTextureUsageShaderRead;
        g->dummy_y = [g->mtl_device newTextureWithDescriptor:dy];
        uint8_t zy[4] = {16, 16, 16, 16};
        [g->dummy_y replaceRegion:MTLRegionMake2D(0, 0, 2, 2) mipmapLevel:0 withBytes:zy bytesPerRow:2];

        MTLTextureDescriptor *duv = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRG8Unorm width:2 height:2 mipmapped:NO];
        duv.usage = MTLTextureUsageShaderRead;
        g->dummy_uv = [g->mtl_device newTextureWithDescriptor:duv];
        uint8_t zuv[8] = {128, 128, 128, 128, 128, 128, 128, 128};
        [g->dummy_uv replaceRegion:MTLRegionMake2D(0, 0, 2, 2) mipmapLevel:0 withBytes:zuv bytesPerRow:4];

        MTLTextureDescriptor *dr = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm width:1 height:1 mipmapped:NO];
        dr.usage = MTLTextureUsageShaderRead;
        g->dummy_rgba = [g->mtl_device newTextureWithDescriptor:dr];
        uint8_t zr[4] = {0, 0, 0, 0};
        [g->dummy_rgba replaceRegion:MTLRegionMake2D(0, 0, 1, 1) mipmapLevel:0 withBytes:zr bytesPerRow:4];

        if (CVMetalTextureCacheCreate(kCFAllocatorDefault, NULL, g->mtl_device, NULL, &g->tex_cache) != kCVReturnSuccess) {
            fclose(g->out_fp); pthread_mutex_destroy(&g->out_lock); free(g); return NULL;
        }
        NSDictionary *poolAttrs = @{ (__bridge NSString *)kCVPixelBufferPoolMinimumBufferCountKey : @8 };
        OSType dst_pixfmt = (g->dst_hdr > 0)
            ? kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange
            : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
        NSDictionary *pbAttrs = @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(dst_pixfmt),
            (__bridge NSString *)kCVPixelBufferWidthKey : @(g->dst_w),
            (__bridge NSString *)kCVPixelBufferHeightKey : @(g->dst_h),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
            (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
        };
        if (CVPixelBufferPoolCreate(kCFAllocatorDefault, (__bridge CFDictionaryRef)poolAttrs,
                                    (__bridge CFDictionaryRef)pbAttrs, &g->dst_pool) != kCVReturnSuccess) {
            CFRelease(g->tex_cache); fclose(g->out_fp); pthread_mutex_destroy(&g->out_lock); free(g); return NULL;
        }

        CMVideoCodecType enc_ct = (g->dst_codec == XUM_CODEC_H264) ? kCMVideoCodecType_H264
                                : (g->dst_codec == XUM_CODEC_PRORES) ? kCMVideoCodecType_AppleProRes422
                                : kCMVideoCodecType_HEVC;
        NSDictionary *encSpec = @{
            (__bridge NSString *)kVTVideoEncoderSpecification_EnableHardwareAcceleratedVideoEncoder : @YES
        };
        OSStatus est = VTCompressionSessionCreate(
            kCFAllocatorDefault, g->dst_w, g->dst_h, enc_ct,
            (__bridge CFDictionaryRef)encSpec, NULL, kCFAllocatorDefault,
            grid_enc_cb, g, &g->enc_session);
        if (est != noErr || !g->enc_session) {
            CVPixelBufferPoolRelease(g->dst_pool); CFRelease(g->tex_cache);
            fclose(g->out_fp); pthread_mutex_destroy(&g->out_lock); free(g); return NULL;
        }
        VTSessionSetProperty(g->enc_session, kVTCompressionPropertyKey_RealTime, kCFBooleanFalse);
        VTSessionSetProperty(g->enc_session, kVTCompressionPropertyKey_AllowFrameReordering, kCFBooleanFalse);
        int32_t gop_v = g->gop;
        CFNumberRef gRef = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &gop_v);
        VTSessionSetProperty(g->enc_session, kVTCompressionPropertyKey_MaxKeyFrameInterval, gRef);
        CFRelease(gRef);
        if (g->bitrate_bps > 0) {
            int32_t br = g->bitrate_bps;
            CFNumberRef brRef = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &br);
            VTSessionSetProperty(g->enc_session, kVTCompressionPropertyKey_AverageBitRate, brRef);
            CFRelease(brRef);
        } else {
            float q = (g->quality > 0.01f && g->quality <= 1.0f) ? g->quality : 0.70f;
            CFNumberRef qRef = CFNumberCreate(kCFAllocatorDefault, kCFNumberFloat32Type, &q);
            VTSessionSetProperty(g->enc_session, kVTCompressionPropertyKey_Quality, qRef);
            CFRelease(qRef);
        }
        if (g->dst_hdr > 0) {
            if (g->dst_codec == XUM_CODEC_HEVC) {
                VTSessionSetProperty(g->enc_session, kVTCompressionPropertyKey_ProfileLevel, kVTProfileLevel_HEVC_Main10_AutoLevel);
            }
            VTSessionSetProperty(g->enc_session, kVTCompressionPropertyKey_ColorPrimaries, kCVImageBufferColorPrimaries_ITU_R_2020);
            VTSessionSetProperty(g->enc_session, kVTCompressionPropertyKey_TransferFunction,
                                 (g->dst_hdr == 2) ? kCVImageBufferTransferFunction_ITU_R_2100_HLG : kCVImageBufferTransferFunction_SMPTE_ST_2084_PQ);
            VTSessionSetProperty(g->enc_session, kVTCompressionPropertyKey_YCbCrMatrix, kCVImageBufferYCbCrMatrix_ITU_R_2020);
        } else {
            VTSessionSetProperty(g->enc_session, kVTCompressionPropertyKey_ColorPrimaries, kCVImageBufferColorPrimaries_ITU_R_709_2);
            VTSessionSetProperty(g->enc_session, kVTCompressionPropertyKey_TransferFunction, kCVImageBufferTransferFunction_ITU_R_709_2);
            VTSessionSetProperty(g->enc_session, kVTCompressionPropertyKey_YCbCrMatrix, kCVImageBufferYCbCrMatrix_ITU_R_709_2);
        }
        VTCompressionSessionPrepareToEncodeFrames(g->enc_session);
        g->enc_serial_q = dispatch_queue_create("xum.grid.enc", DISPATCH_QUEUE_SERIAL);
        g->in_flight_sem = dispatch_semaphore_create(6);
        return (void *)g;
    }
}

int64_t xum_grid_add_cam(void *handle, int64_t idx, int64_t codec, int64_t w, int64_t h,
                         const uint8_t *ed, int64_t ed_len, int64_t has_bf) {
    XumGridPipe *g = (XumGridPipe *)handle;
    if (!g || idx < 0 || idx >= XUM_GRID_MAX_CAMS) return -1;
    @autoreleasepool {
        XumGridSlot *s = &g->slots[idx];
        pthread_mutex_init(&s->lock, NULL);
        pthread_cond_init(&s->cond, NULL);
        s->sem = dispatch_semaphore_create(10);
        s->reorder_depth = has_bf ? 5 : 0;
        s->p010 = (int)((codec >> 8) & 1);
        int32_t raw_codec = (int32_t)(codec & 0xFF);
        s->fmt = make_format_desc(raw_codec, (int32_t)w, (int32_t)h, ed, (int32_t)ed_len);
        if (!s->fmt) {
            pthread_cond_destroy(&s->cond);
            pthread_mutex_destroy(&s->lock);
            s->sem = nil;
            return -2;
        }
        NSDictionary *spec = @{
            (__bridge NSString *)kVTVideoDecoderSpecification_EnableHardwareAcceleratedVideoDecoder : @YES
        };
        OSType src_pf = s->p010
            ? kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange
            : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
        NSDictionary *dst = @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(src_pf),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
            (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
        };
        VTDecompressionOutputCallbackRecord cb = { grid_slot_cb, s };
        OSStatus st = VTDecompressionSessionCreate(
            kCFAllocatorDefault, s->fmt, (__bridge CFDictionaryRef)spec,
            (__bridge CFDictionaryRef)dst, &cb, &s->session);
        if (st != noErr || !s->session) {
            CFRelease(s->fmt); s->fmt = NULL;
            pthread_cond_destroy(&s->cond);
            pthread_mutex_destroy(&s->lock);
            s->sem = nil;
            return -3;
        }
        VTSessionSetProperty(s->session, kVTDecompressionPropertyKey_RealTime, kCFBooleanFalse);
        s->active = 1;
        if (s->p010) g->uni.hdr_mask |= (1u << (uint32_t)idx);
        if (w > 0 && h > 0) g->uni.cam_ar[idx] = (float)w / (float)h;
        if ((int)idx + 1 > g->n_cams) {
            g->n_cams = (int)idx + 1;
            g->uni.n_cams = (uint32_t)g->n_cams;
        }
        return 0;
    }
}

int64_t xum_grid_set_title(void *handle, const char *title) {
    XumGridPipe *g = (XumGridPipe *)handle;
    if (!g || !g->mtl_device) return -1;
    @autoreleasepool {
        g->title_tex = nil;
        g->uni.has_title = 0; g->uni.ti_w = 0; g->uni.ti_h = 0;
        if (title && title[0]) {
            g->title_tex = render_dual_badge_texture(g->mtl_device, title, g->dst_h, 0.22, 0.78, 0.98, 1, &g->uni.ti_w, &g->uni.ti_h);
            if (g->title_tex && g->uni.ti_w > 0) g->uni.has_title = 1;
        }
        return 0;
    }
}

int64_t xum_grid_feed(void *handle, int64_t idx, const uint8_t *pkt, int64_t sz,
                      int64_t pts, int64_t dts, int64_t dur, int64_t ts) {
    XumGridPipe *g = (XumGridPipe *)handle;
    if (!g || idx < 0 || idx >= XUM_GRID_MAX_CAMS || !pkt || sz <= 0) return -1;
    XumGridSlot *s = &g->slots[idx];
    if (!s->active || !s->session) return -2;
    dispatch_semaphore_wait(s->sem, DISPATCH_TIME_FOREVER);
    pthread_mutex_lock(&s->lock);
    s->inflight_held++;
    pthread_mutex_unlock(&s->lock);

    CMBlockBufferRef bb = NULL;
    OSStatus st = CMBlockBufferCreateWithMemoryBlock(
        kCFAllocatorDefault, NULL, (size_t)sz, kCFAllocatorDefault, NULL, 0, (size_t)sz, 0, &bb);
    if (st != kCMBlockBufferNoErr || !bb) {
        pthread_mutex_lock(&s->lock); if (s->inflight_held > 0) s->inflight_held--; pthread_mutex_unlock(&s->lock);
        dispatch_semaphore_signal(s->sem);
        return -3;
    }
    CMBlockBufferReplaceDataBytes(pkt, bb, 0, (size_t)sz);
    int32_t tscale = (ts > 0) ? (int32_t)ts : 90000;
    CMSampleTimingInfo timing = {
        .duration = (dur > 0) ? CMTimeMake(dur, tscale) : kCMTimeInvalid,
        .presentationTimeStamp = CMTimeMake(pts, tscale),
        .decodeTimeStamp = CMTimeMake(dts, tscale)
    };
    size_t sample_sz = (size_t)sz;
    CMSampleBufferRef sbuf = NULL;
    st = CMSampleBufferCreateReady(kCFAllocatorDefault, bb, s->fmt, 1, 1, &timing, 1, &sample_sz, &sbuf);
    CFRelease(bb);
    if (st != noErr || !sbuf) {
        pthread_mutex_lock(&s->lock); if (s->inflight_held > 0) s->inflight_held--; pthread_mutex_unlock(&s->lock);
        dispatch_semaphore_signal(s->sem);
        return -4;
    }
    VTDecodeFrameFlags fl = kVTDecodeFrame_EnableAsynchronousDecompression | kVTDecodeFrame_EnableTemporalProcessing;
    VTDecodeInfoFlags ofl = 0;
    st = VTDecompressionSessionDecodeFrame(s->session, sbuf, fl, NULL, &ofl);
    CFRelease(sbuf);
    if (st != noErr) {
        pthread_mutex_lock(&s->lock); if (s->inflight_held > 0) s->inflight_held--; pthread_mutex_unlock(&s->lock);
        dispatch_semaphore_signal(s->sem);
        return (int64_t)st;
    }
    return 0;
}

int64_t xum_grid_flush_dec(void *handle, int64_t idx) {
    XumGridPipe *g = (XumGridPipe *)handle;
    if (!g || idx < 0 || idx >= XUM_GRID_MAX_CAMS) return -1;
    XumGridSlot *s = &g->slots[idx];
    if (!s->active) return 0;
    if (s->session) VTDecompressionSessionWaitForAsynchronousFrames(s->session);
    pthread_mutex_lock(&s->lock);
    s->flushed = 1;
    pthread_cond_broadcast(&s->cond);
    pthread_mutex_unlock(&s->lock);
    return 0;
}

int64_t xum_grid_step(void *handle, int64_t out_pts, int64_t out_dur) {
    XumGridPipe *g = (XumGridPipe *)handle;
    if (!g || g->n_cams <= 0) return -1;
    @autoreleasepool {
        CVPixelBufferRef pbs[XUM_GRID_MAX_CAMS] = {0};
        for (int i = 0; i < g->n_cams; i++) {
            pbs[i] = grid_slot_pop(&g->slots[i]);
            if (!pbs[i]) {
                for (int k = 0; k < i; k++) if (pbs[k]) CVPixelBufferRelease(pbs[k]);
                return 1; // clean EOF
            }
        }

        dispatch_semaphore_wait(g->in_flight_sem, DISPATCH_TIME_FOREVER);
        CVPixelBufferRef dstPB = NULL;
        if (CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, g->dst_pool, &dstPB) != kCVReturnSuccess || !dstPB) {
            for (int i = 0; i < g->n_cams; i++) CVPixelBufferRelease(pbs[i]);
            dispatch_semaphore_signal(g->in_flight_sem);
            return -2;
        }

        CVMetalTextureRef cYRef[XUM_GRID_MAX_CAMS] = {0};
        CVMetalTextureRef cUVRef[XUM_GRID_MAX_CAMS] = {0};
        id<MTLTexture> texY[XUM_GRID_MAX_CAMS];
        id<MTLTexture> texUV[XUM_GRID_MAX_CAMS];
        for (int i = 0; i < XUM_GRID_MAX_CAMS; i++) {
            texY[i] = g->dummy_y;
            texUV[i] = g->dummy_uv;
            if (i < g->n_cams && pbs[i]) {
                MTLPixelFormat syf = g->slots[i].p010 ? MTLPixelFormatR16Unorm : MTLPixelFormatR8Unorm;
                MTLPixelFormat suvf = g->slots[i].p010 ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
                CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, g->tex_cache, pbs[i], NULL, syf,
                    CVPixelBufferGetWidthOfPlane(pbs[i], 0), CVPixelBufferGetHeightOfPlane(pbs[i], 0), 0, &cYRef[i]);
                CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, g->tex_cache, pbs[i], NULL, suvf,
                    CVPixelBufferGetWidthOfPlane(pbs[i], 1), CVPixelBufferGetHeightOfPlane(pbs[i], 1), 1, &cUVRef[i]);
                if (cYRef[i]) texY[i] = CVMetalTextureGetTexture(cYRef[i]);
                if (cUVRef[i]) texUV[i] = CVMetalTextureGetTexture(cUVRef[i]);
            }
        }

        CVMetalTextureRef dYRef = NULL, dUVRef = NULL;
        uint32_t dw = (uint32_t)g->dst_w, dh = (uint32_t)g->dst_h;
        MTLPixelFormat dyf = (g->dst_hdr > 0) ? MTLPixelFormatR16Unorm : MTLPixelFormatR8Unorm;
        MTLPixelFormat duvf = (g->dst_hdr > 0) ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
        if (CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, g->tex_cache, dstPB, NULL, dyf, dw, dh, 0, &dYRef) != kCVReturnSuccess ||
            CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, g->tex_cache, dstPB, NULL, duvf, dw / 2, dh / 2, 1, &dUVRef) != kCVReturnSuccess) {
            for (int i = 0; i < g->n_cams; i++) {
                if (cYRef[i]) CFRelease(cYRef[i]);
                if (cUVRef[i]) CFRelease(cUVRef[i]);
                CVPixelBufferRelease(pbs[i]);
            }
            if (dYRef) CFRelease(dYRef); if (dUVRef) CFRelease(dUVRef);
            CVPixelBufferRelease(dstPB);
            dispatch_semaphore_signal(g->in_flight_sem);
            return -3;
        }

        XumGridUniforms u = g->uni;
        id<MTLCommandBuffer> cmd = [g->mtl_queue commandBuffer];
        id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
        [enc setComputePipelineState:g->mtl_pso];
        for (int i = 0; i < XUM_GRID_MAX_CAMS; i++) {
            [enc setTexture:texY[i] atIndex:(NSUInteger)i];
            [enc setTexture:texUV[i] atIndex:(NSUInteger)(9 + i)];
        }
        [enc setTexture:CVMetalTextureGetTexture(dYRef) atIndex:18];
        [enc setTexture:CVMetalTextureGetTexture(dUVRef) atIndex:19];
        [enc setTexture:(g->title_tex ? g->title_tex : g->dummy_rgba) atIndex:20];
        [enc setBytes:&u length:sizeof(u) atIndex:0];
        [enc dispatchThreads:MTLSizeMake((dw + 1) / 2, (dh + 1) / 2, 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
        [enc endEncoding];

        // Copy raw CF/CV handles into a small heap array for clean ARC block release
        typedef struct {
            int n;
            CVMetalTextureRef cy[XUM_GRID_MAX_CAMS];
            CVMetalTextureRef cuv[XUM_GRID_MAX_CAMS];
            CVPixelBufferRef pbs[XUM_GRID_MAX_CAMS];
            CVMetalTextureRef dy, duv;
        } XumGridHold;
        XumGridHold *hold = (XumGridHold *)malloc(sizeof(XumGridHold));
        hold->n = g->n_cams;
        hold->dy = dYRef; hold->duv = dUVRef;
        for (int i = 0; i < XUM_GRID_MAX_CAMS; i++) {
            hold->cy[i] = cYRef[i];
            hold->cuv[i] = cUVRef[i];
            hold->pbs[i] = pbs[i];
        }

        [cmd addCompletedHandler:^(id<MTLCommandBuffer> cb) {
            for (int i = 0; i < hold->n; i++) {
                if (hold->cy[i]) CFRelease(hold->cy[i]);
                if (hold->cuv[i]) CFRelease(hold->cuv[i]);
                if (hold->pbs[i]) CVPixelBufferRelease(hold->pbs[i]);
            }
            if (hold->dy) CFRelease(hold->dy);
            if (hold->duv) CFRelease(hold->duv);
            free(hold);

            if (cb.status != MTLCommandBufferStatusCompleted) {
                g->last_err = -11;
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(g->in_flight_sem);
                return;
            }
            dispatch_async(g->enc_serial_q, ^{
                g->frames_composed++;
                g->zero_copy_frames++;
                CMTime cm_pts = CMTimeMake(out_pts, g->timescale);
                CMTime cm_dur = (out_dur > 0) ? CMTimeMake(out_dur, g->timescale) : kCMTimeInvalid;
                VTEncodeInfoFlags efl = 0;
                OSStatus est = VTCompressionSessionEncodeFrame(g->enc_session, dstPB, cm_pts, cm_dur, NULL, NULL, &efl);
                if (est != noErr) g->last_err = (int32_t)est;
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(g->in_flight_sem);
            });
        }];
        [cmd commit];
        return (int64_t)g->last_err;
    }
}

int64_t xum_grid_finish(void *handle) {
    XumGridPipe *g = (XumGridPipe *)handle;
    if (!g) return -1;
    @autoreleasepool {
        if (g->in_flight_sem) {
            for (int i = 0; i < 6; i++) dispatch_semaphore_wait(g->in_flight_sem, DISPATCH_TIME_FOREVER);
            for (int i = 0; i < 6; i++) dispatch_semaphore_signal(g->in_flight_sem);
        }
        if (g->enc_serial_q) dispatch_sync(g->enc_serial_q, ^{});
        if (g->enc_session) VTCompressionSessionCompleteFrames(g->enc_session, kCMTimeInvalid);
        if (g->out_fp) { fflush(g->out_fp); fclose(g->out_fp); g->out_fp = NULL; }
        if (g->tex_cache) CVMetalTextureCacheFlush(g->tex_cache, 0);
        return (int64_t)g->last_err;
    }
}

int64_t xum_grid_extra_len(void *handle) {
    XumGridPipe *g = (XumGridPipe *)handle;
    return g ? (int64_t)g->extradata_len : 0;
}

int64_t xum_grid_extra_copy(void *handle, uint8_t *dst, int64_t cap) {
    XumGridPipe *g = (XumGridPipe *)handle;
    if (!g || !dst || !g->extradata || g->extradata_len <= 0 || cap < g->extradata_len) return -1;
    memcpy(dst, g->extradata, (size_t)g->extradata_len);
    return (int64_t)g->extradata_len;
}

int64_t xum_grid_sample_count(void *handle) {
    XumGridPipe *g = (XumGridPipe *)handle;
    return g ? g->sample_count : 0;
}

int64_t xum_grid_sample_field(void *handle, int64_t idx, int64_t field) {
    XumGridPipe *g = (XumGridPipe *)handle;
    if (!g || idx < 0 || idx >= g->sample_count) return 0;
    XumGridSample s = g->samples[idx];
    if (field == 0) return s.offset;
    if (field == 1) return s.size;
    if (field == 2) return s.pts;
    if (field == 3) return s.dts;
    if (field == 4) return s.duration;
    return s.is_key;
}

int64_t xum_grid_stat(void *handle, int64_t key) {
    XumGridPipe *g = (XumGridPipe *)handle;
    if (!g) return 0;
    if (key == 0) return g->frames_composed;
    if (key == 1) return g->zero_copy_frames;
    return (int64_t)g->last_err;
}

void xum_grid_destroy(void *handle) {
    XumGridPipe *g = (XumGridPipe *)handle;
    if (!g) return;
    @autoreleasepool {
        for (int i = 0; i < XUM_GRID_MAX_CAMS; i++) grid_slot_destroy(&g->slots[i]);
        if (g->enc_session) { VTCompressionSessionInvalidate(g->enc_session); CFRelease(g->enc_session); }
        if (g->dst_pool) CVPixelBufferPoolRelease(g->dst_pool);
        if (g->tex_cache) CFRelease(g->tex_cache);
        if (g->out_fp) fclose(g->out_fp);
        free(g->extradata);
        free(g->samples);
        pthread_mutex_destroy(&g->out_lock);
        g->enc_serial_q = nil; g->in_flight_sem = nil;
        g->dummy_y = nil; g->dummy_uv = nil; g->dummy_rgba = nil; g->title_tex = nil;
        g->mtl_pso = nil; g->mtl_queue = nil; g->mtl_device = nil;
        free(g);
    }
}
