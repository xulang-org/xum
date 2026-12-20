#include "xum_apple_internal.h"

id<MTLDevice> xum_shared_mtl_device(void);
int xum_is_pure_sdr_scale_or_passthrough(const XumPipeConfig *cfg,
                                         const XumFilterUniforms *u,
                                         const char *msl,
                                         int64_t msl_len);

// ============== Single-Decode Multi-Rendition ABR GPU Fan-Out (Track 3) ==============

#define XUM_ABR_MAX_RENDITIONS 8

typedef struct {
    XumPipeConfig cfg;
    XumFilterUniforms uniforms;
    id<MTLComputePipelineState> pso;
    CVPixelBufferPoolRef dst_pool;
    VTPixelTransferSessionRef vt_transfer;
    int fast_path;
    int fast_passthrough;
    VTCompressionSessionRef enc_session;
    FILE *out_fp;
    int64_t out_offset;
    uint8_t *extradata;
    int32_t extradata_len;
    XumEncodedSample *samples;
    int64_t sample_count;
    int64_t sample_cap;
    int64_t frames_encoded;
    pthread_mutex_t out_lock;
    int32_t last_err;
} XumAbrRendition;

typedef struct {
    int32_t src_codec;
    int32_t src_width;
    int32_t src_height;
    int32_t src_pix_fmt;
    int32_t src_full_range;
    int32_t timescale;
    int num_renditions;
    int any_metal;
    XumAbrRendition rends[XUM_ABR_MAX_RENDITIONS];

    id<MTLDevice> mtl_device;
    id<MTLCommandQueue> mtl_queue;
    CVMetalTextureCacheRef tex_cache;
    CMVideoFormatDescriptionRef src_fmt;
    VTDecompressionSessionRef dec_session;

    dispatch_queue_t enc_serial_q;
    dispatch_semaphore_t in_flight_sem;
    pthread_mutex_t reorder_lock;
    ReorderFrame *reorder_buf;
    int reorder_cap;
    int reorder_len;
    int reorder_depth;

    int64_t frames_decoded;
    int64_t frames_filtered;
    int64_t gpu_ns;
    int32_t last_err;
} XumAbrPipe;

static void abr_enc_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                       VTEncodeInfoFlags infoFlags, CMSampleBufferRef sbuf) {
    (void)sourceFrameRefCon; (void)infoFlags;
    XumAbrRendition *r = (XumAbrRendition *)refCon;
    if (!r) return;
    if (status != noErr || !sbuf) {
        if (status != noErr) r->last_err = (int32_t)status;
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

    pthread_mutex_lock(&r->out_lock);
    if (fmt && r->extradata == NULL) {
        CFDictionaryRef atoms = (CFDictionaryRef)CMFormatDescriptionGetExtension(
            fmt, kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms);
        if (atoms) {
            CFStringRef key = (r->cfg.dst_codec == XUM_CODEC_HEVC) ? CFSTR("hvcC") : CFSTR("avcC");
            CFDataRef data = (CFDataRef)CFDictionaryGetValue(atoms, key);
            if (data) {
                CFIndex len = CFDataGetLength(data);
                if (len > 0) {
                    r->extradata = (uint8_t *)malloc((size_t)len);
                    if (r->extradata) {
                        memcpy(r->extradata, CFDataGetBytePtr(data), (size_t)len);
                        r->extradata_len = (int32_t)len;
                    }
                }
            }
        }
    }
    int64_t start_off = r->out_offset;
    char *data_ptr = NULL;
    size_t at_offset_len = 0;
    OSStatus bst = CMBlockBufferGetDataPointer(bb, 0, &at_offset_len, &total_len, &data_ptr);
    if (bst == kCMBlockBufferNoErr && data_ptr && at_offset_len == total_len) {
        fwrite(data_ptr, 1, total_len, r->out_fp);
    } else {
        uint8_t *tmp = (uint8_t *)malloc(total_len);
        if (tmp) {
            CMBlockBufferCopyDataBytes(bb, 0, total_len, tmp);
            fwrite(tmp, 1, total_len, r->out_fp);
            free(tmp);
        }
    }
    r->out_offset += (int64_t)total_len;
    if (r->sample_count >= r->sample_cap) {
        int64_t ncap = (r->sample_cap == 0) ? 1024 : (r->sample_cap * 2);
        XumEncodedSample *ns = (XumEncodedSample *)realloc(r->samples, (size_t)ncap * sizeof(XumEncodedSample));
        if (ns) { r->samples = ns; r->sample_cap = ncap; }
    }
    if (r->sample_count < r->sample_cap) {
        r->samples[r->sample_count++] = (XumEncodedSample){
            .offset = start_off, .size = (int64_t)total_len,
            .pts = pts, .dts = dts, .duration = dur, .is_key = is_key
        };
    }
    r->frames_encoded++;
    pthread_mutex_unlock(&r->out_lock);
}

static int abr_ensure_fast_scaler(XumAbrRendition *r) {
    if (!r->vt_transfer) {
        if (VTPixelTransferSessionCreate(kCFAllocatorDefault, &r->vt_transfer) != noErr || !r->vt_transfer) return 0;
        VTSessionSetProperty(r->vt_transfer, kVTPixelTransferPropertyKey_ScalingMode, kVTScalingMode_Normal);
    }
    if (!r->dst_pool) {
        OSType dcv = r->cfg.dst_full_range ? kCVPixelFormatType_420YpCbCr8BiPlanarFullRange
                                           : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
        NSDictionary *pa = @{ (__bridge NSString *)kCVPixelBufferPoolMinimumBufferCountKey : @10 };
        NSDictionary *pba = @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(dcv),
            (__bridge NSString *)kCVPixelBufferWidthKey : @(r->cfg.dst_width),
            (__bridge NSString *)kCVPixelBufferHeightKey : @(r->cfg.dst_height),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{}
        };
        if (CVPixelBufferPoolCreate(kCFAllocatorDefault, (__bridge CFDictionaryRef)pa,
                                    (__bridge CFDictionaryRef)pba, &r->dst_pool) != kCVReturnSuccess || !r->dst_pool) {
            return 0;
        }
    }
    return 1;
}

