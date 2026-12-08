// xum Apple VideoToolbox Low-Latency Real-Time Live Encoder
// Supports H.264 / HEVC with RealTime=YES, zero B-frames (AllowFrameReordering=NO),
// DataRateLimits VBV capping, ForceKeyFrame IDR insertion, dynamic bitrate updates,
// and in-memory AVCC/HVCC packet FIFO popping with zero temp files.

#import <Foundation/Foundation.h>
#import <VideoToolbox/VideoToolbox.h>
#import <CoreMedia/CoreMedia.h>
#import <CoreVideo/CoreVideo.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>

typedef struct {
    uint8_t *data;
    int64_t  size;
    int64_t  pts_ms;
    int64_t  dts_ms;
    int64_t  is_key;
    int64_t  dur_ms;
} XumAppleLivePkt;

typedef struct {
    int64_t codec_id; // 1 = H.264, 2 = HEVC
    int32_t w;
    int32_t h;
    int32_t fps_num;
    int32_t fps_den;
    int32_t realtime;
    VTCompressionSessionRef session;
    pthread_mutex_t lock;

    uint8_t *extradata;
    int32_t  extradata_len;

    XumAppleLivePkt *pkts;
    int64_t pkt_count;
    int64_t pkt_cap;
    int64_t last_pts_ms;
    int32_t last_err;
} XumAppleLiveEnc;

static void capture_live_extradata(XumAppleLiveEnc *e, CMFormatDescriptionRef fmt) {
    if (!e || !fmt || e->extradata != NULL) return;
    CFDictionaryRef atoms = (CFDictionaryRef)CMFormatDescriptionGetExtension(
        fmt, kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms);
    if (!atoms) return;
    CFStringRef key = (e->codec_id == 2) ? CFSTR("hvcC") : CFSTR("avcC");
    CFDataRef data = (CFDataRef)CFDictionaryGetValue(atoms, key);
    if (!data) return;
    CFIndex len = CFDataGetLength(data);
    if (len <= 0) return;
    e->extradata = (uint8_t *)malloc((size_t)len);
    if (e->extradata) {
        memcpy(e->extradata, CFDataGetBytePtr(data), (size_t)len);
        e->extradata_len = (int32_t)len;
    }
}

static void live_enc_cb(void *refCon, void *sourceFrameRefCon, OSStatus status,
                        VTEncodeInfoFlags infoFlags, CMSampleBufferRef sbuf) {
    (void)sourceFrameRefCon;
    (void)infoFlags;
    XumAppleLiveEnc *e = (XumAppleLiveEnc *)refCon;
    if (!e) return;
    if (status != noErr || !sbuf) {
        if (status != noErr) {
            pthread_mutex_lock(&e->lock);
            if (e->last_err == 0) e->last_err = (int32_t)status;
            pthread_mutex_unlock(&e->lock);
        }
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
    int64_t pts_ms = CMTIME_IS_VALID(pts_t) ? (int64_t)(CMTimeGetSeconds(pts_t) * 1000.0 + 0.5) : 0;
    int64_t dts_ms = CMTIME_IS_VALID(dts_t) ? (int64_t)(CMTimeGetSeconds(dts_t) * 1000.0 + 0.5) : pts_ms;
    int64_t dur_ms = CMTIME_IS_VALID(dur_t) ? (int64_t)(CMTimeGetSeconds(dur_t) * 1000.0 + 0.5) : 33;
    if (dur_ms <= 0) dur_ms = 33;

    int64_t is_key = 1;
    CFArrayRef atts = CMSampleBufferGetSampleAttachmentsArray(sbuf, false);
    if (atts && CFArrayGetCount(atts) > 0) {
        CFDictionaryRef d = (CFDictionaryRef)CFArrayGetValueAtIndex(atts, 0);
        if (d) {
            CFBooleanRef not_sync = (CFBooleanRef)CFDictionaryGetValue(d, kCMSampleAttachmentKey_NotSync);
            if (not_sync == kCFBooleanTrue) is_key = 0;
        }
    }

    uint8_t *buf = (uint8_t *)malloc(total_len);
    if (!buf) return;
    if (CMBlockBufferCopyDataBytes(bb, 0, total_len, buf) != kCMBlockBufferNoErr) {
        free(buf);
        return;
    }

    pthread_mutex_lock(&e->lock);
    capture_live_extradata(e, fmt);
    if (e->pkt_count >= 64) {
        free(e->pkts[0].data);
        for (int64_t k = 1; k < e->pkt_count; k++) {
            e->pkts[k - 1] = e->pkts[k];
        }
        e->pkt_count--;
    }
    if (e->pkt_count >= e->pkt_cap) {
        int64_t ncap = (e->pkt_cap == 0) ? 32 : (e->pkt_cap * 2);
        if (ncap > 64) ncap = 64;
        XumAppleLivePkt *nl = (XumAppleLivePkt *)realloc(e->pkts, (size_t)ncap * sizeof(XumAppleLivePkt));
        if (!nl) {
            free(buf);
            pthread_mutex_unlock(&e->lock);
            return;
        }
        e->pkts = nl;
        e->pkt_cap = ncap;
    }
    e->pkts[e->pkt_count].data = buf;
    e->pkts[e->pkt_count].size = (int64_t)total_len;
    e->pkts[e->pkt_count].pts_ms = pts_ms;
    e->pkts[e->pkt_count].dts_ms = dts_ms;
    e->pkts[e->pkt_count].is_key = is_key;
    e->pkts[e->pkt_count].dur_ms = dur_ms;
    e->pkt_count++;
    pthread_mutex_unlock(&e->lock);
}

static void apply_vt_bitrate(VTCompressionSessionRef session, int64_t bitrate_kbps,
                             int64_t maxrate_kbps, int64_t bufsize_kbps) {
    if (!session) return;
    if (bitrate_kbps > 0) {
        int32_t br = (int32_t)(bitrate_kbps * 1000);
        CFNumberRef brn = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &br);
        VTSessionSetProperty(session, kVTCompressionPropertyKey_AverageBitRate, brn);
        CFRelease(brn);
    }
    if (maxrate_kbps > 0) {
        double window_s = 1.0;
        if (bufsize_kbps > 0 && maxrate_kbps > 0) {
            double w = (double)bufsize_kbps / (double)maxrate_kbps;
            if (w >= 0.2 && w <= 10.0) window_s = w;
        }
        int64_t bytes_per_win = (int64_t)(((double)maxrate_kbps * 1000.0 / 8.0) * window_s);
        if (bytes_per_win < 1024) bytes_per_win = 1024;
        CFNumberRef bnum = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt64Type, &bytes_per_win);
        CFNumberRef wnum = CFNumberCreate(kCFAllocatorDefault, kCFNumberFloat64Type, &window_s);
        const void *vals[2] = { bnum, wnum };
        CFArrayRef limits = CFArrayCreate(kCFAllocatorDefault, vals, 2, &kCFTypeArrayCallBacks);
        VTSessionSetProperty(session, kVTCompressionPropertyKey_DataRateLimits, limits);
        CFRelease(limits);
        CFRelease(bnum);
        CFRelease(wnum);
    }
}

