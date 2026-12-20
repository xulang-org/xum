#include "xum_apple_internal.h"

// ============== GPU RGBA Image-Sequence & Ken Burns Slideshow Hardware Encoder ==============

typedef struct {
    uint32_t dst_w, dst_h;
    uint32_t a_w, a_h;
    uint32_t b_w, b_h;
    float scale_a, pan_ax, pan_ay;
    float scale_b, pan_bx, pan_by;
    float blend_t;
    uint32_t has_b;
} XumImgKbUniforms;

static const char *XUM_IMG_KB_MSL =
"#include <metal_stdlib>\n"
"using namespace metal;\n"
"struct KbUni {\n"
"  uint dst_w, dst_h, a_w, a_h, b_w, b_h;\n"
"  float scale_a, pan_ax, pan_ay;\n"
"  float scale_b, pan_bx, pan_by;\n"
"  float blend_t; uint has_b;\n"
"};\n"
"static inline float3 sample_kb(texture2d<float, access::sample> tex, uint sw, uint sh,\n"
"                               float2 uv, uint dw, uint dh, float sc, float px, float py) {\n"
"  constexpr sampler s(coord::normalized, address::clamp_to_edge, filter::linear);\n"
"  float src_ar = float(sw) / max(1.0f, float(sh));\n"
"  float dst_ar = float(dw) / max(1.0f, float(dh));\n"
"  float2 c = uv - float2(0.5f, 0.5f);\n"
"  if (src_ar > dst_ar) { c.x *= dst_ar / src_ar; }\n"
"  else { c.y *= src_ar / dst_ar; }\n"
"  c = c / max(0.25f, sc) + float2(0.5f + px, 0.5f + py);\n"
"  return tex.sample(s, clamp(c, float2(0.0f), float2(1.0f))).rgb;\n"
"}\n"
"static inline float3 rgb_to_ycbcr709(float3 rgb) {\n"
"  float y  =  0.2126f * rgb.r + 0.7152f * rgb.g + 0.0722f * rgb.b;\n"
"  float cb = -0.114572f * rgb.r - 0.385428f * rgb.g + 0.5f * rgb.b;\n"
"  float cr =  0.5f * rgb.r - 0.454153f * rgb.g - 0.045847f * rgb.b;\n"
"  return float3((16.0f + 219.0f * y) / 255.0f,\n"
"                (128.0f + 224.0f * cb) / 255.0f,\n"
"                (128.0f + 224.0f * cr) / 255.0f);\n"
"}\n"
"kernel void xum_img_kb_nv12(\n"
"  texture2d<float, access::sample> texA [[texture(0)]],\n"
"  texture2d<float, access::sample> texB [[texture(1)]],\n"
"  texture2d<float, access::write> outY  [[texture(2)]],\n"
"  texture2d<float, access::write> outUV [[texture(3)]],\n"
"  constant KbUni &u [[buffer(0)]],\n"
"  uint2 gid [[thread_position_in_grid]]) {\n"
"  uint x0 = gid.x * 2, y0 = gid.y * 2;\n"
"  if (x0 >= u.dst_w || y0 >= u.dst_h) return;\n"
"  float2 uv_sum = float2(0.0f);\n"
"  float cnt = 0.0f;\n"
"  for (uint dy = 0; dy < 2; dy++) {\n"
"    for (uint dx = 0; dx < 2; dx++) {\n"
"      uint px = x0 + dx, py = y0 + dy;\n"
"      if (px >= u.dst_w || py >= u.dst_h) continue;\n"
"      float2 uv = (float2(px, py) + 0.5f) / float2(u.dst_w, u.dst_h);\n"
"      float3 c = sample_kb(texA, u.a_w, u.a_h, uv, u.dst_w, u.dst_h, u.scale_a, u.pan_ax, u.pan_ay);\n"
"      if (u.has_b != 0 && u.blend_t > 0.0001f) {\n"
"        float3 cb = sample_kb(texB, u.b_w, u.b_h, uv, u.dst_w, u.dst_h, u.scale_b, u.pan_bx, u.pan_by);\n"
"        c = mix(c, cb, clamp(u.blend_t, 0.0f, 1.0f));\n"
"      }\n"
"      float3 yuv = rgb_to_ycbcr709(clamp(c, 0.0f, 1.0f));\n"
"      outY.write(float4(yuv.x, 0, 0, 1), uint2(px, py));\n"
"      uv_sum += yuv.yz;\n"
"      cnt += 1.0f;\n"
"    }\n"
"  }\n"
"  float2 uv_avg = uv_sum / max(1.0f, cnt);\n"
"  outUV.write(float4(uv_avg.x, uv_avg.y, 0, 1), gid);\n"
"}\n"
"static inline float4 sample_kb_rgba(texture2d<float, access::sample> tex, uint sw, uint sh,\n"
"                                    float2 uv, uint dw, uint dh, float sc, float px, float py) {\n"
"  constexpr sampler s(coord::normalized, address::clamp_to_edge, filter::linear);\n"
"  float src_ar = float(sw) / max(1.0f, float(sh));\n"
"  float dst_ar = float(dw) / max(1.0f, float(dh));\n"
"  float2 c = uv - float2(0.5f, 0.5f);\n"
"  if (src_ar > dst_ar) { c.x *= dst_ar / src_ar; }\n"
"  else { c.y *= src_ar / dst_ar; }\n"
"  c = c / max(0.25f, sc) + float2(0.5f + px, 0.5f + py);\n"
"  return tex.sample(s, clamp(c, float2(0.0f), float2(1.0f)));\n"
"}\n"
"kernel void xum_img_kb_bgra(\n"
"  texture2d<float, access::sample> texA [[texture(0)]],\n"
"  texture2d<float, access::sample> texB [[texture(1)]],\n"
"  texture2d<float, access::write> outBGRA [[texture(2)]],\n"
"  constant KbUni &u [[buffer(0)]],\n"
"  uint2 gid [[thread_position_in_grid]]) {\n"
"  if (gid.x >= u.dst_w || gid.y >= u.dst_h) return;\n"
"  float2 uv = (float2(gid.x, gid.y) + 0.5f) / float2(u.dst_w, u.dst_h);\n"
"  float4 c = sample_kb_rgba(texA, u.a_w, u.a_h, uv, u.dst_w, u.dst_h, u.scale_a, u.pan_ax, u.pan_ay);\n"
"  if (u.has_b != 0 && u.blend_t > 0.0001f) {\n"
"    float4 cb = sample_kb_rgba(texB, u.b_w, u.b_h, uv, u.dst_w, u.dst_h, u.scale_b, u.pan_bx, u.pan_by);\n"
"    c = mix(c, cb, clamp(u.blend_t, 0.0f, 1.0f));\n"
"  }\n"
"  outBGRA.write(clamp(c, 0.0f, 1.0f), gid);\n"
"}\n";

typedef struct {
    int32_t dst_codec, dst_w, dst_h, timescale, bitrate_bps, gop;
    int32_t is_alpha_bgra, prores_profile;
    float quality;
    id<MTLDevice> mtl_device;
    id<MTLCommandQueue> mtl_queue;
    id<MTLComputePipelineState> mtl_pso;
    id<MTLTexture> slot_tex[2];
    uint32_t slot_w[2], slot_h[2];
    id<MTLTexture> slot_ring[2][16];
    uint32_t ring_w[2][16], ring_h[2][16];
    int ring_cur[2];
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
    int64_t sample_count, sample_cap;
    pthread_mutex_t out_lock;
    int32_t last_err;
} XumImgEnc;

