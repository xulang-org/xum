// xum Apple Silicon Zero-Copy Hardware Media Bridge
// Pipeline: VideoToolbox HW Decode (IOSurface CVPixelBuffer)
//        -> CVMetalTextureCache Zero-Copy Bind (NV12 / 10-bit P010)
//        -> Pure-Xu Compiled Single-Pass Fused Metal Compute Shader
//        -> CVPixelBufferPool IOSurface Output -> VideoToolbox HW Encode
//
// Zero CPU-GPU pixel copies across the entire Decode -> Filter -> Encode loop.

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <VideoToolbox/VideoToolbox.h>
#import <CoreMedia/CoreMedia.h>
#import <CoreVideo/CoreVideo.h>
#import <IOSurface/IOSurface.h>
#import <CoreGraphics/CoreGraphics.h>
#import <CoreText/CoreText.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>
#include <dlfcn.h>
#include <mach/mach_time.h>

#include "xum_apple_internal.h"

// ===================== Optional Dynamic dlopen AV1 Plugin Bridge =====================
static XumAv1PluginApi g_av1;
static dispatch_once_t g_av1_once;

static void ensure_av1_plugin(void) {
    dispatch_once(&g_av1_once, ^{
        char sibling[1024] = {0};
        Dl_info dli;
        if (dladdr((void *)ensure_av1_plugin, &dli) && dli.dli_fname) {
            const char *slash = strrchr(dli.dli_fname, '/');
            if (slash) {
                size_t dlen = (size_t)(slash - dli.dli_fname);
                if (dlen + 32 < sizeof(sibling)) {
                    memcpy(sibling, dli.dli_fname, dlen);
                    snprintf(sibling + dlen, sizeof(sibling) - dlen, "/libxum_av1_plugin.dylib");
                }
            }
        }
        const char *env_p = getenv("XUM_AV1_LIB");
        const char *cands[6];
        int n = 0;
        if (env_p && env_p[0]) cands[n++] = env_p;
        if (sibling[0]) cands[n++] = sibling;
        cands[n++] = "native/libxum_av1_plugin.dylib";
        cands[n++] = "libxum_av1_plugin.dylib";
        cands[n++] = NULL;
        void *h = NULL;
        for (int i = 0; cands[i] != NULL; i++) {
            h = dlopen(cands[i], RTLD_NOW | RTLD_LOCAL);
            if (h) break;
        }
        if (!h) return;
        g_av1.enc_avail        = (fn_av1_avail)dlsym(h, "xum_av1_enc_available");
        g_av1.dec_avail        = (fn_av1_avail)dlsym(h, "xum_av1_dec_available");
        g_av1.enc_create       = (fn_av1_enc_create)dlsym(h, "xum_av1_enc_create");
        g_av1.enc_feed_nv12    = (fn_av1_enc_feed_nv12)dlsym(h, "xum_av1_enc_feed_nv12");
        g_av1.enc_feed_p010    = (fn_av1_enc_feed_p010)dlsym(h, "xum_av1_enc_feed_p010");
        g_av1.enc_flush        = (fn_av1_enc_flush)dlsym(h, "xum_av1_enc_flush");
        g_av1.enc_extra_len    = (fn_av1_enc_extra_len)dlsym(h, "xum_av1_enc_extradata_len");
        g_av1.enc_extra_copy   = (fn_av1_enc_extra_copy)dlsym(h, "xum_av1_enc_extradata_copy");
        g_av1.enc_sample_count = (fn_av1_enc_sample_count)dlsym(h, "xum_av1_enc_sample_count");
        g_av1.enc_sample_field = (fn_av1_enc_sample_field)dlsym(h, "xum_av1_enc_sample_field");
        g_av1.enc_destroy      = (fn_av1_enc_destroy)dlsym(h, "xum_av1_enc_destroy");
        g_av1.dec_create       = (fn_av1_dec_create)dlsym(h, "xum_av1_dec_create");
        g_av1.dec_feed         = (fn_av1_dec_feed)dlsym(h, "xum_av1_dec_feed");
        g_av1.dec_flush        = (fn_av1_dec_flush)dlsym(h, "xum_av1_dec_flush");
        g_av1.dec_ready        = (fn_av1_dec_ready)dlsym(h, "xum_av1_dec_ready");
        g_av1.dec_pop_y        = (fn_av1_dec_pop_y)dlsym(h, "xum_av1_dec_pop_y");
        g_av1.dec_destroy      = (fn_av1_dec_destroy)dlsym(h, "xum_av1_dec_destroy");
        if (g_av1.enc_create && g_av1.enc_feed_nv12 && g_av1.enc_flush && g_av1.dec_create && g_av1.dec_pop_y) {
            g_av1.loaded = 1;
        }
    });
}

const XumAv1PluginApi *xum_get_av1_api(void) {
    ensure_av1_plugin();
    return &g_av1;
}



// Uniform struct shared with Pure-Xu generated MSL fused kernel (144 bytes, 16B aligned)

typedef struct {
    int64_t start_ms;
    int64_t end_ms;
    char *text;
} XumSubCue;

typedef struct {
    int64_t start_pts;
    int64_t end_pts;
    int64_t out_base_pts;
} XumKeepRange;


typedef struct {
    XumPipeConfig cfg;
    XumFilterUniforms uniforms;

    id<MTLDevice> mtl_device;
    id<MTLCommandQueue> mtl_queue;
    id<MTLComputePipelineState> mtl_pso;
    id<MTLComputePipelineState> stage_pso[3];
    id<MTLTexture> stage_tex_a[4];
    id<MTLTexture> stage_tex_b[4];
    uint32_t stage_ring_idx;
    int pingpong_hops;
    id<MTLComputePipelineState> bloom_h_pso;
    id<MTLComputePipelineState> bloom_v_pso;
    id<MTLTexture> bloom_tmp[4];
    id<MTLTexture> bloom_tex[4];
    uint32_t bloom_ring_idx;
    int has_hq_bloom;
    id<MTLTexture> overlay_tex;
    id<MTLTexture> lut3d_tex;
    id<MTLTexture> sub_tex;
    id<MTLTexture> sub_dummy_tex;
    XumSubCue *sub_cues;
    int sub_count;
    int sub_cap;
    int active_sub_cue;
    int32_t sub_font_size;
    int32_t sub_margin_bottom;
    int sub_prebaked;
    int sub_baked_count;
    CFTypeRef *sub_baked_tex;
    int *sub_baked_w;
    int *sub_baked_h;
    int *sub_baked_anchor;
    XumKeepRange *keep_ranges;
    int keep_count;
    int keep_cap;
    float *audio_energy_curve;
    float *audio_bass_curve;
    int64_t audio_curve_len;
    // Zero-Copy Metal GPU Timelapse & RGBA16F Temporal Trail Accumulator state
    int tlp_enabled;
    int tlp_trail_mode; // 0=exp decay, 1=avg, 2=max peak-hold
    double tlp_step_src;
    int64_t tlp_trails;
    int64_t tlp_dst_target;
    int64_t tlp_out_dur;
    int64_t tlp_dec_idx;
    int64_t tlp_next_out;
    int64_t tlp_acc_cnt;
    id<MTLTexture> tlp_accum_tex;
    id<MTLComputePipelineState> tlp_acc_pso;
    id<MTLComputePipelineState> tlp_emit_pso;
    CVMetalTextureCacheRef tex_cache;
    CVPixelBufferPoolRef dst_pool;
    VTPixelTransferSessionRef vt_transfer;
    int fast_path;
    int fast_passthrough;
    char *saved_msl;
    int64_t saved_msl_len;

    CMVideoFormatDescriptionRef src_fmt;
    VTDecompressionSessionRef dec_session;
    VTCompressionSessionRef enc_session;
    void *av1_enc;

    dispatch_queue_t enc_serial_q;
    dispatch_semaphore_t in_flight_sem;
    pthread_mutex_t reorder_lock;

    // Sliding PTS reorder buffer for B-frame streams
    ReorderFrame *reorder_buf;
    int reorder_cap;
    int reorder_len;
    int reorder_depth;

    // Output sample stream file + table
    FILE *out_fp;
    int64_t out_offset;
    uint8_t *extradata;
    int32_t extradata_len;
    XumEncodedSample *samples;
    int64_t sample_count;
    int64_t sample_cap;
    pthread_mutex_t out_lock;

    // Telemetry
    int64_t frames_decoded;
    int64_t frames_filtered;
    int64_t frames_encoded;
    int64_t zero_copy_frames;
    int64_t gpu_ns;
    int32_t last_err;
    char err_msg[512];
} XumApplePipe;

static void pipe_set_err(XumApplePipe *p, int32_t code, const char *msg) {
    if (!p || code == 0) return;
    if (__sync_bool_compare_and_swap(&p->last_err, 0, code)) {
        snprintf(p->err_msg, sizeof(p->err_msg), "%s", msg ? msg : "unknown error");
    }
}

static void pipe_nil_arc_fields(XumApplePipe *p) {
    if (!p) return;
    p->enc_serial_q = nil;
    p->in_flight_sem = nil;
    p->overlay_tex = nil;
    p->lut3d_tex = nil;
    p->sub_tex = nil;
    p->sub_dummy_tex = nil;
    for (int i = 0; i < 4; i++) {
        p->stage_tex_a[i] = nil;
        p->stage_tex_b[i] = nil;
        p->bloom_tmp[i] = nil;
        p->bloom_tex[i] = nil;
    }
    for (int i = 0; i < 3; i++) p->stage_pso[i] = nil;
    p->bloom_h_pso = nil;
    p->bloom_v_pso = nil;
    p->tlp_accum_tex = nil;
    p->tlp_acc_pso = nil;
    p->tlp_emit_pso = nil;
    p->mtl_pso = nil;
    p->mtl_queue = nil;
    p->mtl_device = nil;
}

static void pipe_encode_pb(XumApplePipe *p, CVPixelBufferRef dstPB, int64_t pts, int64_t dur) {
    if (p->av1_enc != NULL) {
        // Unified Memory zero-PCIe handoff from Metal IOSurface -> dynamic SVT-AV1 plugin
        CVPixelBufferLockBaseAddress(dstPB, kCVPixelBufferLock_ReadOnly);
        const uint8_t *y_p = (const uint8_t *)CVPixelBufferGetBaseAddressOfPlane(dstPB, 0);
        size_t y_s = CVPixelBufferGetBytesPerRowOfPlane(dstPB, 0);
        const uint8_t *uv_p = (const uint8_t *)CVPixelBufferGetBaseAddressOfPlane(dstPB, 1);
        size_t uv_s = CVPixelBufferGetBytesPerRowOfPlane(dstPB, 1);
        int64_t arc = 0;
        if (p->cfg.dst_pix_fmt == XUM_PIX_P010) {
            arc = g_av1.enc_feed_p010(p->av1_enc, (const uint16_t *)y_p, (int64_t)y_s,
                                      (const uint16_t *)uv_p, (int64_t)uv_s, pts, dur);
        } else {
            arc = g_av1.enc_feed_nv12(p->av1_enc, y_p, (int64_t)y_s,
                                      uv_p, (int64_t)uv_s, pts, dur);
        }
        CVPixelBufferUnlockBaseAddress(dstPB, kCVPixelBufferLock_ReadOnly);
        if (arc != 0) {
            pipe_set_err(p, (int32_t)arc, "SVT-AV1 encode frame failed");
        }
    } else if (p->enc_session != NULL) {
        CMTime cm_pts = CMTimeMake(pts, p->cfg.timescale);
        CMTime cm_dur = (dur > 0) ? CMTimeMake(dur, p->cfg.timescale) : kCMTimeInvalid;
        VTEncodeInfoFlags flags = 0;
        OSStatus est = VTCompressionSessionEncodeFrame(
            p->enc_session, dstPB, cm_pts, cm_dur, NULL, NULL, &flags);
        if (est != noErr) {
            pipe_set_err(p, (int32_t)est, "VTCompressionSessionEncodeFrame failed");
        }
    }
}

// Capture avcC / hvcC atom from encoded CMSampleBuffer format description
static void capture_extradata(XumApplePipe *p, CMFormatDescriptionRef fmt) {
    if (!fmt || p->extradata != NULL) return;
    CFDictionaryRef atoms = (CFDictionaryRef)CMFormatDescriptionGetExtension(
        fmt, kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms);
    if (!atoms) return;
    CFStringRef key = (p->cfg.dst_codec == XUM_CODEC_HEVC) ? CFSTR("hvcC") : CFSTR("avcC");
    CFDataRef data = (CFDataRef)CFDictionaryGetValue(atoms, key);
    if (!data) return;
    CFIndex len = CFDataGetLength(data);
    if (len <= 0) return;
    p->extradata = (uint8_t *)malloc((size_t)len);
    if (p->extradata) {
        memcpy(p->extradata, CFDataGetBytePtr(data), (size_t)len);
        p->extradata_len = (int32_t)len;
    }
}