void *xum_apple_live_enc_create(int64_t codec_id, int64_t w, int64_t h,
                                int64_t fps_num, int64_t fps_den,
                                int64_t bitrate_kbps, int64_t maxrate_kbps,
                                int64_t bufsize_kbps, int64_t gop_frames,
                                int64_t realtime) {
    if (w <= 0 || h <= 0) return NULL;
    XumAppleLiveEnc *e = (XumAppleLiveEnc *)calloc(1, sizeof(XumAppleLiveEnc));
    if (!e) return NULL;
    e->codec_id = (codec_id == 2) ? 2 : ((codec_id == 3) ? 3 : 1);
    e->w = (int32_t)w;
    e->h = (int32_t)h;
    e->fps_num = (fps_num > 0) ? (int32_t)fps_num : 30;
    e->fps_den = (fps_den > 0) ? (int32_t)fps_den : 1;
    e->realtime = realtime ? 1 : 0;
    e->last_pts_ms = -1;
    pthread_mutex_init(&e->lock, NULL);

    CMVideoCodecType ct = (e->codec_id == 2) ? kCMVideoCodecType_HEVC : kCMVideoCodecType_H264;
    const void *sp_keys[1] = { kVTVideoEncoderSpecification_EnableHardwareAcceleratedVideoEncoder };
    const void *sp_vals[1] = { kCFBooleanTrue };
    CFDictionaryRef encSpec = CFDictionaryCreate(
        kCFAllocatorDefault, sp_keys, sp_vals, 1,
        &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);

    OSStatus st = VTCompressionSessionCreate(
        kCFAllocatorDefault, e->w, e->h, ct,
        encSpec, NULL, kCFAllocatorDefault,
        live_enc_cb, e, &e->session);
    if (encSpec) CFRelease(encSpec);
    if (st != noErr || !e->session) {
        pthread_mutex_destroy(&e->lock);
        free(e);
        return NULL;
    }

    VTSessionSetProperty(e->session, kVTCompressionPropertyKey_RealTime,
                         e->realtime ? kCFBooleanTrue : kCFBooleanFalse);
    VTSessionSetProperty(e->session, kVTCompressionPropertyKey_AllowFrameReordering, kCFBooleanFalse);
    CFStringRef profLevel = kVTProfileLevel_H264_High_AutoLevel;
    if (e->codec_id == 2) {
        profLevel = kVTProfileLevel_HEVC_Main_AutoLevel;
    } else if (e->codec_id == 3) {
        profLevel = kVTProfileLevel_H264_ConstrainedBaseline_AutoLevel;
    }
    VTSessionSetProperty(e->session, kVTCompressionPropertyKey_ProfileLevel, profLevel);
    VTSessionSetProperty(e->session, kVTCompressionPropertyKey_ColorPrimaries, kCVImageBufferColorPrimaries_ITU_R_709_2);
    VTSessionSetProperty(e->session, kVTCompressionPropertyKey_TransferFunction, kCVImageBufferTransferFunction_ITU_R_709_2);
    VTSessionSetProperty(e->session, kVTCompressionPropertyKey_YCbCrMatrix, kCVImageBufferYCbCrMatrix_ITU_R_709_2);
    if (gop_frames > 0) {
        int32_t gop = (int32_t)gop_frames;
        CFNumberRef gnum = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &gop);
        VTSessionSetProperty(e->session, kVTCompressionPropertyKey_MaxKeyFrameInterval, gnum);
        CFRelease(gnum);
    }
    if (e->fps_num > 0 && e->fps_den > 0) {
        double fps = (double)e->fps_num / (double)e->fps_den;
        CFNumberRef fnum = CFNumberCreate(kCFAllocatorDefault, kCFNumberFloat64Type, &fps);
        VTSessionSetProperty(e->session, kVTCompressionPropertyKey_ExpectedFrameRate, fnum);
        CFRelease(fnum);
    }
    apply_vt_bitrate(e->session, (bitrate_kbps > 0) ? bitrate_kbps : 2000, maxrate_kbps, bufsize_kbps);
    VTCompressionSessionPrepareToEncodeFrames(e->session);
    return (void *)e;
}