static void imgenc_cb(void *refCon, void *frameRef, OSStatus status, VTEncodeInfoFlags flags, CMSampleBufferRef sbuf) {
    (void)frameRef; (void)flags;
    XumImgEnc *e = (XumImgEnc *)refCon;
    if (!e || status != noErr || !sbuf) {
        if (e && status != noErr) __sync_bool_compare_and_swap(&e->last_err, 0, (int32_t)status);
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

    pthread_mutex_lock(&e->out_lock);
    CMFormatDescriptionRef fmt = CMSampleBufferGetFormatDescription(sbuf);
    if (fmt && e->extradata == NULL && e->dst_codec != XUM_CODEC_PRORES) {
        CFDictionaryRef atoms = (CFDictionaryRef)CMFormatDescriptionGetExtension(
            fmt, kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms);
        if (atoms) {
            CFStringRef key = (e->dst_codec == XUM_CODEC_HEVC) ? CFSTR("hvcC") : CFSTR("avcC");
            CFDataRef data = (CFDataRef)CFDictionaryGetValue(atoms, key);
            if (data) {
                CFIndex len = CFDataGetLength(data);
                if (len > 0) {
                    e->extradata = (uint8_t *)malloc((size_t)len);
                    if (e->extradata) {
                        memcpy(e->extradata, CFDataGetBytePtr(data), (size_t)len);
                        e->extradata_len = (int32_t)len;
                    }
                }
            }
        }
    }
    if (!e->out_fp) {
        __sync_bool_compare_and_swap(&e->last_err, 0, -13);
        pthread_mutex_unlock(&e->out_lock);
        return;
    }
    int64_t start_off = e->out_offset;
    char *dp = NULL;
    size_t at_len = 0;
    int write_ok = 0;
    OSStatus bst = CMBlockBufferGetDataPointer(bb, 0, &at_len, &total_len, &dp);
    if (bst == kCMBlockBufferNoErr && dp && at_len == total_len) {
        write_ok = (fwrite(dp, 1, total_len, e->out_fp) == total_len);
    } else {
        uint8_t *tmp = (uint8_t *)malloc(total_len);
        if (tmp) {
            if (CMBlockBufferCopyDataBytes(bb, 0, total_len, tmp) == kCMBlockBufferNoErr) {
                write_ok = (fwrite(tmp, 1, total_len, e->out_fp) == total_len);
            }
            free(tmp);
        }
    }
    if (!write_ok) {
        __sync_bool_compare_and_swap(&e->last_err, 0, -13);
        pthread_mutex_unlock(&e->out_lock);
        return;
    }
    e->out_offset += (int64_t)total_len;
    if (e->sample_count >= e->sample_cap) {
        int64_t ncap = (e->sample_cap == 0) ? 1024 : (e->sample_cap * 2);
        XumEncodedSample *ns = (XumEncodedSample *)realloc(e->samples, (size_t)ncap * sizeof(XumEncodedSample));
        if (ns) { e->samples = ns; e->sample_cap = ncap; }
    }
    if (e->sample_count < e->sample_cap) {
        e->samples[e->sample_count++] = (XumEncodedSample){
            .offset = start_off, .size = (int64_t)total_len,
            .pts = pts, .dts = dts, .duration = dur, .is_key = is_key
        };
    }
    pthread_mutex_unlock(&e->out_lock);
}

static void imgenc_nil_arc(XumImgEnc *e) {
    if (!e) return;
    e->enc_serial_q = nil;
    e->in_flight_sem = nil;
    for (int s = 0; s < 2; s++) {
        for (int r = 0; r < 16; r++) e->slot_ring[s][r] = nil;
    }
    e->slot_tex[0] = nil;
    e->slot_tex[1] = nil;
    e->mtl_pso = nil;
    e->mtl_queue = nil;
    e->mtl_device = nil;
}

void *xum_imgenc_create(int64_t dst_codec, int64_t dst_w, int64_t dst_h,
                        int64_t timescale, int64_t bitrate_bps, int64_t gop,
                        float quality, const char *out_vdat_path) {
    if (!out_vdat_path || dst_w <= 0 || dst_h <= 0) return NULL;
    @autoreleasepool {
        XumImgEnc *e = (XumImgEnc *)calloc(1, sizeof(XumImgEnc));
        if (!e) return NULL;
        int32_t base_codec = (int32_t)(dst_codec & 0xFF);
        int32_t prores_prof = (int32_t)((dst_codec >> 8) & 0xFF);
        e->dst_codec = base_codec;
        e->prores_profile = prores_prof;
        e->is_alpha_bgra = (base_codec == XUM_CODEC_PRORES && prores_prof == 4) ? 1 : 0;
        e->dst_w = (int32_t)dst_w;
        e->dst_h = (int32_t)dst_h;
        e->timescale = (int32_t)(timescale > 0 ? timescale : 30000);
        e->bitrate_bps = (int32_t)bitrate_bps;
        e->gop = (int32_t)(gop > 0 ? gop : 60);
        e->quality = quality;
        pthread_mutex_init(&e->out_lock, NULL);

        e->out_fp = fopen(out_vdat_path, "wb");
        if (!e->out_fp) { pthread_mutex_destroy(&e->out_lock); free(e); return NULL; }

        e->mtl_device = MTLCreateSystemDefaultDevice();
        if (!e->mtl_device) { fclose(e->out_fp); pthread_mutex_destroy(&e->out_lock); imgenc_nil_arc(e); free(e); return NULL; }
        e->mtl_queue = [e->mtl_device newCommandQueue];
        NSError *nsErr = nil;
        NSString *src = [NSString stringWithUTF8String:XUM_IMG_KB_MSL];
        id<MTLLibrary> lib = [e->mtl_device newLibraryWithSource:src options:nil error:&nsErr];
        NSString *kname = e->is_alpha_bgra ? @"xum_img_kb_bgra" : @"xum_img_kb_nv12";
        id<MTLFunction> fn = lib ? [lib newFunctionWithName:kname] : nil;
        if (fn) e->mtl_pso = [e->mtl_device newComputePipelineStateWithFunction:fn error:&nsErr];
        if (!e->mtl_pso) { fclose(e->out_fp); pthread_mutex_destroy(&e->out_lock); imgenc_nil_arc(e); free(e); return NULL; }

        // Seed 2x2 dummy textures for both slots
        uint8_t black[16] = {0};
        for (int s = 0; s < 2; s++) {
            MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm width:2 height:2 mipmapped:NO];
            td.usage = MTLTextureUsageShaderRead;
            e->slot_tex[s] = [e->mtl_device newTextureWithDescriptor:td];
            [e->slot_tex[s] replaceRegion:MTLRegionMake2D(0, 0, 2, 2) mipmapLevel:0 withBytes:black bytesPerRow:8];
            e->slot_w[s] = 2; e->slot_h[s] = 2;
        }

        if (CVMetalTextureCacheCreate(kCFAllocatorDefault, NULL, e->mtl_device, NULL, &e->tex_cache) != kCVReturnSuccess) {
            fclose(e->out_fp); pthread_mutex_destroy(&e->out_lock); imgenc_nil_arc(e); free(e); return NULL;
        }
        OSType pool_fmt = e->is_alpha_bgra ? kCVPixelFormatType_32BGRA : kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
        NSDictionary *poolAttrs = @{ (__bridge NSString *)kCVPixelBufferPoolMinimumBufferCountKey : @8 };
        NSDictionary *pbAttrs = @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(pool_fmt),
            (__bridge NSString *)kCVPixelBufferWidthKey : @(e->dst_w),
            (__bridge NSString *)kCVPixelBufferHeightKey : @(e->dst_h),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
            (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
        };
        if (CVPixelBufferPoolCreate(kCFAllocatorDefault, (__bridge CFDictionaryRef)poolAttrs,
                                    (__bridge CFDictionaryRef)pbAttrs, &e->dst_pool) != kCVReturnSuccess) {
            CFRelease(e->tex_cache); fclose(e->out_fp); pthread_mutex_destroy(&e->out_lock); imgenc_nil_arc(e); free(e); return NULL;
        }

        CMVideoCodecType enc_ct = kCMVideoCodecType_HEVC;
        if (base_codec == XUM_CODEC_H264) {
            enc_ct = kCMVideoCodecType_H264;
        } else if (base_codec == XUM_CODEC_PRORES) {
            if (prores_prof == 1) enc_ct = kCMVideoCodecType_AppleProRes422Proxy;
            else if (prores_prof == 2) enc_ct = kCMVideoCodecType_AppleProRes422LT;
            else if (prores_prof == 3) enc_ct = kCMVideoCodecType_AppleProRes422HQ;
            else if (prores_prof == 4) enc_ct = kCMVideoCodecType_AppleProRes4444;
            else enc_ct = kCMVideoCodecType_AppleProRes422;
        }
        NSDictionary *encSpec = @{
            (__bridge NSString *)kVTVideoEncoderSpecification_EnableHardwareAcceleratedVideoEncoder : @YES
        };
        OSStatus est = VTCompressionSessionCreate(
            kCFAllocatorDefault, e->dst_w, e->dst_h, enc_ct,
            (__bridge CFDictionaryRef)encSpec, NULL, kCFAllocatorDefault,
            imgenc_cb, e, &e->enc_session);
        if (est != noErr || !e->enc_session) {
            CVPixelBufferPoolRelease(e->dst_pool); CFRelease(e->tex_cache);
            fclose(e->out_fp); pthread_mutex_destroy(&e->out_lock); imgenc_nil_arc(e); free(e); return NULL;
        }
        VTSessionSetProperty(e->enc_session, kVTCompressionPropertyKey_RealTime, kCFBooleanFalse);
        VTSessionSetProperty(e->enc_session, kVTCompressionPropertyKey_AllowFrameReordering, kCFBooleanFalse);
        int32_t g = e->gop;
        CFNumberRef gRef = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &g);
        VTSessionSetProperty(e->enc_session, kVTCompressionPropertyKey_MaxKeyFrameInterval, gRef);
        CFRelease(gRef);
        if (e->bitrate_bps > 0) {
            int32_t br = e->bitrate_bps;
            CFNumberRef brRef = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &br);
            VTSessionSetProperty(e->enc_session, kVTCompressionPropertyKey_AverageBitRate, brRef);
            CFRelease(brRef);
        } else {
            float q = (e->quality > 0.01f && e->quality <= 1.0f) ? e->quality : 0.72f;
            CFNumberRef qRef = CFNumberCreate(kCFAllocatorDefault, kCFNumberFloat32Type, &q);
            VTSessionSetProperty(e->enc_session, kVTCompressionPropertyKey_Quality, qRef);
            CFRelease(qRef);
        }
        VTSessionSetProperty(e->enc_session, kVTCompressionPropertyKey_ColorPrimaries, kCVImageBufferColorPrimaries_ITU_R_709_2);
        VTSessionSetProperty(e->enc_session, kVTCompressionPropertyKey_TransferFunction, kCVImageBufferTransferFunction_ITU_R_709_2);
        VTSessionSetProperty(e->enc_session, kVTCompressionPropertyKey_YCbCrMatrix, kCVImageBufferYCbCrMatrix_ITU_R_709_2);
        VTCompressionSessionPrepareToEncodeFrames(e->enc_session);
        e->enc_serial_q = dispatch_queue_create("xum.imgenc.enc", DISPATCH_QUEUE_SERIAL);
        e->in_flight_sem = dispatch_semaphore_create(6);
        return (void *)e;
    }
}