// VTCompressionSession output callback: writes encoded AVCC/HVCC bitstream to temp vdat file
static void enc_output_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                          VTEncodeInfoFlags infoFlags, CMSampleBufferRef sbuf) {
    (void)sourceFrameRefCon;
    (void)infoFlags;
    XumApplePipe *p = (XumApplePipe *)refCon;
    if (!p) return;
    if (status != noErr || !sbuf) {
        if (status != noErr) pipe_set_err(p, (int32_t)status, "VTCompressionSession encode error");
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
        CFDictionaryRef d = (CFDictionaryRef)CFArrayGetValueAtIndex(atts, 0);
        if (d) {
            CFBooleanRef not_sync = (CFBooleanRef)CFDictionaryGetValue(d, kCMSampleAttachmentKey_NotSync);
            if (not_sync == kCFBooleanTrue) is_key = 0;
        }
    }

    pthread_mutex_lock(&p->out_lock);
    capture_extradata(p, fmt);

    if (!p->out_fp) {
        pipe_set_err(p, -13, "vdat output file closed");
        pthread_mutex_unlock(&p->out_lock);
        return;
    }

    int64_t start_off = p->out_offset;
    char *data_ptr = NULL;
    size_t at_offset_len = 0;
    int write_ok = 0;
    OSStatus bst = CMBlockBufferGetDataPointer(bb, 0, &at_offset_len, &total_len, &data_ptr);
    if (bst == kCMBlockBufferNoErr && data_ptr && at_offset_len == total_len) {
        write_ok = (fwrite(data_ptr, 1, total_len, p->out_fp) == total_len);
    } else {
        uint8_t *tmp = (uint8_t *)malloc(total_len);
        if (tmp) {
            if (CMBlockBufferCopyDataBytes(bb, 0, total_len, tmp) == kCMBlockBufferNoErr) {
                write_ok = (fwrite(tmp, 1, total_len, p->out_fp) == total_len);
            }
            free(tmp);
        }
    }
    if (!write_ok) {
        pipe_set_err(p, -13, "vdat write failed");
        pthread_mutex_unlock(&p->out_lock);
        return;
    }
    p->out_offset += (int64_t)total_len;

    if (p->sample_count >= p->sample_cap) {
        int64_t new_cap = (p->sample_cap == 0) ? 1024 : (p->sample_cap * 2);
        XumEncodedSample *ns = (XumEncodedSample *)realloc(p->samples, (size_t)new_cap * sizeof(XumEncodedSample));
        if (ns) {
            p->samples = ns;
            p->sample_cap = new_cap;
        }
    }
    if (p->sample_count < p->sample_cap) {
        p->samples[p->sample_count++] = (XumEncodedSample){
            .offset = start_off,
            .size = (int64_t)total_len,
            .pts = pts,
            .dts = dts,
            .duration = dur,
            .is_key = is_key
        };
    }
    p->frames_encoded++;
    pthread_mutex_unlock(&p->out_lock);
}

static void update_subtitle_for_pts(XumApplePipe *p, int64_t pts, size_t dw, size_t dh) {
    if (p->sub_count <= 0) return;
    // Parallel GCD pre-bake of <=96 cue textures across all CPU cores (eliminates ~350ms serial CoreText stalls!)
    if (!p->sub_prebaked && p->sub_count <= 96 && p->mtl_device) {
        p->sub_prebaked = 1;
        int n = p->sub_count;
        p->sub_baked_tex = (CFTypeRef *)calloc((size_t)n, sizeof(CFTypeRef));
        p->sub_baked_w = (int *)calloc((size_t)n, sizeof(int));
        p->sub_baked_h = (int *)calloc((size_t)n, sizeof(int));
        p->sub_baked_anchor = (int *)calloc((size_t)n, sizeof(int));
        if (p->sub_baked_tex && p->sub_baked_w && p->sub_baked_h && p->sub_baked_anchor) {
            p->sub_baked_count = n;
            // Warm font cache once before parallel fan-out so zero threads contend on font lookup
            CGFloat wfsz = (p->sub_font_size > 12) ? (CGFloat)p->sub_font_size : (CGFloat)((dw >= 3200) ? 92 : (dw >= 1800 ? 54 : (dw >= 1100 ? 38 : 28)));
            CTFontRef wf = xum_cached_ctfont(1, wfsz);
            if (wf) CFRelease(wf);
            id<MTLDevice> dev = p->mtl_device;
            int idw = (int)dw;
            int fsz = p->sub_font_size;
            dispatch_apply((size_t)n, dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^(size_t idx) {
                @autoreleasepool {
                    int tw = 0, th = 0, anc = 0;
                    id<MTLTexture> t = render_sub_cue_texture(dev, p->sub_cues[idx].text, idw, fsz, &tw, &th, &anc);
                    if (t) {
                        p->sub_baked_tex[idx] = (__bridge_retained CFTypeRef)t;
                        p->sub_baked_w[idx] = tw;
                        p->sub_baked_h[idx] = th;
                        p->sub_baked_anchor[idx] = anc;
                    }
                }
            });
        }
    }
    int64_t ts = (p->cfg.timescale > 0) ? p->cfg.timescale : 1000;
    int64_t pts_ms = (pts * 1000) / ts;
    int found = -1;
    for (int i = 0; i < p->sub_count; i++) {
        if (pts_ms >= p->sub_cues[i].start_ms && pts_ms < p->sub_cues[i].end_ms) {
            found = i;
            break;
        }
    }
    if (found != p->active_sub_cue) {
        p->active_sub_cue = found;
        if (found < 0) {
            p->sub_tex = nil;
            p->uniforms.has_sub = 0;
            return;
        }
        int tw = 0, th = 0, anchor = 0;
        id<MTLTexture> tex = nil;
        if (p->sub_baked_tex && found < p->sub_baked_count && p->sub_baked_tex[found]) {
            tex = (__bridge id<MTLTexture>)p->sub_baked_tex[found];
            tw = p->sub_baked_w[found];
            th = p->sub_baked_h[found];
            anchor = p->sub_baked_anchor[found];
        } else {
            tex = render_sub_cue_texture(p->mtl_device, p->sub_cues[found].text,
                                         (int)dw, p->sub_font_size, &tw, &th, &anchor);
        }
        if (tex) {
            p->sub_tex = tex;
            int mb = (p->sub_margin_bottom > 0) ? p->sub_margin_bottom : ((int)dh / 18);
            p->uniforms.sub_w = (float)tw;
            p->uniforms.sub_h = (float)th;
            if (anchor == 1) { // center
                p->uniforms.sub_x = ((float)dw - (float)tw) * 0.5f;
                p->uniforms.sub_y = ((float)dh - (float)th) * 0.5f;
            } else if (anchor == 2) { // top
                p->uniforms.sub_x = ((float)dw - (float)tw) * 0.5f;
                p->uniforms.sub_y = (float)dh * 0.08f;
            } else if (anchor == 3) { // bl
                p->uniforms.sub_x = 36.0f;
                p->uniforms.sub_y = (float)dh - (float)th - 42.0f;
            } else if (anchor == 4) { // br
                p->uniforms.sub_x = (float)dw - (float)tw - 36.0f;
                p->uniforms.sub_y = (float)dh - (float)th - 42.0f;
            } else if (anchor == 5) { // tl
                p->uniforms.sub_x = 36.0f;
                p->uniforms.sub_y = 36.0f;
            } else if (anchor == 6) { // tr
                p->uniforms.sub_x = (float)dw - (float)tw - 36.0f;
                p->uniforms.sub_y = 36.0f;
            } else if (anchor == 7) { // bottom-full banner
                p->uniforms.sub_x = 32.0f;
                p->uniforms.sub_y = (float)dh - (float)th - 24.0f;
            } else { // bottom-center subtitle / karaoke
                p->uniforms.sub_x = ((float)dw - (float)tw) * 0.5f;
                p->uniforms.sub_y = (float)dh - (float)th - (float)mb;
            }
            p->uniforms.has_sub = 1;
        } else {
            p->sub_tex = nil;
            p->uniforms.has_sub = 0;
        }
    }
    // Zero-re-rasterization GPU cubic slide-in/out for Broadcast Banners ("@@B|")
    if (found >= 0 && p->uniforms.has_sub && strncmp(p->sub_cues[found].text, "@@B|", 4) == 0) {
        int64_t age = pts_ms - p->sub_cues[found].start_ms;
        int64_t rem = p->sub_cues[found].end_ms - pts_ms;
        float u = 1.0f;
        if (age < 380) u = (float)age / 380.0f;
        else if (rem < 380) u = (float)rem / 380.0f;
        if (u < 0.0f) u = 0.0f;
        if (u > 1.0f) u = 1.0f;
        float inv = 1.0f - u;
        float vis = 1.0f - inv * inv * inv;
        float slide = (1.0f - vis) * 52.0f;
        // Slide horizontally from nearest edge without touching cached texture!
        if (strstr(p->sub_cues[found].text, "|br|") || strstr(p->sub_cues[found].text, "|tr|")) {
            p->uniforms.sub_x = ((float)dw - p->uniforms.sub_w - 36.0f) + slide;
        } else if (strstr(p->sub_cues[found].text, "|bottom|")) {
            p->uniforms.sub_y = ((float)dh - p->uniforms.sub_h - 24.0f) + slide;
        } else {
            p->uniforms.sub_x = 36.0f - slide;
        }
    }
}