static void abr_process_frame(XumAbrPipe *a, CVPixelBufferRef srcPB, int64_t pts, int64_t dur) {
    if (!a || !srcPB) return;
    if (a->last_err != 0) { CVPixelBufferRelease(srcPB); return; }
    dispatch_semaphore_wait(a->in_flight_sem, DISPATCH_TIME_FOREVER);

    @autoreleasepool {
        int N = a->num_renditions;
        size_t sw = CVPixelBufferGetWidthOfPlane(srcPB, 0);
        size_t sh = CVPixelBufferGetHeightOfPlane(srcPB, 0);
        CVPixelBufferRef *dstPBs = (CVPixelBufferRef *)calloc((size_t)N, sizeof(CVPixelBufferRef));
        if (!dstPBs) {
            CVPixelBufferRelease(srcPB);
            dispatch_semaphore_signal(a->in_flight_sem);
            a->last_err = -20;
            return;
        }

        // Pure zero-shader-compile fast path when ALL renditions are pure SDR passthrough/scale
        if (!a->any_metal) {
            uint64_t t0 = now_monotonic_ns();
            int ok = 1;
            for (int i = 0; i < N; i++) {
                XumAbrRendition *r = &a->rends[i];
                if (r->fast_passthrough && sw == (size_t)r->cfg.dst_width && sh == (size_t)r->cfg.dst_height) {
                    CVPixelBufferRetain(srcPB);
                    dstPBs[i] = srcPB;
                } else {
                    if (!abr_ensure_fast_scaler(r) ||
                        CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, r->dst_pool, &dstPBs[i]) != kCVReturnSuccess ||
                        !dstPBs[i] ||
                        VTPixelTransferSessionTransferImage(r->vt_transfer, srcPB, dstPBs[i]) != noErr) {
                        ok = 0;
                        break;
                    }
                }
            }
            uint64_t t1 = now_monotonic_ns();
            CVPixelBufferRelease(srcPB);
            if (!ok) {
                for (int i = 0; i < N; i++) if (dstPBs[i]) CVPixelBufferRelease(dstPBs[i]);
                free(dstPBs);
                a->last_err = -21;
                dispatch_semaphore_signal(a->in_flight_sem);
                return;
            }
            dispatch_async(a->enc_serial_q, ^{
                a->gpu_ns += (int64_t)(t1 - t0);
                a->frames_filtered++;
                CMTime cm_pts = CMTimeMake(pts, a->timescale);
                CMTime cm_dur = (dur > 0) ? CMTimeMake(dur, a->timescale) : kCMTimeInvalid;
                for (int i = 0; i < N; i++) {
                    VTEncodeInfoFlags flags = 0;
                    OSStatus est = VTCompressionSessionEncodeFrame(
                        a->rends[i].enc_session, dstPBs[i], cm_pts, cm_dur, NULL, NULL, &flags);
                    if (est != noErr && a->last_err == 0) a->last_err = (int32_t)est;
                    CVPixelBufferRelease(dstPBs[i]);
                }
                free(dstPBs);
                dispatch_semaphore_signal(a->in_flight_sem);
            });
            return;
        }

        MTLPixelFormat src_y_fmt  = (a->src_pix_fmt == XUM_PIX_P010) ? MTLPixelFormatR16Unorm  : MTLPixelFormatR8Unorm;
        MTLPixelFormat src_uv_fmt = (a->src_pix_fmt == XUM_PIX_P010) ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
        size_t scw = CVPixelBufferGetWidthOfPlane(srcPB, 1);
        size_t sch = CVPixelBufferGetHeightOfPlane(srcPB, 1);

        CVMetalTextureRef srcYRef = NULL, srcUVRef = NULL;
        CVReturn r1 = CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, a->tex_cache, srcPB, NULL, src_y_fmt, sw, sh, 0, &srcYRef);
        CVReturn r2 = CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, a->tex_cache, srcPB, NULL, src_uv_fmt, scw, sch, 1, &srcUVRef);
        if (r1 != kCVReturnSuccess || r2 != kCVReturnSuccess) {
            if (srcYRef) CFRelease(srcYRef);
            if (srcUVRef) CFRelease(srcUVRef);
            free(dstPBs);
            CVPixelBufferRelease(srcPB);
            dispatch_semaphore_signal(a->in_flight_sem);
            a->last_err = -20;
            return;
        }
        id<MTLTexture> srcY = CVMetalTextureGetTexture(srcYRef);
        id<MTLTexture> srcUV = CVMetalTextureGetTexture(srcUVRef);

        CVMetalTextureRef *dstYRefs = (CVMetalTextureRef *)calloc((size_t)N, sizeof(CVMetalTextureRef));
        CVMetalTextureRef *dstUVRefs = (CVMetalTextureRef *)calloc((size_t)N, sizeof(CVMetalTextureRef));

        uint64_t t0 = now_monotonic_ns();
        id<MTLCommandBuffer> cmd = [a->mtl_queue commandBuffer];
        int ok = 1;
        for (int i = 0; i < N; i++) {
            XumAbrRendition *r = &a->rends[i];
            if (r->fast_path) {
                if (r->fast_passthrough && sw == (size_t)r->cfg.dst_width && sh == (size_t)r->cfg.dst_height) {
                    CVPixelBufferRetain(srcPB);
                    dstPBs[i] = srcPB;
                } else if (!abr_ensure_fast_scaler(r) ||
                           CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, r->dst_pool, &dstPBs[i]) != kCVReturnSuccess ||
                           !dstPBs[i] ||
                           VTPixelTransferSessionTransferImage(r->vt_transfer, srcPB, dstPBs[i]) != noErr) {
                    ok = 0; break;
                }
                continue;
            }
            if (CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, r->dst_pool, &dstPBs[i]) != kCVReturnSuccess) {
                ok = 0; break;
            }
            MTLPixelFormat dyf = (r->cfg.dst_pix_fmt == XUM_PIX_P010) ? MTLPixelFormatR16Unorm : MTLPixelFormatR8Unorm;
            MTLPixelFormat duvf = (r->cfg.dst_pix_fmt == XUM_PIX_P010) ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
            size_t dw = CVPixelBufferGetWidthOfPlane(dstPBs[i], 0);
            size_t dh = CVPixelBufferGetHeightOfPlane(dstPBs[i], 0);
            size_t dcw = CVPixelBufferGetWidthOfPlane(dstPBs[i], 1);
            size_t dch = CVPixelBufferGetHeightOfPlane(dstPBs[i], 1);
            if (CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, a->tex_cache, dstPBs[i], NULL, dyf, dw, dh, 0, &dstYRefs[i]) != kCVReturnSuccess ||
                CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, a->tex_cache, dstPBs[i], NULL, duvf, dcw, dch, 1, &dstUVRefs[i]) != kCVReturnSuccess) {
                ok = 0; break;
            }
            XumFilterUniforms u = r->uniforms;
            u.src_w = (uint32_t)sw; u.src_h = (uint32_t)sh;
            u.dst_w = (uint32_t)dw; u.dst_h = (uint32_t)dh;
            id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
            [enc setComputePipelineState:r->pso];
            [enc setTexture:srcY atIndex:0];
            [enc setTexture:srcUV atIndex:1];
            [enc setTexture:CVMetalTextureGetTexture(dstYRefs[i]) atIndex:2];
            [enc setTexture:CVMetalTextureGetTexture(dstUVRefs[i]) atIndex:3];
            [enc setBytes:&u length:sizeof(u) atIndex:0];
            [enc dispatchThreads:MTLSizeMake((dw + 1) / 2, (dh + 1) / 2, 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
            [enc endEncoding];
        }

        if (!ok) {
            for (int i = 0; i < N; i++) {
                if (dstYRefs[i]) CFRelease(dstYRefs[i]);
                if (dstUVRefs[i]) CFRelease(dstUVRefs[i]);
                if (dstPBs[i]) CVPixelBufferRelease(dstPBs[i]);
            }
            free(dstPBs); free(dstYRefs); free(dstUVRefs);
            CFRelease(srcYRef); CFRelease(srcUVRef);
            CVPixelBufferRelease(srcPB);
            dispatch_semaphore_signal(a->in_flight_sem);
            a->last_err = -21;
            return;
        }

        [cmd addCompletedHandler:^(id<MTLCommandBuffer> cb) {
            uint64_t t1 = now_monotonic_ns();
            for (int i = 0; i < N; i++) {
                if (dstYRefs[i]) CFRelease(dstYRefs[i]);
                if (dstUVRefs[i]) CFRelease(dstUVRefs[i]);
            }
            free(dstYRefs); free(dstUVRefs);
            CFRelease(srcYRef); CFRelease(srcUVRef);
            CVPixelBufferRelease(srcPB);

            if (cb.status != MTLCommandBufferStatusCompleted) {
                for (int i = 0; i < N; i++) if (dstPBs[i]) CVPixelBufferRelease(dstPBs[i]);
                free(dstPBs);
                a->last_err = -22;
                dispatch_semaphore_signal(a->in_flight_sem);
                return;
            }
            dispatch_async(a->enc_serial_q, ^{
                a->gpu_ns += (int64_t)(t1 - t0);
                a->frames_filtered++;
                CMTime cm_pts = CMTimeMake(pts, a->timescale);
                CMTime cm_dur = (dur > 0) ? CMTimeMake(dur, a->timescale) : kCMTimeInvalid;
                for (int i = 0; i < N; i++) {
                    VTEncodeInfoFlags flags = 0;
                    OSStatus est = VTCompressionSessionEncodeFrame(
                        a->rends[i].enc_session, dstPBs[i], cm_pts, cm_dur, NULL, NULL, &flags);
                    if (est != noErr && a->last_err == 0) a->last_err = (int32_t)est;
                    CVPixelBufferRelease(dstPBs[i]);
                }
                free(dstPBs);
                dispatch_semaphore_signal(a->in_flight_sem);
            });
        }];
        [cmd commit];
    }
}