int64_t xum_imgenc_set_slot(void *handle, int64_t slot, const uint8_t *rgba, int64_t w, int64_t h) {
    XumImgEnc *e = (XumImgEnc *)handle;
    if (!e || !rgba || w <= 0 || h <= 0 || (slot != 0 && slot != 1)) return -1;
    @autoreleasepool {
        // 16-texture ring per slot with 6-in-flight semaphore guarantees zero GPU pipeline stall for BOTH slots!
        int s = (int)slot;
        int idx = e->ring_cur[s];
        e->ring_cur[s] = (e->ring_cur[s] + 1) & 15;
        if ((uint32_t)w != e->ring_w[s][idx] || (uint32_t)h != e->ring_h[s][idx] || !e->slot_ring[s][idx]) {
            MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                                          width:(NSUInteger)w
                                                                                         height:(NSUInteger)h
                                                                                      mipmapped:NO];
            td.usage = MTLTextureUsageShaderRead;
            e->slot_ring[s][idx] = [e->mtl_device newTextureWithDescriptor:td];
            e->ring_w[s][idx] = (uint32_t)w;
            e->ring_h[s][idx] = (uint32_t)h;
        }
        [e->slot_ring[s][idx] replaceRegion:MTLRegionMake2D(0, 0, (NSUInteger)w, (NSUInteger)h)
                                mipmapLevel:0 withBytes:rgba bytesPerRow:(NSUInteger)w * 4];
        e->slot_tex[s] = e->slot_ring[s][idx];
        e->slot_w[s] = (uint32_t)w;
        e->slot_h[s] = (uint32_t)h;
        return 0;
    }
}