// Submit one decoded IOSurface CVPixelBuffer through our single-pass fused Metal kernel
// directly into a pooled IOSurface output CVPixelBuffer and enqueue to VTCompressionSession.
static void process_and_encode_frame(XumApplePipe *p, CVPixelBufferRef srcPB, int64_t pts, int64_t dur) {
    if (!p || !srcPB) return;
    if (p->last_err != 0) {
        CVPixelBufferRelease(srcPB);
        return;
    }
    if (p->keep_count > 0) {
        int matched = 0;
        for (int i = 0; i < p->keep_count; i++) {
            if (pts >= p->keep_ranges[i].start_pts && pts <= p->keep_ranges[i].end_pts) {
                pts = p->keep_ranges[i].out_base_pts + (pts - p->keep_ranges[i].start_pts);
                matched = 1;
                break;
            }
        }
        if (!matched) {
            CVPixelBufferRelease(srcPB);
            return;
        }
    }

    // 100% Zero-Copy Metal GPU Timelapse & RGBA16F Temporal Exposure Trail Path
    if (p->tlp_enabled) {
        if (p->tlp_dst_target > 0 && p->tlp_next_out >= p->tlp_dst_target) {
            CVPixelBufferRelease(srcPB);
            return;
        }
        int64_t dec_idx = p->tlp_dec_idx++;
        int64_t target_src = (int64_t)floor((double)p->tlp_next_out * p->tlp_step_src + 0.5);
        if (p->tlp_trails <= 1) {
            if (dec_idx < target_src) {
                CVPixelBufferRelease(srcPB);
                return;
            }
            pts = p->tlp_next_out * p->tlp_out_dur;
            dur = p->tlp_out_dur;
            p->tlp_next_out++;
        } else {
            int64_t win_lo = target_src - p->tlp_trails + 1;
            if (dec_idx < win_lo) {
                CVPixelBufferRelease(srcPB);
                return;
            }
            if (dec_idx <= target_src && p->tlp_accum_tex && p->tlp_acc_pso && p->tlp_emit_pso) {
                @autoreleasepool {
                    MTLPixelFormat syf  = (p->cfg.src_pix_fmt == XUM_PIX_P010) ? MTLPixelFormatR16Unorm  : MTLPixelFormatR8Unorm;
                    MTLPixelFormat suvf = (p->cfg.src_pix_fmt == XUM_PIX_P010) ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
                    size_t sw = CVPixelBufferGetWidthOfPlane(srcPB, 0);
                    size_t sh = CVPixelBufferGetHeightOfPlane(srcPB, 0);
                    size_t scw = CVPixelBufferGetWidthOfPlane(srcPB, 1);
                    size_t sch = CVPixelBufferGetHeightOfPlane(srcPB, 1);
                    CVMetalTextureRef sYRef = NULL, sUVRef = NULL;
                    if (CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, p->tex_cache, srcPB, NULL, syf, sw, sh, 0, &sYRef) != kCVReturnSuccess ||
                        CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, p->tex_cache, srcPB, NULL, suvf, scw, sch, 1, &sUVRef) != kCVReturnSuccess) {
                        if (sYRef) CFRelease(sYRef);
                        if (sUVRef) CFRelease(sUVRef);
                        CVPixelBufferRelease(srcPB);
                        return;
                    }
                    uint32_t clear_flag = (p->tlp_acc_cnt == 0) ? 1u : 0u;
                    p->tlp_acc_cnt++;
                    int emit_now = (dec_idx >= target_src && p->tlp_acc_cnt > 0);

                    typedef struct { uint32_t dw, dh, sfr, clear_flag; float decay, trail_mode, p1, p2; } XumTlpUni;
                    uint32_t dw = (uint32_t)p->tlp_accum_tex.width;
                    uint32_t dh = (uint32_t)p->tlp_accum_tex.height;
                    XumTlpUni tu = {
                        .dw = dw, .dh = dh, .sfr = p->uniforms.src_full_range, .clear_flag = clear_flag,
                        .decay = 0.62f, .trail_mode = (float)p->tlp_trail_mode,
                        .p1 = (p->cfg.src_pix_fmt == XUM_PIX_P010) ? 1.0f : 0.0f,
                        .p2 = (p->cfg.dst_matrix == 9 || p->cfg.dst_pix_fmt == XUM_PIX_P010) ? 1.0f : 0.0f
                    };

                    if (!emit_now) {
                        id<MTLCommandBuffer> cmd = [p->mtl_queue commandBuffer];
                        id<MTLComputeCommandEncoder> eA = [cmd computeCommandEncoder];
                        [eA setComputePipelineState:p->tlp_acc_pso];
                        [eA setTexture:CVMetalTextureGetTexture(sYRef) atIndex:0];
                        [eA setTexture:CVMetalTextureGetTexture(sUVRef) atIndex:1];
                        [eA setTexture:p->tlp_accum_tex atIndex:2];
                        [eA setBytes:&tu length:sizeof(tu) atIndex:0];
                        [eA dispatchThreads:MTLSizeMake(dw, dh, 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
                        [eA endEncoding];
                        [cmd addCompletedHandler:^(id<MTLCommandBuffer> cb) {
                            (void)cb;
                            CFRelease(sYRef);
                            CFRelease(sUVRef);
                            CVPixelBufferRelease(srcPB);
                        }];
                        [cmd commit];
                        return;
                    }

                    dispatch_semaphore_wait(p->in_flight_sem, DISPATCH_TIME_FOREVER);
                    CVPixelBufferRef dstPB = NULL;
                    if (CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, p->dst_pool, &dstPB) != kCVReturnSuccess || !dstPB) {
                        CFRelease(sYRef); CFRelease(sUVRef); CVPixelBufferRelease(srcPB);
                        dispatch_semaphore_signal(p->in_flight_sem);
                        return;
                    }
                    MTLPixelFormat dyf  = (p->cfg.dst_pix_fmt == XUM_PIX_P010) ? MTLPixelFormatR16Unorm  : MTLPixelFormatR8Unorm;
                    MTLPixelFormat duvf = (p->cfg.dst_pix_fmt == XUM_PIX_P010) ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
                    size_t dcw = CVPixelBufferGetWidthOfPlane(dstPB, 1);
                    size_t dch = CVPixelBufferGetHeightOfPlane(dstPB, 1);
                    CVMetalTextureRef dYRef = NULL, dUVRef = NULL;
                    if (CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, p->tex_cache, dstPB, NULL, dyf, dw, dh, 0, &dYRef) != kCVReturnSuccess ||
                        CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, p->tex_cache, dstPB, NULL, duvf, dcw, dch, 1, &dUVRef) != kCVReturnSuccess) {
                        if (dYRef) CFRelease(dYRef); if (dUVRef) CFRelease(dUVRef);
                        CFRelease(sYRef); CFRelease(sUVRef);
                        CVPixelBufferRelease(srcPB); CVPixelBufferRelease(dstPB);
                        dispatch_semaphore_signal(p->in_flight_sem);
                        return;
                    }
                    int64_t out_pts = p->tlp_next_out * p->tlp_out_dur;
                    int64_t out_dur = p->tlp_out_dur;
                    p->tlp_next_out++;
                    p->tlp_acc_cnt = 0;

                    uint64_t t_gpu0 = now_monotonic_ns();
                    id<MTLCommandBuffer> cmd = [p->mtl_queue commandBuffer];
                    id<MTLComputeCommandEncoder> eA = [cmd computeCommandEncoder];
                    [eA setComputePipelineState:p->tlp_acc_pso];
                    [eA setTexture:CVMetalTextureGetTexture(sYRef) atIndex:0];
                    [eA setTexture:CVMetalTextureGetTexture(sUVRef) atIndex:1];
                    [eA setTexture:p->tlp_accum_tex atIndex:2];
                    [eA setBytes:&tu length:sizeof(tu) atIndex:0];
                    [eA dispatchThreads:MTLSizeMake(dw, dh, 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
                    [eA endEncoding];

                    id<MTLComputeCommandEncoder> eE = [cmd computeCommandEncoder];
                    [eE setComputePipelineState:p->tlp_emit_pso];
                    [eE setTexture:p->tlp_accum_tex atIndex:0];
                    [eE setTexture:CVMetalTextureGetTexture(dYRef) atIndex:1];
                    [eE setTexture:CVMetalTextureGetTexture(dUVRef) atIndex:2];
                    [eE setBytes:&tu length:sizeof(tu) atIndex:0];
                    [eE dispatchThreads:MTLSizeMake((dw + 1) / 2, (dh + 1) / 2, 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
                    [eE endEncoding];

                    [cmd addCompletedHandler:^(id<MTLCommandBuffer> cb) {
                        uint64_t t_gpu1 = now_monotonic_ns();
                        CFRelease(sYRef); CFRelease(sUVRef);
                        CFRelease(dYRef); CFRelease(dUVRef);
                        CVPixelBufferRelease(srcPB);
                        if (cb.status != MTLCommandBufferStatusCompleted) {
                            pipe_set_err(p, -11, "Metal timelapse trail compute failed");
                            CVPixelBufferRelease(dstPB);
                            dispatch_semaphore_signal(p->in_flight_sem);
                            return;
                        }
                        dispatch_async(p->enc_serial_q, ^{
                            p->gpu_ns += (int64_t)(t_gpu1 - t_gpu0);
                            p->frames_filtered++;
                            p->zero_copy_frames++;
                            pipe_encode_pb(p, dstPB, out_pts, out_dur);
                            CVPixelBufferRelease(dstPB);
                            dispatch_semaphore_signal(p->in_flight_sem);
                        });
                    }];
                    [cmd commit];
                    return;
                }
            }
            CVPixelBufferRelease(srcPB);
            return;
        }
    }

    // Fast zero-shader-compile path for pure SDR 8-bit 4:2:0 passthrough or hardware scale
    if (p->fast_path && !p->tlp_enabled) {
        size_t sw_rt = CVPixelBufferGetWidth(srcPB);
        size_t sh_rt = CVPixelBufferGetHeight(srcPB);
        if (p->fast_passthrough && sw_rt == (size_t)p->cfg.dst_width && sh_rt == (size_t)p->cfg.dst_height) {
            dispatch_semaphore_wait(p->in_flight_sem, DISPATCH_TIME_FOREVER);
            dispatch_async(p->enc_serial_q, ^{
                p->frames_filtered++;
                p->zero_copy_frames++;
                CMTime cm_pts = CMTimeMake(pts, p->cfg.timescale);
                CMTime cm_dur = (dur > 0) ? CMTimeMake(dur, p->cfg.timescale) : kCMTimeInvalid;
                VTEncodeInfoFlags flags = 0;
                OSStatus est = VTCompressionSessionEncodeFrame(
                    p->enc_session, srcPB, cm_pts, cm_dur, NULL, NULL, &flags);
                if (est != noErr) {
                    pipe_set_err(p, (int32_t)est, "VTCompressionSessionEncodeFrame failed");
                }
                CVPixelBufferRelease(srcPB);
                dispatch_semaphore_signal(p->in_flight_sem);
            });
            return;
        }
        if (!p->vt_transfer) {
            if (VTPixelTransferSessionCreate(kCFAllocatorDefault, &p->vt_transfer) == noErr && p->vt_transfer) {
                VTSessionSetProperty(p->vt_transfer, kVTPixelTransferPropertyKey_ScalingMode, kVTScalingMode_Normal);
            }
        }
        if (!p->dst_pool) {
            OSType dcv = p->cfg.dst_full_range ? kCVPixelFormatType_420YpCbCr8BiPlanarFullRange
                                               : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
            NSDictionary *pa = @{ (__bridge NSString *)kCVPixelBufferPoolMinimumBufferCountKey : @12 };
            NSDictionary *pba = @{
                (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(dcv),
                (__bridge NSString *)kCVPixelBufferWidthKey : @(p->cfg.dst_width),
                (__bridge NSString *)kCVPixelBufferHeightKey : @(p->cfg.dst_height),
                (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{}
            };
            CVPixelBufferPoolCreate(kCFAllocatorDefault, (__bridge CFDictionaryRef)pa,
                                    (__bridge CFDictionaryRef)pba, &p->dst_pool);
        }
        if (p->vt_transfer && p->dst_pool) {
            dispatch_semaphore_wait(p->in_flight_sem, DISPATCH_TIME_FOREVER);
            CVPixelBufferRef dstPB = NULL;
            CVReturn pool_rc = CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, p->dst_pool, &dstPB);
            if (pool_rc != kCVReturnSuccess || !dstPB) {
                pipe_set_err(p, (int32_t)pool_rc, "CVPixelBufferPoolCreatePixelBuffer failed");
                CVPixelBufferRelease(srcPB);
                dispatch_semaphore_signal(p->in_flight_sem);
                return;
            }
            uint64_t t_vt0 = now_monotonic_ns();
            OSStatus xst = VTPixelTransferSessionTransferImage(p->vt_transfer, srcPB, dstPB);
            uint64_t t_vt1 = now_monotonic_ns();
            CVPixelBufferRelease(srcPB);
            if (xst != noErr) {
                pipe_set_err(p, (int32_t)xst, "VTPixelTransferSessionTransferImage failed");
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(p->in_flight_sem);
                return;
            }
            dispatch_async(p->enc_serial_q, ^{
                p->gpu_ns += (int64_t)(t_vt1 - t_vt0);
                p->frames_filtered++;
                p->zero_copy_frames++;
                CMTime cm_pts = CMTimeMake(pts, p->cfg.timescale);
                CMTime cm_dur = (dur > 0) ? CMTimeMake(dur, p->cfg.timescale) : kCMTimeInvalid;
                VTEncodeInfoFlags flags = 0;
                OSStatus est = VTCompressionSessionEncodeFrame(
                    p->enc_session, dstPB, cm_pts, cm_dur, NULL, NULL, &flags);
                if (est != noErr) {
                    pipe_set_err(p, (int32_t)est, "VTCompressionSessionEncodeFrame failed");
                }
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(p->in_flight_sem);
            });
            return;
        }
    }

    // Backpressure: allow up to 4 frames simultaneously in flight across GPU + Encode ASIC
    dispatch_semaphore_wait(p->in_flight_sem, DISPATCH_TIME_FOREVER);

    @autoreleasepool {
        CVPixelBufferRef dstPB = NULL;
        CVReturn pool_rc = CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, p->dst_pool, &dstPB);
        if (pool_rc != kCVReturnSuccess || !dstPB) {
            pipe_set_err(p, (int32_t)pool_rc, "CVPixelBufferPoolCreatePixelBuffer failed");
            CVPixelBufferRelease(srcPB);
            dispatch_semaphore_signal(p->in_flight_sem);
            return;
        }

        // Bind input & output IOSurfaces to Metal textures with ZERO pixel copy
        MTLPixelFormat src_y_fmt  = (p->cfg.src_pix_fmt == XUM_PIX_P010) ? MTLPixelFormatR16Unorm  : MTLPixelFormatR8Unorm;
        MTLPixelFormat src_uv_fmt = (p->cfg.src_pix_fmt == XUM_PIX_P010) ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
        MTLPixelFormat dst_y_fmt  = (p->cfg.dst_pix_fmt == XUM_PIX_P010) ? MTLPixelFormatR16Unorm  : MTLPixelFormatR8Unorm;
        MTLPixelFormat dst_uv_fmt = (p->cfg.dst_pix_fmt == XUM_PIX_P010) ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;

        size_t sw = CVPixelBufferGetWidthOfPlane(srcPB, 0);
        size_t sh = CVPixelBufferGetHeightOfPlane(srcPB, 0);
        size_t scw = CVPixelBufferGetWidthOfPlane(srcPB, 1);
        size_t sch = CVPixelBufferGetHeightOfPlane(srcPB, 1);

        size_t dw = CVPixelBufferGetWidthOfPlane(dstPB, 0);
        size_t dh = CVPixelBufferGetHeightOfPlane(dstPB, 0);
        size_t dcw = CVPixelBufferGetWidthOfPlane(dstPB, 1);
        size_t dch = CVPixelBufferGetHeightOfPlane(dstPB, 1);

        CVMetalTextureRef srcYRef = NULL, srcUVRef = NULL, dstYRef = NULL, dstUVRef = NULL;
        CVReturn r1 = CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, p->tex_cache, srcPB, NULL, src_y_fmt, sw, sh, 0, &srcYRef);
        CVReturn r2 = CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, p->tex_cache, srcPB, NULL, src_uv_fmt, scw, sch, 1, &srcUVRef);
        CVReturn r3 = CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, p->tex_cache, dstPB, NULL, dst_y_fmt, dw, dh, 0, &dstYRef);
        CVReturn r4 = CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, p->tex_cache, dstPB, NULL, dst_uv_fmt, dcw, dch, 1, &dstUVRef);

        if (r1 != kCVReturnSuccess || r2 != kCVReturnSuccess || r3 != kCVReturnSuccess || r4 != kCVReturnSuccess) {
            pipe_set_err(p, -10, "CVMetalTextureCacheCreateTextureFromImage failed");
            if (srcYRef) CFRelease(srcYRef);
            if (srcUVRef) CFRelease(srcUVRef);
            if (dstYRef) CFRelease(dstYRef);
            if (dstUVRef) CFRelease(dstUVRef);
            CVPixelBufferRelease(srcPB);
            CVPixelBufferRelease(dstPB);
            dispatch_semaphore_signal(p->in_flight_sem);
            return;
        }

        id<MTLTexture> srcY = CVMetalTextureGetTexture(srcYRef);
        id<MTLTexture> srcUV = CVMetalTextureGetTexture(srcUVRef);
        id<MTLTexture> dstY = CVMetalTextureGetTexture(dstYRef);
        id<MTLTexture> dstUV = CVMetalTextureGetTexture(dstUVRef);

        update_subtitle_for_pts(p, pts, dw, dh);
        XumFilterUniforms u = p->uniforms;
        u.src_w = (uint32_t)sw;
        u.src_h = (uint32_t)sh;
        u.dst_w = (uint32_t)dw;
        u.dst_h = (uint32_t)dh;
        int64_t ts_v = (p->cfg.timescale > 0) ? p->cfg.timescale : 1000;
        int64_t fnum = (p->cfg.fps_num > 0) ? p->cfg.fps_num : 60;
        int64_t fden = (p->cfg.fps_den > 0) ? p->cfg.fps_den : 1;
        int64_t frame_n = (pts >= 0) ? ((pts * fnum) / (ts_v * fden)) : 0;
        u.tc_frame_num = (uint32_t)(frame_n >= 0 ? frame_n : 0);
        u.tc_fps = (uint32_t)((fnum + fden / 2) / fden);
        if (u.tc_fps == 0) u.tc_fps = 30;
        if (p->audio_curve_len > 0 && p->audio_energy_curve && p->audio_bass_curve) {
            int64_t ai = (int64_t)u.tc_frame_num;
            if (ai < 0) ai = 0;
            if (ai >= p->audio_curve_len) ai = p->audio_curve_len - 1;
            u.audio_energy = p->audio_energy_curve[ai];
            u.audio_bass = p->audio_bass_curve[ai];
            u.has_audio_reactive = 1;
        } else {
            u.audio_energy = 0.0f;
            u.audio_bass = 0.0f;
            u.has_audio_reactive = 0;
        }

        uint64_t t_gpu0 = now_monotonic_ns();
        id<MTLCommandBuffer> cmd = [p->mtl_queue commandBuffer];

        // Optional Multi-Pass FP16 Separable 13x13 Cinema Gaussian Bloom (Ping-Pong in 1 CommandBuffer, 0 CPU sync!)
        id<MTLTexture> activeBloom = nil;
        if (p->has_hq_bloom && p->bloom_h_pso && p->bloom_v_pso) {
            uint32_t bslot = (p->bloom_ring_idx++) & 3u;
            id<MTLTexture> bTmp = p->bloom_tmp[bslot];
            id<MTLTexture> bOut = p->bloom_tex[bslot];
            if (bTmp && bOut) {
                uint32_t bw = (uint32_t)bTmp.width;
                uint32_t bh = (uint32_t)bTmp.height;
                MTLSize bGrid = MTLSizeMake(bw, bh, 1);
                MTLSize bTg = MTLSizeMake(16, 16, 1);

                id<MTLComputeCommandEncoder> eH = [cmd computeCommandEncoder];
                [eH setComputePipelineState:p->bloom_h_pso];
                [eH setTexture:srcY atIndex:0];
                [eH setTexture:srcUV atIndex:1];
                [eH setTexture:bTmp atIndex:2];
                [eH setBytes:&u length:sizeof(u) atIndex:0];
                [eH dispatchThreads:bGrid threadsPerThreadgroup:bTg];
                [eH endEncoding];

                id<MTLComputeCommandEncoder> eV = [cmd computeCommandEncoder];
                [eV setComputePipelineState:p->bloom_v_pso];
                [eV setTexture:bTmp atIndex:0];
                [eV setTexture:bOut atIndex:1];
                [eV dispatchThreads:bGrid threadsPerThreadgroup:bTg];
                [eV endEncoding];

                activeBloom = bOut;
            }
        }

        // Optional Arbitrary N-Pass Full-Res RGBA16F Ping-Pong Spatial Chaining (1..3 extra stages -> up to 4 passes, 0 CPU sync!)
        id<MTLTexture> activeStage = nil;
        if (p->pingpong_hops > 0 && p->stage_pso[0]) {
            uint32_t sslot = (p->stage_ring_idx++) & 3u;
            id<MTLTexture> texA = p->stage_tex_a[sslot];
            id<MTLTexture> texB = p->stage_tex_b[sslot];
            if (texA) {
                MTLSize sGrid = MTLSizeMake((uint32_t)dw, (uint32_t)dh, 1);
                MTLSize sTg = MTLSizeMake(16, 16, 1);
                // Stage 1: srcY/srcUV -> texA
                id<MTLComputeCommandEncoder> eS1 = [cmd computeCommandEncoder];
                [eS1 setComputePipelineState:p->stage_pso[0]];
                [eS1 setTexture:srcY atIndex:0];
                [eS1 setTexture:srcUV atIndex:1];
                [eS1 setTexture:texA atIndex:2];
                [eS1 setBytes:&u length:sizeof(u) atIndex:0];
                [eS1 dispatchThreads:sGrid threadsPerThreadgroup:sTg];
                [eS1 endEncoding];
                activeStage = texA;

                // Stage 2..N: ping-pong between texA <-> texB inside the SAME MTLCommandBuffer!
                for (int h = 1; h < p->pingpong_hops && h < 3; h++) {
                    if (!p->stage_pso[h] || !texB) break;
                    id<MTLTexture> inT  = (h & 1) ? texA : texB;
                    id<MTLTexture> outT = (h & 1) ? texB : texA;
                    id<MTLComputeCommandEncoder> eSn = [cmd computeCommandEncoder];
                    [eSn setComputePipelineState:p->stage_pso[h]];
                    [eSn setTexture:inT atIndex:0];
                    [eSn setTexture:outT atIndex:1];
                    [eSn setBytes:&u length:sizeof(u) atIndex:0];
                    [eSn dispatchThreads:sGrid threadsPerThreadgroup:sTg];
                    [eSn endEncoding];
                    activeStage = outT;
                }
            }
        }

        id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
        [enc setComputePipelineState:p->mtl_pso];
        [enc setTexture:srcY atIndex:0];
        [enc setTexture:srcUV atIndex:1];
        [enc setTexture:dstY atIndex:2];
        [enc setTexture:dstUV atIndex:3];
        if (p->overlay_tex != nil) {
            [enc setTexture:p->overlay_tex atIndex:4];
        }
        if (p->lut3d_tex != nil) {
            [enc setTexture:p->lut3d_tex atIndex:5];
        }
        if (p->sub_tex != nil || p->sub_dummy_tex != nil) {
            id<MTLTexture> stex = (p->sub_tex != nil) ? p->sub_tex : p->sub_dummy_tex;
            [enc setTexture:stex atIndex:6];
        }
        if (activeBloom != nil) {
            [enc setTexture:activeBloom atIndex:7];
        }
        if (activeStage != nil) {
            [enc setTexture:activeStage atIndex:8];
        }
        [enc setBytes:&u length:sizeof(u) atIndex:0];

        // 1 thread computes one 2x2 luma block + 1 chroma pair directly into NV12/P010!
        MTLSize grid = MTLSizeMake((dw + 1) / 2, (dh + 1) / 2, 1);
        MTLSize tg = MTLSizeMake(16, 16, 1);
        [enc dispatchThreads:grid threadsPerThreadgroup:tg];
        [enc endEncoding];

        // Non-blocking GPU completion handler -> hands zero-copy dstPB straight to VTCompressionSession
        [cmd addCompletedHandler:^(id<MTLCommandBuffer> cb) {
            uint64_t t_gpu1 = now_monotonic_ns();
            if (srcYRef) CFRelease(srcYRef);
            if (srcUVRef) CFRelease(srcUVRef);
            if (dstYRef) CFRelease(dstYRef);
            if (dstUVRef) CFRelease(dstUVRef);
            CVPixelBufferRelease(srcPB);

            if (cb.status != MTLCommandBufferStatusCompleted) {
                pipe_set_err(p, -11, "Metal fused compute command failed");
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(p->in_flight_sem);
                return;
            }

            dispatch_async(p->enc_serial_q, ^{
                p->gpu_ns += (int64_t)(t_gpu1 - t_gpu0);
                p->frames_filtered++;
                p->zero_copy_frames++;
                pipe_encode_pb(p, dstPB, pts, dur);
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(p->in_flight_sem);
            });
        }];
        [cmd commit];
    }
}

