// Modular 100% Zero-Copy Apple CoreML Neural Engine (ANE / GPU / CPU) + Metal + VideoToolbox Pipe (`xum_metal_coreml.m`):
//   Pipeline:
//     VideoToolbox HW Decode (NV12 BT.709 / 10-bit P010 BT.2020 PQ/HLG IOSurface)
//       -> Metal Kernel 1 (`xum_cml_pre_yuv_to_bgra`, MTLBinaryArchive cached):
//            Bilinear resize + YUV->BGRA/Gray directly into IOSurface CVPixelBufferPool
//       -> Synchronous Apple CoreML Inference (`MLModel predictionFromFeatures:`) on IOSurface
//       -> Zero-Copy `CVMetalTextureCacheCreateTextureFromImage` bind on CoreML output IOSurface
//            (with automatic `MTLTexture replaceRegion` fallback if a model outputs non-IOSurface CVPixelBuffer)
//       -> Metal Kernel 2 (`xum_cml_post_bgra_to_yuv`, MTLBinaryArchive cached):
//            Bilinear resize + blend `mix(orig_rgb, cml_rgb, clamp(blend, 0, 1))` -> NV12 / P010 IOSurface
//       -> Async 6-in-flight Serial VideoToolbox HW Encode (HEVC 8-bit/10-bit HDR10, H.264, ProRes).

#import <CoreML/CoreML.h>
#include "xum_apple_internal.h"
#include "xum_coreml_abi.h"

// ===================== 1. Shared Zero-Copy VideoToolbox Decoder Slot =====================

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
} XumCmlDecSlot;

