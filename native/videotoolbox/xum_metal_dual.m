#include "xum_apple_internal.h"

// ============== Dual-Video Zero-Copy GPU Single-Pass Compositor (xum compose) ==============

typedef struct {
    int32_t codec_a;
    int32_t w_a;
    int32_t h_a;
    int32_t bf_a;
    int32_t codec_b;
    int32_t w_b;
    int32_t h_b;
    int32_t bf_b;
    int32_t dst_codec;
    int32_t dst_w;
    int32_t dst_h;
    int32_t timescale;
    int32_t bitrate_bps;
    int32_t gop;
    float   quality;
    int32_t mode; // 0=pip, 1=hstack, 2=vstack, 3=xfade, 4=wipe
    float   pip_x;
    float   pip_y;
    float   pip_w;
    float   pip_h;
    float   pip_radius;
    float   pip_opacity;
    int32_t pad0;
    int32_t pad1;
} XumDualConfig;

typedef struct {
    uint32_t dst_w;
    uint32_t dst_h;
    uint32_t mode;
    uint32_t has_a;
    uint32_t has_b;
    float    blend_t;
    float    pip_x;
    float    pip_y;
    float    pip_w;
    float    pip_h;
    float    pip_radius;
    float    pip_opacity;
    uint32_t has_la;
    uint32_t has_lb;
    uint32_t has_title;
    uint32_t hdr_flags; // bit0=a2020, bit1=b2020, bit2=dst2020
    uint32_t la_w;
    uint32_t la_h;
    uint32_t lb_w;
    uint32_t lb_h;
    uint32_t ti_w;
    uint32_t ti_h;
    uint32_t pad_l2;
    uint32_t pad_l3;
} XumDualUniforms;

typedef struct {
    CMVideoFormatDescriptionRef fmt;
    VTDecompressionSessionRef session;
    ReorderFrame *q;
    int q_len;
    int q_cap;
    int reorder_depth;
    int flushed;
    int inflight_held;
    CVPixelBufferRef last_pb;
    pthread_mutex_t lock;
    pthread_cond_t cond;
    dispatch_semaphore_t sem;
} XumDualSlot;

typedef struct {
    XumDualConfig cfg;
    int a_p010;
    int b_p010;
    int dst_hdr; // 0=SDR BT.709, 1=HDR10 PQ BT.2020, 2=HLG BT.2020
    XumDualSlot slot_a;
    XumDualSlot slot_b;

    id<MTLDevice> mtl_device;
    id<MTLCommandQueue> mtl_queue;
    id<MTLComputePipelineState> mtl_pso;
    id<MTLTexture> dummy_y;
    id<MTLTexture> dummy_uv;
    id<MTLTexture> dummy_rgba;
    id<MTLTexture> label_a_tex;
    id<MTLTexture> label_b_tex;
    id<MTLTexture> title_tex;
    uint32_t la_w, la_h, lb_w, lb_h, ti_w, ti_h;
    CVMetalTextureCacheRef tex_cache;
    CVPixelBufferPoolRef dst_pool;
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

    int64_t frames_composed;
    int64_t zero_copy_frames;
    int64_t gpu_ns;
    int32_t last_err;
} XumDualPipe;