static void drain_one_lowest_pts(XumApplePipe *p) {
    if (p->reorder_len <= 0) return;
    int best = 0;
    for (int i = 1; i < p->reorder_len; i++) {
        if (p->reorder_buf[i].pts < p->reorder_buf[best].pts) best = i;
    }
    ReorderFrame rf = p->reorder_buf[best];
    p->reorder_buf[best] = p->reorder_buf[p->reorder_len - 1];
    p->reorder_len--;
    process_and_encode_frame(p, rf.pb, rf.pts, rf.duration);
}

// VTDecompressionSession output callback
static void dec_output_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                          VTDecodeInfoFlags infoFlags, CVImageBufferRef imageBuffer,
                          CMTime pts, CMTime duration) {
    (void)sourceFrameRefCon;
    (void)infoFlags;
    XumApplePipe *p = (XumApplePipe *)refCon;
    if (!p) return;
    if (status != noErr || !imageBuffer) {
        // Open-GOP HEVC CRA keyframes can be followed by 1-2 RASL leading frames whose prior-GOP
        // reference is absent when splitting/seeking mid-stream (-17694 = kVTVideoDecoderReferenceMissingErr).
        // Skip those unreferenceable leading frames cleanly rather than aborting the chunk!
        if (status != noErr && status != -17694) {
            pipe_set_err(p, (int32_t)status, "VTDecompressionSession decode error");
        }
        return;
    }
    pthread_mutex_lock(&p->reorder_lock);
    p->frames_decoded++;
    CVPixelBufferRef pb = (CVPixelBufferRef)imageBuffer;
    CVPixelBufferRetain(pb);
    int64_t pts_val = CMTIME_IS_VALID(pts) ? pts.value : 0;
    int64_t dur_val = CMTIME_IS_VALID(duration) ? duration.value : 0;

    if (p->reorder_depth <= 0) {
        pthread_mutex_unlock(&p->reorder_lock);
        process_and_encode_frame(p, pb, pts_val, dur_val);
        return;
    }
    if (p->reorder_len >= p->reorder_cap) {
        int best = 0;
        for (int i = 1; i < p->reorder_len; i++) {
            if (p->reorder_buf[i].pts < p->reorder_buf[best].pts) best = i;
        }
        ReorderFrame rf = p->reorder_buf[best];
        p->reorder_buf[best] = p->reorder_buf[p->reorder_len - 1];
        p->reorder_len--;
        p->reorder_buf[p->reorder_len++] = (ReorderFrame){ .pb = pb, .pts = pts_val, .duration = dur_val };
        pthread_mutex_unlock(&p->reorder_lock);
        process_and_encode_frame(p, rf.pb, rf.pts, rf.duration);
        return;
    }
    p->reorder_buf[p->reorder_len++] = (ReorderFrame){ .pb = pb, .pts = pts_val, .duration = dur_val };
    if (p->reorder_len > p->reorder_depth) {
        int best = 0;
        for (int i = 1; i < p->reorder_len; i++) {
            if (p->reorder_buf[i].pts < p->reorder_buf[best].pts) best = i;
        }
        ReorderFrame rf = p->reorder_buf[best];
        p->reorder_buf[best] = p->reorder_buf[p->reorder_len - 1];
        p->reorder_len--;
        pthread_mutex_unlock(&p->reorder_lock);
        process_and_encode_frame(p, rf.pb, rf.pts, rf.duration);
        return;
    }
    pthread_mutex_unlock(&p->reorder_lock);
}