int64_t xum_imgenc_render(void *handle,
                          float scale_a, float pan_ax, float pan_ay,
                          float scale_b, float pan_bx, float pan_by,
                          float blend_t, int64_t has_b,
                          int64_t pts, int64_t dur) {
    XumImgEnc *e = (XumImgEnc *)handle;
    if (!e) return -1;
    dispatch_semaphore_wait(e->in_flight_sem, DISPATCH_TIME_FOREVER);
    @autoreleasepool {
        CVPixelBufferRef dstPB = NULL;
        if (CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, e->dst_pool, &dstPB) != kCVReturnSuccess || !dstPB) {
            dispatch_semaphore_signal(e->in_flight_sem);
            return -2;
        }
        uint32_t dw = (uint32_t)e->dst_w, dh = (uint32_t)e->dst_h;
        XumImgKbUniforms u = {
            .dst_w = dw, .dst_h = dh,
            .a_w = e->slot_w[0], .a_h = e->slot_h[0],
            .b_w = e->slot_w[1], .b_h = e->slot_h[1],
            .scale_a = scale_a, .pan_ax = pan_ax, .pan_ay = pan_ay,
            .scale_b = scale_b, .pan_bx = pan_bx, .pan_by = pan_by,
            .blend_t = blend_t, .has_b = (uint32_t)(has_b ? 1 : 0)
        };
        if (e->is_alpha_bgra) {
            CVMetalTextureRef dBgRef = NULL;
            if (CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, e->tex_cache, dstPB, NULL,
                                                          MTLPixelFormatBGRA8Unorm, dw, dh, 0, &dBgRef) != kCVReturnSuccess) {
                if (dBgRef) CFRelease(dBgRef);
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(e->in_flight_sem);
                return -3;
            }
            id<MTLCommandBuffer> cmd = [e->mtl_queue commandBuffer];
            id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
            [enc setComputePipelineState:e->mtl_pso];
            [enc setTexture:e->slot_tex[0] atIndex:0];
            [enc setTexture:e->slot_tex[1] atIndex:1];
            [enc setTexture:CVMetalTextureGetTexture(dBgRef) atIndex:2];
            [enc setBytes:&u length:sizeof(u) atIndex:0];
            [enc dispatchThreads:MTLSizeMake(dw, dh, 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
            [enc endEncoding];
            [cmd addCompletedHandler:^(id<MTLCommandBuffer> cb) {
                if (dBgRef) CFRelease(dBgRef);
                if (cb.status != MTLCommandBufferStatusCompleted) {
                    __sync_bool_compare_and_swap(&e->last_err, 0, -11);
                    CVPixelBufferRelease(dstPB);
                    dispatch_semaphore_signal(e->in_flight_sem);
                    return;
                }
                dispatch_async(e->enc_serial_q, ^{
                    CMTime cm_pts = CMTimeMake(pts, e->timescale);
                    CMTime cm_dur = (dur > 0) ? CMTimeMake(dur, e->timescale) : kCMTimeInvalid;
                    OSStatus st = e->enc_session ? VTCompressionSessionEncodeFrame(e->enc_session, dstPB, cm_pts, cm_dur, NULL, NULL, NULL) : noErr;
                    if (st != noErr) __sync_bool_compare_and_swap(&e->last_err, 0, (int32_t)st);
                    CVPixelBufferRelease(dstPB);
                    dispatch_semaphore_signal(e->in_flight_sem);
                });
            }];
            [cmd commit];
            return (int64_t)e->last_err;
        }
        CVMetalTextureRef dYRef = NULL, dUVRef = NULL;
        size_t dcw = CVPixelBufferGetWidthOfPlane(dstPB, 1);
        size_t dch = CVPixelBufferGetHeightOfPlane(dstPB, 1);
        if (CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, e->tex_cache, dstPB, NULL,
                                                      MTLPixelFormatR8Unorm, dw, dh, 0, &dYRef) != kCVReturnSuccess ||
            CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, e->tex_cache, dstPB, NULL,
                                                      MTLPixelFormatRG8Unorm, dcw, dch, 1, &dUVRef) != kCVReturnSuccess) {
            if (dYRef) CFRelease(dYRef); if (dUVRef) CFRelease(dUVRef);
            CVPixelBufferRelease(dstPB);
            dispatch_semaphore_signal(e->in_flight_sem);
            return -3;
        }
        id<MTLCommandBuffer> cmd = [e->mtl_queue commandBuffer];
        id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
        [enc setComputePipelineState:e->mtl_pso];
        [enc setTexture:e->slot_tex[0] atIndex:0];
        [enc setTexture:e->slot_tex[1] atIndex:1];
        [enc setTexture:CVMetalTextureGetTexture(dYRef) atIndex:2];
        [enc setTexture:CVMetalTextureGetTexture(dUVRef) atIndex:3];
        [enc setBytes:&u length:sizeof(u) atIndex:0];
        [enc dispatchThreads:MTLSizeMake((dw + 1) / 2, (dh + 1) / 2, 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
        [enc endEncoding];

        [cmd addCompletedHandler:^(id<MTLCommandBuffer> cb) {
            if (dYRef) CFRelease(dYRef);
            if (dUVRef) CFRelease(dUVRef);
            if (cb.status != MTLCommandBufferStatusCompleted) {
                __sync_bool_compare_and_swap(&e->last_err, 0, -11);
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(e->in_flight_sem);
                return;
            }
            dispatch_async(e->enc_serial_q, ^{
                CMTime cm_pts = CMTimeMake(pts, e->timescale);
                CMTime cm_dur = (dur > 0) ? CMTimeMake(dur, e->timescale) : kCMTimeInvalid;
                VTEncodeInfoFlags efl = 0;
                OSStatus est = e->enc_session ? VTCompressionSessionEncodeFrame(e->enc_session, dstPB, cm_pts, cm_dur, NULL, NULL, &efl) : noErr;
                if (est != noErr) __sync_bool_compare_and_swap(&e->last_err, 0, (int32_t)est);
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(e->in_flight_sem);
            });
        }];
        [cmd commit];
        return (int64_t)e->last_err;
    }
}

int64_t xum_imgenc_finish(void *handle) {
    XumImgEnc *e = (XumImgEnc *)handle;
    if (!e) return -1;
    @autoreleasepool {
        if (e->in_flight_sem) {
            for (int i = 0; i < 6; i++) dispatch_semaphore_wait(e->in_flight_sem, DISPATCH_TIME_FOREVER);
            for (int i = 0; i < 6; i++) dispatch_semaphore_signal(e->in_flight_sem);
        }
        if (e->enc_serial_q) dispatch_sync(e->enc_serial_q, ^{});
        if (e->enc_session) VTCompressionSessionCompleteFrames(e->enc_session, kCMTimeInvalid);
        if (e->out_fp) { fflush(e->out_fp); fclose(e->out_fp); e->out_fp = NULL; }
        if (e->tex_cache) CVMetalTextureCacheFlush(e->tex_cache, 0);
        return (int64_t)e->last_err;
    }
}

int64_t xum_imgenc_extra_len(void *handle) {
    XumImgEnc *e = (XumImgEnc *)handle;
    return e ? (int64_t)e->extradata_len : 0;
}

int64_t xum_imgenc_extra_copy(void *handle, uint8_t *dst, int64_t cap) {
    XumImgEnc *e = (XumImgEnc *)handle;
    if (!e || !dst || !e->extradata || e->extradata_len <= 0 || cap < e->extradata_len) return -1;
    memcpy(dst, e->extradata, (size_t)e->extradata_len);
    return (int64_t)e->extradata_len;
}

int64_t xum_imgenc_sample_count(void *handle) {
    XumImgEnc *e = (XumImgEnc *)handle;
    return e ? e->sample_count : 0;
}

int64_t xum_imgenc_sample_field(void *handle, int64_t idx, int64_t field) {
    XumImgEnc *e = (XumImgEnc *)handle;
    if (!e || !e->samples || idx < 0 || idx >= e->sample_count) return 0;
    XumEncodedSample s = e->samples[idx];
    if (field == 0) return s.offset;
    if (field == 1) return s.size;
    if (field == 2) return s.pts;
    if (field == 3) return s.dts;
    if (field == 4) return s.duration;
    return s.is_key;
}

void xum_imgenc_destroy(void *handle) {
    XumImgEnc *e = (XumImgEnc *)handle;
    if (!e) return;
    @autoreleasepool {
        if (e->in_flight_sem) {
            for (int i = 0; i < 6; i++) dispatch_semaphore_wait(e->in_flight_sem, DISPATCH_TIME_FOREVER);
            for (int i = 0; i < 6; i++) dispatch_semaphore_signal(e->in_flight_sem);
        }
        if (e->enc_serial_q) dispatch_sync(e->enc_serial_q, ^{});
        if (e->enc_session) { VTCompressionSessionInvalidate(e->enc_session); CFRelease(e->enc_session); e->enc_session = NULL; }
        if (e->dst_pool) CVPixelBufferPoolRelease(e->dst_pool);
        if (e->tex_cache) CFRelease(e->tex_cache);
        if (e->out_fp) fclose(e->out_fp);
        free(e->extradata);
        free(e->samples);
        pthread_mutex_destroy(&e->out_lock);
        imgenc_nil_arc(e);
        free(e);
    }
}

// ============== 100% Zero-Copy Metal GPU Procedural Audio Visualizer Engine (`xum visualizer` v3.0) ==============

typedef struct {
    uint32_t dst_w;
    uint32_t dst_h;
    uint32_t style;     // 0=bars, 1=ring, 2=wave
    uint32_t theme;     // 0=cyber, 1=sunset, 2=emerald, 3=studio
    float    bass;
    float    progress;
    uint32_t has_hud;
    uint32_t hud_w;
    uint32_t hud_h;
    uint32_t pad0;
    uint32_t pad1;
    uint32_t pad2;
    float    bands[48];
    float    peaks[48];
    float    wave[64];
} XumVisUniforms;