static void dual_slot_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                         VTDecodeInfoFlags infoFlags, CVImageBufferRef imageBuffer,
                         CMTime pts, CMTime duration) {
    (void)sourceFrameRefCon; (void)infoFlags;
    XumDualSlot *s = (XumDualSlot *)refCon;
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
        if (nq) { s->q = nq; s->q_cap = ncap; }
    }
    if (s->q_len < s->q_cap) {
        s->q[s->q_len++] = (ReorderFrame){ .pb = pb, .pts = pts_v, .duration = dur_v };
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

static int dual_slot_init(XumDualSlot *s, int32_t codec, int32_t w, int32_t h,
                          const uint8_t *ed, int32_t ed_len, int32_t has_bf, int p010) {
    pthread_mutex_init(&s->lock, NULL);
    pthread_cond_init(&s->cond, NULL);
    s->sem = dispatch_semaphore_create(12);
    s->reorder_depth = has_bf ? 5 : 0;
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
    VTDecompressionOutputCallbackRecord cb = { dual_slot_cb, s };
    OSStatus st = VTDecompressionSessionCreate(
        kCFAllocatorDefault, s->fmt, (__bridge CFDictionaryRef)spec,
        (__bridge CFDictionaryRef)dst, &cb, &s->session);
    if (st != noErr || !s->session) {
        CFRelease(s->fmt); s->fmt = NULL;
        return -2;
    }
    VTSessionSetProperty(s->session, kVTDecompressionPropertyKey_RealTime, kCFBooleanFalse);
    return 0;
}

static void dual_slot_destroy(XumDualSlot *s) {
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
}

static CVPixelBufferRef dual_slot_pop(XumDualSlot *s) {
    pthread_mutex_lock(&s->lock);
    while (s->q_len <= s->reorder_depth && !s->flushed) {
        pthread_cond_wait(&s->cond, &s->lock);
    }
    if (s->q_len == 0) {
        pthread_mutex_unlock(&s->lock);
        if (s->last_pb) {
            CVPixelBufferRetain(s->last_pb);
            return s->last_pb;
        }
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
    pthread_mutex_unlock(&s->lock);
    dispatch_semaphore_signal(s->sem);

    if (s->last_pb) CVPixelBufferRelease(s->last_pb);
    s->last_pb = pb;
    CVPixelBufferRetain(s->last_pb);
    return pb;
}

static void dual_enc_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                        VTEncodeInfoFlags infoFlags, CMSampleBufferRef sbuf) {
    (void)sourceFrameRefCon; (void)infoFlags;
    XumDualPipe *d = (XumDualPipe *)refCon;
    if (!d) return;
    if (status != noErr || !sbuf) {
        if (status != noErr) d->last_err = (int32_t)status;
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

    pthread_mutex_lock(&d->out_lock);
    if (fmt && d->extradata == NULL && d->cfg.dst_codec != XUM_CODEC_PRORES) {
        CFDictionaryRef atoms = (CFDictionaryRef)CMFormatDescriptionGetExtension(
            fmt, kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms);
        if (atoms) {
            CFStringRef key = (d->cfg.dst_codec == XUM_CODEC_HEVC) ? CFSTR("hvcC") : CFSTR("avcC");
            CFDataRef data = (CFDataRef)CFDictionaryGetValue(atoms, key);
            if (data) {
                CFIndex len = CFDataGetLength(data);
                if (len > 0) {
                    d->extradata = (uint8_t *)malloc((size_t)len);
                    if (d->extradata) {
                        memcpy(d->extradata, CFDataGetBytePtr(data), (size_t)len);
                        d->extradata_len = (int32_t)len;
                    }
                }
            }
        }
    }
    int64_t start_off = d->out_offset;
    char *dp = NULL;
    size_t at_len = 0;
    OSStatus bst = CMBlockBufferGetDataPointer(bb, 0, &at_len, &total_len, &dp);
    if (bst == kCMBlockBufferNoErr && dp && at_len == total_len) {
        fwrite(dp, 1, total_len, d->out_fp);
    } else {
        uint8_t *tmp = (uint8_t *)malloc(total_len);
        if (tmp) {
            CMBlockBufferCopyDataBytes(bb, 0, total_len, tmp);
            fwrite(tmp, 1, total_len, d->out_fp);
            free(tmp);
        }
    }
    d->out_offset += (int64_t)total_len;
    if (d->sample_count >= d->sample_cap) {
        int64_t ncap = (d->sample_cap == 0) ? 1024 : (d->sample_cap * 2);
        XumEncodedSample *ns = (XumEncodedSample *)realloc(d->samples, (size_t)ncap * sizeof(XumEncodedSample));
        if (ns) { d->samples = ns; d->sample_cap = ncap; }
    }
    if (d->sample_count < d->sample_cap) {
        d->samples[d->sample_count++] = (XumEncodedSample){
            .offset = start_off, .size = (int64_t)total_len,
            .pts = pts, .dts = dts, .duration = dur, .is_key = is_key
        };
    }
    pthread_mutex_unlock(&d->out_lock);
}

void *xum_dual_create(const XumDualConfig *cfg,
                      const uint8_t *ed_a, int64_t len_a,
                      const uint8_t *ed_b, int64_t len_b,
                      const char *msl_src, int64_t msl_len,
                      const char *out_vdat_path,
                      char *err_buf, int64_t err_cap) {
    if (!cfg || !msl_src || !out_vdat_path) return NULL;
    @autoreleasepool {
        XumDualPipe *d = (XumDualPipe *)calloc(1, sizeof(XumDualPipe));
        if (!d) return NULL;
        d->cfg = *cfg;
        d->a_p010 = (int)((cfg->codec_a >> 8) & 1);
        d->b_p010 = (int)((cfg->codec_b >> 8) & 1);
        d->dst_hdr = (int)((cfg->dst_codec >> 8) & 3);
        d->cfg.codec_a = cfg->codec_a & 0xFF;
        d->cfg.codec_b = cfg->codec_b & 0xFF;
        d->cfg.dst_codec = cfg->dst_codec & 0xFF;
        pthread_mutex_init(&d->out_lock, NULL);

        d->out_fp = fopen(out_vdat_path, "wb");
        if (!d->out_fp) {
            if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "failed to open dual vdat");
            free(d); return NULL;
        }
        setvbuf(d->out_fp, NULL, _IOFBF, 1024 * 1024);

        d->mtl_device = MTLCreateSystemDefaultDevice();
        if (!d->mtl_device) { fclose(d->out_fp); free(d); return NULL; }
        d->mtl_queue = [d->mtl_device newCommandQueue];

        // Compile (or load persistent MTLBinaryArchive cache for) Dual-Video Zero-Copy Metal kernel!
        d->mtl_pso = xum_compile_cached_pso(d->mtl_device, msl_src, msl_len, "xum_dual_kernel", err_buf, err_cap);
        if (!d->mtl_pso) {
            if (err_buf && err_cap > 0 && !err_buf[0]) snprintf(err_buf, (size_t)err_cap, "dual Metal PSO failed");
            fclose(d->out_fp); free(d); return NULL;
        }

        // 2x2 dummy neutral Y/UV textures when only one input stream is active during transition lead-in/out
        MTLTextureDescriptor *dy_desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatR8Unorm width:2 height:2 mipmapped:NO];
        dy_desc.usage = MTLTextureUsageShaderRead;
        d->dummy_y = [d->mtl_device newTextureWithDescriptor:dy_desc];
        uint8_t zy[4] = {16, 16, 16, 16};
        [d->dummy_y replaceRegion:MTLRegionMake2D(0, 0, 2, 2) mipmapLevel:0 withBytes:zy bytesPerRow:2];

        MTLTextureDescriptor *duv_desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRG8Unorm width:2 height:2 mipmapped:NO];
        duv_desc.usage = MTLTextureUsageShaderRead;
        d->dummy_uv = [d->mtl_device newTextureWithDescriptor:duv_desc];
        uint8_t zuv[8] = {128, 128, 128, 128, 128, 128, 128, 128};
        [d->dummy_uv replaceRegion:MTLRegionMake2D(0, 0, 2, 2) mipmapLevel:0 withBytes:zuv bytesPerRow:4];

        MTLTextureDescriptor *drgba_desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm width:1 height:1 mipmapped:NO];
        drgba_desc.usage = MTLTextureUsageShaderRead;
        d->dummy_rgba = [d->mtl_device newTextureWithDescriptor:drgba_desc];
        uint8_t zrgba[4] = {0, 0, 0, 0};
        [d->dummy_rgba replaceRegion:MTLRegionMake2D(0, 0, 1, 1) mipmapLevel:0 withBytes:zrgba bytesPerRow:4];

        if (CVMetalTextureCacheCreate(kCFAllocatorDefault, NULL, d->mtl_device, NULL, &d->tex_cache) != kCVReturnSuccess) {
            fclose(d->out_fp); free(d); return NULL;
        }
        NSDictionary *poolAttrs = @{ (__bridge NSString *)kCVPixelBufferPoolMinimumBufferCountKey : @8 };
        OSType dst_pf = (d->dst_hdr > 0)
            ? kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange
            : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
        NSDictionary *pbAttrs = @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(dst_pf),
            (__bridge NSString *)kCVPixelBufferWidthKey : @(cfg->dst_w),
            (__bridge NSString *)kCVPixelBufferHeightKey : @(cfg->dst_h),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
            (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
        };
        if (CVPixelBufferPoolCreate(kCFAllocatorDefault, (__bridge CFDictionaryRef)poolAttrs,
                                    (__bridge CFDictionaryRef)pbAttrs, &d->dst_pool) != kCVReturnSuccess) {
            CFRelease(d->tex_cache); fclose(d->out_fp); free(d); return NULL;
        }

        if (dual_slot_init(&d->slot_a, d->cfg.codec_a, cfg->w_a, cfg->h_a, ed_a, (int32_t)len_a, cfg->bf_a, d->a_p010) != 0 ||
            dual_slot_init(&d->slot_b, d->cfg.codec_b, cfg->w_b, cfg->h_b, ed_b, (int32_t)len_b, cfg->bf_b, d->b_p010) != 0) {
            if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "failed to open dual VideoToolbox decoders");
            dual_slot_destroy(&d->slot_a);
            dual_slot_destroy(&d->slot_b);
            CVPixelBufferPoolRelease(d->dst_pool);
            CFRelease(d->tex_cache);
            fclose(d->out_fp);
            free(d);
            return NULL;
        }

        CMVideoCodecType enc_ct = (d->cfg.dst_codec == XUM_CODEC_H264) ? kCMVideoCodecType_H264
                                : (d->cfg.dst_codec == XUM_CODEC_PRORES) ? kCMVideoCodecType_AppleProRes422
                                : kCMVideoCodecType_HEVC;
        NSDictionary *encSpec = @{
            (__bridge NSString *)kVTVideoEncoderSpecification_EnableHardwareAcceleratedVideoEncoder : @YES
        };
        OSStatus est = VTCompressionSessionCreate(
            kCFAllocatorDefault, cfg->dst_w, cfg->dst_h, enc_ct,
            (__bridge CFDictionaryRef)encSpec, NULL, kCFAllocatorDefault,
            dual_enc_cb, d, &d->enc_session);
        if (est != noErr || !d->enc_session) {
            if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "dual VTCompressionSessionCreate failed (%d)", (int)est);
            dual_slot_destroy(&d->slot_a);
            dual_slot_destroy(&d->slot_b);
            CVPixelBufferPoolRelease(d->dst_pool);
            CFRelease(d->tex_cache);
            fclose(d->out_fp);
            free(d);
            return NULL;
        }
        VTSessionSetProperty(d->enc_session, kVTCompressionPropertyKey_RealTime, kCFBooleanFalse);
        VTSessionSetProperty(d->enc_session, kVTCompressionPropertyKey_AllowFrameReordering, kCFBooleanFalse);
        if (cfg->gop > 0) {
            int32_t g = cfg->gop;
            CFNumberRef gRef = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &g);
            VTSessionSetProperty(d->enc_session, kVTCompressionPropertyKey_MaxKeyFrameInterval, gRef);
            CFRelease(gRef);
        }
        if (cfg->bitrate_bps > 0) {
            int32_t br = cfg->bitrate_bps;
            CFNumberRef brRef = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &br);
            VTSessionSetProperty(d->enc_session, kVTCompressionPropertyKey_AverageBitRate, brRef);
            CFRelease(brRef);
        } else {
            float q = (cfg->quality > 0.01f && cfg->quality <= 1.0f) ? cfg->quality : 0.68f;
            CFNumberRef qRef = CFNumberCreate(kCFAllocatorDefault, kCFNumberFloat32Type, &q);
            VTSessionSetProperty(d->enc_session, kVTCompressionPropertyKey_Quality, qRef);
            CFRelease(qRef);
        }
        if (d->dst_hdr > 0) {
            if (d->cfg.dst_codec == XUM_CODEC_HEVC) {
                VTSessionSetProperty(d->enc_session, kVTCompressionPropertyKey_ProfileLevel, kVTProfileLevel_HEVC_Main10_AutoLevel);
            }
            VTSessionSetProperty(d->enc_session, kVTCompressionPropertyKey_ColorPrimaries, kCVImageBufferColorPrimaries_ITU_R_2020);
            VTSessionSetProperty(d->enc_session, kVTCompressionPropertyKey_TransferFunction,
                                 (d->dst_hdr == 2) ? kCVImageBufferTransferFunction_ITU_R_2100_HLG : kCVImageBufferTransferFunction_SMPTE_ST_2084_PQ);
            VTSessionSetProperty(d->enc_session, kVTCompressionPropertyKey_YCbCrMatrix, kCVImageBufferYCbCrMatrix_ITU_R_2020);
        } else {
            VTSessionSetProperty(d->enc_session, kVTCompressionPropertyKey_ColorPrimaries, kCVImageBufferColorPrimaries_ITU_R_709_2);
            VTSessionSetProperty(d->enc_session, kVTCompressionPropertyKey_TransferFunction, kCVImageBufferTransferFunction_ITU_R_709_2);
            VTSessionSetProperty(d->enc_session, kVTCompressionPropertyKey_YCbCrMatrix, kCVImageBufferYCbCrMatrix_ITU_R_709_2);
        }
        VTCompressionSessionPrepareToEncodeFrames(d->enc_session);
        d->enc_serial_q = dispatch_queue_create("xum.dual.enc", DISPATCH_QUEUE_SERIAL);
        d->in_flight_sem = dispatch_semaphore_create(6);
        return (void *)d;
    }
}