static void abr_dec_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                       VTDecodeInfoFlags infoFlags, CVImageBufferRef imageBuffer,
                       CMTime pts, CMTime duration) {
    (void)sourceFrameRefCon; (void)infoFlags;
    XumAbrPipe *a = (XumAbrPipe *)refCon;
    if (!a) return;
    if (status != noErr || !imageBuffer) {
        if (status != noErr) a->last_err = (int32_t)status;
        return;
    }
    pthread_mutex_lock(&a->reorder_lock);
    a->frames_decoded++;
    CVPixelBufferRef pb = (CVPixelBufferRef)imageBuffer;
    CVPixelBufferRetain(pb);
    int64_t pts_v = CMTIME_IS_VALID(pts) ? pts.value : 0;
    int64_t dur_v = CMTIME_IS_VALID(duration) ? duration.value : 0;
    if (a->reorder_depth <= 0) {
        pthread_mutex_unlock(&a->reorder_lock);
        abr_process_frame(a, pb, pts_v, dur_v);
        return;
    }
    a->reorder_buf[a->reorder_len++] = (ReorderFrame){ .pb = pb, .pts = pts_v, .duration = dur_v };
    if (a->reorder_len > a->reorder_depth) {
        int best = 0;
        for (int i = 1; i < a->reorder_len; i++) if (a->reorder_buf[i].pts < a->reorder_buf[best].pts) best = i;
        ReorderFrame rf = a->reorder_buf[best];
        a->reorder_buf[best] = a->reorder_buf[a->reorder_len - 1];
        a->reorder_len--;
        pthread_mutex_unlock(&a->reorder_lock);
        abr_process_frame(a, rf.pb, rf.pts, rf.duration);
        return;
    }
    pthread_mutex_unlock(&a->reorder_lock);
}