static const char *XUM_VIS_MSL =
"#include <metal_stdlib>\n"
"using namespace metal;\n"
"struct VisUni {\n"
"    uint dst_w, dst_h, style, theme;\n"
"    float bass, progress;\n"
"    uint has_hud, hud_w, hud_h, pad0, pad1, pad2;\n"
"    float bands[48];\n"
"    float peaks[48];\n"
"    float wave[64];\n"
"};\n"
"static inline float3 vis_rgb_to_nv12(float3 rgb) {\n"
"    rgb = clamp(rgb, 0.0f, 1.0f);\n"
"    float y  =  0.2126f * rgb.r + 0.7152f * rgb.g + 0.0722f * rgb.b;\n"
"    float cb = -0.114572f * rgb.r - 0.385428f * rgb.g + 0.5f * rgb.b;\n"
"    float cr =  0.5f * rgb.r - 0.454153f * rgb.g - 0.045847f * rgb.b;\n"
"    return float3(y * (219.0f / 255.0f) + 16.0f / 255.0f,\n"
"                  cb * (224.0f / 255.0f) + 128.0f / 255.0f,\n"
"                  cr * (224.0f / 255.0f) + 128.0f / 255.0f);\n"
"}\n"
"static inline void vis_theme_cols(uint th, thread float3 &bg0, thread float3 &bg1,\n"
"                                  thread float3 &c0, thread float3 &c1, thread float3 &pk) {\n"
"    if (th == 1u) {\n"
"        bg0 = float3(0.08f, 0.03f, 0.12f); bg1 = float3(0.18f, 0.05f, 0.16f);\n"
"        c0 = float3(0.98f, 0.34f, 0.24f); c1 = float3(1.00f, 0.84f, 0.22f); pk = float3(1.00f, 0.96f, 0.80f);\n"
"    } else if (th == 2u) {\n"
"        bg0 = float3(0.02f, 0.08f, 0.07f); bg1 = float3(0.04f, 0.16f, 0.14f);\n"
"        c0 = float3(0.06f, 0.78f, 0.52f); c1 = float3(0.55f, 1.00f, 0.74f); pk = float3(0.90f, 1.00f, 0.94f);\n"
"    } else if (th == 3u) {\n"
"        bg0 = float3(0.04f, 0.05f, 0.09f); bg1 = float3(0.10f, 0.13f, 0.20f);\n"
"        c0 = float3(0.32f, 0.54f, 0.98f); c1 = float3(0.76f, 0.86f, 1.00f); pk = float3(1.00f, 1.00f, 1.00f);\n"
"    } else {\n"
"        bg0 = float3(0.03f, 0.04f, 0.10f); bg1 = float3(0.09f, 0.06f, 0.22f);\n"
"        c0 = float3(0.06f, 0.82f, 0.98f); c1 = float3(0.96f, 0.24f, 0.78f); pk = float3(0.96f, 0.99f, 1.00f);\n"
"    }\n"
"}\n"
"static inline float3 eval_vis(uint px, uint py, texture2d<float, access::sample> hudTex,\n"
"                              sampler samp, constant VisUni &u) {\n"
"    float2 pf = float2(float(px), float(py)) + 0.5f;\n"
"    float2 uv = pf / float2(float(u.dst_w), float(u.dst_h));\n"
"    float ar = float(u.dst_w) / max(1.0f, float(u.dst_h));\n"
"    float3 bg0, bg1, c0, c1, pk;\n"
"    vis_theme_cols(u.theme, bg0, bg1, c0, c1, pk);\n"
"    float2 cen = (uv - float2(0.5f, 0.52f)) * float2(ar, 1.0f);\n"
"    float rlen = length(cen);\n"
"    float aura = exp(-rlen * rlen * (2.6f - 0.8f * clamp(u.bass, 0.0f, 1.0f)));\n"
"    float3 rgb = mix(bg0, bg1, clamp(aura * 0.85f + (1.0f - uv.y) * 0.25f, 0.0f, 1.0f));\n"
"    rgb += mix(c0, c1, 0.5f) * (aura * 0.18f * (0.25f + u.bass));\n"
"    if (u.style == 0u) {\n"
"        // 48-band logarithmic spectrum bars + glowing peak caps + floor reflection\n"
"        float x0 = 0.06f, x1 = 0.94f, base_y = 0.76f, max_h = 0.52f;\n"
"        if (uv.x >= x0 && uv.x <= x1) {\n"
"            float bx = (uv.x - x0) / (x1 - x0) * 48.0f;\n"
"            int bi = clamp(int(floor(bx)), 0, 47);\n"
"            float fx = fract(bx);\n"
"            float bar_mask = smoothstep(0.10f, 0.18f, fx) * (1.0f - smoothstep(0.82f, 0.90f, fx));\n"
"            float amp = clamp(u.bands[bi], 0.0f, 1.0f);\n"
"            float pk_v = clamp(u.peaks[bi], 0.0f, 1.0f);\n"
"            float bh = max(0.012f, amp * max_h);\n"
"            float top_y = base_y - bh;\n"
"            float3 bcol = mix(c0, c1, clamp(float(bi) / 47.0f, 0.0f, 1.0f));\n"
"            if (uv.y <= base_y && uv.y >= top_y) {\n"
"                float vgrad = clamp((base_y - uv.y) / max(0.01f, bh), 0.0f, 1.0f);\n"
"                float3 fill = mix(bcol * 0.72f, mix(bcol, pk, 0.35f), vgrad);\n"
"                rgb = mix(rgb, fill, bar_mask * 0.94f);\n"
"            } else if (uv.y > base_y && uv.y < base_y + bh * 0.32f) {\n"
"                float rfade = (1.0f - (uv.y - base_y) / max(0.01f, bh * 0.32f));\n"
"                rgb += bcol * (bar_mask * rfade * rfade * 0.32f);\n"
"            }\n"
"            float py_cap = base_y - max(0.016f, pk_v * max_h);\n"
"            float cap_d = abs(uv.y - py_cap);\n"
"            float cap_m = (1.0f - smoothstep(0.003f, 0.009f, cap_d)) * bar_mask;\n"
"            rgb = clamp(rgb + pk * cap_m * 0.95f, 0.0f, 1.0f);\n"
"        }\n"
"        float bl_d = abs(uv.y - base_y);\n"
"        rgb += c0 * exp(-bl_d * 240.0f) * 0.45f;\n"
"    } else if (u.style == 1u) {\n"
"        // Neon radial audio-reactive halo with 48 frequency rays + pulsing bass core\n"
"        float base_r = 0.17f + 0.032f * clamp(u.bass, 0.0f, 1.0f);\n"
"        float ang = atan2(cen.y, cen.x);\n"
"        float na = fract(ang / 6.2831853f + 0.25f);\n"
"        float rb = na * 48.0f;\n"
"        int bi = clamp(int(floor(rb)), 0, 47);\n"
"        float fx = fract(rb);\n"
"        float ray_m = smoothstep(0.14f, 0.24f, fx) * (1.0f - smoothstep(0.76f, 0.86f, fx));\n"
"        float amp = clamp(u.bands[bi], 0.0f, 1.0f);\n"
"        float pk_v = clamp(u.peaks[bi], 0.0f, 1.0f);\n"
"        float outer_r = base_r + 0.015f + amp * 0.24f;\n"
"        float3 rcol = mix(c0, c1, na);\n"
"        if (rlen >= base_r && rlen <= outer_r) {\n"
"            float rg = clamp((rlen - base_r) / max(0.01f, outer_r - base_r), 0.0f, 1.0f);\n"
"            rgb = mix(rgb, mix(rcol, pk, rg * 0.4f), ray_m * 0.94f);\n"
"        }\n"
"        float pk_r = base_r + 0.022f + pk_v * 0.24f;\n"
"        rgb += pk * (1.0f - smoothstep(0.004f, 0.012f, abs(rlen - pk_r))) * ray_m * 0.95f;\n"
"        float ring_glow = exp(-abs(rlen - base_r) * 85.0f);\n"
"        rgb += mix(c0, pk, 0.45f) * ring_glow * (0.75f + 0.45f * u.bass);\n"
"        if (rlen < base_r) {\n"
"            float inner = smoothstep(base_r, 0.0f, rlen);\n"
"            rgb = mix(rgb, mix(bg0, c0, 0.25f * u.bass), inner * 0.65f);\n"
"        }\n"
"    } else {\n"
"        // Smooth interpolated 64-sample neon oscilloscope ribbon + translucent spectrum backdrop\n"
"        float wx = clamp(uv.x, 0.0f, 1.0f) * 63.0f;\n"
"        int w0 = clamp(int(floor(wx)), 0, 62);\n"
"        float wf = fract(wx);\n"
"        float sv = mix(u.wave[w0], u.wave[w0 + 1], wf);\n"
"        float wy = 0.52f - clamp(sv, -1.0f, 1.0f) * 0.30f;\n"
"        float wd = abs(uv.y - wy);\n"
"        float3 wcol = mix(c0, c1, uv.x);\n"
"        float core = 1.0f - smoothstep(0.003f, 0.009f, wd);\n"
"        float halo = exp(-wd * 42.0f) * (0.55f + 0.45f * u.bass);\n"
"        int bi = clamp(int(uv.x * 48.0f), 0, 47);\n"
"        float bg_bar = step(abs(uv.y - 0.52f), u.bands[bi] * 0.24f);\n"
"        rgb += wcol * (bg_bar * 0.14f + halo * 0.80f) + pk * core * 0.95f;\n"
"    }\n"
"    // Sleek bottom progress bar\n"
"    if (uv.x >= 0.06f && uv.x <= 0.94f && abs(uv.y - 0.91f) < 0.0045f) {\n"
"        float px_p = (uv.x - 0.06f) / 0.88f;\n"
"        rgb = (px_p <= clamp(u.progress, 0.0f, 1.0f)) ? mix(c0, c1, px_p) : float3(0.18f, 0.22f, 0.32f);\n"
"    }\n"
"    // Native CoreText UTF-8/CJK Title & Artist HUD badge (premultiplied RGBA8)\n"
"    if (u.has_hud != 0u && u.hud_w > 1u && u.hud_h > 1u) {\n"
"        float sc = max(1.0f, float(u.dst_h) / 720.0f);\n"
"        float hx = 28.0f * sc;\n"
"        float hy = 24.0f * sc;\n"
"        if (pf.x >= hx && pf.x < hx + float(u.hud_w) && pf.y >= hy && pf.y < hy + float(u.hud_h)) {\n"
"            float2 huv = (pf - float2(hx, hy)) / float2(float(u.hud_w), float(u.hud_h));\n"
"            float4 hc = hudTex.sample(samp, huv);\n"
"            rgb = clamp(rgb * (1.0f - hc.a) + hc.rgb, 0.0f, 1.0f);\n"
"        }\n"
"    }\n"
"    return vis_rgb_to_nv12(rgb);\n"
"}\n"
"kernel void xum_vis_nv12(\n"
"    texture2d<float, access::write> outY   [[texture(0)]],\n"
"    texture2d<float, access::write> outUV  [[texture(1)]],\n"
"    texture2d<float, access::sample> hudTex [[texture(2)]],\n"
"    constant VisUni &u [[buffer(0)]],\n"
"    uint2 gid [[thread_position_in_grid]]) {\n"
"    uint x0 = gid.x * 2u, y0 = gid.y * 2u;\n"
"    if (x0 >= u.dst_w || y0 >= u.dst_h) return;\n"
"    constexpr sampler samp(coord::normalized, address::clamp_to_edge, filter::linear);\n"
"    uint x1 = min(x0 + 1u, u.dst_w - 1u), y1 = min(y0 + 1u, u.dst_h - 1u);\n"
"    float3 p00 = eval_vis(x0, y0, hudTex, samp, u);\n"
"    float3 p10 = eval_vis(x1, y0, hudTex, samp, u);\n"
"    float3 p01 = eval_vis(x0, y1, hudTex, samp, u);\n"
"    float3 p11 = eval_vis(x1, y1, hudTex, samp, u);\n"
"    outY.write(float4(p00.x, 0.0f, 0.0f, 1.0f), uint2(x0, y0));\n"
"    if (x0 + 1u < u.dst_w) outY.write(float4(p10.x, 0.0f, 0.0f, 1.0f), uint2(x1, y0));\n"
"    if (y0 + 1u < u.dst_h) outY.write(float4(p01.x, 0.0f, 0.0f, 1.0f), uint2(x0, y1));\n"
"    if (x0 + 1u < u.dst_w && y0 + 1u < u.dst_h) outY.write(float4(p11.x, 0.0f, 0.0f, 1.0f), uint2(x1, y1));\n"
"    float2 avg = (p00.yz + p10.yz + p01.yz + p11.yz) * 0.25f;\n"
"    outUV.write(float4(avg.x, avg.y, 0.0f, 1.0f), gid);\n"
"}\n";