static int64_t dual_slot_feed(XumDualSlot *s, const uint8_t *data, int64_t size,
                              int64_t pts, int64_t dts, int64_t dur, int64_t ts) {
    if (!s || !s->session || !data || size <= 0) return -1;
    dispatch_semaphore_wait(s->sem, DISPATCH_TIME_FOREVER);
    pthread_mutex_lock(&s->lock);
    s->inflight_held++;
    pthread_mutex_unlock(&s->lock);
    @autoreleasepool {
        CMBlockBufferRef bb = NULL;
        OSStatus st = CMBlockBufferCreateWithMemoryBlock(
            kCFAllocatorDefault, (void *)data, (size_t)size, kCFAllocatorNull,
            NULL, 0, (size_t)size, 0, &bb);
        if (st != noErr || !bb) {
            pthread_mutex_lock(&s->lock);
            if (s->inflight_held > 0) s->inflight_held--;
            pthread_mutex_unlock(&s->lock);
            dispatch_semaphore_signal(s->sem);
            return -2;
        }
        CMSampleTimingInfo ti = {
            .duration = (dur > 0) ? CMTimeMake(dur, (int32_t)ts) : kCMTimeInvalid,
            .presentationTimeStamp = CMTimeMake(pts, (int32_t)ts),
            .decodeTimeStamp = CMTimeMake(dts, (int32_t)ts)
        };
        size_t ssz = (size_t)size;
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
        VTDecodeInfoFlags flags = 0;
        st = VTDecompressionSessionDecodeFrame(
            s->session, sb,
            kVTDecodeFrame_EnableAsynchronousDecompression | kVTDecodeFrame_EnableTemporalProcessing,
            NULL, &flags);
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

int64_t xum_dual_feed(void *handle, int64_t which, const uint8_t *data, int64_t size,
                      int64_t pts, int64_t dts, int64_t dur, int64_t ts) {
    XumDualPipe *d = (XumDualPipe *)handle;
    if (!d) return -1;
    return dual_slot_feed(which == 0 ? &d->slot_a : &d->slot_b, data, size, pts, dts, dur, ts);
}

int64_t xum_dual_flush_dec(void *handle, int64_t which) {
    XumDualPipe *d = (XumDualPipe *)handle;
    if (!d) return -1;
    XumDualSlot *s = (which == 0) ? &d->slot_a : &d->slot_b;
    if (s->session) VTDecompressionSessionWaitForAsynchronousFrames(s->session);
    pthread_mutex_lock(&s->lock);
    s->reorder_depth = 0;
    s->flushed = 1;
    pthread_cond_broadcast(&s->cond);
    pthread_mutex_unlock(&s->lock);
    return 0;
}

int64_t xum_dual_step(void *handle, int64_t pop_a, int64_t pop_b, float blend_t,
                      int64_t out_pts, int64_t out_dur) {
    XumDualPipe *d = (XumDualPipe *)handle;
    if (!d) return -1;
    @autoreleasepool {
        CVPixelBufferRef pbA = pop_a ? dual_slot_pop(&d->slot_a) : NULL;
        CVPixelBufferRef pbB = pop_b ? dual_slot_pop(&d->slot_b) : NULL;
        if (!pbA && !pbB) return 1; // both streams exhausted

        CVPixelBufferRef dstPB = NULL;
        if (CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, d->dst_pool, &dstPB) != kCVReturnSuccess || !dstPB) {
            if (pbA) CVPixelBufferRelease(pbA);
            if (pbB) CVPixelBufferRelease(pbB);
            return -2;
        }

        CVMetalTextureRef aYRef = NULL, aUVRef = NULL, bYRef = NULL, bUVRef = NULL, dYRef = NULL, dUVRef = NULL;
        id<MTLTexture> texAY = d->dummy_y, texAUV = d->dummy_uv;
        id<MTLTexture> texBY = d->dummy_y, texBUV = d->dummy_uv;

        if (pbA) {
            MTLPixelFormat ayf = d->a_p010 ? MTLPixelFormatR16Unorm : MTLPixelFormatR8Unorm;
            MTLPixelFormat auvf = d->a_p010 ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
            CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, d->tex_cache, pbA, NULL, ayf,
                CVPixelBufferGetWidthOfPlane(pbA, 0), CVPixelBufferGetHeightOfPlane(pbA, 0), 0, &aYRef);
            CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, d->tex_cache, pbA, NULL, auvf,
                CVPixelBufferGetWidthOfPlane(pbA, 1), CVPixelBufferGetHeightOfPlane(pbA, 1), 1, &aUVRef);
            if (aYRef) texAY = CVMetalTextureGetTexture(aYRef);
            if (aUVRef) texAUV = CVMetalTextureGetTexture(aUVRef);
        }
        if (pbB) {
            MTLPixelFormat byf = d->b_p010 ? MTLPixelFormatR16Unorm : MTLPixelFormatR8Unorm;
            MTLPixelFormat buvf = d->b_p010 ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
            CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, d->tex_cache, pbB, NULL, byf,
                CVPixelBufferGetWidthOfPlane(pbB, 0), CVPixelBufferGetHeightOfPlane(pbB, 0), 0, &bYRef);
            CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, d->tex_cache, pbB, NULL, buvf,
                CVPixelBufferGetWidthOfPlane(pbB, 1), CVPixelBufferGetHeightOfPlane(pbB, 1), 1, &bUVRef);
            if (bYRef) texBY = CVMetalTextureGetTexture(bYRef);
            if (bUVRef) texBUV = CVMetalTextureGetTexture(bUVRef);
        }
        size_t dw = CVPixelBufferGetWidthOfPlane(dstPB, 0);
        size_t dh = CVPixelBufferGetHeightOfPlane(dstPB, 0);
        MTLPixelFormat dyf = (d->dst_hdr > 0) ? MTLPixelFormatR16Unorm : MTLPixelFormatR8Unorm;
        MTLPixelFormat duvf = (d->dst_hdr > 0) ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
        CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, d->tex_cache, dstPB, NULL, dyf,
            dw, dh, 0, &dYRef);
        CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, d->tex_cache, dstPB, NULL, duvf,
            CVPixelBufferGetWidthOfPlane(dstPB, 1), CVPixelBufferGetHeightOfPlane(dstPB, 1), 1, &dUVRef);

        if (!dYRef || !dUVRef) {
            if (aYRef) CFRelease(aYRef); if (aUVRef) CFRelease(aUVRef);
            if (bYRef) CFRelease(bYRef); if (bUVRef) CFRelease(bUVRef);
            if (dYRef) CFRelease(dYRef); if (dUVRef) CFRelease(dUVRef);
            if (pbA) CVPixelBufferRelease(pbA); if (pbB) CVPixelBufferRelease(pbB);
            CVPixelBufferRelease(dstPB);
            return -3;
        }

        // Non-blocking 6-in-flight async Metal -> VideoToolbox ASIC pipeline (0 GPU/CPU sync stalls!)
        dispatch_semaphore_wait(d->in_flight_sem, DISPATCH_TIME_FOREVER);

        XumDualUniforms u = {
            .dst_w = (uint32_t)dw, .dst_h = (uint32_t)dh,
            .mode = (uint32_t)d->cfg.mode,
            .has_a = (pbA != NULL) ? 1u : 0u,
            .has_b = (pbB != NULL) ? 1u : 0u,
            .blend_t = blend_t,
            .pip_x = d->cfg.pip_x, .pip_y = d->cfg.pip_y,
            .pip_w = d->cfg.pip_w, .pip_h = d->cfg.pip_h,
            .pip_radius = d->cfg.pip_radius, .pip_opacity = d->cfg.pip_opacity,
            .has_la = (d->label_a_tex != nil && d->la_w > 0) ? 1u : 0u,
            .has_lb = (d->label_b_tex != nil && d->lb_w > 0) ? 1u : 0u,
            .has_title = (d->title_tex != nil && d->ti_w > 0) ? 1u : 0u,
            .hdr_flags = (d->a_p010 ? 1u : 0u) | (d->b_p010 ? 2u : 0u) | (d->dst_hdr > 0 ? 4u : 0u),
            .la_w = d->la_w, .la_h = d->la_h,
            .lb_w = d->lb_w, .lb_h = d->lb_h,
            .ti_w = d->ti_w, .ti_h = d->ti_h,
            .pad_l2 = 0u, .pad_l3 = 0u
        };

        uint64_t t0 = now_monotonic_ns();
        id<MTLCommandBuffer> cmd = [d->mtl_queue commandBuffer];
        id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
        [enc setComputePipelineState:d->mtl_pso];
        [enc setTexture:texAY atIndex:0];
        [enc setTexture:texAUV atIndex:1];
        [enc setTexture:texBY atIndex:2];
        [enc setTexture:texBUV atIndex:3];
        [enc setTexture:CVMetalTextureGetTexture(dYRef) atIndex:4];
        [enc setTexture:CVMetalTextureGetTexture(dUVRef) atIndex:5];
        [enc setTexture:(d->label_a_tex ? d->label_a_tex : d->dummy_rgba) atIndex:6];
        [enc setTexture:(d->label_b_tex ? d->label_b_tex : d->dummy_rgba) atIndex:7];
        [enc setTexture:(d->title_tex   ? d->title_tex   : d->dummy_rgba) atIndex:8];
        [enc setBytes:&u length:sizeof(u) atIndex:0];
        MTLSize grid = MTLSizeMake((dw + 1) / 2, (dh + 1) / 2, 1);
        MTLSize tg = MTLSizeMake(16, 16, 1);
        [enc dispatchThreads:grid threadsPerThreadgroup:tg];
        [enc endEncoding];

        [cmd addCompletedHandler:^(id<MTLCommandBuffer> cb) {
            uint64_t t1 = now_monotonic_ns();
            if (aYRef) CFRelease(aYRef); if (aUVRef) CFRelease(aUVRef);
            if (bYRef) CFRelease(bYRef); if (bUVRef) CFRelease(bUVRef);
            if (dYRef) CFRelease(dYRef); if (dUVRef) CFRelease(dUVRef);
            if (pbA) CVPixelBufferRelease(pbA);
            if (pbB) CVPixelBufferRelease(pbB);

            if (cb.status != MTLCommandBufferStatusCompleted) {
                d->last_err = -11;
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(d->in_flight_sem);
                return;
            }
            dispatch_async(d->enc_serial_q, ^{
                d->gpu_ns += (int64_t)(t1 - t0);
                d->frames_composed++;
                d->zero_copy_frames++;
                CMTime cm_pts = CMTimeMake(out_pts, d->cfg.timescale);
                CMTime cm_dur = (out_dur > 0) ? CMTimeMake(out_dur, d->cfg.timescale) : kCMTimeInvalid;
                VTEncodeInfoFlags efl = 0;
                OSStatus est = VTCompressionSessionEncodeFrame(d->enc_session, dstPB, cm_pts, cm_dur, NULL, NULL, &efl);
                if (est != noErr) d->last_err = (int32_t)est;
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(d->in_flight_sem);
            });
        }];
        [cmd commit];
        return (int64_t)d->last_err;
    }
}