void *xum_abr_create(int64_t src_codec, int64_t src_w, int64_t src_h,
                     int64_t src_pix_fmt, int64_t src_full_range,
                     int64_t timescale, int64_t src_has_bframes,
                     const uint8_t *src_extra, int64_t src_extra_len,
                     int64_t num_renditions) {
    if (num_renditions <= 0 || num_renditions > XUM_ABR_MAX_RENDITIONS) return NULL;
    @autoreleasepool {
        XumAbrPipe *a = (XumAbrPipe *)calloc(1, sizeof(XumAbrPipe));
        if (!a) return NULL;
        a->src_codec = (int32_t)src_codec;
        a->src_width = (int32_t)src_w;
        a->src_height = (int32_t)src_h;
        a->src_pix_fmt = (int32_t)src_pix_fmt;
        a->src_full_range = (int32_t)src_full_range;
        a->timescale = (int32_t)timescale;
        a->num_renditions = (int)num_renditions;
        pthread_mutex_init(&a->reorder_lock, NULL);

        a->src_fmt = make_format_desc(a->src_codec, a->src_width, a->src_height, src_extra, (int32_t)src_extra_len);
        if (!a->src_fmt) { free(a); return NULL; }
        a->enc_serial_q = dispatch_queue_create("org.xulang.xum.abr", DISPATCH_QUEUE_SERIAL);
        a->in_flight_sem = dispatch_semaphore_create(8);
        a->reorder_depth = src_has_bframes ? 6 : 0;
        a->reorder_cap = 16;
        a->reorder_buf = (ReorderFrame *)calloc((size_t)a->reorder_cap, sizeof(ReorderFrame));
        return (void *)a;
    }
}