static int ensure_metal_initialized(XumApplePipe *p) {
    if (!p) return -1;
    if (p->mtl_device && p->mtl_pso && p->tex_cache && p->dst_pool) {
        p->fast_path = 0;
        p->fast_passthrough = 0;
        return 0;
    }
    @autoreleasepool {
        if (!p->mtl_device) {
            p->mtl_device = xum_shared_mtl_device();
            if (!p->mtl_device) {
                pipe_set_err(p, -1, "no Metal device available");
                return -1;
            }
        }
        if (!p->mtl_queue) {
            p->mtl_queue = [p->mtl_device newCommandQueue];
        }
        if (!p->mtl_pso) {
            if (!p->saved_msl || p->saved_msl_len <= 0) {
                pipe_set_err(p, -1, "missing saved MSL for lazy Metal compilation");
                return -1;
            }
            p->mtl_pso = xum_compile_cached_pso(p->mtl_device, p->saved_msl, p->saved_msl_len,
                                                "xum_fused_kernel", p->err_msg, sizeof(p->err_msg));
            if (!p->mtl_pso) {
                if (p->last_err == 0) p->last_err = -1;
                return -1;
            }
        }
        if (!p->tex_cache) {
            if (CVMetalTextureCacheCreate(kCFAllocatorDefault, NULL, p->mtl_device, NULL, &p->tex_cache) != kCVReturnSuccess || !p->tex_cache) {
                pipe_set_err(p, -1, "CVMetalTextureCacheCreate failed");
                return -1;
            }
        }
        if (!p->dst_pool) {
            OSType dst_cv_fmt;
            if (p->cfg.dst_pix_fmt == XUM_PIX_P010) {
                dst_cv_fmt = p->cfg.dst_full_range ? kCVPixelFormatType_420YpCbCr10BiPlanarFullRange
                                                    : kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange;
            } else {
                dst_cv_fmt = p->cfg.dst_full_range ? kCVPixelFormatType_420YpCbCr8BiPlanarFullRange
                                                    : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
            }
            NSDictionary *poolAttrs = @{ (__bridge NSString *)kCVPixelBufferPoolMinimumBufferCountKey : @12 };
            NSDictionary *pbAttrs = @{
                (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(dst_cv_fmt),
                (__bridge NSString *)kCVPixelBufferWidthKey : @(p->cfg.dst_width),
                (__bridge NSString *)kCVPixelBufferHeightKey : @(p->cfg.dst_height),
                (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
                (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
            };
            if (CVPixelBufferPoolCreate(kCFAllocatorDefault, (__bridge CFDictionaryRef)poolAttrs,
                                        (__bridge CFDictionaryRef)pbAttrs, &p->dst_pool) != kCVReturnSuccess || !p->dst_pool) {
                pipe_set_err(p, -1, "CVPixelBufferPoolCreate failed");
                return -1;
            }
        }
        if (!p->sub_dummy_tex) {
            MTLTextureDescriptor *dtd = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                                           width:1 height:1 mipmapped:NO];
            dtd.usage = MTLTextureUsageShaderRead;
            p->sub_dummy_tex = [p->mtl_device newTextureWithDescriptor:dtd];
            uint8_t zero4[4] = {0, 0, 0, 0};
            [p->sub_dummy_tex replaceRegion:MTLRegionMake2D(0, 0, 1, 1) mipmapLevel:0 withBytes:zero4 bytesPerRow:4];
        }
        p->fast_path = 0;
        p->fast_passthrough = 0;
        return 0;
    }
}

// ============== Public C ABI ==============

static void pipe_cleanup_partial(XumApplePipe *p) {
    if (!p) return;
    if (p->dec_session) {
        VTDecompressionSessionWaitForAsynchronousFrames(p->dec_session);
        VTDecompressionSessionInvalidate(p->dec_session);
        CFRelease(p->dec_session);
    }
    if (p->mtl_queue) {
        id<MTLCommandBuffer> syncCmd = [p->mtl_queue commandBuffer];
        [syncCmd commit];
        [syncCmd waitUntilCompleted];
    }
    if (p->enc_serial_q) {
        dispatch_sync(p->enc_serial_q, ^{});
    }
    if (p->enc_session) {
        VTCompressionSessionInvalidate(p->enc_session);
        CFRelease(p->enc_session);
    }
    if (p->av1_enc) g_av1.enc_destroy(p->av1_enc);
    if (p->src_fmt) CFRelease(p->src_fmt);
    if (p->vt_transfer) {
        VTPixelTransferSessionInvalidate(p->vt_transfer);
        CFRelease(p->vt_transfer);
    }
    if (p->dst_pool) CVPixelBufferPoolRelease(p->dst_pool);
    if (p->tex_cache) CFRelease(p->tex_cache);
    if (p->out_fp) fclose(p->out_fp);
    free(p->reorder_buf);
    pthread_mutex_destroy(&p->out_lock);
    pthread_mutex_destroy(&p->reorder_lock);
    free(p->saved_msl);
    pipe_nil_arc_fields(p);
    free(p);
}

int64_t xum_apple_vt_enabled(void) {
    const char *force_port = getenv("XUM_FORCE_PORTABLE");
    if (force_port && force_port[0] == '1') return 0;
    return 1;
}

int64_t xum_apple_available(void) {
    const char *force_port = getenv("XUM_FORCE_PORTABLE");
    if (force_port && force_port[0] == '1') return 0;

    static dispatch_once_t once_tok;
    static int64_t s_avail = 0;
    dispatch_once(&once_tok, ^{
        @autoreleasepool {
            if (xum_shared_mtl_device() == nil) {
                s_avail = 0;
                return;
            }
            if (!VTIsHardwareDecodeSupported(kCMVideoCodecType_H264)) {
                s_avail = 0;
                return;
            }
            NSDictionary *pbAttrs = @{
                (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange),
                (__bridge NSString *)kCVPixelBufferWidthKey : @16,
                (__bridge NSString *)kCVPixelBufferHeightKey : @16,
                (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
                (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
            };
            CVPixelBufferRef pb = NULL;
            CVReturn rc = CVPixelBufferCreate(kCFAllocatorDefault, 16, 16,
                                              kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
                                              (__bridge CFDictionaryRef)pbAttrs, &pb);
            if (rc == kCVReturnSuccess && pb != NULL && CVPixelBufferGetIOSurface(pb) != NULL) {
                s_avail = 1;
            } else {
                s_avail = 0;
            }
            if (pb) CVPixelBufferRelease(pb);
        }
    });
    return s_avail;
}

int64_t xum_apple_device_name(char *dst, int64_t cap) {
    if (!dst || cap <= 0) return 0;
    static char s_name[256] = "unavailable";
    static dispatch_once_t s_once;
    dispatch_once(&s_once, ^{
        @autoreleasepool {
            id<MTLDevice> dev = xum_shared_mtl_device();
            const char *name = dev ? [dev.name UTF8String] : "unavailable";
            snprintf(s_name, sizeof(s_name), "%s", name ? name : "unavailable");
        }
    });
    size_t n = strlen(s_name);
    if ((int64_t)n >= cap) n = (size_t)(cap - 1);
    memcpy(dst, s_name, n);
    dst[n] = '\0';
    return (int64_t)n;
}

void *xum_pipe_create(const XumPipeConfig *cfg,
                      const XumFilterUniforms *uniforms,
                      const uint8_t *src_extradata, int64_t src_extradata_len,
                      const char *msl_source, int64_t msl_len,
                      const char *out_vdat_path,
                      char *err_buf, int64_t err_cap) {
    if (!cfg || !uniforms || !msl_source || !out_vdat_path) return NULL;
    @autoreleasepool {
        XumApplePipe *p = (XumApplePipe *)calloc(1, sizeof(XumApplePipe));
        if (!p) return NULL;
        p->cfg = *cfg;
        p->uniforms = *uniforms;
        pthread_mutex_init(&p->out_lock, NULL);
        pthread_mutex_init(&p->reorder_lock, NULL);

        if (cfg->dst_codec != XUM_CODEC_AV1) {
            p->out_fp = fopen(out_vdat_path, "wb");
            if (!p->out_fp) {
                if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "failed to open temp vdat file");
                pipe_cleanup_partial(p);
                return NULL;
            }
            // Use a 1 MiB stdio buffer for fast sequential output writes
            setvbuf(p->out_fp, NULL, _IOFBF, 1024 * 1024);
        }

        p->fast_path = xum_is_pure_sdr_scale_or_passthrough(cfg, uniforms, msl_source, msl_len);
        if (p->fast_path) {
            p->saved_msl = (char *)malloc((size_t)msl_len + 1);
            if (p->saved_msl) {
                memcpy(p->saved_msl, msl_source, (size_t)msl_len);
                p->saved_msl[msl_len] = '\0';
                p->saved_msl_len = msl_len;
            }
            p->fast_passthrough = (cfg->src_width == cfg->dst_width && cfg->src_height == cfg->dst_height) ? 1 : 0;
            if (!p->fast_passthrough) {
                if (VTPixelTransferSessionCreate(kCFAllocatorDefault, &p->vt_transfer) != noErr || !p->vt_transfer) {
                    if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "VTPixelTransferSessionCreate failed");
                    pipe_cleanup_partial(p);
                    return NULL;
                }
                VTSessionSetProperty(p->vt_transfer, kVTPixelTransferPropertyKey_ScalingMode, kVTScalingMode_Normal);

                OSType dst_cv_fmt = cfg->dst_full_range ? kCVPixelFormatType_420YpCbCr8BiPlanarFullRange
                                                        : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
                NSDictionary *poolAttrs = @{
                    (__bridge NSString *)kCVPixelBufferPoolMinimumBufferCountKey : @12
                };
                NSDictionary *pbAttrs = @{
                    (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(dst_cv_fmt),
                    (__bridge NSString *)kCVPixelBufferWidthKey : @(cfg->dst_width),
                    (__bridge NSString *)kCVPixelBufferHeightKey : @(cfg->dst_height),
                    (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{}
                };
                CVReturn pool_rc = CVPixelBufferPoolCreate(
                    kCFAllocatorDefault, (__bridge CFDictionaryRef)poolAttrs,
                    (__bridge CFDictionaryRef)pbAttrs, &p->dst_pool);
                if (pool_rc != kCVReturnSuccess || !p->dst_pool) {
                    if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "CVPixelBufferPoolCreate failed");
                    pipe_cleanup_partial(p);
                    return NULL;
                }
            }
        } else {
            p->mtl_device = xum_shared_mtl_device();
            if (!p->mtl_device) {
                if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "no Metal device available");
                pipe_cleanup_partial(p);
                return NULL;
            }
            p->mtl_queue = [p->mtl_device newCommandQueue];

            // Compile (or load cached binary archive for) Pure-Xu generated fused MSL compute shader
            p->mtl_pso = xum_compile_cached_pso(p->mtl_device, msl_source, msl_len, "xum_fused_kernel", err_buf, err_cap);
            if (!p->mtl_pso) {
                pipe_cleanup_partial(p);
                return NULL;
            }

            // Optional Arbitrary N-Pass Full-Res RGBA16F Ping-Pong Spatial Chaining ((cfg->pad_cfg >> 1) & 3 -> 1..3 extra stages)
            int req_hops = (cfg->pad_cfg >> 1) & 3;
            if (req_hops > 0) {
                static const char *kStageNames[3] = { "xum_stage1_kernel", "xum_stage2_kernel", "xum_stage3_kernel" };
                int built_hops = 0;
                for (int h = 0; h < req_hops && h < 3; h++) {
                    p->stage_pso[h] = xum_compile_cached_pso(p->mtl_device, msl_source, msl_len, kStageNames[h], err_buf, err_cap);
                    if (!p->stage_pso[h]) break;
                    built_hops++;
                }
                if (built_hops > 0) {
                    NSUInteger sw_p = (NSUInteger)((cfg->dst_width > 2) ? cfg->dst_width : 2);
                    NSUInteger sh_p = (NSUInteger)((cfg->dst_height > 2) ? cfg->dst_height : 2);
                    MTLTextureDescriptor *std_p = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA16Float
                                                                                                     width:sw_p height:sh_p mipmapped:NO];
                    std_p.storageMode = MTLStorageModePrivate;
                    std_p.usage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
                    for (int si = 0; si < 4; si++) {
                        p->stage_tex_a[si] = [p->mtl_device newTextureWithDescriptor:std_p];
                        if (built_hops >= 2) {
                            p->stage_tex_b[si] = [p->mtl_device newTextureWithDescriptor:std_p];
                        }
                    }
                    p->pingpong_hops = built_hops;
                }
            }

            // Optional Multi-Pass Separable 13x13 FP16 Cinema Gaussian Bloom (cfg->pad_cfg & 1)
            if ((cfg->pad_cfg & 1) != 0) {
                static const char *kBloomMsl =
                    "#include <metal_stdlib>\n"
                    "using namespace metal;\n"
                    "struct XumBloomU { uint sw, sh, dw, dh; float cx, cy, cw, ch; float a[12]; uint f0, sfr, dfr, f3; };\n"
                    "static inline float3 bt709_rgb(float y, float2 uv, uint fr) {\n"
                    "    float fy = (fr != 0u) ? y : ((y - 16.0f/255.0f) * (255.0f/219.0f));\n"
                    "    float cb = (fr != 0u) ? (uv.x - 0.5f) : ((uv.x - 128.0f/255.0f) * (255.0f/224.0f));\n"
                    "    float cr = (fr != 0u) ? (uv.y - 0.5f) : ((uv.y - 128.0f/255.0f) * (255.0f/224.0f));\n"
                    "    return clamp(float3(fy + 1.5748f*cr, fy - 0.187324f*cb - 0.468124f*cr, fy + 1.8556f*cb), 0.0f, 1.0f);\n"
                    "}\n"
                    "kernel void xum_bloom_h_kernel(\n"
                    "    texture2d<float, access::sample> srcY  [[texture(0)]],\n"
                    "    texture2d<float, access::sample> srcUV [[texture(1)]],\n"
                    "    texture2d<half,  access::write>  dst   [[texture(2)]],\n"
                    "    constant XumBloomU &u [[buffer(0)]],\n"
                    "    uint2 gid [[thread_position_in_grid]]) {\n"
                    "    uint bw = dst.get_width(), bh = dst.get_height();\n"
                    "    if (gid.x >= bw || gid.y >= bh) return;\n"
                    "    constexpr sampler s(coord::normalized, address::clamp_to_edge, filter::linear);\n"
                    "    constexpr float w[7] = {0.145f, 0.136f, 0.114f, 0.086f, 0.056f, 0.031f, 0.014f};\n"
                    "    float2 uv0 = (float2(gid) + 0.5f) / float2(float(bw), float(bh));\n"
                    "    float dx = 2.0f / max(1.0f, float(bw));\n"
                    "    float3 acc = float3(0.0f);\n"
                    "    for (int k = -6; k <= 6; ++k) {\n"
                    "        float2 uvk = clamp(uv0 + float2(float(k) * dx, 0.0f), 0.0f, 1.0f);\n"
                    "        float3 c = bt709_rgb(srcY.sample(s, uvk).r, srcUV.sample(s, uvk).rg, u.sfr);\n"
                    "        float l = dot(c, float3(0.2126f, 0.7152f, 0.0722f));\n"
                    "        float m = smoothstep(0.50f, 0.98f, l);\n"
                    "        acc += c * m * w[abs(k)];\n"
                    "    }\n"
                    "    dst.write(half4(half3(acc), half(1.0)), gid);\n"
                    "}\n"
                    "kernel void xum_bloom_v_kernel(\n"
                    "    texture2d<half, access::sample> src [[texture(0)]],\n"
                    "    texture2d<half, access::write>  dst [[texture(1)]],\n"
                    "    uint2 gid [[thread_position_in_grid]]) {\n"
                    "    uint bw = dst.get_width(), bh = dst.get_height();\n"
                    "    if (gid.x >= bw || gid.y >= bh) return;\n"
                    "    constexpr sampler s(coord::normalized, address::clamp_to_edge, filter::linear);\n"
                    "    constexpr float w[7] = {0.145f, 0.136f, 0.114f, 0.086f, 0.056f, 0.031f, 0.014f};\n"
                    "    float2 uv0 = (float2(gid) + 0.5f) / float2(float(bw), float(bh));\n"
                    "    float dy = 2.0f / max(1.0f, float(bh));\n"
                    "    float3 acc = float3(0.0f);\n"
                    "    for (int k = -6; k <= 6; ++k) {\n"
                    "        float2 uvk = clamp(uv0 + float2(0.0f, float(k) * dy), 0.0f, 1.0f);\n"
                    "        acc += float3(src.sample(s, uvk).rgb) * w[abs(k)];\n"
                    "    }\n"
                    "    dst.write(half4(half3(acc), half(1.0)), gid);\n"
                    "}\n";
                int64_t bml = (int64_t)strlen(kBloomMsl);
                p->bloom_h_pso = xum_compile_cached_pso(p->mtl_device, kBloomMsl, bml, "xum_bloom_h_kernel", err_buf, err_cap);
                p->bloom_v_pso = xum_compile_cached_pso(p->mtl_device, kBloomMsl, bml, "xum_bloom_v_kernel", err_buf, err_cap);
                if (p->bloom_h_pso && p->bloom_v_pso) {
                    NSUInteger bw = (NSUInteger)((cfg->dst_width > 4) ? (cfg->dst_width / 2) : 2);
                    NSUInteger bh = (NSUInteger)((cfg->dst_height > 4) ? (cfg->dst_height / 2) : 2);
                    MTLTextureDescriptor *btd = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA16Float
                                                                                                   width:bw height:bh mipmapped:NO];
                    btd.storageMode = MTLStorageModePrivate;
                    btd.usage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
                    for (int bi = 0; bi < 4; bi++) {
                        p->bloom_tmp[bi] = [p->mtl_device newTextureWithDescriptor:btd];
                        p->bloom_tex[bi] = [p->mtl_device newTextureWithDescriptor:btd];
                    }
                    p->has_hq_bloom = 1;
                }
            }

            // Create CVMetalTextureCache for zero-copy IOSurface binding
            CVReturn tc_rc = CVMetalTextureCacheCreate(kCFAllocatorDefault, NULL, p->mtl_device, NULL, &p->tex_cache);
            if (tc_rc != kCVReturnSuccess || !p->tex_cache) {
                if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "CVMetalTextureCacheCreate failed");
                pipe_cleanup_partial(p);
                return NULL;
            }

            // Create IOSurface-backed CVPixelBufferPool for GPU-filtered output frames
            OSType dst_cv_fmt;
            if (cfg->dst_pix_fmt == XUM_PIX_P010) {
                dst_cv_fmt = cfg->dst_full_range ? kCVPixelFormatType_420YpCbCr10BiPlanarFullRange
                                                 : kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange;
            } else {
                dst_cv_fmt = cfg->dst_full_range ? kCVPixelFormatType_420YpCbCr8BiPlanarFullRange
                                                 : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
            }
            NSDictionary *poolAttrs = @{
                (__bridge NSString *)kCVPixelBufferPoolMinimumBufferCountKey : @12
            };
            NSDictionary *pbAttrs = @{
                (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(dst_cv_fmt),
                (__bridge NSString *)kCVPixelBufferWidthKey : @(cfg->dst_width),
                (__bridge NSString *)kCVPixelBufferHeightKey : @(cfg->dst_height),
                (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
                (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
            };
            CVReturn pool_rc = CVPixelBufferPoolCreate(
                kCFAllocatorDefault, (__bridge CFDictionaryRef)poolAttrs,
                (__bridge CFDictionaryRef)pbAttrs, &p->dst_pool);
            if (pool_rc != kCVReturnSuccess || !p->dst_pool) {
                if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "CVPixelBufferPoolCreate failed");
                pipe_cleanup_partial(p);
                return NULL;
            }
        }

        if (cfg->dst_codec == XUM_CODEC_AV1) {
            ensure_av1_plugin();
            if (!g_av1.loaded) {
                if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "SVT-AV1 dynamic plugin unavailable");
                pipe_cleanup_partial(p);
                return NULL;
            }
            int64_t bd = (cfg->dst_pix_fmt == XUM_PIX_P010) ? 10 : 8;
            p->av1_enc = g_av1.enc_create(
                cfg->dst_width, cfg->dst_height, bd,
                cfg->fps_num > 0 ? cfg->fps_num : 60,
                cfg->fps_den > 0 ? cfg->fps_den : 1,
                cfg->timescale, cfg->av1_preset, cfg->av1_crf, cfg->bitrate_bps,
                cfg->av1_lp, cfg->keyframe_interval,
                cfg->dst_primaries, cfg->dst_transfer, cfg->dst_matrix, cfg->dst_full_range,
                out_vdat_path, err_buf, err_cap);
            if (!p->av1_enc) {
                pipe_cleanup_partial(p);
                return NULL;
            }
        } else {
            // Create VTCompressionSession (Hardware H.264 / HEVC / Apple ProRes 422 Encoder)
            CMVideoCodecType enc_ct = kCMVideoCodecType_H264;
            if (cfg->dst_codec == XUM_CODEC_HEVC) enc_ct = kCMVideoCodecType_HEVC;
            else if (cfg->dst_codec == XUM_CODEC_PRORES) enc_ct = kCMVideoCodecType_AppleProRes422;
            NSDictionary *encSpec = @{
                (__bridge NSString *)kVTVideoEncoderSpecification_EnableHardwareAcceleratedVideoEncoder : @YES
            };
            OSStatus est = VTCompressionSessionCreate(
                kCFAllocatorDefault, cfg->dst_width, cfg->dst_height, enc_ct,
                (__bridge CFDictionaryRef)encSpec, NULL, kCFAllocatorDefault,
                enc_output_cb, p, &p->enc_session);
            if (est != noErr || !p->enc_session) {
                if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "VTCompressionSessionCreate failed (%d)", (int)est);
                pipe_cleanup_partial(p);
                return NULL;
            }

            VTSessionSetProperty(p->enc_session, kVTCompressionPropertyKey_RealTime, kCFBooleanFalse);
            VTSessionSetProperty(p->enc_session, kVTCompressionPropertyKey_MaximizePowerEfficiency, kCFBooleanFalse);
            if (cfg->dst_codec != XUM_CODEC_PRORES) {
                VTSessionSetProperty(p->enc_session, kVTCompressionPropertyKey_AllowFrameReordering,
                                     cfg->allow_bframes ? kCFBooleanTrue : kCFBooleanFalse);
                if (cfg->keyframe_interval > 0) {
                    int32_t gop = cfg->keyframe_interval;
                    CFNumberRef num = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &gop);
                    VTSessionSetProperty(p->enc_session, kVTCompressionPropertyKey_MaxKeyFrameInterval, num);
                    CFRelease(num);
                }
                if (cfg->dst_codec == XUM_CODEC_HEVC) {
                    CFStringRef prof = (cfg->dst_pix_fmt == XUM_PIX_P010)
                        ? kVTProfileLevel_HEVC_Main10_AutoLevel
                        : kVTProfileLevel_HEVC_Main_AutoLevel;
                    VTSessionSetProperty(p->enc_session, kVTCompressionPropertyKey_ProfileLevel, prof);
                } else {
                    VTSessionSetProperty(p->enc_session, kVTCompressionPropertyKey_ProfileLevel,
                                         kVTProfileLevel_H264_High_AutoLevel);
                }
                if (cfg->quality > 0.001f) {
                    float q = cfg->quality;
                    CFNumberRef qn = CFNumberCreate(kCFAllocatorDefault, kCFNumberFloat32Type, &q);
                    VTSessionSetProperty(p->enc_session, kVTCompressionPropertyKey_Quality, qn);
                    CFRelease(qn);
                } else if (cfg->bitrate_bps > 0) {
                    int32_t br = cfg->bitrate_bps;
                    CFNumberRef brn = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &br);
                    VTSessionSetProperty(p->enc_session, kVTCompressionPropertyKey_AverageBitRate, brn);
                    CFRelease(brn);
                }
            }
            if (cfg->dst_primaries == 9) {
                VTSessionSetProperty(p->enc_session, kVTCompressionPropertyKey_ColorPrimaries, kCVImageBufferColorPrimaries_ITU_R_2020);
            } else {
                VTSessionSetProperty(p->enc_session, kVTCompressionPropertyKey_ColorPrimaries, kCVImageBufferColorPrimaries_ITU_R_709_2);
            }
            if (cfg->dst_transfer == 16) {
                VTSessionSetProperty(p->enc_session, kVTCompressionPropertyKey_TransferFunction, kCVImageBufferTransferFunction_SMPTE_ST_2084_PQ);
            } else if (cfg->dst_transfer == 18) {
                VTSessionSetProperty(p->enc_session, kVTCompressionPropertyKey_TransferFunction, kCVImageBufferTransferFunction_ITU_R_2100_HLG);
            } else {
                VTSessionSetProperty(p->enc_session, kVTCompressionPropertyKey_TransferFunction, kCVImageBufferTransferFunction_ITU_R_709_2);
            }
            if (cfg->dst_matrix == 9) {
                VTSessionSetProperty(p->enc_session, kVTCompressionPropertyKey_YCbCrMatrix, kCVImageBufferYCbCrMatrix_ITU_R_2020);
            } else {
                VTSessionSetProperty(p->enc_session, kVTCompressionPropertyKey_YCbCrMatrix, kCVImageBufferYCbCrMatrix_ITU_R_709_2);
            }
            VTCompressionSessionPrepareToEncodeFrames(p->enc_session);
        }

        // Create VTDecompressionSession (Hardware H.264 / HEVC Decoder -> IOSurface)
        p->src_fmt = make_format_desc(cfg->src_codec, cfg->src_width, cfg->src_height,
                                      src_extradata, (int32_t)src_extradata_len);
        if (!p->src_fmt) {
            if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "CMVideoFormatDescriptionCreate failed");
            pipe_cleanup_partial(p);
            return NULL;
        }
        OSType src_cv_fmt;
        if (cfg->src_pix_fmt == XUM_PIX_P010) {
            src_cv_fmt = uniforms->src_full_range ? kCVPixelFormatType_420YpCbCr10BiPlanarFullRange
                                                  : kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange;
        } else {
            src_cv_fmt = uniforms->src_full_range ? kCVPixelFormatType_420YpCbCr8BiPlanarFullRange
                                                  : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
        }
        NSDictionary *decSpec = @{
            (__bridge NSString *)kVTVideoDecoderSpecification_EnableHardwareAcceleratedVideoDecoder : @YES
        };
        NSDictionary *decDst = p->fast_path ? @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(src_cv_fmt),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{}
        } : @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(src_cv_fmt),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
            (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
        };
        VTDecompressionOutputCallbackRecord cbRec = { dec_output_cb, p };
        OSStatus dst = VTDecompressionSessionCreate(
            kCFAllocatorDefault, p->src_fmt, (__bridge CFDictionaryRef)decSpec,
            (__bridge CFDictionaryRef)decDst, &cbRec, &p->dec_session);
        if (dst != noErr || !p->dec_session) {
            if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "VTDecompressionSessionCreate failed (%d)", (int)dst);
            pipe_cleanup_partial(p);
            return NULL;
        }

        p->enc_serial_q = dispatch_queue_create("org.xulang.xum.encode", DISPATCH_QUEUE_SERIAL);
        p->in_flight_sem = dispatch_semaphore_create(8);

        p->reorder_depth = cfg->src_has_bframes ? 6 : 0;
        p->reorder_cap = 16;
        p->reorder_buf = (ReorderFrame *)calloc((size_t)p->reorder_cap, sizeof(ReorderFrame));
        if (!p->reorder_buf) {
            if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "OOM allocating reorder buffer");
            pipe_cleanup_partial(p);
            return NULL;
        }
        p->active_sub_cue = -2;
        if (!p->fast_path && p->mtl_device) {
            MTLTextureDescriptor *dtd = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                                           width:1 height:1 mipmapped:NO];
            dtd.usage = MTLTextureUsageShaderRead;
            p->sub_dummy_tex = [p->mtl_device newTextureWithDescriptor:dtd];
            uint8_t zero4[4] = {0, 0, 0, 0};
            [p->sub_dummy_tex replaceRegion:MTLRegionMake2D(0, 0, 1, 1) mipmapLevel:0 withBytes:zero4 bytesPerRow:4];
        }

        return (void *)p;
    }
}