int64_t xum_dual_finish(void *handle) {
    XumDualPipe *d = (XumDualPipe *)handle;
    if (!d) return -1;
    @autoreleasepool {
        if (d->in_flight_sem) {
            for (int i = 0; i < 6; i++) dispatch_semaphore_wait(d->in_flight_sem, DISPATCH_TIME_FOREVER);
            for (int i = 0; i < 6; i++) dispatch_semaphore_signal(d->in_flight_sem);
        }
        if (d->enc_serial_q) dispatch_sync(d->enc_serial_q, ^{});
        if (d->enc_session) VTCompressionSessionCompleteFrames(d->enc_session, kCMTimeInvalid);
        if (d->out_fp) { fflush(d->out_fp); fclose(d->out_fp); d->out_fp = NULL; }
        if (d->tex_cache) CVMetalTextureCacheFlush(d->tex_cache, 0);
        return (int64_t)d->last_err;
    }
}

int64_t xum_dual_extra_len(void *handle) {
    XumDualPipe *d = (XumDualPipe *)handle;
    return d ? (int64_t)d->extradata_len : 0;
}

int64_t xum_dual_extra_copy(void *handle, uint8_t *dst, int64_t cap) {
    XumDualPipe *d = (XumDualPipe *)handle;
    if (!d || !dst || !d->extradata || d->extradata_len <= 0 || cap < d->extradata_len) return -1;
    memcpy(dst, d->extradata, (size_t)d->extradata_len);
    return (int64_t)d->extradata_len;
}