typedef struct {
    int32_t dst_codec, dst_w, dst_h, timescale, bitrate_bps, gop;
    float quality;
    id<MTLDevice> mtl_device;
    id<MTLCommandQueue> mtl_queue;
    id<MTLComputePipelineState> mtl_pso;
    id<MTLTexture> dummy_rgba;
    id<MTLTexture> hud_tex;
    uint32_t hud_w, hud_h;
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
    int64_t sample_count, sample_cap;
    pthread_mutex_t out_lock;
    int32_t last_err;
} XumVisEnc;

static void visenc_cb(void *refCon, void *frameRef, OSStatus status, VTEncodeInfoFlags flags, CMSampleBufferRef sbuf) {
    (void)frameRef; (void)flags;
    XumVisEnc *v = (XumVisEnc *)refCon;
    if (!v || status != noErr || !sbuf) {
        if (v && status != noErr) __sync_bool_compare_and_swap(&v->last_err, 0, (int32_t)status);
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

    pthread_mutex_lock(&v->out_lock);
    CMFormatDescriptionRef fmt = CMSampleBufferGetFormatDescription(sbuf);
    if (fmt && v->extradata == NULL && v->dst_codec != XUM_CODEC_PRORES) {
        CFDictionaryRef atoms = (CFDictionaryRef)CMFormatDescriptionGetExtension(
            fmt, kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms);
        if (atoms) {
            CFStringRef key = (v->dst_codec == XUM_CODEC_HEVC) ? CFSTR("hvcC") : CFSTR("avcC");
            CFDataRef data = (CFDataRef)CFDictionaryGetValue(atoms, key);
            if (data) {
                CFIndex len = CFDataGetLength(data);
                if (len > 0) {
                    v->extradata = (uint8_t *)malloc((size_t)len);
                    if (v->extradata) {
                        memcpy(v->extradata, CFDataGetBytePtr(data), (size_t)len);
                        v->extradata_len = (int32_t)len;
                    }
                }
            }
        }
    }
    if (!v->out_fp) {
        __sync_bool_compare_and_swap(&v->last_err, 0, -13);
        pthread_mutex_unlock(&v->out_lock);
        return;
    }
    int64_t start_off = v->out_offset;
    char *dp = NULL;
    size_t at_len = 0;
    int write_ok = 0;
    OSStatus bst = CMBlockBufferGetDataPointer(bb, 0, &at_len, &total_len, &dp);
    if (bst == kCMBlockBufferNoErr && dp && at_len == total_len) {
        write_ok = (fwrite(dp, 1, total_len, v->out_fp) == total_len);
    } else {
        uint8_t *tmp = (uint8_t *)malloc(total_len);
        if (tmp) {
            if (CMBlockBufferCopyDataBytes(bb, 0, total_len, tmp) == kCMBlockBufferNoErr) {
                write_ok = (fwrite(tmp, 1, total_len, v->out_fp) == total_len);
            }
            free(tmp);
        }
    }
    if (!write_ok) {
        __sync_bool_compare_and_swap(&v->last_err, 0, -13);
        pthread_mutex_unlock(&v->out_lock);
        return;
    }
    v->out_offset += (int64_t)total_len;
    if (v->sample_count >= v->sample_cap) {
        int64_t ncap = (v->sample_cap == 0) ? 1024 : (v->sample_cap * 2);
        XumEncodedSample *ns = (XumEncodedSample *)realloc(v->samples, (size_t)ncap * sizeof(XumEncodedSample));
        if (ns) { v->samples = ns; v->sample_cap = ncap; }
    }
    if (v->sample_count < v->sample_cap) {
        v->samples[v->sample_count++] = (XumEncodedSample){
            .offset = start_off, .size = (int64_t)total_len,
            .pts = pts, .dts = dts, .duration = dur, .is_key = is_key
        };
    }
    pthread_mutex_unlock(&v->out_lock);
}

static void vis_nil_arc(XumVisEnc *v) {
    if (!v) return;
    v->enc_serial_q = nil;
    v->in_flight_sem = nil;
    v->dummy_rgba = nil;
    v->hud_tex = nil;
    v->mtl_pso = nil;
    v->mtl_queue = nil;
    v->mtl_device = nil;
}

void *xum_vis_create(int64_t dst_codec, int64_t dst_w, int64_t dst_h,
                     int64_t timescale, int64_t bitrate_bps, int64_t gop,
                     float quality, const char *out_vdat_path) {
    if (!out_vdat_path || dst_w <= 0 || dst_h <= 0) return NULL;
    @autoreleasepool {
        XumVisEnc *v = (XumVisEnc *)calloc(1, sizeof(XumVisEnc));
        if (!v) return NULL;
        v->dst_codec = (int32_t)dst_codec;
        v->dst_w = (int32_t)dst_w;
        v->dst_h = (int32_t)dst_h;
        v->timescale = (int32_t)(timescale > 0 ? timescale : 30000);
        v->bitrate_bps = (int32_t)bitrate_bps;
        v->gop = (int32_t)(gop > 0 ? gop : 60);
        v->quality = quality;
        pthread_mutex_init(&v->out_lock, NULL);

        v->out_fp = fopen(out_vdat_path, "wb");
        if (!v->out_fp) { pthread_mutex_destroy(&v->out_lock); free(v); return NULL; }
        setvbuf(v->out_fp, NULL, _IOFBF, 1024 * 1024);

        v->mtl_device = MTLCreateSystemDefaultDevice();
        if (!v->mtl_device) { fclose(v->out_fp); pthread_mutex_destroy(&v->out_lock); vis_nil_arc(v); free(v); return NULL; }
        v->mtl_queue = [v->mtl_device newCommandQueue];
        v->mtl_pso = xum_compile_cached_pso(v->mtl_device, XUM_VIS_MSL, (int64_t)strlen(XUM_VIS_MSL), "xum_vis_nv12", NULL, 0);
        if (!v->mtl_pso) { fclose(v->out_fp); pthread_mutex_destroy(&v->out_lock); vis_nil_arc(v); free(v); return NULL; }

        MTLTextureDescriptor *dtd = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm width:1 height:1 mipmapped:NO];
        dtd.usage = MTLTextureUsageShaderRead;
        v->dummy_rgba = [v->mtl_device newTextureWithDescriptor:dtd];
        uint8_t z4[4] = {0, 0, 0, 0};
        [v->dummy_rgba replaceRegion:MTLRegionMake2D(0, 0, 1, 1) mipmapLevel:0 withBytes:z4 bytesPerRow:4];

        if (CVMetalTextureCacheCreate(kCFAllocatorDefault, NULL, v->mtl_device, NULL, &v->tex_cache) != kCVReturnSuccess) {
            fclose(v->out_fp); pthread_mutex_destroy(&v->out_lock); vis_nil_arc(v); free(v); return NULL;
        }
        NSDictionary *poolAttrs = @{ (__bridge NSString *)kCVPixelBufferPoolMinimumBufferCountKey : @8 };
        NSDictionary *pbAttrs = @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey : @(kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange),
            (__bridge NSString *)kCVPixelBufferWidthKey : @(v->dst_w),
            (__bridge NSString *)kCVPixelBufferHeightKey : @(v->dst_h),
            (__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey : @{},
            (__bridge NSString *)kCVPixelBufferMetalCompatibilityKey : @YES
        };
        if (CVPixelBufferPoolCreate(kCFAllocatorDefault, (__bridge CFDictionaryRef)poolAttrs,
                                    (__bridge CFDictionaryRef)pbAttrs, &v->dst_pool) != kCVReturnSuccess) {
            CFRelease(v->tex_cache); fclose(v->out_fp); pthread_mutex_destroy(&v->out_lock); vis_nil_arc(v); free(v); return NULL;
        }

        CMVideoCodecType enc_ct = (v->dst_codec == XUM_CODEC_H264) ? kCMVideoCodecType_H264
                                : (v->dst_codec == XUM_CODEC_PRORES) ? kCMVideoCodecType_AppleProRes422
                                : kCMVideoCodecType_HEVC;
        NSDictionary *encSpec = @{
            (__bridge NSString *)kVTVideoEncoderSpecification_EnableHardwareAcceleratedVideoEncoder : @YES
        };
        OSStatus est = VTCompressionSessionCreate(
            kCFAllocatorDefault, v->dst_w, v->dst_h, enc_ct,
            (__bridge CFDictionaryRef)encSpec, NULL, kCFAllocatorDefault,
            visenc_cb, v, &v->enc_session);
        if (est != noErr || !v->enc_session) {
            CVPixelBufferPoolRelease(v->dst_pool); CFRelease(v->tex_cache);
            fclose(v->out_fp); pthread_mutex_destroy(&v->out_lock); vis_nil_arc(v); free(v); return NULL;
        }
        VTSessionSetProperty(v->enc_session, kVTCompressionPropertyKey_RealTime, kCFBooleanFalse);
        VTSessionSetProperty(v->enc_session, kVTCompressionPropertyKey_AllowFrameReordering, kCFBooleanFalse);
        int32_t g = v->gop;
        CFNumberRef gRef = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &g);
        VTSessionSetProperty(v->enc_session, kVTCompressionPropertyKey_MaxKeyFrameInterval, gRef);
        CFRelease(gRef);
        if (v->bitrate_bps > 0) {
            int32_t br = v->bitrate_bps;
            CFNumberRef brRef = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &br);
            VTSessionSetProperty(v->enc_session, kVTCompressionPropertyKey_AverageBitRate, brRef);
            CFRelease(brRef);
        } else {
            float q = (v->quality > 0.01f && v->quality <= 1.0f) ? v->quality : 0.72f;
            CFNumberRef qRef = CFNumberCreate(kCFAllocatorDefault, kCFNumberFloat32Type, &q);
            VTSessionSetProperty(v->enc_session, kVTCompressionPropertyKey_Quality, qRef);
            CFRelease(qRef);
        }
        VTSessionSetProperty(v->enc_session, kVTCompressionPropertyKey_ColorPrimaries, kCVImageBufferColorPrimaries_ITU_R_709_2);
        VTSessionSetProperty(v->enc_session, kVTCompressionPropertyKey_TransferFunction, kCVImageBufferTransferFunction_ITU_R_709_2);
        VTSessionSetProperty(v->enc_session, kVTCompressionPropertyKey_YCbCrMatrix, kCVImageBufferYCbCrMatrix_ITU_R_709_2);
        VTCompressionSessionPrepareToEncodeFrames(v->enc_session);
        v->enc_serial_q = dispatch_queue_create("xum.visenc.enc", DISPATCH_QUEUE_SERIAL);
        v->in_flight_sem = dispatch_semaphore_create(6);
        return (void *)v;
    }
}