// Upload an optional RGBA8 overlay image ONCE to a GPU MTLTexture before transcoding
int64_t xum_pipe_set_overlay_rgba(void *handle, const uint8_t *rgba, int64_t w, int64_t h) {
    XumApplePipe *p = (XumApplePipe *)handle;
    if (!p || !rgba || w <= 0 || h <= 0) return -1;
    if (p->fast_path && ensure_metal_initialized(p) != 0) return -1;
    @autoreleasepool {
        MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                                      width:(NSUInteger)w
                                                                                     height:(NSUInteger)h
                                                                                  mipmapped:NO];
        td.usage = MTLTextureUsageShaderRead;
        id<MTLTexture> tex = [p->mtl_device newTextureWithDescriptor:td];
        if (!tex) return -1;
        MTLRegion reg = MTLRegionMake2D(0, 0, (NSUInteger)w, (NSUInteger)h);
        [tex replaceRegion:reg mipmapLevel:0 withBytes:rgba bytesPerRow:(NSUInteger)(w * 4)];
        p->overlay_tex = tex;
        p->uniforms.has_overlay = 1;
        return 0;
    }
}

// Upload an optional 3D LUT (N x N x N RGBA32Float) ONCE to a hardware-interpolated MTLTextureType3D
int64_t xum_pipe_set_lut3d_rgba32f(void *handle, const float *rgba32f, int64_t lut_size) {
    XumApplePipe *p = (XumApplePipe *)handle;
    if (!p || !rgba32f || lut_size < 2 || lut_size > 128) return -1;
    if (p->fast_path && ensure_metal_initialized(p) != 0) return -1;
    @autoreleasepool {
        MTLTextureDescriptor *td = [MTLTextureDescriptor new];
        td.textureType = MTLTextureType3D;
        td.pixelFormat = MTLPixelFormatRGBA32Float;
        td.width = (NSUInteger)lut_size;
        td.height = (NSUInteger)lut_size;
        td.depth = (NSUInteger)lut_size;
        td.mipmapLevelCount = 1;
        td.usage = MTLTextureUsageShaderRead;
        id<MTLTexture> tex = [p->mtl_device newTextureWithDescriptor:td];
        if (!tex) return -1;
        MTLRegion reg = MTLRegionMake3D(0, 0, 0, (NSUInteger)lut_size, (NSUInteger)lut_size, (NSUInteger)lut_size);
        NSUInteger bpr = (NSUInteger)lut_size * 16;
        NSUInteger bpi = bpr * (NSUInteger)lut_size;
        [tex replaceRegion:reg mipmapLevel:0 slice:0 withBytes:rgba32f bytesPerRow:bpr bytesPerImage:bpi];
        p->lut3d_tex = tex;
        p->uniforms.has_lut3d = 1;
        return 0;
    }
}