int64_t xum_dual_sample_count(void *handle) {
    XumDualPipe *d = (XumDualPipe *)handle;
    return d ? d->sample_count : 0;
}

int64_t xum_dual_sample_field(void *handle, int64_t idx, int64_t field) {
    XumDualPipe *d = (XumDualPipe *)handle;
    if (!d || idx < 0 || idx >= d->sample_count) return 0;
    XumEncodedSample s = d->samples[idx];
    if (field == 0) return s.offset;
    if (field == 1) return s.size;
    if (field == 2) return s.pts;
    if (field == 3) return s.dts;
    if (field == 4) return s.duration;
    return s.is_key;
}

int64_t xum_dual_stat(void *handle, int64_t key) {
    XumDualPipe *d = (XumDualPipe *)handle;
    if (!d) return 0;
    if (key == 0) return d->frames_composed;
    if (key == 1) return d->zero_copy_frames;
    if (key == 2) return d->gpu_ns;
    return (int64_t)d->last_err;
}

void xum_dual_destroy(void *handle) {
    XumDualPipe *d = (XumDualPipe *)handle;
    if (!d) return;
    @autoreleasepool {
        dual_slot_destroy(&d->slot_a);
        dual_slot_destroy(&d->slot_b);
        if (d->enc_session) { VTCompressionSessionInvalidate(d->enc_session); CFRelease(d->enc_session); }
        if (d->dst_pool) CVPixelBufferPoolRelease(d->dst_pool);
        if (d->tex_cache) CFRelease(d->tex_cache);
        if (d->out_fp) fclose(d->out_fp);
        free(d->extradata);
        free(d->samples);
        pthread_mutex_destroy(&d->out_lock);
        d->enc_serial_q = nil; d->in_flight_sem = nil;
        d->dummy_y = nil; d->dummy_uv = nil; d->dummy_rgba = nil;
        d->label_a_tex = nil; d->label_b_tex = nil; d->title_tex = nil;
        d->mtl_pso = nil; d->mtl_queue = nil; d->mtl_device = nil;
        free(d);
    }
}