int64_t xum_abr_add_rendition(void *handle, int64_t idx, const XumPipeConfig *cfg,
                              const XumFilterUniforms *uni, const char *msl, int64_t msl_len,
                              const char *vdat_path) {
    XumAbrPipe *a = (XumAbrPipe *)handle;
    if (!a || idx < 0 || idx >= a->num_renditions || !cfg || !uni || !msl || !vdat_path) return -1;
    @autoreleasepool {
        XumAbrRendition *r = &a->rends[idx];
        r->cfg = *cfg;
        r->uniforms = *uni;
        pthread_mutex_init(&r->out_lock, NULL);
        r->out_fp = fopen(vdat_path, "wb");
        if (!r->out_fp) return -2;
        setvbuf(r->out_fp, NULL, _IOFBF, 512 * 1024);

        r->fast_path = xum_is_pure_sdr_scale_or_passthrough(cfg, uni, msl, msl_len);
        if (r->fast_path) {
            r->fast_passthrough = (a->src_width == cfg->dst_width &&
                                   a->src_height == cfg->dst_height &&
                                   a->src_pix_fmt == cfg->dst_pix_fmt &&
                                   a->src_full_range == cfg->dst_full_range) ? 1 : 0;
            if (!r->fast_passthrough) {
                if (!abr_ensure_fast_scaler(r)) return -6;
            }
        } else {
            a->any_metal = 1;
            if (!a->mtl_device) {
                a->mtl_device = xum_shared_mtl_device();
                if (!a->mtl_device) return -3;
                a->mtl_queue = [a->mtl_device newCommandQueue];
                if (CVMetalTextureCacheCreate(kCFAllocatorDefault, NULL, a->mtl_device, NULL, &a->tex_cache) != kCVReturnSuccess) {
                    return -3;
                }
            }
            r->pso = xum_compile_cached_pso(a->mtl_device, msl, msl_len, "xum_fused_kernel", NULL, 0);
            if (!r->pso) return -5;

            OSType dcv = (cfg->dst_pix_fmt == XUM_PIX_P010)
                ? (cfg->dst_full_range ? kCVPixelFormatType_420YpCbCr10BiPlanarFullRange : kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange)
                : (cfg->dst_full_range ? kCVPixelFormatType_420YpCbCr8BiPlanarFullRange : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange);
            NSDictionary *pa = @{ (__bridge NSString *)kCVPixelBufferPoolMinimumBufferCountKey : @10 };
            NSDictionary *pba = @{
                (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(dcv),
                (__bridge NSString *)kCVPixelBufferWidthKey : @(cfg->dst_width),
                (__bridge NSString *)kCVPixelBufferHeightKey : @(cfg->dst_height),
                (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
                (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
            };
            if (CVPixelBufferPoolCreate(kCFAllocatorDefault, (__bridge CFDictionaryRef)pa, (__bridge CFDictionaryRef)pba, &r->dst_pool) != kCVReturnSuccess) return -6;
        }

        CMVideoCodecType ct = (cfg->dst_codec == XUM_CODEC_HEVC) ? kCMVideoCodecType_HEVC : kCMVideoCodecType_H264;
        NSDictionary *es = @{ (__bridge NSString *)kVTVideoEncoderSpecification_EnableHardwareAcceleratedVideoEncoder : @YES };
        if (VTCompressionSessionCreate(kCFAllocatorDefault, cfg->dst_width, cfg->dst_height, ct,
                                       (__bridge CFDictionaryRef)es, NULL, kCFAllocatorDefault,
                                       abr_enc_cb, r, &r->enc_session) != noErr) return -7;
        VTSessionSetProperty(r->enc_session, kVTCompressionPropertyKey_RealTime, kCFBooleanFalse);
        VTSessionSetProperty(r->enc_session, kVTCompressionPropertyKey_MaximizePowerEfficiency, kCFBooleanFalse);
        VTSessionSetProperty(r->enc_session, kVTCompressionPropertyKey_AllowFrameReordering,
                             cfg->allow_bframes ? kCFBooleanTrue : kCFBooleanFalse);
        if (cfg->keyframe_interval > 0) {
            int32_t gop = cfg->keyframe_interval;
            CFNumberRef num = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &gop);
            VTSessionSetProperty(r->enc_session, kVTCompressionPropertyKey_MaxKeyFrameInterval, num);
            CFRelease(num);
        }
        if (cfg->dst_codec == XUM_CODEC_HEVC) {
            CFStringRef prof = (cfg->dst_pix_fmt == XUM_PIX_P010) ? kVTProfileLevel_HEVC_Main10_AutoLevel : kVTProfileLevel_HEVC_Main_AutoLevel;
            VTSessionSetProperty(r->enc_session, kVTCompressionPropertyKey_ProfileLevel, prof);
        } else {
            VTSessionSetProperty(r->enc_session, kVTCompressionPropertyKey_ProfileLevel, kVTProfileLevel_H264_High_AutoLevel);
        }
        if (cfg->bitrate_bps > 0) {
            int32_t br = cfg->bitrate_bps;
            CFNumberRef brn = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &br);
            VTSessionSetProperty(r->enc_session, kVTCompressionPropertyKey_AverageBitRate, brn);
            CFRelease(brn);
        } else {
            float q = (cfg->quality > 0.001f) ? cfg->quality : 0.65f;
            CFNumberRef qn = CFNumberCreate(kCFAllocatorDefault, kCFNumberFloat32Type, &q);
            VTSessionSetProperty(r->enc_session, kVTCompressionPropertyKey_Quality, qn);
            CFRelease(qn);
        }
        VTSessionSetProperty(r->enc_session, kVTCompressionPropertyKey_ColorPrimaries,
                             cfg->dst_primaries == 9 ? kCVImageBufferColorPrimaries_ITU_R_2020 : kCVImageBufferColorPrimaries_ITU_R_709_2);
        VTSessionSetProperty(r->enc_session, kVTCompressionPropertyKey_TransferFunction,
                             cfg->dst_transfer == 16 ? kCVImageBufferTransferFunction_SMPTE_ST_2084_PQ : kCVImageBufferTransferFunction_ITU_R_709_2);
        VTSessionSetProperty(r->enc_session, kVTCompressionPropertyKey_YCbCrMatrix,
                             cfg->dst_matrix == 9 ? kCVImageBufferYCbCrMatrix_ITU_R_2020 : kCVImageBufferYCbCrMatrix_ITU_R_709_2);
        VTCompressionSessionPrepareToEncodeFrames(r->enc_session);
        return 0;
    }
}

int64_t xum_abr_start(void *handle) {
    XumAbrPipe *a = (XumAbrPipe *)handle;
    if (!a) return -1;
    @autoreleasepool {
        OSType scv = (a->src_pix_fmt == XUM_PIX_P010)
            ? (a->src_full_range ? kCVPixelFormatType_420YpCbCr10BiPlanarFullRange : kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange)
            : (a->src_full_range ? kCVPixelFormatType_420YpCbCr8BiPlanarFullRange : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange);
        NSDictionary *ds = @{ (__bridge NSString *)kVTVideoDecoderSpecification_EnableHardwareAcceleratedVideoDecoder : @YES };
        NSDictionary *dd = a->any_metal ? @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(scv),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
            (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
        } : @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(scv),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{}
        };
        VTDecompressionOutputCallbackRecord cb = { abr_dec_cb, a };
        OSStatus st = VTDecompressionSessionCreate(kCFAllocatorDefault, a->src_fmt, (__bridge CFDictionaryRef)ds,
                                                   (__bridge CFDictionaryRef)dd, &cb, &a->dec_session);
        return (st == noErr && a->dec_session) ? 0 : (int64_t)st;
    }
}