int64_t xum_vis_set_hud(void *handle, const char *title, const char *artist, const char *theme) {
    XumVisEnc *v = (XumVisEnc *)handle;
    if (!v || !v->mtl_device) return -1;
    @autoreleasepool {
        v->hud_tex = nil; v->hud_w = 0; v->hud_h = 0;
        int has_t = (title && title[0]);
        int has_a = (artist && artist[0]);
        if (!has_t && !has_a) return 0;
        NSString *ths = (theme && theme[0]) ? [NSString stringWithUTF8String:theme] : @"cyber";
        NSString *ts = has_t ? [NSString stringWithUTF8String:title] : @"";
        NSString *as = has_a ? [NSString stringWithUTF8String:artist] : @"";
        NSString *spec = has_a
            ? [NSString stringWithFormat:@"@@B|%@|tl|%@\t%@", ths, ts, as]
            : [NSString stringWithFormat:@"@@B|%@|tl|%@", ths, ts];
        int hw = 0, hh = 0, anc = 0;
        int fsz = (v->dst_h >= 1800) ? 72 : ((v->dst_h >= 960) ? 40 : 28);
        v->hud_tex = render_sub_cue_texture(v->mtl_device, [spec UTF8String], v->dst_w, fsz, &hw, &hh, &anc);
        if (v->hud_tex && hw > 0 && hh > 0) {
            v->hud_w = (uint32_t)hw;
            v->hud_h = (uint32_t)hh;
        }
        return 0;
    }
}