// Render frosted-glass CoreText UTF-8/CJK pill badge into a premultiplied RGBA8 MTLTexture (shared with xum_metal_grid.m)
id<MTLTexture> render_dual_badge_texture(id<MTLDevice> dev, const char *utf8,
                                         int dst_h, double ar, double ag, double ab,
                                         int is_title, uint32_t *out_w, uint32_t *out_h) {
    if (out_w) *out_w = 0;
    if (out_h) *out_h = 0;
    if (!dev || !utf8 || !utf8[0]) return nil;
    NSString *str = [NSString stringWithUTF8String:utf8];
    if (!str || str.length == 0) return nil;
    CGFloat fsz = is_title ? fmax(22.0, (CGFloat)dst_h * 0.036) : fmax(18.0, (CGFloat)dst_h * 0.028);
    CTFontRef font = xum_cached_ctfont(1, fsz);
    CGColorSpaceRef cs = CGColorSpaceCreateDeviceRGB();
    CGFloat whiteC[4] = {0.98, 0.99, 1.0, 1.0};
    CGColorRef colW = CGColorCreate(cs, whiteC);
    NSDictionary *attrs = @{
        (__bridge NSString *)kCTFontAttributeName : (__bridge id)font,
        (__bridge NSString *)kCTForegroundColorAttributeName : (__bridge id)colW
    };
    NSAttributedString *as = [[NSAttributedString alloc] initWithString:str attributes:attrs];
    CTLineRef ctl = CTLineCreateWithAttributedString((__bridge CFAttributedStringRef)as);
    CGFloat asc = 0, desc = 0, lead = 0;
    double tw_f = CTLineGetTypographicBounds(ctl, &asc, &desc, &lead);
    int padX = (int)ceil(fsz * 0.65);
    int padY = (int)ceil(fsz * 0.34);
    int tw = (int)ceil(tw_f) + padX * 2;
    int th = (int)ceil(asc + desc) + padY * 2;
    if (tw < 40) tw = 40;
    if (th < 28) th = 28;
    if (tw > 2400) tw = 2400;
    uint8_t *rgba = (uint8_t *)calloc((size_t)tw * (size_t)th * 4, 1);
    CGContextRef ctx = rgba ? CGBitmapContextCreate(rgba, (size_t)tw, (size_t)th, 8, (size_t)tw * 4, cs,
                                                    kCGImageAlphaPremultipliedLast | kCGBitmapByteOrder32Big) : NULL;
    if (ctx) {
        CGContextSetAllowsAntialiasing(ctx, true);
        CGContextSetShouldAntialias(ctx, true);
        CGContextSetAllowsFontSmoothing(ctx, true);
        CGFloat rad = fmin((CGFloat)th * 0.36, 16.0);
        CGPathRef pill = CGPathCreateWithRoundedRect(CGRectMake(1.5, 1.5, tw - 3.0, th - 3.0), rad, rad, NULL);
        CGContextSaveGState(ctx);
        CGContextAddPath(ctx, pill);
        CGContextClip(ctx);
        CGContextSetRGBFillColor(ctx, 0.04, 0.07, 0.14, 0.88);
        CGContextFillRect(ctx, CGRectMake(0, 0, tw, th));
        CGContextRestoreGState(ctx);
        CGContextSetRGBStrokeColor(ctx, ar, ag, ab, 0.96);
        CGContextSetLineWidth(ctx, is_title ? 2.5 : 2.2);
        CGContextAddPath(ctx, pill);
        CGContextStrokePath(ctx);
        CGPathRelease(pill);
        CGContextSetTextMatrix(ctx, CGAffineTransformIdentity);
        CGFloat baseY = ((CGFloat)th - (asc - desc)) * 0.5;
        CGContextSetTextPosition(ctx, (CGFloat)padX, baseY);
        CTLineDraw(ctl, ctx);
        CGContextRelease(ctx);
    }
    CFRelease(ctl);
    CGColorRelease(colW);
    CGColorSpaceRelease(cs);
    CFRelease(font);
    id<MTLTexture> tex = nil;
    if (rgba) {
        MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                                      width:(NSUInteger)tw height:(NSUInteger)th mipmapped:NO];
        td.usage = MTLTextureUsageShaderRead;
        tex = [dev newTextureWithDescriptor:td];
        if (tex) [tex replaceRegion:MTLRegionMake2D(0, 0, (NSUInteger)tw, (NSUInteger)th) mipmapLevel:0 withBytes:rgba bytesPerRow:(NSUInteger)(tw * 4)];
        free(rgba);
    }
    if (tex) {
        if (out_w) *out_w = (uint32_t)tw;
        if (out_h) *out_h = (uint32_t)th;
    }
    return tex;
}

int64_t xum_dual_set_labels(void *handle, const char *label_a, const char *label_b, const char *title) {
    XumDualPipe *d = (XumDualPipe *)handle;
    if (!d || !d->mtl_device) return -1;
    @autoreleasepool {
        d->label_a_tex = nil; d->la_w = 0; d->la_h = 0;
        d->label_b_tex = nil; d->lb_w = 0; d->lb_h = 0;
        d->title_tex = nil;   d->ti_w = 0; d->ti_h = 0;
        if (label_a && label_a[0]) {
            d->label_a_tex = render_dual_badge_texture(d->mtl_device, label_a, d->cfg.dst_h, 0.22, 0.74, 0.97, 0, &d->la_w, &d->la_h);
        }
        if (label_b && label_b[0]) {
            d->label_b_tex = render_dual_badge_texture(d->mtl_device, label_b, d->cfg.dst_h, 0.98, 0.75, 0.14, 0, &d->lb_w, &d->lb_h);
        }
        if (title && title[0]) {
            d->title_tex = render_dual_badge_texture(d->mtl_device, title, d->cfg.dst_h, 0.22, 0.78, 0.98, 1, &d->ti_w, &d->ti_h);
        }
        return 0;
    }
}