int64_t xum_abr_feed(void *handle, const uint8_t *data, int64_t size, int64_t pts, int64_t dts, int64_t dur) {
    XumAbrPipe *a = (XumAbrPipe *)handle;
    if (!a || !data || size <= 0) return -1;
    if (a->last_err != 0) return a->last_err;
    @autoreleasepool {
        CMBlockBufferRef bb = NULL;
        if (CMBlockBufferCreateWithMemoryBlock(kCFAllocatorDefault, (void *)data, (size_t)size, kCFAllocatorNull,
                                               NULL, 0, (size_t)size, 0, &bb) != noErr || !bb) return -2;
        CMSampleTimingInfo ti = {
            .duration = (dur > 0) ? CMTimeMake(dur, a->timescale) : kCMTimeInvalid,
            .presentationTimeStamp = CMTimeMake(pts, a->timescale),
            .decodeTimeStamp = CMTimeMake(dts, a->timescale)
        };
        size_t ssz = (size_t)size;
        CMSampleBufferRef sb = NULL;
        OSStatus st = CMSampleBufferCreateReady(kCFAllocatorDefault, bb, a->src_fmt, 1, 1, &ti, 1, &ssz, &sb);
        CFRelease(bb);
        if (st != noErr || !sb) return -3;
        VTDecodeInfoFlags fl = 0;
        st = VTDecompressionSessionDecodeFrame(a->dec_session, sb,
            kVTDecodeFrame_EnableAsynchronousDecompression | kVTDecodeFrame_EnableTemporalProcessing, NULL, &fl);
        CFRelease(sb);
        return (int64_t)st;
    }
}