int64_t xum_vis_render(void *handle, int64_t style, int64_t theme,
                       const float *bands48, const float *peaks48, const float *wave64,
                       float bass, float progress, int64_t pts, int64_t dur) {
    XumVisEnc *v = (XumVisEnc *)handle;
    if (!v) return -1;
    dispatch_semaphore_wait(v->in_flight_sem, DISPATCH_TIME_FOREVER);
    @autoreleasepool {
        CVPixelBufferRef dstPB = NULL;
        if (CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, v->dst_pool, &dstPB) != kCVReturnSuccess || !dstPB) {
            dispatch_semaphore_signal(v->in_flight_sem);
            return -2;
        }
        CVMetalTextureRef dYRef = NULL, dUVRef = NULL;
        uint32_t dw = (uint32_t)v->dst_w, dh = (uint32_t)v->dst_h;
        size_t dcw = CVPixelBufferGetWidthOfPlane(dstPB, 1);
        size_t dch = CVPixelBufferGetHeightOfPlane(dstPB, 1);
        if (CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, v->tex_cache, dstPB, NULL,
                                                      MTLPixelFormatR8Unorm, dw, dh, 0, &dYRef) != kCVReturnSuccess ||
            CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, v->tex_cache, dstPB, NULL,
                                                      MTLPixelFormatRG8Unorm, dcw, dch, 1, &dUVRef) != kCVReturnSuccess) {
            if (dYRef) CFRelease(dYRef); if (dUVRef) CFRelease(dUVRef);
            CVPixelBufferRelease(dstPB);
            dispatch_semaphore_signal(v->in_flight_sem);
            return -3;
        }
        XumVisUniforms u;
        memset(&u, 0, sizeof(u));
        u.dst_w = dw; u.dst_h = dh;
        u.style = (uint32_t)style;
        u.theme = (uint32_t)theme;
        u.bass = bass;
        u.progress = progress;
        u.has_hud = (v->hud_tex != nil && v->hud_w > 0) ? 1u : 0u;
        u.hud_w = v->hud_w;
        u.hud_h = v->hud_h;
        if (bands48) memcpy(u.bands, bands48, sizeof(u.bands));
        if (peaks48) memcpy(u.peaks, peaks48, sizeof(u.peaks));
        if (wave64)  memcpy(u.wave,  wave64,  sizeof(u.wave));

        id<MTLCommandBuffer> cmd = [v->mtl_queue commandBuffer];
        id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
        [enc setComputePipelineState:v->mtl_pso];
        [enc setTexture:CVMetalTextureGetTexture(dYRef) atIndex:0];
        [enc setTexture:CVMetalTextureGetTexture(dUVRef) atIndex:1];
        [enc setTexture:(v->hud_tex ? v->hud_tex : v->dummy_rgba) atIndex:2];
        [enc setBytes:&u length:sizeof(u) atIndex:0];
        [enc dispatchThreads:MTLSizeMake((dw + 1) / 2, (dh + 1) / 2, 1) threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
        [enc endEncoding];

        [cmd addCompletedHandler:^(id<MTLCommandBuffer> cb) {
            if (dYRef) CFRelease(dYRef);
            if (dUVRef) CFRelease(dUVRef);
            if (cb.status != MTLCommandBufferStatusCompleted) {
                __sync_bool_compare_and_swap(&v->last_err, 0, -11);
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(v->in_flight_sem);
                return;
            }
            dispatch_async(v->enc_serial_q, ^{
                CMTime cm_pts = CMTimeMake(pts, v->timescale);
                CMTime cm_dur = (dur > 0) ? CMTimeMake(dur, v->timescale) : kCMTimeInvalid;
                VTEncodeInfoFlags efl = 0;
                OSStatus est = v->enc_session ? VTCompressionSessionEncodeFrame(v->enc_session, dstPB, cm_pts, cm_dur, NULL, NULL, &efl) : noErr;
                if (est != noErr) __sync_bool_compare_and_swap(&v->last_err, 0, (int32_t)est);
                CVPixelBufferRelease(dstPB);
                dispatch_semaphore_signal(v->in_flight_sem);
            });
        }];
        [cmd commit];
        return (int64_t)v->last_err;
    }
}

int64_t xum_vis_finish(void *handle) {
    XumVisEnc *v = (XumVisEnc *)handle;
    if (!v) return -1;
    @autoreleasepool {
        if (v->in_flight_sem) {
            for (int i = 0; i < 6; i++) dispatch_semaphore_wait(v->in_flight_sem, DISPATCH_TIME_FOREVER);
            for (int i = 0; i < 6; i++) dispatch_semaphore_signal(v->in_flight_sem);
        }
        if (v->enc_serial_q) dispatch_sync(v->enc_serial_q, ^{});
        if (v->enc_session) VTCompressionSessionCompleteFrames(v->enc_session, kCMTimeInvalid);
        if (v->out_fp) { fflush(v->out_fp); fclose(v->out_fp); v->out_fp = NULL; }
        if (v->tex_cache) CVMetalTextureCacheFlush(v->tex_cache, 0);
        return (int64_t)v->last_err;
    }
}

int64_t xum_vis_extra_len(void *handle) {
    XumVisEnc *v = (XumVisEnc *)handle;
    return v ? (int64_t)v->extradata_len : 0;
}

int64_t xum_vis_extra_copy(void *handle, uint8_t *dst, int64_t cap) {
    XumVisEnc *v = (XumVisEnc *)handle;
    if (!v || !dst || !v->extradata || v->extradata_len <= 0 || cap < v->extradata_len) return -1;
    memcpy(dst, v->extradata, (size_t)v->extradata_len);
    return (int64_t)v->extradata_len;
}

int64_t xum_vis_sample_count(void *handle) {
    XumVisEnc *v = (XumVisEnc *)handle;
    return v ? v->sample_count : 0;
}

int64_t xum_vis_sample_field(void *handle, int64_t idx, int64_t field) {
    XumVisEnc *v = (XumVisEnc *)handle;
    if (!v || !v->samples || idx < 0 || idx >= v->sample_count) return 0;
    XumEncodedSample s = v->samples[idx];
    if (field == 0) return s.offset;
    if (field == 1) return s.size;
    if (field == 2) return s.pts;
    if (field == 3) return s.dts;
    if (field == 4) return s.duration;
    return s.is_key;
}

void xum_vis_destroy(void *handle) {
    XumVisEnc *v = (XumVisEnc *)handle;
    if (!v) return;
    @autoreleasepool {
        if (v->in_flight_sem) {
            for (int i = 0; i < 6; i++) dispatch_semaphore_wait(v->in_flight_sem, DISPATCH_TIME_FOREVER);
            for (int i = 0; i < 6; i++) dispatch_semaphore_signal(v->in_flight_sem);
        }
        if (v->enc_serial_q) dispatch_sync(v->enc_serial_q, ^{});
        if (v->enc_session) { VTCompressionSessionInvalidate(v->enc_session); CFRelease(v->enc_session); v->enc_session = NULL; }
        if (v->dst_pool) CVPixelBufferPoolRelease(v->dst_pool);
        if (v->tex_cache) CFRelease(v->tex_cache);
        if (v->out_fp) fclose(v->out_fp);
        free(v->extradata);
        free(v->samples);
        pthread_mutex_destroy(&v->out_lock);
        vis_nil_arc(v);
        free(v);
    }
}