static void cml_dec_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                       VTDecodeInfoFlags infoFlags, CVImageBufferRef imageBuffer,
                       CMTime pts, CMTime duration) {
    (void)sourceFrameRefCon; (void)infoFlags;
    XumCmlDecSlot *s = (XumCmlDecSlot *)refCon;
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

static int cml_dec_init(XumCmlDecSlot *s, int32_t codec, int32_t w, int32_t h,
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
    VTDecompressionOutputCallbackRecord cb = { cml_dec_cb, s };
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

static int64_t cml_dec_feed(XumCmlDecSlot *s, const uint8_t *pkt, int64_t sz,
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

static int64_t cml_dec_flush(XumCmlDecSlot *s) {
    if (!s || !s->initialized) return -1;
    if (s->session) VTDecompressionSessionWaitForAsynchronousFrames(s->session);
    pthread_mutex_lock(&s->lock);
    s->reorder_depth = 0;
    s->flushed = 1;
    pthread_cond_broadcast(&s->cond);
    pthread_mutex_unlock(&s->lock);
    return 0;
}

static CVPixelBufferRef cml_dec_pop(XumCmlDecSlot *s) {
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

static void cml_dec_destroy(XumCmlDecSlot *s) {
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

static inline int cml_is_p010_pb(CVPixelBufferRef pb, int hint) {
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

// ===================== 2. CoreML Availability, Compilation & Model Inspection =====================

static inline int cml_pf_is_gray(OSType pf) {
    return (pf == kCVPixelFormatType_OneComponent8 ||
            pf == kCVPixelFormatType_OneComponent16Half ||
            pf == kCVPixelFormatType_OneComponent32Float) ? 1 : 0;
}

static const char *cml_color_space_str(OSType pf) {
    if (cml_pf_is_gray(pf)) return "gray";
    if (pf == kCVPixelFormatType_32BGRA) return "bgr";
    return "rgb";
}

typedef struct {
    MLModel *model;
    NSURL *temp_compiled_url;
    int is_temp_compiled;
    NSString *input_name;
    NSString *output_name;
    int32_t in_w;
    int32_t in_h;
    int32_t out_w;
    int32_t out_h;
    OSType in_pf;
    OSType out_pf;
    int valid;
} XumCmlModelInfo;

static void cml_extract_constraint_dims(MLImageConstraint *ic, int32_t hint_w, int32_t hint_h,
                                        int32_t *out_w, int32_t *out_h) {
    int32_t w = (int32_t)ic.pixelsWide;
    int32_t h = (int32_t)ic.pixelsHigh;
    if ((w <= 0 || h <= 0) && ic.sizeConstraint) {
        MLImageSizeConstraint *sc = ic.sizeConstraint;
        if (sc.type == MLImageSizeConstraintTypeEnumerated && sc.enumeratedImageSizes.count > 0) {
            MLImageSize *sz0 = sc.enumeratedImageSizes.firstObject;
            if (w <= 0) w = (int32_t)sz0.pixelsWide;
            if (h <= 0) h = (int32_t)sz0.pixelsHigh;
        } else if (sc.type == MLImageSizeConstraintTypeRange) {
            NSRange wr = sc.pixelsWideRange;
            NSRange hr = sc.pixelsHighRange;
            int32_t tw = (hint_w > 0) ? hint_w : 512;
            int32_t th = (hint_h > 0) ? hint_h : 512;
            if (wr.length > 0) {
                int32_t lo = (int32_t)wr.location;
                int32_t hi = (int32_t)(wr.location + wr.length - 1);
                if (tw < lo) tw = lo;
                if (tw > hi) tw = hi;
                if (w <= 0) w = tw;
            }
            if (hr.length > 0) {
                int32_t lo = (int32_t)hr.location;
                int32_t hi = (int32_t)(hr.location + hr.length - 1);
                if (th < lo) th = lo;
                if (th > hi) th = hi;
                if (h <= 0) h = th;
            }
        }
    }
    *out_w = w;
    *out_h = h;
}

static void cml_model_info_release(XumCmlModelInfo *mi) {
    if (!mi) return;
    mi->model = nil;
    mi->input_name = nil;
    mi->output_name = nil;
    if (mi->is_temp_compiled && mi->temp_compiled_url) {
        [[NSFileManager defaultManager] removeItemAtURL:mi->temp_compiled_url error:nil];
    }
    mi->temp_compiled_url = nil;
    mi->is_temp_compiled = 0;
}

// Loads a .mlmodelc directly OR auto-compiles .mlmodel/.mlpackage into a temp .mlmodelc.
// Returns 0 on successful load (check mi->valid for valid image->image I/O), <0 on load error.
static int cml_load_model(const char *model_path, int64_t compute_units,
                          id<MTLDevice> mtl_dev, int32_t hint_w, int32_t hint_h,
                          XumCmlModelInfo *mi) {
    if (!model_path || !model_path[0] || !mi) return -1;

    NSString *rawPath = [NSString stringWithUTF8String:model_path];
    if (!rawPath || rawPath.length == 0) return -1;
    NSString *stdPath = [rawPath stringByStandardizingPath];

    BOOL isDir = NO;
    if (![[NSFileManager defaultManager] fileExistsAtPath:stdPath isDirectory:&isDir]) {
        return -2;
    }

    NSURL *srcURL = [NSURL fileURLWithPath:stdPath isDirectory:isDir];
    if (!srcURL) return -2;

    NSString *ext = [[stdPath pathExtension] lowercaseString];
    NSURL *loadURL = nil;
    int is_temp = 0;

    if (isDir && [ext isEqualToString:@"mlmodelc"]) {
        loadURL = srcURL;
        is_temp = 0;
    } else {
        __block NSURL *compiledURL = nil;
        __block NSError *compileErr = nil;
        if (@available(macOS 13.0, *)) {
            dispatch_semaphore_t csem = dispatch_semaphore_create(0);
            [MLModel compileModelAtURL:srcURL completionHandler:^(NSURL * _Nullable url, NSError * _Nullable err) {
                compiledURL = url;
                compileErr = err;
                dispatch_semaphore_signal(csem);
            }];
            dispatch_semaphore_wait(csem, DISPATCH_TIME_FOREVER);
        } else {
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
            compiledURL = [MLModel compileModelAtURL:srcURL error:&compileErr];
#pragma clang diagnostic pop
        }
        if (!compiledURL || compileErr) {
            if (compiledURL) {
                [[NSFileManager defaultManager] removeItemAtURL:compiledURL error:nil];
            }
            return -3;
        }
        loadURL = compiledURL;
        is_temp = 1;
    }

    MLModelConfiguration *cfg = [[MLModelConfiguration alloc] init];
    if (compute_units == XUM_COREML_UNITS_ANE) {
        if (@available(macOS 13.0, *)) {
            cfg.computeUnits = MLComputeUnitsCPUAndNeuralEngine;
        } else {
            cfg.computeUnits = MLComputeUnitsAll;
        }
    } else if (compute_units == XUM_COREML_UNITS_GPU) {
        cfg.computeUnits = MLComputeUnitsCPUAndGPU;
    } else if (compute_units == XUM_COREML_UNITS_CPU) {
        cfg.computeUnits = MLComputeUnitsCPUOnly;
    } else {
        cfg.computeUnits = MLComputeUnitsAll;
    }
    if (mtl_dev) {
        cfg.preferredMetalDevice = mtl_dev;
    }

    NSError *loadErr = nil;
    MLModel *model = [MLModel modelWithContentsOfURL:loadURL configuration:cfg error:&loadErr];
    if (!model || loadErr) {
        if (is_temp && loadURL) {
            [[NSFileManager defaultManager] removeItemAtURL:loadURL error:nil];
        }
        return -4;
    }

    mi->model = model;
    mi->temp_compiled_url = is_temp ? loadURL : nil;
    mi->is_temp_compiled = is_temp;
    mi->input_name = nil;
    mi->output_name = nil;
    mi->in_w = 0;
    mi->in_h = 0;
    mi->out_w = 0;
    mi->out_h = 0;
    mi->in_pf = 0;
    mi->out_pf = 0;
    mi->valid = 0;

    MLModelDescription *desc = model.modelDescription;
    NSDictionary<NSString *, MLFeatureDescription *> *inputs = desc.inputDescriptionsByName;
    if (inputs) {
        NSArray<NSString *> *keys = [[inputs allKeys] sortedArrayUsingSelector:@selector(compare:)];
        for (NSString *k in keys) {
            MLFeatureDescription *fd = inputs[k];
            if (fd && fd.type == MLFeatureTypeImage && fd.imageConstraint) {
                mi->input_name = k;
                mi->in_pf = fd.imageConstraint.pixelFormatType;
                cml_extract_constraint_dims(fd.imageConstraint, hint_w, hint_h, &mi->in_w, &mi->in_h);
                break;
            }
        }
    }

    NSDictionary<NSString *, MLFeatureDescription *> *outputs = desc.outputDescriptionsByName;
    if (outputs) {
        NSArray<NSString *> *keys = [[outputs allKeys] sortedArrayUsingSelector:@selector(compare:)];
        for (NSString *k in keys) {
            MLFeatureDescription *fd = outputs[k];
            if (fd && fd.type == MLFeatureTypeImage && fd.imageConstraint) {
                mi->output_name = k;
                mi->out_pf = fd.imageConstraint.pixelFormatType;
                int32_t oh_w = (mi->in_w > 0) ? mi->in_w : hint_w;
                int32_t oh_h = (mi->in_h > 0) ? mi->in_h : hint_h;
                cml_extract_constraint_dims(fd.imageConstraint, oh_w, oh_h, &mi->out_w, &mi->out_h);
                break;
            }
        }
    }

    // If output image dimensions are dynamic/unspecified, default to input dimensions.
    if (mi->output_name && mi->in_w > 0 && mi->in_h > 0) {
        if (mi->out_w <= 0) mi->out_w = mi->in_w;
        if (mi->out_h <= 0) mi->out_h = mi->in_h;
    }

    mi->valid = (mi->input_name != nil && mi->output_name != nil &&
                 mi->in_w > 0 && mi->in_h > 0 &&
                 mi->out_w > 0 && mi->out_h > 0) ? 1 : 0;
    return 0;
}

static size_t cml_json_escape(const char *src, char *dst, size_t cap) {
    if (!dst || cap == 0) return 0;
    size_t pos = 0;
    if (!src) {
        dst[0] = '\0';
        return 0;
    }
    for (const unsigned char *p = (const unsigned char *)src; *p; p++) {
        unsigned char c = *p;
        if (c == '"' || c == '\\') {
            if (pos + 2 >= cap) break;
            dst[pos++] = '\\';
            dst[pos++] = (char)c;
        } else if (c == '\b') {
            if (pos + 2 >= cap) break;
            dst[pos++] = '\\'; dst[pos++] = 'b';
        } else if (c == '\f') {
            if (pos + 2 >= cap) break;
            dst[pos++] = '\\'; dst[pos++] = 'f';
        } else if (c == '\n') {
            if (pos + 2 >= cap) break;
            dst[pos++] = '\\'; dst[pos++] = 'n';
        } else if (c == '\r') {
            if (pos + 2 >= cap) break;
            dst[pos++] = '\\'; dst[pos++] = 'r';
        } else if (c == '\t') {
            if (pos + 2 >= cap) break;
            dst[pos++] = '\\'; dst[pos++] = 't';
        } else if (c < 0x20) {
            if (pos + 6 >= cap) break;
            int n = snprintf(dst + pos, cap - pos, "\\u%04x", (unsigned int)c);
            if (n > 0) pos += (size_t)n;
        } else {
            if (pos + 1 >= cap) break;
            dst[pos++] = (char)c;
        }
    }
    dst[pos] = '\0';
    return pos;
}

int64_t xum_coreml_available(void) {
    @autoreleasepool {
        id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
        if (!dev) return 0;
        if ([MLModel class] == Nil) return 0;
        return 1;
    }
}

int64_t xum_coreml_inspect(const char *model_path, char *out_json, int64_t cap) {
    if (!model_path || !model_path[0] || !out_json || cap <= 2) return -1;
    out_json[0] = '\0';

    @autoreleasepool {
        XumCmlModelInfo mi = {0};
        // Inspect with CPUOnly to avoid expensive ANE/GPU graph specialization solely for metadata read.
        int rc = cml_load_model(model_path, XUM_COREML_UNITS_CPU, nil, 0, 0, &mi);
        if (rc != 0) {
            cml_model_info_release(&mi);
            return (int64_t)rc;
        }

        char esc_path[1024];
        char esc_in[256];
        char esc_out[256];
        cml_json_escape(model_path, esc_path, sizeof(esc_path));
        cml_json_escape(mi.input_name ? [mi.input_name UTF8String] : "", esc_in, sizeof(esc_in));
        cml_json_escape(mi.output_name ? [mi.output_name UTF8String] : "", esc_out, sizeof(esc_out));

        OSType cs_pf = (mi.in_pf != 0) ? mi.in_pf : mi.out_pf;
        const char *cs_str = cml_color_space_str(cs_pf);

        int n = snprintf(out_json, (size_t)cap,
                         "{\"model_path\":\"%s\",\"input_name\":\"%s\",\"output_name\":\"%s\","
                         "\"in_w\":%d,\"in_h\":%d,\"out_w\":%d,\"out_h\":%d,"
                         "\"color_space\":\"%s\",\"valid\":%s}",
                         esc_path, esc_in, esc_out,
                         (int)mi.in_w, (int)mi.in_h, (int)mi.out_w, (int)mi.out_h,
                         cs_str, mi.valid ? "true" : "false");

        cml_model_info_release(&mi);

        if (n < 0 || (int64_t)n >= cap) {
            out_json[0] = '\0';
            return -5;
        }
        return (int64_t)n;
    }
}

// ===================== 3. Embedded Metal Shaders (Pre & Post CoreML Kernels) =====================

typedef struct {
    uint32_t src_w;
    uint32_t src_h;
    uint32_t in_w;
    uint32_t in_h;
    uint32_t src_is_2020; // 0=BT.709 NV12, 1=BT.2020 P010
    uint32_t dst_is_gray; // 0=BGRA8Unorm, 1=R8Unorm
    uint32_t pad0;
    uint32_t pad1;
} XumCmlPreUni;

typedef struct {
    uint32_t src_w;
    uint32_t src_h;
    uint32_t dst_w;
    uint32_t dst_h;
    uint32_t hdr_flags;    // bit0=src2020, bit1=dst2020
    uint32_t out_fmt_mode; // 0=BGRA8/RGBA8(.rgb), 1=Gray(.r), 2=ARGB-as-RGBA8(.gba)
    float    blend;        // 0.0..1.0
    uint32_t pad0;
} XumCmlPostUni;

_Static_assert(sizeof(XumCmlPreUni) == 32, "XumCmlPreUni must match Metal CmlPreUni (32 bytes)");
_Static_assert(sizeof(XumCmlPostUni) == 32, "XumCmlPostUni must match Metal CmlPostUni (32 bytes)");

static const char *XUM_COREML_PIPE_MSL =
"#include <metal_stdlib>\n"
"using namespace metal;\n"
"\n"
"struct CmlPreUni {\n"
"    uint src_w, src_h, in_w, in_h;\n"
"    uint src_is_2020, dst_is_gray, pad0, pad1;\n"
"};\n"
"\n"
"struct CmlPostUni {\n"
"    uint src_w, src_h, dst_w, dst_h;\n"
"    uint hdr_flags, out_fmt_mode;\n"
"    float blend;\n"
"    uint pad0;\n"
"};\n"
"\n"
"static inline float3 cml_sample_yuv(texture2d<float, access::sample> tY,\n"
"                                    texture2d<float, access::sample> tUV,\n"
"                                    sampler samp, float2 uv, bool is2020) {\n"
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
"static inline float3 cml_rgb_to_yuv(float3 rgb, bool is2020) {\n"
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
"kernel void xum_cml_pre_yuv_to_bgra(\n"
"    texture2d<float, access::sample> srcY   [[texture(0)]],\n"
"    texture2d<float, access::sample> srcUV  [[texture(1)]],\n"
"    texture2d<float, access::write>  dstTex [[texture(2)]],\n"
"    constant CmlPreUni &u [[buffer(0)]],\n"
"    uint2 gid [[thread_position_in_grid]]) {\n"
"    if (gid.x >= u.in_w || gid.y >= u.in_h) return;\n"
"    float2 in_sz = float2(float(max(1u, u.in_w)), float(max(1u, u.in_h)));\n"
"    float2 uv = (float2(gid) + 0.5f) / in_sz;\n"
"    constexpr sampler samp(coord::normalized, address::clamp_to_edge, filter::linear);\n"
"    float3 rgb = cml_sample_yuv(srcY, srcUV, samp, uv, (u.src_is_2020 != 0u));\n"
"    if (u.dst_is_gray != 0u) {\n"
"        float lum = clamp(dot(rgb, float3(0.2126f, 0.7152f, 0.0722f)), 0.0f, 1.0f);\n"
"        dstTex.write(float4(lum, 0.0f, 0.0f, 1.0f), gid);\n"
"    } else {\n"
"        dstTex.write(float4(rgb.r, rgb.g, rgb.b, 1.0f), gid);\n"
"    }\n"
"}\n"
"\n"
"static inline float3 cml_post_eval_px(uint px, uint py,\n"
"                                      texture2d<float, access::sample> srcY,\n"
"                                      texture2d<float, access::sample> srcUV,\n"
"                                      texture2d<float, access::sample> cmlTex,\n"
"                                      sampler samp, constant CmlPostUni &u) {\n"
"    float2 dst_sz = float2(float(max(1u, u.dst_w)), float(max(1u, u.dst_h)));\n"
"    float2 uv = (float2(float(px), float(py)) + 0.5f) / dst_sz;\n"
"    bool src2020 = ((u.hdr_flags & 1u) != 0u);\n"
"    bool dst2020 = ((u.hdr_flags & 2u) != 0u);\n"
"    float b = clamp(u.blend, 0.0f, 1.0f);\n"
"    float3 rgb;\n"
"    if (b <= 0.0001f) {\n"
"        rgb = cml_sample_yuv(srcY, srcUV, samp, uv, src2020);\n"
"    } else {\n"
"        float4 c = cmlTex.sample(samp, uv);\n"
"        float3 cml_rgb;\n"
"        if (u.out_fmt_mode == 1u) {\n"
"            cml_rgb = float3(c.r, c.r, c.r);\n"
"        } else if (u.out_fmt_mode == 2u) {\n"
"            cml_rgb = c.gba;\n"
"        } else {\n"
"            cml_rgb = c.rgb;\n"
"        }\n"
"        cml_rgb = clamp(cml_rgb, 0.0f, 1.0f);\n"
"        if (b >= 0.9999f) {\n"
"            rgb = cml_rgb;\n"
"        } else {\n"
"            float3 orig_rgb = cml_sample_yuv(srcY, srcUV, samp, uv, src2020);\n"
"            rgb = mix(orig_rgb, cml_rgb, b);\n"
"        }\n"
"    }\n"
"    return cml_rgb_to_yuv(rgb, dst2020);\n"
"}\n"
"\n"
"kernel void xum_cml_post_bgra_to_yuv(\n"
"    texture2d<float, access::sample> srcY   [[texture(0)]],\n"
"    texture2d<float, access::sample> srcUV  [[texture(1)]],\n"
"    texture2d<float, access::sample> cmlTex [[texture(2)]],\n"
"    texture2d<float, access::write>  dstY   [[texture(3)]],\n"
"    texture2d<float, access::write>  dstUV  [[texture(4)]],\n"
"    constant CmlPostUni &u [[buffer(0)]],\n"
"    uint2 gid [[thread_position_in_grid]]) {\n"
"    uint x0 = gid.x * 2u, y0 = gid.y * 2u;\n"
"    if (x0 >= u.dst_w || y0 >= u.dst_h) return;\n"
"    constexpr sampler samp(coord::normalized, address::clamp_to_edge, filter::linear);\n"
"    uint x1 = min(x0 + 1u, u.dst_w - 1u);\n"
"    uint y1 = min(y0 + 1u, u.dst_h - 1u);\n"
"    float3 p00 = cml_post_eval_px(x0, y0, srcY, srcUV, cmlTex, samp, u);\n"
"    float3 p10 = cml_post_eval_px(x1, y0, srcY, srcUV, cmlTex, samp, u);\n"
"    float3 p01 = cml_post_eval_px(x0, y1, srcY, srcUV, cmlTex, samp, u);\n"
"    float3 p11 = cml_post_eval_px(x1, y1, srcY, srcUV, cmlTex, samp, u);\n"
"    dstY.write(float4(p00.x, 0.0f, 0.0f, 1.0f), uint2(x0, y0));\n"
"    if (x0 + 1u < u.dst_w) dstY.write(float4(p10.x, 0.0f, 0.0f, 1.0f), uint2(x1, y0));\n"
"    if (y0 + 1u < u.dst_h) dstY.write(float4(p01.x, 0.0f, 0.0f, 1.0f), uint2(x0, y1));\n"
"    if (x0 + 1u < u.dst_w && y0 + 1u < u.dst_h) dstY.write(float4(p11.x, 0.0f, 0.0f, 1.0f), uint2(x1, y1));\n"
"    float2 avg_uv = (p00.yz + p10.yz + p01.yz + p11.yz) * 0.25f;\n"
"    dstUV.write(float4(avg_uv.x, avg_uv.y, 0.0f, 1.0f), gid);\n"
"}\n";

// ===================== 4. XumCoreMLPipe (Zero-Copy Decode -> Metal -> CoreML -> Metal -> Encode) =====================

typedef struct {
    int32_t src_codec;
    int32_t dst_codec;
    int32_t src_w;
    int32_t src_h;
    int32_t dst_w;
    int32_t dst_h;
    int32_t timescale;
    int32_t bitrate_bps;
    int32_t gop;
    float   quality;
    float   blend;
    int     src_p010;
    int     dst_hdr; // 0=SDR BT.709 NV12, 1=HDR10 PQ BT.2020 P010, 2=HLG BT.2020 P010

    // CoreML model & metadata
    MLModel *model;
    NSURL *temp_compiled_url;
    int is_temp_compiled;
    NSString *input_name;
    NSString *output_name;
    int32_t model_in_w;
    int32_t model_in_h;
    int32_t model_out_w;
    int32_t model_out_h;
    int in_is_gray;

    XumCmlDecSlot dec;

    // Metal GPU state
    id<MTLDevice> mtl_device;
    id<MTLCommandQueue> mtl_queue;
    id<MTLComputePipelineState> pre_pso;
    id<MTLComputePipelineState> post_pso;
    CVMetalTextureCacheRef tex_cache;
    CVPixelBufferPoolRef in_pool;
    CVPixelBufferPoolRef dst_pool;

    // VideoToolbox encoder & 6-in-flight async encode queue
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

    int64_t frames_encoded;
    int64_t zero_copy_frames;
    int64_t coreml_frames;
    int32_t last_err;
} XumCoreMLPipe;

static void cml_enc_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                       VTEncodeInfoFlags infoFlags, CMSampleBufferRef sbuf) {
    (void)sourceFrameRefCon; (void)infoFlags;
    XumCoreMLPipe *cp = (XumCoreMLPipe *)refCon;
    if (!cp) return;
    if (status != noErr || !sbuf) {
        if (status != noErr) cp->last_err = (int32_t)status;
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

    pthread_mutex_lock(&cp->out_lock);
    if (fmt && cp->extradata == NULL && cp->dst_codec != XUM_CODEC_PRORES) {
        CFDictionaryRef atoms = (CFDictionaryRef)CMFormatDescriptionGetExtension(
            fmt, kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms);
        if (atoms) {
            CFStringRef key = (cp->dst_codec == XUM_CODEC_HEVC) ? CFSTR("hvcC") : CFSTR("avcC");
            CFDataRef data = (CFDataRef)CFDictionaryGetValue(atoms, key);
            if (data) {
                CFIndex len = CFDataGetLength(data);
                if (len > 0) {
                    cp->extradata = (uint8_t *)malloc((size_t)len);
                    if (cp->extradata) {
                        memcpy(cp->extradata, CFDataGetBytePtr(data), (size_t)len);
                        cp->extradata_len = (int32_t)len;
                    }
                }
            }
        }
    }

    if (cp->out_fp) {
        int64_t start_off = cp->out_offset;
        size_t written = 0;
        char *dp = NULL;
        size_t at_len = 0;
        OSStatus bst = CMBlockBufferGetDataPointer(bb, 0, &at_len, &total_len, &dp);
        if (bst == kCMBlockBufferNoErr && dp && at_len == total_len) {
            written = fwrite(dp, 1, total_len, cp->out_fp);
        } else {
            uint8_t *tmp = (uint8_t *)malloc(total_len);
            if (tmp) {
                if (CMBlockBufferCopyDataBytes(bb, 0, total_len, tmp) == kCMBlockBufferNoErr) {
                    written = fwrite(tmp, 1, total_len, cp->out_fp);
                }
                free(tmp);
            }
        }
        if (written == total_len) {
            cp->out_offset += (int64_t)total_len;
            if (cp->sample_count >= cp->sample_cap) {
                int64_t ncap = (cp->sample_cap == 0) ? 1024 : (cp->sample_cap * 2);
                XumEncodedSample *ns = (XumEncodedSample *)realloc(
                    cp->samples, (size_t)ncap * sizeof(XumEncodedSample));
                if (ns) {
                    cp->samples = ns;
                    cp->sample_cap = ncap;
                }
            }
            if (cp->sample_count < cp->sample_cap) {
                cp->samples[cp->sample_count++] = (XumEncodedSample){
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
    pthread_mutex_unlock(&cp->out_lock);
}

// Graceful fallback upload ONLY when CoreML returns a non-IOSurface CVPixelBuffer or unsupported format.
static id<MTLTexture> cml_upload_outpb_fallback(id<MTLDevice> dev, CVPixelBufferRef pb,
                                                OSType pf, uint32_t *out_fmt_mode) {
    if (!dev || !pb) return nil;
    if (CVPixelBufferLockBaseAddress(pb, kCVPixelBufferLock_ReadOnly) != kCVReturnSuccess) return nil;

    size_t ow = CVPixelBufferGetWidth(pb);
    size_t oh = CVPixelBufferGetHeight(pb);
    size_t stride = CVPixelBufferGetBytesPerRow(pb);
    const void *base = CVPixelBufferGetBaseAddress(pb);
    id<MTLTexture> tex = nil;

    if (base && ow > 0 && oh > 0) {
        if (pf == kCVPixelFormatType_OneComponent32Float) {
            // Convert float32 grayscale -> R8Unorm so linear filtering works on every Apple Silicon generation.
            uint8_t *u8buf = (uint8_t *)malloc(ow * oh);
            if (u8buf) {
                const uint8_t *src = (const uint8_t *)base;
                for (size_t y = 0; y < oh; y++) {
                    const float *row = (const float *)(src + y * stride);
                    uint8_t *dst = u8buf + y * ow;
                    for (size_t x = 0; x < ow; x++) {
                        float v = row[x];
                        if (v < 0.0f) v = 0.0f;
                        if (v > 1.0f) v = 1.0f;
                        dst[x] = (uint8_t)(v * 255.0f + 0.5f);
                    }
                }
                MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatR8Unorm
                                                                                              width:ow height:oh mipmapped:NO];
                td.usage = MTLTextureUsageShaderRead;
                td.storageMode = MTLStorageModeShared;
                tex = [dev newTextureWithDescriptor:td];
                if (tex) {
                    [tex replaceRegion:MTLRegionMake2D(0, 0, ow, oh) mipmapLevel:0 withBytes:u8buf bytesPerRow:ow];
                    *out_fmt_mode = 1u;
                }
                free(u8buf);
            }
        } else {
            MTLPixelFormat mfmt = MTLPixelFormatBGRA8Unorm;
            uint32_t mode = 0u;
            if (pf == kCVPixelFormatType_OneComponent8) {
                mfmt = MTLPixelFormatR8Unorm;
                mode = 1u;
            } else if (pf == kCVPixelFormatType_OneComponent16Half) {
                mfmt = MTLPixelFormatR16Float;
                mode = 1u;
            } else if (pf == kCVPixelFormatType_32RGBA) {
                mfmt = MTLPixelFormatRGBA8Unorm;
                mode = 0u;
            } else if (pf == kCVPixelFormatType_32ARGB) {
                mfmt = MTLPixelFormatRGBA8Unorm;
                mode = 2u;
            } else {
                mfmt = MTLPixelFormatBGRA8Unorm;
                mode = 0u;
            }
            MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:mfmt
                                                                                          width:ow height:oh mipmapped:NO];
            td.usage = MTLTextureUsageShaderRead;
            td.storageMode = MTLStorageModeShared;
            tex = [dev newTextureWithDescriptor:td];
            if (tex) {
                [tex replaceRegion:MTLRegionMake2D(0, 0, ow, oh) mipmapLevel:0 withBytes:base bytesPerRow:stride];
                *out_fmt_mode = mode;
            }
        }
    }

    CVPixelBufferUnlockBaseAddress(pb, kCVPixelBufferLock_ReadOnly);
    return tex;
}

void *xum_cml_pipe_create(const char *model_path, int64_t compute_units,
                          int64_t src_codec, int64_t dst_codec,
                          int64_t src_w, int64_t src_h, int64_t dst_w, int64_t dst_h,
                          const uint8_t *ed, int64_t ed_len, int64_t has_bf,
                          int64_t timescale, int64_t bitrate_bps, int64_t gop,
                          float quality, float blend, const char *out_vdat_path) {
    if (!model_path || !model_path[0]) return NULL;
    if (src_w <= 0 || src_h <= 0 || dst_w <= 0 || dst_h <= 0) return NULL;
    if (!out_vdat_path || !out_vdat_path[0]) return NULL;

    @autoreleasepool {
        id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
        if (!dev) return NULL;

        XumCoreMLPipe *cp = (XumCoreMLPipe *)calloc(1, sizeof(XumCoreMLPipe));
        if (!cp) return NULL;

        cp->src_p010 = (int)((src_codec >> 8) & 1);
        cp->dst_hdr  = (int)((dst_codec >> 8) & 3);
        cp->src_codec = (int32_t)(src_codec & 0xFF);
        cp->dst_codec = (int32_t)(dst_codec & 0xFF);
        cp->src_w = (int32_t)src_w;
        cp->src_h = (int32_t)src_h;
        cp->dst_w = (int32_t)dst_w;
        cp->dst_h = (int32_t)dst_h;
        cp->timescale = (timescale > 0) ? (int32_t)timescale : 30000;
        cp->bitrate_bps = (int32_t)bitrate_bps;
        cp->gop = (gop > 0) ? (int32_t)gop : 60;
        cp->quality = quality;
        if (blend < 0.0f) blend = 0.0f;
        if (blend > 1.0f) blend = 1.0f;
        cp->blend = blend;

        pthread_mutex_init(&cp->out_lock, NULL);
        cp->out_lock_init = 1;

        // 1. Load & validate CoreML model (auto-compiling .mlmodel / .mlpackage if needed)
        XumCmlModelInfo mi = {0};
        int mrc = cml_load_model(model_path, compute_units, dev, cp->src_w, cp->src_h, &mi);
        if (mrc != 0 || !mi.valid) {
            cml_model_info_release(&mi);
            xum_cml_pipe_destroy(cp);
            return NULL;
        }
        cp->model = mi.model;
        cp->temp_compiled_url = mi.temp_compiled_url;
        cp->is_temp_compiled = mi.is_temp_compiled;
        cp->input_name = mi.input_name;
        cp->output_name = mi.output_name;
        cp->model_in_w = mi.in_w;
        cp->model_in_h = mi.in_h;
        cp->model_out_w = mi.out_w;
        cp->model_out_h = mi.out_h;
        cp->in_is_gray = cml_pf_is_gray(mi.in_pf);

        // 2. Open output compressed bitstream file
        cp->out_fp = fopen(out_vdat_path, "wb");
        if (!cp->out_fp) {
            xum_cml_pipe_destroy(cp);
            return NULL;
        }
        setvbuf(cp->out_fp, NULL, _IOFBF, 1024 * 1024);

        // 3. Compile both Metal compute kernels via MTLBinaryArchive cache
        cp->mtl_device = dev;
        cp->mtl_queue = [dev newCommandQueue];
        if (!cp->mtl_queue) {
            xum_cml_pipe_destroy(cp);
            return NULL;
        }

        char err_buf[256] = {0};
        int64_t msl_len = (int64_t)strlen(XUM_COREML_PIPE_MSL);
        cp->pre_pso = xum_compile_cached_pso(dev, XUM_COREML_PIPE_MSL, msl_len,
                                             "xum_cml_pre_yuv_to_bgra", err_buf, sizeof(err_buf));
        if (!cp->pre_pso) {
            xum_cml_pipe_destroy(cp);
            return NULL;
        }
        cp->post_pso = xum_compile_cached_pso(dev, XUM_COREML_PIPE_MSL, msl_len,
                                              "xum_cml_post_bgra_to_yuv", err_buf, sizeof(err_buf));
        if (!cp->post_pso) {
            xum_cml_pipe_destroy(cp);
            return NULL;
        }

        if (CVMetalTextureCacheCreate(kCFAllocatorDefault, NULL, dev, NULL, &cp->tex_cache) != kCVReturnSuccess ||
            !cp->tex_cache) {
            xum_cml_pipe_destroy(cp);
            return NULL;
        }

        // 4. Create IOSurface-backed CVPixelBufferPool for CoreML model input (32BGRA or OneComponent8)
        OSType in_pf = cp->in_is_gray ? kCVPixelFormatType_OneComponent8 : kCVPixelFormatType_32BGRA;
        NSDictionary *inPoolAttrs = @{ (__bridge NSString *)kCVPixelBufferPoolMinimumBufferCountKey : @4 };
        NSDictionary *inPbAttrs = @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(in_pf),
            (__bridge NSString *)kCVPixelBufferWidthKey : @(cp->model_in_w),
            (__bridge NSString *)kCVPixelBufferHeightKey : @(cp->model_in_h),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
            (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
        };
        if (CVPixelBufferPoolCreate(kCFAllocatorDefault, (__bridge CFDictionaryRef)inPoolAttrs,
                                    (__bridge CFDictionaryRef)inPbAttrs, &cp->in_pool) != kCVReturnSuccess ||
            !cp->in_pool) {
            xum_cml_pipe_destroy(cp);
            return NULL;
        }

        // 5. Create IOSurface-backed CVPixelBufferPool for encoded YUV output (NV12 or 10-bit P010)
        NSDictionary *dstPoolAttrs = @{ (__bridge NSString *)kCVPixelBufferPoolMinimumBufferCountKey : @8 };
        OSType dst_pf = (cp->dst_hdr > 0)
            ? kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange
            : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
        NSDictionary *dstPbAttrs = @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(dst_pf),
            (__bridge NSString *)kCVPixelBufferWidthKey : @(cp->dst_w),
            (__bridge NSString *)kCVPixelBufferHeightKey : @(cp->dst_h),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
            (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
        };
        if (CVPixelBufferPoolCreate(kCFAllocatorDefault, (__bridge CFDictionaryRef)dstPoolAttrs,
                                    (__bridge CFDictionaryRef)dstPbAttrs, &cp->dst_pool) != kCVReturnSuccess ||
            !cp->dst_pool) {
            xum_cml_pipe_destroy(cp);
            return NULL;
        }

        // 6. Initialize VideoToolbox hardware decoder
        if (cml_dec_init(&cp->dec, cp->src_codec, cp->src_w, cp->src_h, ed, (int32_t)ed_len,
                         (int32_t)has_bf, cp->src_p010) != 0) {
            xum_cml_pipe_destroy(cp);
            return NULL;
        }

        // 7. Initialize VideoToolbox hardware encoder (HEVC 8/10-bit, H.264, ProRes)
        CMVideoCodecType enc_ct = kCMVideoCodecType_HEVC;
        if (cp->dst_codec == XUM_CODEC_H264) enc_ct = kCMVideoCodecType_H264;
        else if (cp->dst_codec == XUM_CODEC_PRORES) enc_ct = kCMVideoCodecType_AppleProRes422;

        NSDictionary *encSpec = @{
            (__bridge NSString *)kVTVideoEncoderSpecification_EnableHardwareAcceleratedVideoEncoder : @YES
        };
        OSStatus est = VTCompressionSessionCreate(
            kCFAllocatorDefault, cp->dst_w, cp->dst_h, enc_ct,
            (__bridge CFDictionaryRef)encSpec, NULL, kCFAllocatorDefault,
            cml_enc_cb, cp, &cp->enc_session);
        if (est != noErr || !cp->enc_session) {
            xum_cml_pipe_destroy(cp);
            return NULL;
        }

        VTSessionSetProperty(cp->enc_session, kVTCompressionPropertyKey_RealTime, kCFBooleanFalse);
        VTSessionSetProperty(cp->enc_session, kVTCompressionPropertyKey_AllowFrameReordering, kCFBooleanFalse);
        VTSessionSetProperty(cp->enc_session, kVTCompressionPropertyKey_MaxKeyFrameInterval,
                             (__bridge CFTypeRef)@(cp->gop));
        if (cp->dst_codec != XUM_CODEC_PRORES) {
            if (cp->bitrate_bps > 0) {
                VTSessionSetProperty(cp->enc_session, kVTCompressionPropertyKey_AverageBitRate,
                                     (__bridge CFTypeRef)@(cp->bitrate_bps));
            } else {
                float q = (cp->quality > 0.01f && cp->quality <= 1.0f) ? cp->quality : 0.72f;
                VTSessionSetProperty(cp->enc_session, kVTCompressionPropertyKey_Quality,
                                     (__bridge CFTypeRef)@(q));
            }
        }
        if (cp->dst_hdr > 0) {
            if (cp->dst_codec == XUM_CODEC_HEVC) {
                VTSessionSetProperty(cp->enc_session, kVTCompressionPropertyKey_ProfileLevel,
                                     kVTProfileLevel_HEVC_Main10_AutoLevel);
            }
            VTSessionSetProperty(cp->enc_session, kVTCompressionPropertyKey_ColorPrimaries,
                                 kCVImageBufferColorPrimaries_ITU_R_2020);
            VTSessionSetProperty(cp->enc_session, kVTCompressionPropertyKey_TransferFunction,
                                 (cp->dst_hdr == 2) ? kCVImageBufferTransferFunction_ITU_R_2100_HLG
                                                    : kCVImageBufferTransferFunction_SMPTE_ST_2084_PQ);
            VTSessionSetProperty(cp->enc_session, kVTCompressionPropertyKey_YCbCrMatrix,
                                 kCVImageBufferYCbCrMatrix_ITU_R_2020);
        } else {
            VTSessionSetProperty(cp->enc_session, kVTCompressionPropertyKey_ColorPrimaries,
                                 kCVImageBufferColorPrimaries_ITU_R_709_2);
            VTSessionSetProperty(cp->enc_session, kVTCompressionPropertyKey_TransferFunction,
                                 kCVImageBufferTransferFunction_ITU_R_709_2);
            VTSessionSetProperty(cp->enc_session, kVTCompressionPropertyKey_YCbCrMatrix,
                                 kCVImageBufferYCbCrMatrix_ITU_R_709_2);
        }
        VTCompressionSessionPrepareToEncodeFrames(cp->enc_session);

        cp->enc_serial_q = dispatch_queue_create("xum.cml.enc", DISPATCH_QUEUE_SERIAL);
        cp->in_flight_sem = dispatch_semaphore_create(6);
        return (void *)cp;
    }
}

int64_t xum_cml_pipe_feed(void *h, const uint8_t *pkt, int64_t sz,
                          int64_t pts, int64_t dts, int64_t dur, int64_t ts) {
    XumCoreMLPipe *cp = (XumCoreMLPipe *)h;
    if (!cp) return -1;
    return cml_dec_feed(&cp->dec, pkt, sz, pts, dts, dur, ts);
}

int64_t xum_cml_pipe_flush_dec(void *h) {
    XumCoreMLPipe *cp = (XumCoreMLPipe *)h;
    if (!cp) return -1;
    return cml_dec_flush(&cp->dec);
}

int64_t xum_cml_pipe_step(void *h, int64_t out_pts, int64_t out_dur) {
    XumCoreMLPipe *cp = (XumCoreMLPipe *)h;
    if (!cp) return -1;

    @autoreleasepool {
        CVPixelBufferRef srcPB = cml_dec_pop(&cp->dec);
        if (!srcPB) return 1; // clean EOF

        int is_src_p010 = cml_is_p010_pb(srcPB, cp->src_p010);
        MTLPixelFormat syf  = is_src_p010 ? MTLPixelFormatR16Unorm  : MTLPixelFormatR8Unorm;
        MTLPixelFormat suvf = is_src_p010 ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
        size_t sw = CVPixelBufferGetWidthOfPlane(srcPB, 0);
        size_t sh = CVPixelBufferGetHeightOfPlane(srcPB, 0);

        CVMetalTextureRef sYRef = NULL, sUVRef = NULL;
        CVReturn rcs0 = CVMetalTextureCacheCreateTextureFromImage(
            kCFAllocatorDefault, cp->tex_cache, srcPB, NULL, syf, sw, sh, 0, &sYRef);
        CVReturn rcs1 = CVMetalTextureCacheCreateTextureFromImage(
            kCFAllocatorDefault, cp->tex_cache, srcPB, NULL, suvf,
            CVPixelBufferGetWidthOfPlane(srcPB, 1), CVPixelBufferGetHeightOfPlane(srcPB, 1), 1, &sUVRef);
        if (rcs0 != kCVReturnSuccess || rcs1 != kCVReturnSuccess || !sYRef || !sUVRef) {
            if (sYRef) CFRelease(sYRef);
            if (sUVRef) CFRelease(sUVRef);
            CVPixelBufferRelease(srcPB);
            cp->last_err = -2;
            return -2;
        }

        // 1. Acquire pooled IOSurface CVPixelBuffer for CoreML input
        CVPixelBufferRef inPB = NULL;
        if (CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, cp->in_pool, &inPB) != kCVReturnSuccess || !inPB) {
            CFRelease(sYRef);
            CFRelease(sUVRef);
            CVPixelBufferRelease(srcPB);
            cp->last_err = -3;
            return -3;
        }

        CVMetalTextureRef inRef = NULL;
        MTLPixelFormat in_mtl_fmt = cp->in_is_gray ? MTLPixelFormatR8Unorm : MTLPixelFormatBGRA8Unorm;
        size_t iw = CVPixelBufferGetWidth(inPB);
        size_t ih = CVPixelBufferGetHeight(inPB);
        if (CVMetalTextureCacheCreateTextureFromImage(
                kCFAllocatorDefault, cp->tex_cache, inPB, NULL,
                in_mtl_fmt, iw, ih, 0, &inRef) != kCVReturnSuccess || !inRef) {
            if (inRef) CFRelease(inRef);
            CVPixelBufferRelease(inPB);
            CFRelease(sYRef);
            CFRelease(sUVRef);
            CVPixelBufferRelease(srcPB);
            cp->last_err = -4;
            return -4;
        }

        // 2. Metal Kernel 1: YUV IOSurface -> BGRA/Gray IOSurface with bilinear resize
        XumCmlPreUni pre_u;
        memset(&pre_u, 0, sizeof(pre_u));
        pre_u.src_w = (uint32_t)sw;
        pre_u.src_h = (uint32_t)sh;
        pre_u.in_w  = (uint32_t)iw;
        pre_u.in_h  = (uint32_t)ih;
        pre_u.src_is_2020 = is_src_p010 ? 1u : 0u;
        pre_u.dst_is_gray = cp->in_is_gray ? 1u : 0u;

        id<MTLCommandBuffer> cmd1 = [cp->mtl_queue commandBuffer];
        id<MTLComputeCommandEncoder> enc1 = [cmd1 computeCommandEncoder];
        [enc1 setComputePipelineState:cp->pre_pso];
        [enc1 setTexture:CVMetalTextureGetTexture(sYRef) atIndex:0];
        [enc1 setTexture:CVMetalTextureGetTexture(sUVRef) atIndex:1];
        [enc1 setTexture:CVMetalTextureGetTexture(inRef) atIndex:2];
        [enc1 setBytes:&pre_u length:sizeof(pre_u) atIndex:0];
        [enc1 dispatchThreads:MTLSizeMake(iw, ih, 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
        [enc1 endEncoding];
        [cmd1 commit];
        // Wait for Kernel 1 to finish populating the input IOSurface before CoreML reads it.
        [cmd1 waitUntilCompleted];
        CFRelease(inRef);

        if (cmd1.status != MTLCommandBufferStatusCompleted) {
            CVPixelBufferRelease(inPB);
            CFRelease(sYRef);
            CFRelease(sUVRef);
            CVPixelBufferRelease(srcPB);
            cp->last_err = -10;
            return -10;
        }

        // 3. Run synchronous CoreML inference directly on the BGRA/Gray IOSurface
        MLFeatureValue *inVal = [MLFeatureValue featureValueWithPixelBuffer:inPB];
        NSDictionary<NSString *, id> *inDict = @{ cp->input_name : inVal };
        NSError *mlErr = nil;
        MLDictionaryFeatureProvider *inProv =
            [[MLDictionaryFeatureProvider alloc] initWithDictionary:inDict error:&mlErr];
        id<MLFeatureProvider> outProv = nil;
        if (inProv && !mlErr) {
            outProv = [cp->model predictionFromFeatures:inProv error:&mlErr];
        }
        // CoreML finished reading inPB; release immediately back to in_pool.
        CVPixelBufferRelease(inPB);
        inPB = NULL;

        MLFeatureValue *outFeat = outProv ? [outProv featureValueForName:cp->output_name] : nil;
        CVPixelBufferRef outPB = (outFeat && outFeat.type == MLFeatureTypeImage)
                                 ? outFeat.imageBufferValue
                                 : NULL;
        if (!outPB) {
            CFRelease(sYRef);
            CFRelease(sUVRef);
            CVPixelBufferRelease(srcPB);
            cp->last_err = -12;
            return -12;
        }
        CVPixelBufferRetain(outPB);

        int64_t cml_n = __sync_add_and_fetch(&cp->coreml_frames, 1);
        if ((cml_n & 31) == 0) {
            CVMetalTextureCacheFlush(cp->tex_cache, 0);
        }

        // 4. Bind CoreML output CVPixelBuffer into Metal (zero-copy primary + safe fallback)
        OSType out_pf = CVPixelBufferGetPixelFormatType(outPB);
        size_t ow = CVPixelBufferGetWidth(outPB);
        size_t oh = CVPixelBufferGetHeight(outPB);
        if (ow > 0 && oh > 0) {
            cp->model_out_w = (int32_t)ow;
            cp->model_out_h = (int32_t)oh;
        }

        MTLPixelFormat out_mtl_fmt = MTLPixelFormatBGRA8Unorm;
        uint32_t out_fmt_mode = 0u;
        int can_zero_copy_fmt = 1;
        if (out_pf == kCVPixelFormatType_OneComponent8) {
            out_mtl_fmt = MTLPixelFormatR8Unorm;
            out_fmt_mode = 1u;
        } else if (out_pf == kCVPixelFormatType_OneComponent16Half) {
            out_mtl_fmt = MTLPixelFormatR16Float;
            out_fmt_mode = 1u;
        } else if (out_pf == kCVPixelFormatType_OneComponent32Float) {
            if (@available(macOS 11.0, *)) {
                if ([cp->mtl_device supports32BitFloatFiltering]) {
                    out_mtl_fmt = MTLPixelFormatR32Float;
                    out_fmt_mode = 1u;
                } else {
                    can_zero_copy_fmt = 0;
                }
            } else {
                can_zero_copy_fmt = 0;
            }
        } else if (out_pf == kCVPixelFormatType_32RGBA) {
            out_mtl_fmt = MTLPixelFormatRGBA8Unorm;
            out_fmt_mode = 0u;
        } else if (out_pf == kCVPixelFormatType_32ARGB) {
            out_mtl_fmt = MTLPixelFormatRGBA8Unorm;
            out_fmt_mode = 2u;
        } else {
            out_mtl_fmt = MTLPixelFormatBGRA8Unorm;
            out_fmt_mode = 0u;
        }

        CVMetalTextureRef outTexRef = NULL;
        id<MTLTexture> texCml = nil;
        id<MTLTexture> fallbackCmlTex = nil;
        int frame_zero_copy = 1;

        if (can_zero_copy_fmt &&
            CVPixelBufferGetIOSurface(outPB) != NULL &&
            CVMetalTextureCacheCreateTextureFromImage(
                kCFAllocatorDefault, cp->tex_cache, outPB, NULL,
                out_mtl_fmt, ow, oh, 0, &outTexRef) == kCVReturnSuccess && outTexRef) {
            texCml = CVMetalTextureGetTexture(outTexRef);
        } else {
            if (outTexRef) { CFRelease(outTexRef); outTexRef = NULL; }
            fallbackCmlTex = cml_upload_outpb_fallback(cp->mtl_device, outPB, out_pf, &out_fmt_mode);
            CVPixelBufferRelease(outPB);
            outPB = NULL;
            if (!fallbackCmlTex) {
                CFRelease(sYRef);
                CFRelease(sUVRef);
                CVPixelBufferRelease(srcPB);
                cp->last_err = -13;
                return -13;
            }
            texCml = fallbackCmlTex;
            frame_zero_copy = 0;
        }

        // 5. Acquire pooled destination YUV IOSurface (bounded by 6-in-flight encode semaphore)
        dispatch_semaphore_wait(cp->in_flight_sem, DISPATCH_TIME_FOREVER);

        CVPixelBufferRef dstPB = NULL;
        if (CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, cp->dst_pool, &dstPB) != kCVReturnSuccess || !dstPB) {
            if (outTexRef) CFRelease(outTexRef);
            if (outPB) CVPixelBufferRelease(outPB);
            CFRelease(sYRef);
            CFRelease(sUVRef);
            CVPixelBufferRelease(srcPB);
            dispatch_semaphore_signal(cp->in_flight_sem);
            cp->last_err = -5;
            return -5;
        }

        CVMetalTextureRef dYRef = NULL, dUVRef = NULL;
        MTLPixelFormat dyf  = (cp->dst_hdr > 0) ? MTLPixelFormatR16Unorm  : MTLPixelFormatR8Unorm;
        MTLPixelFormat duvf = (cp->dst_hdr > 0) ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
        size_t dw = CVPixelBufferGetWidthOfPlane(dstPB, 0);
        size_t dh = CVPixelBufferGetHeightOfPlane(dstPB, 0);

        CVReturn rcd0 = CVMetalTextureCacheCreateTextureFromImage(
            kCFAllocatorDefault, cp->tex_cache, dstPB, NULL, dyf, dw, dh, 0, &dYRef);
        CVReturn rcd1 = CVMetalTextureCacheCreateTextureFromImage(
            kCFAllocatorDefault, cp->tex_cache, dstPB, NULL, duvf,
            CVPixelBufferGetWidthOfPlane(dstPB, 1), CVPixelBufferGetHeightOfPlane(dstPB, 1), 1, &dUVRef);
        if (rcd0 != kCVReturnSuccess || rcd1 != kCVReturnSuccess || !dYRef || !dUVRef) {
            if (dYRef) CFRelease(dYRef);
            if (dUVRef) CFRelease(dUVRef);
            if (outTexRef) CFRelease(outTexRef);
            if (outPB) CVPixelBufferRelease(outPB);
            CFRelease(sYRef);
            CFRelease(sUVRef);
            CVPixelBufferRelease(srcPB);
            CVPixelBufferRelease(dstPB);
            dispatch_semaphore_signal(cp->in_flight_sem);
            cp->last_err = -6;
            return -6;
        }

        // 6. Metal Kernel 2: Bilinear resize + blend CoreML output & source -> NV12 / P010 IOSurface
        XumCmlPostUni post_u;
        memset(&post_u, 0, sizeof(post_u));
        post_u.src_w = (uint32_t)sw;
        post_u.src_h = (uint32_t)sh;
        post_u.dst_w = (uint32_t)dw;
        post_u.dst_h = (uint32_t)dh;
        post_u.hdr_flags = (is_src_p010 ? 1u : 0u) | ((cp->dst_hdr > 0) ? 2u : 0u);
        post_u.out_fmt_mode = out_fmt_mode;
        post_u.blend = cp->blend;

        id<MTLCommandBuffer> cmd2 = [cp->mtl_queue commandBuffer];
        id<MTLComputeCommandEncoder> enc2 = [cmd2 computeCommandEncoder];
        [enc2 setComputePipelineState:cp->post_pso];
        [enc2 setTexture:CVMetalTextureGetTexture(sYRef) atIndex:0];
        [enc2 setTexture:CVMetalTextureGetTexture(sUVRef) atIndex:1];
        [enc2 setTexture:texCml atIndex:2];
        [enc2 setTexture:CVMetalTextureGetTexture(dYRef) atIndex:3];
        [enc2 setTexture:CVMetalTextureGetTexture(dUVRef) atIndex:4];
        [enc2 setBytes:&post_u length:sizeof(post_u) atIndex:0];
        MTLSize grid2 = MTLSizeMake((dw + 1) / 2, (dh + 1) / 2, 1);
        [enc2 dispatchThreads:grid2 threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
        [enc2 endEncoding];
        [cmd2 commit];
        // Wait for Kernel 2 so srcPB/outPB are released cleanly before the next CoreML prediction,
        // and dstPB IOSurface is fully written before VideoToolbox HW encode reads it.
        [cmd2 waitUntilCompleted];

        CFRelease(sYRef);
        CFRelease(sUVRef);
        CFRelease(dYRef);
        CFRelease(dUVRef);
        if (outTexRef) CFRelease(outTexRef);
        if (outPB) CVPixelBufferRelease(outPB);
        CVPixelBufferRelease(srcPB);
        fallbackCmlTex = nil;

        if (cmd2.status != MTLCommandBufferStatusCompleted) {
            CVPixelBufferRelease(dstPB);
            dispatch_semaphore_signal(cp->in_flight_sem);
            cp->last_err = -14;
            return -14;
        }

        // 7. Submit dstPB asynchronously to serial VideoToolbox HW encoder (overlaps next frame's ANE work)
        dispatch_async(cp->enc_serial_q, ^{
            __sync_fetch_and_add(&cp->frames_encoded, 1);
            if (frame_zero_copy) {
                __sync_fetch_and_add(&cp->zero_copy_frames, 1);
            }
            CMTime cm_pts = CMTimeMake(out_pts, cp->timescale);
            CMTime cm_dur = (out_dur > 0) ? CMTimeMake(out_dur, cp->timescale) : kCMTimeInvalid;
            VTEncodeInfoFlags efl = 0;
            OSStatus est = VTCompressionSessionEncodeFrame(
                cp->enc_session, dstPB, cm_pts, cm_dur, NULL, NULL, &efl);
            if (est != noErr) cp->last_err = (int32_t)est;
            CVPixelBufferRelease(dstPB);
            dispatch_semaphore_signal(cp->in_flight_sem);
        });

        return (int64_t)cp->last_err;
    }
}

int64_t xum_cml_pipe_finish(void *h) {
    XumCoreMLPipe *cp = (XumCoreMLPipe *)h;
    if (!cp) return -1;
    @autoreleasepool {
        if (cp->in_flight_sem) {
            for (int i = 0; i < 6; i++) dispatch_semaphore_wait(cp->in_flight_sem, DISPATCH_TIME_FOREVER);
            for (int i = 0; i < 6; i++) dispatch_semaphore_signal(cp->in_flight_sem);
        }
        if (cp->enc_serial_q) dispatch_sync(cp->enc_serial_q, ^{});
        if (cp->enc_session) VTCompressionSessionCompleteFrames(cp->enc_session, kCMTimeInvalid);
        if (cp->out_fp) {
            fflush(cp->out_fp);
            fclose(cp->out_fp);
            cp->out_fp = NULL;
        }
        if (cp->tex_cache) CVMetalTextureCacheFlush(cp->tex_cache, 0);
        return (int64_t)cp->last_err;
    }
}

int64_t xum_cml_pipe_extra_len(void *h) {
    XumCoreMLPipe *cp = (XumCoreMLPipe *)h;
    return cp ? (int64_t)cp->extradata_len : 0;
}

int64_t xum_cml_pipe_extra_copy(void *h, uint8_t *dst, int64_t cap) {
    XumCoreMLPipe *cp = (XumCoreMLPipe *)h;
    if (!cp || !dst || !cp->extradata || cp->extradata_len <= 0 || cap < cp->extradata_len) return -1;
    memcpy(dst, cp->extradata, (size_t)cp->extradata_len);
    return (int64_t)cp->extradata_len;
}

int64_t xum_cml_pipe_sample_count(void *h) {
    XumCoreMLPipe *cp = (XumCoreMLPipe *)h;
    return cp ? cp->sample_count : 0;
}

int64_t xum_cml_pipe_sample_field(void *h, int64_t idx, int64_t field) {
    XumCoreMLPipe *cp = (XumCoreMLPipe *)h;
    if (!cp || idx < 0 || idx >= cp->sample_count) return 0;
    XumEncodedSample s = cp->samples[idx];
    if (field == 0) return s.offset;
    if (field == 1) return s.size;
    if (field == 2) return s.pts;
    if (field == 3) return s.dts;
    if (field == 4) return s.duration;
    return s.is_key;
}

int64_t xum_cml_pipe_stat(void *h, int64_t key) {
    XumCoreMLPipe *cp = (XumCoreMLPipe *)h;
    if (!cp) return 0;
    if (key == 0) return cp->frames_encoded;
    if (key == 1) return cp->zero_copy_frames;
    if (key == 2) return cp->coreml_frames;
    if (key == 3) return (int64_t)cp->last_err;
    if (key == 4) return (int64_t)cp->model_in_w;
    if (key == 5) return (int64_t)cp->model_in_h;
    if (key == 6) return (int64_t)cp->model_out_w;
    if (key == 7) return (int64_t)cp->model_out_h;
    return 0;
}

void xum_cml_pipe_destroy(void *h) {
    XumCoreMLPipe *cp = (XumCoreMLPipe *)h;
    if (!cp) return;
    @autoreleasepool {
        if (cp->in_flight_sem) {
            for (int i = 0; i < 6; i++) dispatch_semaphore_wait(cp->in_flight_sem, DISPATCH_TIME_FOREVER);
            for (int i = 0; i < 6; i++) dispatch_semaphore_signal(cp->in_flight_sem);
        }
        if (cp->enc_serial_q) dispatch_sync(cp->enc_serial_q, ^{});

        cml_dec_destroy(&cp->dec);
        if (cp->enc_session) {
            VTCompressionSessionInvalidate(cp->enc_session);
            CFRelease(cp->enc_session);
            cp->enc_session = NULL;
        }
        if (cp->in_pool) {
            CVPixelBufferPoolRelease(cp->in_pool);
            cp->in_pool = NULL;
        }
        if (cp->dst_pool) {
            CVPixelBufferPoolRelease(cp->dst_pool);
            cp->dst_pool = NULL;
        }
        if (cp->tex_cache) {
            CFRelease(cp->tex_cache);
            cp->tex_cache = NULL;
        }
        if (cp->out_fp) {
            fclose(cp->out_fp);
            cp->out_fp = NULL;
        }
        free(cp->extradata);
        free(cp->samples);
        if (cp->out_lock_init) {
            pthread_mutex_destroy(&cp->out_lock);
            cp->out_lock_init = 0;
        }

        // Release MLModel first before cleaning up any temp compiled .mlmodelc directory.
        cp->model = nil;
        cp->input_name = nil;
        cp->output_name = nil;
        if (cp->is_temp_compiled && cp->temp_compiled_url) {
            [[NSFileManager defaultManager] removeItemAtURL:cp->temp_compiled_url error:nil];
        }
        cp->temp_compiled_url = nil;
        cp->is_temp_compiled = 0;

        cp->enc_serial_q = nil;
        cp->in_flight_sem = nil;
        cp->pre_pso = nil;
        cp->post_pso = nil;
        cp->mtl_queue = nil;
        cp->mtl_device = nil;
        free(cp);
    }
}