int64_t xum_abr_flush(void *handle) {
    XumAbrPipe *a = (XumAbrPipe *)handle;
    if (!a) return -1;
    @autoreleasepool {
        VTDecompressionSessionWaitForAsynchronousFrames(a->dec_session);
        while (a->reorder_len > 0) {
            int best = 0;
            for (int i = 1; i < a->reorder_len; i++) if (a->reorder_buf[i].pts < a->reorder_buf[best].pts) best = i;
            ReorderFrame rf = a->reorder_buf[best];
            a->reorder_buf[best] = a->reorder_buf[a->reorder_len - 1];
            a->reorder_len--;
            abr_process_frame(a, rf.pb, rf.pts, rf.duration);
        }
        for (int i = 0; i < 8; i++) dispatch_semaphore_wait(a->in_flight_sem, DISPATCH_TIME_FOREVER);
        for (int i = 0; i < 8; i++) dispatch_semaphore_signal(a->in_flight_sem);
        dispatch_sync(a->enc_serial_q, ^{});
        for (int i = 0; i < a->num_renditions; i++) {
            XumAbrRendition *r = &a->rends[i];
            if (r->enc_session) VTCompressionSessionCompleteFrames(r->enc_session, kCMTimeInvalid);
            if (r->out_fp) { fflush(r->out_fp); fclose(r->out_fp); r->out_fp = NULL; }
        }
        if (a->tex_cache) CVMetalTextureCacheFlush(a->tex_cache, 0);
        return (int64_t)a->last_err;
    }
}