int64_t xum_apple_live_enc_feed_rgba(void *handle, const uint8_t *rgba, int64_t pts_ms, int64_t force_key) {
    XumAppleLiveEnc *e = (XumAppleLiveEnc *)handle;
    if (!e || !e->session || !rgba) return -1;

    CVPixelBufferRef pb = NULL;
    const void *pb_keys[1] = { kCVPixelBufferIOSurfacePropertiesKey };
    CFDictionaryRef empty_d = CFDictionaryCreate(
        kCFAllocatorDefault, NULL, NULL, 0,
        &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    const void *pb_vals[1] = { empty_d };
    CFDictionaryRef attrs = CFDictionaryCreate(
        kCFAllocatorDefault, pb_keys, pb_vals, 1,
        &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    CVReturn cr = CVPixelBufferCreate(
        kCFAllocatorDefault, (size_t)e->w, (size_t)e->h,
        kCVPixelFormatType_32BGRA, attrs, &pb);
    if (attrs) CFRelease(attrs);
    if (empty_d) CFRelease(empty_d);
    if (cr != kCVReturnSuccess || !pb) return -2;

    CVBufferSetAttachment(pb, kCVImageBufferColorPrimariesKey, kCVImageBufferColorPrimaries_ITU_R_709_2, kCVAttachmentMode_ShouldPropagate);
    CVBufferSetAttachment(pb, kCVImageBufferTransferFunctionKey, kCVImageBufferTransferFunction_ITU_R_709_2, kCVAttachmentMode_ShouldPropagate);
    CVBufferSetAttachment(pb, kCVImageBufferYCbCrMatrixKey, kCVImageBufferYCbCrMatrix_ITU_R_709_2, kCVAttachmentMode_ShouldPropagate);

    CVPixelBufferLockBaseAddress(pb, 0);
    uint8_t *dst = (uint8_t *)CVPixelBufferGetBaseAddress(pb);
    size_t stride = CVPixelBufferGetBytesPerRow(pb);
    for (int32_t y = 0; y < e->h; y++) {
        const uint8_t *srow = rgba + (size_t)y * (size_t)e->w * 4u;
        uint8_t *drow = dst + (size_t)y * stride;
        for (int32_t x = 0; x < e->w; x++) {
            drow[x * 4 + 0] = srow[x * 4 + 2]; // B
            drow[x * 4 + 1] = srow[x * 4 + 1]; // G
            drow[x * 4 + 2] = srow[x * 4 + 0]; // R
            drow[x * 4 + 3] = srow[x * 4 + 3]; // A
        }
    }
    CVPixelBufferUnlockBaseAddress(pb, 0);

    int64_t dur_ms = (e->fps_num > 0) ? ((1000LL * e->fps_den) / e->fps_num) : 33;
    if (dur_ms <= 0) dur_ms = 33;
    CMTime pts = CMTimeMake(pts_ms, 1000);
    CMTime dur = CMTimeMake(dur_ms, 1000);

    CFDictionaryRef fopts = NULL;
    if (force_key) {
        const void *okeys[1] = { kVTEncodeFrameOptionKey_ForceKeyFrame };
        const void *ovals[1] = { kCFBooleanTrue };
        fopts = CFDictionaryCreate(
            kCFAllocatorDefault, okeys, ovals, 1,
            &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    }
    pthread_mutex_lock(&e->lock);
    e->last_err = 0;
    pthread_mutex_unlock(&e->lock);

    VTEncodeInfoFlags flags = 0;
    OSStatus st = VTCompressionSessionEncodeFrame(e->session, pb, pts, dur, fopts, NULL, &flags);
    if (fopts) CFRelease(fopts);
    CVPixelBufferRelease(pb);
    if (st != noErr) return (int64_t)st;
    e->last_pts_ms = pts_ms;
    if (e->realtime) {
        (void)VTCompressionSessionCompleteFrames(e->session, pts);
    }
    pthread_mutex_lock(&e->lock);
    int32_t cb_err = e->last_err;
    e->last_err = 0;
    pthread_mutex_unlock(&e->lock);
    return (int64_t)cb_err;
}

int64_t xum_apple_live_enc_flush(void *handle) {
    XumAppleLiveEnc *e = (XumAppleLiveEnc *)handle;
    if (!e || !e->session) return -1;
    OSStatus st = VTCompressionSessionCompleteFrames(e->session, kCMTimeInvalid);
    pthread_mutex_lock(&e->lock);
    int32_t err = e->last_err;
    pthread_mutex_unlock(&e->lock);
    return (st != noErr) ? (int64_t)st : (int64_t)err;
}

int64_t xum_apple_live_enc_pop_packet(void *handle, uint8_t *dst, int64_t dst_cap, int64_t *out_meta) {
    XumAppleLiveEnc *e = (XumAppleLiveEnc *)handle;
    if (!e) return -1;
    pthread_mutex_lock(&e->lock);
    if (e->pkt_count <= 0) {
        pthread_mutex_unlock(&e->lock);
        return 0;
    }
    XumAppleLivePkt pkt = e->pkts[0];
    if (!dst || dst_cap < pkt.size) {
        if (out_meta) out_meta[0] = pkt.size;
        pthread_mutex_unlock(&e->lock);
        return -2;
    }
    memcpy(dst, pkt.data, (size_t)pkt.size);
    if (out_meta) {
        out_meta[0] = pkt.pts_ms;
        out_meta[1] = pkt.dts_ms;
        out_meta[2] = pkt.is_key;
        out_meta[3] = pkt.dur_ms;
    }
    free(pkt.data);
    for (int64_t i = 1; i < e->pkt_count; i++) {
        e->pkts[i - 1] = e->pkts[i];
    }
    e->pkt_count--;
    pthread_mutex_unlock(&e->lock);
    return pkt.size;
}

int64_t xum_apple_live_enc_set_bitrate(void *handle, int64_t bitrate_kbps,
                                       int64_t maxrate_kbps, int64_t bufsize_kbps) {
    XumAppleLiveEnc *e = (XumAppleLiveEnc *)handle;
    if (!e || !e->session) return -1;
    apply_vt_bitrate(e->session, bitrate_kbps, maxrate_kbps, bufsize_kbps);
    return 0;
}

int64_t xum_apple_live_enc_extra_len(void *handle) {
    XumAppleLiveEnc *e = (XumAppleLiveEnc *)handle;
    if (!e) return 0;
    pthread_mutex_lock(&e->lock);
    int64_t len = (int64_t)e->extradata_len;
    pthread_mutex_unlock(&e->lock);
    return len;
}

int64_t xum_apple_live_enc_extra_copy(void *handle, uint8_t *dst, int64_t cap) {
    XumAppleLiveEnc *e = (XumAppleLiveEnc *)handle;
    if (!e || !dst) return -1;
    pthread_mutex_lock(&e->lock);
    if (!e->extradata || e->extradata_len <= 0 || cap < e->extradata_len) {
        pthread_mutex_unlock(&e->lock);
        return -1;
    }
    int32_t len = e->extradata_len;
    memcpy(dst, e->extradata, (size_t)len);
    pthread_mutex_unlock(&e->lock);
    return (int64_t)len;
}

void xum_apple_live_enc_destroy(void *handle) {
    XumAppleLiveEnc *e = (XumAppleLiveEnc *)handle;
    if (!e) return;
    if (e->session) {
        VTCompressionSessionInvalidate(e->session);
        CFRelease(e->session);
        e->session = NULL;
    }
    pthread_mutex_lock(&e->lock);
    for (int64_t i = 0; i < e->pkt_count; i++) {
        free(e->pkts[i].data);
    }
    free(e->pkts);
    free(e->extradata);
    pthread_mutex_unlock(&e->lock);
    pthread_mutex_destroy(&e->lock);
    free(e);
}