int64_t xum_pipe_add_sub_cue(void *handle, int64_t start_ms, int64_t end_ms, const char *utf8_text) {
    XumApplePipe *p = (XumApplePipe *)handle;
    if (!p || !utf8_text) return -1;
    if (p->fast_path && ensure_metal_initialized(p) != 0) return -1;
    if (p->sub_count >= p->sub_cap) {
        int ncap = (p->sub_cap == 0) ? 32 : (p->sub_cap * 2);
        XumSubCue *nc = (XumSubCue *)realloc(p->sub_cues, (size_t)ncap * sizeof(XumSubCue));
        if (!nc) return -2;
        p->sub_cues = nc;
        p->sub_cap = ncap;
    }
    p->sub_cues[p->sub_count++] = (XumSubCue){
        .start_ms = start_ms,
        .end_ms = end_ms,
        .text = strdup(utf8_text)
    };
    return 0;
}

int64_t xum_pipe_set_sub_style(void *handle, int64_t font_size, int64_t margin_bottom) {
    XumApplePipe *p = (XumApplePipe *)handle;
    if (!p) return -1;
    p->sub_font_size = (int32_t)font_size;
    p->sub_margin_bottom = (int32_t)margin_bottom;
    return 0;
}

int64_t xum_pipe_set_audio_curve(void *handle, const float *energy, const float *bass, int64_t count) {
    XumApplePipe *p = (XumApplePipe *)handle;
    if (!p || !energy || !bass || count <= 0) return -1;
    if (p->fast_path && ensure_metal_initialized(p) != 0) return -1;
    free(p->audio_energy_curve);
    free(p->audio_bass_curve);
    p->audio_energy_curve = (float *)malloc((size_t)count * sizeof(float));
    p->audio_bass_curve = (float *)malloc((size_t)count * sizeof(float));
    if (!p->audio_energy_curve || !p->audio_bass_curve) {
        free(p->audio_energy_curve);
        free(p->audio_bass_curve);
        p->audio_energy_curve = NULL;
        p->audio_bass_curve = NULL;
        p->audio_curve_len = 0;
        return -2;
    }
    memcpy(p->audio_energy_curve, energy, (size_t)count * sizeof(float));
    memcpy(p->audio_bass_curve, bass, (size_t)count * sizeof(float));
    p->audio_curve_len = count;
    return 0;
}

// Feed one compressed H.264/HEVC packet directly from mmap pointer (zero copy!)
int64_t xum_pipe_feed_packet(void *handle, const uint8_t *data, int64_t size,
                             int64_t pts, int64_t dts, int64_t dur) {
    XumApplePipe *p = (XumApplePipe *)handle;
    if (!p || !data || size <= 0) return -1;
    if (p->last_err != 0) return p->last_err;

    @autoreleasepool {
        CMBlockBufferRef bb = NULL;
        // Because caller's mmap stays alive until after flush(), kCFAllocatorNull is 100% safe
        // even with async hardware decompression! Zero compressed packet copies AND full async ASIC!
        OSStatus st = CMBlockBufferCreateWithMemoryBlock(
            kCFAllocatorDefault, (void *)data, (size_t)size, kCFAllocatorNull,
            NULL, 0, (size_t)size, 0, &bb);
        if (st != noErr || !bb) {
            pipe_set_err(p, (int32_t)st, "CMBlockBufferCreateWithMemoryBlock failed");
            return -2;
        }
        CMSampleTimingInfo timing = {
            .duration = (dur > 0) ? CMTimeMake(dur, p->cfg.timescale) : kCMTimeInvalid,
            .presentationTimeStamp = CMTimeMake(pts, p->cfg.timescale),
            .decodeTimeStamp = CMTimeMake(dts, p->cfg.timescale)
        };
        size_t sampleSize = (size_t)size;
        CMSampleBufferRef sbuf = NULL;
        st = CMSampleBufferCreateReady(
            kCFAllocatorDefault, bb, p->src_fmt, 1, 1, &timing, 1, &sampleSize, &sbuf);
        CFRelease(bb);
        if (st != noErr || !sbuf) {
            pipe_set_err(p, (int32_t)st, "CMSampleBufferCreateReady failed");
            return -3;
        }
        VTDecodeInfoFlags outFlags = 0;
        VTDecodeFrameFlags decFlags = kVTDecodeFrame_EnableAsynchronousDecompression | kVTDecodeFrame_EnableTemporalProcessing;
        st = VTDecompressionSessionDecodeFrame(p->dec_session, sbuf, decFlags, NULL, &outFlags);
        CFRelease(sbuf);
        if (st != noErr) {
            pipe_set_err(p, (int32_t)st, "VTDecompressionSessionDecodeFrame failed");
            return (int64_t)st;
        }
        return (int64_t)p->last_err;
    }
}

// Flush decoder -> reorder queue -> in-flight Metal GPU passes -> hardware encoder
int64_t xum_pipe_flush(void *handle) {
    XumApplePipe *p = (XumApplePipe *)handle;
    if (!p) return -1;
    @autoreleasepool {
        VTDecompressionSessionWaitForAsynchronousFrames(p->dec_session);
        while (p->reorder_len > 0) {
            drain_one_lowest_pts(p);
        }
        if (p->tlp_enabled && p->mtl_queue) {
            id<MTLCommandBuffer> syncCmd = [p->mtl_queue commandBuffer];
            [syncCmd commit];
            [syncCmd waitUntilCompleted];
        }
        // Wait for all 8 in-flight GPU+encode slots to finish submitting to VTCompressionSession
        for (int i = 0; i < 8; i++) {
            dispatch_semaphore_wait(p->in_flight_sem, DISPATCH_TIME_FOREVER);
        }
        for (int i = 0; i < 8; i++) {
            dispatch_semaphore_signal(p->in_flight_sem);
        }
        dispatch_sync(p->enc_serial_q, ^{});
        if (p->av1_enc != NULL) {
            int64_t frc = g_av1.enc_flush(p->av1_enc);
            if (frc != 0 && p->last_err == 0) pipe_set_err(p, (int32_t)frc, "SVT-AV1 flush error");
            p->frames_encoded = g_av1.enc_sample_count(p->av1_enc);
        } else {
            VTCompressionSessionCompleteFrames(p->enc_session, kCMTimeInvalid);
            if (p->out_fp) {
                fflush(p->out_fp);
                fclose(p->out_fp);
                p->out_fp = NULL;
            }
        }
        if (p->tex_cache) CVMetalTextureCacheFlush(p->tex_cache, 0);
        return (int64_t)p->last_err;
    }
}

int64_t xum_pipe_extradata_len(void *handle) {
    XumApplePipe *p = (XumApplePipe *)handle;
    if (!p) return 0;
    if (p->av1_enc != NULL) return g_av1.enc_extra_len(p->av1_enc);
    return (int64_t)p->extradata_len;
}

int64_t xum_pipe_extradata_copy(void *handle, uint8_t *dst, int64_t cap) {
    XumApplePipe *p = (XumApplePipe *)handle;
    if (!p || !dst) return -1;
    if (p->av1_enc != NULL) return g_av1.enc_extra_copy(p->av1_enc, dst, cap);
    if (!p->extradata || p->extradata_len <= 0 || cap < p->extradata_len) return -1;
    memcpy(dst, p->extradata, (size_t)p->extradata_len);
    return (int64_t)p->extradata_len;
}

int64_t xum_pipe_sample_count(void *handle) {
    XumApplePipe *p = (XumApplePipe *)handle;
    if (!p) return 0;
    if (p->av1_enc != NULL) return g_av1.enc_sample_count(p->av1_enc);
    return p->sample_count;
}

// Field: 0=offset, 1=size, 2=pts, 3=dts, 4=duration, 5=is_key
int64_t xum_pipe_sample_field(void *handle, int64_t idx, int64_t field) {
    XumApplePipe *p = (XumApplePipe *)handle;
    if (!p) return 0;
    if (p->av1_enc != NULL) return g_av1.enc_sample_field(p->av1_enc, idx, field);
    if (idx < 0 || idx >= p->sample_count || !p->samples) return 0;
    XumEncodedSample s = p->samples[idx];
    if (field == 0) return s.offset;
    if (field == 1) return s.size;
    if (field == 2) return s.pts;
    if (field == 3) return s.dts;
    if (field == 4) return s.duration;
    return s.is_key;
}