int64_t xum_abr_extradata_len(void *handle, int64_t idx) {
    XumAbrPipe *a = (XumAbrPipe *)handle;
    if (!a || idx < 0 || idx >= a->num_renditions) return 0;
    return (int64_t)a->rends[idx].extradata_len;
}

int64_t xum_abr_extradata_copy(void *handle, int64_t idx, uint8_t *dst, int64_t cap) {
    XumAbrPipe *a = (XumAbrPipe *)handle;
    if (!a || idx < 0 || idx >= a->num_renditions || !dst) return -1;
    XumAbrRendition *r = &a->rends[idx];
    if (!r->extradata || r->extradata_len <= 0 || cap < r->extradata_len) return -1;
    memcpy(dst, r->extradata, (size_t)r->extradata_len);
    return (int64_t)r->extradata_len;
}

int64_t xum_abr_sample_count(void *handle, int64_t idx) {
    XumAbrPipe *a = (XumAbrPipe *)handle;
    if (!a || idx < 0 || idx >= a->num_renditions) return 0;
    return a->rends[idx].sample_count;
}

int64_t xum_abr_sample_field(void *handle, int64_t idx, int64_t sidx, int64_t field) {
    XumAbrPipe *a = (XumAbrPipe *)handle;
    if (!a || idx < 0 || idx >= a->num_renditions) return 0;
    XumAbrRendition *r = &a->rends[idx];
    if (sidx < 0 || sidx >= r->sample_count) return 0;
    XumEncodedSample s = r->samples[sidx];
    if (field == 0) return s.offset;
    if (field == 1) return s.size;
    if (field == 2) return s.pts;
    if (field == 3) return s.dts;
    if (field == 4) return s.duration;
    return s.is_key;
}

int64_t xum_abr_stat(void *handle, int64_t key) {
    XumAbrPipe *a = (XumAbrPipe *)handle;
    if (!a) return 0;
    if (key == 0) return a->frames_decoded;
    if (key == 1) return a->frames_filtered;
    if (key == 2) return a->gpu_ns;
    return (int64_t)a->last_err;
}

void xum_abr_destroy(void *handle) {
    XumAbrPipe *a = (XumAbrPipe *)handle;
    if (!a) return;
    @autoreleasepool {
        if (a->dec_session) { VTDecompressionSessionInvalidate(a->dec_session); CFRelease(a->dec_session); }
        for (int i = 0; i < a->num_renditions; i++) {
            XumAbrRendition *r = &a->rends[i];
            if (r->enc_session) { VTCompressionSessionInvalidate(r->enc_session); CFRelease(r->enc_session); }
            if (r->vt_transfer) { VTPixelTransferSessionInvalidate(r->vt_transfer); CFRelease(r->vt_transfer); }
            if (r->dst_pool) CVPixelBufferPoolRelease(r->dst_pool);
            if (r->out_fp) fclose(r->out_fp);
            free(r->extradata);
            free(r->samples);
            pthread_mutex_destroy(&r->out_lock);
            r->pso = nil;
        }
        if (a->src_fmt) CFRelease(a->src_fmt);
        if (a->tex_cache) CFRelease(a->tex_cache);
        for (int i = 0; i < a->reorder_len; i++) if (a->reorder_buf[i].pb) CVPixelBufferRelease(a->reorder_buf[i].pb);
        free(a->reorder_buf);
        pthread_mutex_destroy(&a->reorder_lock);
        a->mtl_queue = nil;
        a->mtl_device = nil;
        free(a);
    }
}