// Stat key: 0=decoded, 1=filtered, 2=encoded, 3=zero_copy, 4=gpu_ns, 5=last_err
int64_t xum_pipe_stat(void *handle, int64_t key) {
    XumApplePipe *p = (XumApplePipe *)handle;
    if (!p) return 0;
    if (key == 0) return p->frames_decoded;
    if (key == 1) return p->frames_filtered;
    if (key == 2) return p->frames_encoded;
    if (key == 3) return p->zero_copy_frames;
    if (key == 4) return p->gpu_ns;
    return (int64_t)p->last_err;
}

int64_t xum_pipe_error_msg(void *handle, char *dst, int64_t cap) {
    XumApplePipe *p = (XumApplePipe *)handle;
    if (!p || !dst || cap <= 0) return 0;
    size_t n = strlen(p->err_msg);
    if ((int64_t)n >= cap) n = (size_t)(cap - 1);
    memcpy(dst, p->err_msg, n);
    dst[n] = '\0';
    return (int64_t)n;
}

void xum_pipe_destroy(void *handle) {
    XumApplePipe *p = (XumApplePipe *)handle;
    if (!p) return;
    @autoreleasepool {
        if (p->dec_session) {
            VTDecompressionSessionWaitForAsynchronousFrames(p->dec_session);
            VTDecompressionSessionInvalidate(p->dec_session);
            CFRelease(p->dec_session);
            p->dec_session = NULL;
        }
        if (p->tlp_enabled && p->mtl_queue) {
            id<MTLCommandBuffer> syncCmd = [p->mtl_queue commandBuffer];
            [syncCmd commit];
            [syncCmd waitUntilCompleted];
        }
        if (p->in_flight_sem) {
            for (int i = 0; i < 8; i++) dispatch_semaphore_wait(p->in_flight_sem, DISPATCH_TIME_FOREVER);
            for (int i = 0; i < 8; i++) dispatch_semaphore_signal(p->in_flight_sem);
        }
        if (p->enc_serial_q) {
            dispatch_sync(p->enc_serial_q, ^{});
        }
        if (p->enc_session) {
            VTCompressionSessionInvalidate(p->enc_session);
            CFRelease(p->enc_session);
            p->enc_session = NULL;
        }
        if (p->av1_enc) {
            g_av1.enc_destroy(p->av1_enc);
            p->av1_enc = NULL;
        }
        if (p->src_fmt) CFRelease(p->src_fmt);
        if (p->vt_transfer) {
            VTPixelTransferSessionInvalidate(p->vt_transfer);
            CFRelease(p->vt_transfer);
            p->vt_transfer = NULL;
        }
        if (p->dst_pool) CVPixelBufferPoolRelease(p->dst_pool);
        if (p->tex_cache) CFRelease(p->tex_cache);
        if (p->out_fp) fclose(p->out_fp);
        free(p->saved_msl);
        for (int i = 0; i < p->reorder_len; i++) {
            if (p->reorder_buf[i].pb) CVPixelBufferRelease(p->reorder_buf[i].pb);
        }
        free(p->reorder_buf);
        free(p->extradata);
        free(p->samples);
        for (int i = 0; i < p->sub_count; i++) free(p->sub_cues[i].text);
        free(p->sub_cues);
        if (p->sub_baked_tex) {
            for (int i = 0; i < p->sub_baked_count; i++) {
                if (p->sub_baked_tex[i]) CFRelease(p->sub_baked_tex[i]);
            }
            free(p->sub_baked_tex);
        }
        free(p->sub_baked_w);
        free(p->sub_baked_h);
        free(p->sub_baked_anchor);
        free(p->keep_ranges);
        free(p->audio_energy_curve);
        free(p->audio_bass_curve);
        pthread_mutex_destroy(&p->out_lock);
        pthread_mutex_destroy(&p->reorder_lock);
        pipe_nil_arc_fields(p);
        free(p);
    }
}

int64_t xum_pipe_add_keep_range(void *handle, int64_t start_pts, int64_t end_pts, int64_t out_base_pts) {
    XumApplePipe *p = (XumApplePipe *)handle;
    if (!p) return -1;
    if (p->keep_count >= p->keep_cap) {
        int ncap = (p->keep_cap == 0) ? 16 : (p->keep_cap * 2);
        XumKeepRange *nr = (XumKeepRange *)realloc(p->keep_ranges, (size_t)ncap * sizeof(XumKeepRange));
        if (!nr) return -2;
        p->keep_ranges = nr;
        p->keep_cap = ncap;
    }
    p->keep_ranges[p->keep_count++] = (XumKeepRange){
        .start_pts = start_pts,
        .end_pts = end_pts,
        .out_base_pts = out_base_pts
    };
    return 0;
}

int64_t xum_pipe_set_timelapse(void *handle, double step_src, int64_t trails, int64_t dst_target, int64_t out_dur, int64_t trail_mode) {
    XumApplePipe *p = (XumApplePipe *)handle;
    if (!p || step_src <= 0.0 || out_dur <= 0) return -1;
    if (p->fast_path && ensure_metal_initialized(p) != 0) return -1;
    @autoreleasepool {
        p->tlp_enabled = 1;
        p->tlp_trail_mode = (trail_mode == 1 || trail_mode == 2) ? (int)trail_mode : 0;
        p->tlp_step_src = step_src;
        p->tlp_trails = (trails < 1) ? 1 : (trails > 8 ? 8 : trails);
        p->tlp_dst_target = dst_target;
        p->tlp_out_dur = out_dur;
        p->tlp_dec_idx = 0;
        p->tlp_next_out = 0;
        p->tlp_acc_cnt = 0;

        if (p->tlp_trails > 1) {
            static const char *kTlpMsl =
                "#include <metal_stdlib>\n"
                "using namespace metal;\n"
                "struct XumTlpUni { uint dw, dh, sfr, clear_flag; float decay, trail_mode, src_2020, dst_2020; };\n"
                "static inline float3 tlp_ycbcr_rgb(float y, float2 uv, uint fr, float is2020) {\n"
                "    float fy = (fr != 0u) ? y : ((y - 16.0f/255.0f) * (255.0f/219.0f));\n"
                "    float cb = (fr != 0u) ? (uv.x - 0.5f) : ((uv.x - 128.0f/255.0f) * (255.0f/224.0f));\n"
                "    float cr = (fr != 0u) ? (uv.y - 0.5f) : ((uv.y - 128.0f/255.0f) * (255.0f/224.0f));\n"
                "    if (is2020 > 0.5f) {\n"
                "        return clamp(float3(fy + 1.474600f*cr, fy - 0.164553f*cb - 0.571353f*cr, fy + 1.881400f*cb), 0.0f, 1.0f);\n"
                "    }\n"
                "    return clamp(float3(fy + 1.5748f*cr, fy - 0.187324f*cb - 0.468124f*cr, fy + 1.8556f*cb), 0.0f, 1.0f);\n"
                "}\n"
                "static inline float3 tlp_rgb_ycbcr(float3 rgb, float is2020) {\n"
                "    rgb = clamp(rgb, 0.0f, 1.0f);\n"
                "    float y, cb, cr;\n"
                "    if (is2020 > 0.5f) {\n"
                "        y  =  0.262700f*rgb.r + 0.678000f*rgb.g + 0.059300f*rgb.b;\n"
                "        cb = -0.139630f*rgb.r - 0.360370f*rgb.g + 0.500000f*rgb.b;\n"
                "        cr =  0.500000f*rgb.r - 0.459786f*rgb.g - 0.040214f*rgb.b;\n"
                "    } else {\n"
                "        y  =  0.2126f*rgb.r + 0.7152f*rgb.g + 0.0722f*rgb.b;\n"
                "        cb = -0.114572f*rgb.r - 0.385428f*rgb.g + 0.5f*rgb.b;\n"
                "        cr =  0.5f*rgb.r - 0.454153f*rgb.g - 0.045847f*rgb.b;\n"
                "    }\n"
                "    return float3(y*(219.0f/255.0f) + 16.0f/255.0f, cb*(224.0f/255.0f) + 128.0f/255.0f, cr*(224.0f/255.0f) + 128.0f/255.0f);\n"
                "}\n"
                "kernel void xum_tlp_acc_kernel(\n"
                "    texture2d<float, access::sample> srcY  [[texture(0)]],\n"
                "    texture2d<float, access::sample> srcUV [[texture(1)]],\n"
                "    texture2d<half,  access::read_write> accTex [[texture(2)]],\n"
                "    constant XumTlpUni &u [[buffer(0)]],\n"
                "    uint2 gid [[thread_position_in_grid]]) {\n"
                "    if (gid.x >= u.dw || gid.y >= u.dh) return;\n"
                "    constexpr sampler s(coord::normalized, address::clamp_to_edge, filter::linear);\n"
                "    float2 uv = (float2(gid) + 0.5f) / float2(float(u.dw), float(u.dh));\n"
                "    half3 c = half3(tlp_ycbcr_rgb(srcY.sample(s, uv).r, srcUV.sample(s, uv).rg, u.sfr, u.src_2020));\n"
                "    if (u.clear_flag != 0u) {\n"
                "        accTex.write(half4(c, half(1.0)), gid);\n"
                "        return;\n"
                "    }\n"
                "    half4 prev = accTex.read(gid);\n"
                "    if (u.trail_mode > 1.5f) {\n"
                "        // Peak-hold Light-Painting / Star-Trail mode\n"
                "        accTex.write(half4(max(prev.rgb, c), half(1.0)), gid);\n"
                "    } else {\n"
                "        // Exponential cinema decay (mode 0) vs uniform average (mode 1)\n"
                "        half d = (u.trail_mode > 0.5f) ? half(1.0) : half(u.decay);\n"
                "        accTex.write(half4(prev.rgb * d + c, prev.a * d + half(1.0)), gid);\n"
                "    }\n"
                "}\n"
                "kernel void xum_tlp_emit_kernel(\n"
                "    texture2d<half,  access::read>  accTex [[texture(0)]],\n"
                "    texture2d<float, access::write> dstY   [[texture(1)]],\n"
                "    texture2d<float, access::write> dstUV  [[texture(2)]],\n"
                "    constant XumTlpUni &u [[buffer(0)]],\n"
                "    uint2 gid [[thread_position_in_grid]]) {\n"
                "    uint x0 = gid.x * 2u, y0 = gid.y * 2u;\n"
                "    if (x0 >= u.dw || y0 >= u.dh) return;\n"
                "    uint x1 = min(x0 + 1u, u.dw - 1u), y1 = min(y0 + 1u, u.dh - 1u);\n"
                "    half4 a00 = accTex.read(uint2(x0, y0));\n"
                "    half4 a10 = accTex.read(uint2(x1, y0));\n"
                "    half4 a01 = accTex.read(uint2(x0, y1));\n"
                "    half4 a11 = accTex.read(uint2(x1, y1));\n"
                "    float3 p00 = tlp_rgb_ycbcr(float3(a00.rgb) / max(1e-4f, float(a00.a)), u.dst_2020);\n"
                "    float3 p10 = tlp_rgb_ycbcr(float3(a10.rgb) / max(1e-4f, float(a10.a)), u.dst_2020);\n"
                "    float3 p01 = tlp_rgb_ycbcr(float3(a01.rgb) / max(1e-4f, float(a01.a)), u.dst_2020);\n"
                "    float3 p11 = tlp_rgb_ycbcr(float3(a11.rgb) / max(1e-4f, float(a11.a)), u.dst_2020);\n"
                "    dstY.write(float4(p00.x, 0.0f, 0.0f, 1.0f), uint2(x0, y0));\n"
                "    if (x0 + 1u < u.dw) dstY.write(float4(p10.x, 0.0f, 0.0f, 1.0f), uint2(x1, y0));\n"
                "    if (y0 + 1u < u.dh) dstY.write(float4(p01.x, 0.0f, 0.0f, 1.0f), uint2(x0, y1));\n"
                "    if (x0 + 1u < u.dw && y0 + 1u < u.dh) dstY.write(float4(p11.x, 0.0f, 0.0f, 1.0f), uint2(x1, y1));\n"
                "    float2 avg = (p00.yz + p10.yz + p01.yz + p11.yz) * 0.25f;\n"
                "    dstUV.write(float4(avg.x, avg.y, 0.0f, 1.0f), gid);\n"
                "}\n";
            int64_t tml = (int64_t)strlen(kTlpMsl);
            p->tlp_acc_pso = xum_compile_cached_pso(p->mtl_device, kTlpMsl, tml, "xum_tlp_acc_kernel", NULL, 0);
            p->tlp_emit_pso = xum_compile_cached_pso(p->mtl_device, kTlpMsl, tml, "xum_tlp_emit_kernel", NULL, 0);
            if (!p->tlp_acc_pso || !p->tlp_emit_pso) return -2;
            MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA16Float
                                                                                          width:(NSUInteger)p->cfg.dst_width
                                                                                         height:(NSUInteger)p->cfg.dst_height
                                                                                      mipmapped:NO];
            td.storageMode = MTLStorageModePrivate;
            td.usage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
            p->tlp_accum_tex = [p->mtl_device newTextureWithDescriptor:td];
            if (!p->tlp_accum_tex) return -3;
        }
        return 0;
    }
}


