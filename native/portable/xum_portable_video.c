// Cross-Platform Portable Dynamic libavcodec Video Codec Bridge for xum (macOS + Linux + Windows).
// Zero FFmpeg headers; zero hard-linked external libraries; loads libavcodec + libavutil lazily
// at runtime via xum_dl_open / xum_dl_sym. Strictly ISO C11 compliant.

#include "xum_platform.h"
#include "xum_portable_abi.h"

#include <errno.h>
#include <limits.h>
#include <math.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>

XUM_INTERNAL int64_t xum_port_y8_grade_fx_mt(uint8_t *y_p, int32_t y_stride, int32_t w, int32_t h,
                                             int full_range,
                                             float exposure, float contrast, float gamma,
                                             float sharpen, float vignette,
                                             int64_t posterize_levels, int64_t invert);

// ===================== ABI Constants & Verified Offsets =====================

#define XUM_VCODEC_H264  1
#define XUM_VCODEC_HEVC  2
#define XUM_VCODEC_AV1   3
#define XUM_VCODEC_VP9   4
#define XUM_VCODEC_VP8   5
#define XUM_VCODEC_PRORES 6
#define XUM_VCODEC_MPEG4 7
#define XUM_VCODEC_MPEG2 9
#define XUM_VCODEC_PNG   10
#define XUM_VCODEC_DNXHD 13
#define XUM_VCODEC_QTRLE 14

#define XUM_AV_LOG_ERROR 16
#define XUM_AV_CODEC_FLAG_GLOBAL_HEADER (1LL << 22)
#define XUM_AV_OPT_SEARCH_CHILDREN 1

#define XUM_AV_PIX_FMT_YUV420P     0
#define XUM_AV_PIX_FMT_YUV422P     4
#define XUM_AV_PIX_FMT_YUVJ420P    12
#define XUM_AV_PIX_FMT_NV12        23
#define XUM_AV_PIX_FMT_ARGB        25
#define XUM_AV_PIX_FMT_RGBA        26
#define XUM_AV_PIX_FMT_YUV422P10LE 64
#define XUM_AV_PIX_FMT_YUVA444P10LE 91

#define XUM_AVERROR_EAGAIN (-(EAGAIN))
#define XUM_AVERROR_EOF (-((int)'E' | ((int)'O' << 8) | ((int)'F' << 16) | ((int)' ' << 24)))

// AVCodec offsets (identical across FFmpeg 58..63+)
#define OFF_AVCODEC_TYPE 16
#define OFF_AVCODEC_ID   20

// AVCodecParameters offsets (identical across FFmpeg 58..63+)
#define OFF_PAR_CODEC_TYPE    0
#define OFF_PAR_CODEC_ID      4
#define OFF_PAR_EXTRADATA     16
#define OFF_PAR_EXTRADATA_SZ  24

// AVPacket offsets (identical across FFmpeg 60..63+)
#define OFF_PKT_PTS      8
#define OFF_PKT_DTS      16
#define OFF_PKT_DATA     24
#define OFF_PKT_SIZE     32
#define OFF_PKT_FLAGS    40
#define OFF_PKT_DURATION 64

// AVFrame offsets (identical across FFmpeg 58..61+)
#define OFF_FRAME_DATA       0
#define OFF_FRAME_LINESIZE   64
#define OFF_FRAME_WIDTH      104
#define OFF_FRAME_HEIGHT     108
#define OFF_FRAME_NB_SAMPLES 112
#define OFF_FRAME_FORMAT     116
#define OFF_FRAME_PTS        136

// Safe typed symbol load without ISO C void* -> fn_ptr cast
#define XUM_LOAD_SYM(dst_fn, dl_h, sym_name) do { \
    void *xum_sym_p_ = xum_dl_sym((dl_h), (sym_name)); \
    memcpy(&(dst_fn), &xum_sym_p_, sizeof(dst_fn)); \
} while (0)

static inline int32_t rd_i32(const void *base, size_t off) {
    int32_t v = 0;
    memcpy(&v, (const uint8_t *)base + off, sizeof(v));
    return v;
}

static inline int64_t rd_i64(const void *base, size_t off) {
    int64_t v = 0;
    memcpy(&v, (const uint8_t *)base + off, sizeof(v));
    return v;
}

static inline void *rd_ptr(const void *base, size_t off) {
    void *p = NULL;
    memcpy(&p, (const uint8_t *)base + off, sizeof(p));
    return p;
}

static inline void wr_i32(void *base, size_t off, int32_t v) {
    memcpy((uint8_t *)base + off, &v, sizeof(v));
}

static inline void wr_i64(void *base, size_t off, int64_t v) {
    memcpy((uint8_t *)base + off, &v, sizeof(v));
}

static inline void wr_ptr(void *base, size_t off, const void *p) {
    memcpy((uint8_t *)base + off, &p, sizeof(p));
}

// ===================== Dynamic libavcodec + libavutil Loader =====================

typedef unsigned (*fn_avutil_version)(void);
typedef void (*fn_av_log_set_level)(int level);
typedef void *(*fn_av_malloc)(size_t size);
typedef void (*fn_av_free)(void *ptr);
typedef void *(*fn_av_frame_alloc)(void);
typedef void (*fn_av_frame_free)(void **frame);
typedef void (*fn_av_frame_unref)(void *frame);
typedef int (*fn_av_frame_get_buffer)(void *frame, int align);
typedef int (*fn_av_frame_make_writable)(void *frame);
typedef int (*fn_av_opt_set)(void *obj, const char *name, const char *val, int search_flags);
typedef int (*fn_av_opt_set_int)(void *obj, const char *name, int64_t val, int search_flags);
typedef int (*fn_av_get_pix_fmt)(const char *name);

typedef const void *(*fn_avcodec_find_by_name)(const char *name);
typedef void *(*fn_avcodec_alloc_context3)(const void *codec);
typedef void (*fn_avcodec_free_context)(void **avctx);
typedef int (*fn_avcodec_open2)(void *avctx, const void *codec, void **options);
typedef void *(*fn_avcodec_parameters_alloc)(void);
typedef void (*fn_avcodec_parameters_free)(void **par);
typedef int (*fn_avcodec_parameters_to_context)(void *codec, const void *par);
typedef int (*fn_avcodec_parameters_from_context)(void *par, const void *codec);
typedef int (*fn_avcodec_send_packet)(void *avctx, const void *avpkt);
typedef int (*fn_avcodec_receive_frame)(void *avctx, void *frame);
typedef int (*fn_avcodec_send_frame)(void *avctx, const void *frame);
typedef int (*fn_avcodec_receive_packet)(void *avctx, void *avpkt);
typedef void *(*fn_av_packet_alloc)(void);
typedef void (*fn_av_packet_free)(void **pkt);
typedef void (*fn_av_packet_unref)(void *pkt);
typedef int (*fn_av_new_packet)(void *pkt, int size);

typedef struct {
    int loaded;
    xum_dl_t avutil_dl;
    xum_dl_t avcodec_dl;
    fn_avutil_version avutil_version;
    fn_av_log_set_level av_log_set_level;
    fn_av_malloc av_malloc;
    fn_av_free av_free;
    fn_av_frame_alloc av_frame_alloc;
    fn_av_frame_free av_frame_free;
    fn_av_frame_unref av_frame_unref;
    fn_av_frame_get_buffer av_frame_get_buffer;
    fn_av_frame_make_writable av_frame_make_writable;
    fn_av_opt_set av_opt_set;
    fn_av_opt_set_int av_opt_set_int;
    fn_av_get_pix_fmt av_get_pix_fmt;
    int32_t fmt_yuv420p10le;
    int32_t fmt_p010le;

    fn_avcodec_find_by_name find_decoder_by_name;
    fn_avcodec_find_by_name find_encoder_by_name;
    fn_avcodec_alloc_context3 alloc_context3;
    fn_avcodec_free_context free_context;
    fn_avcodec_open2 open2;
    fn_avcodec_parameters_alloc parameters_alloc;
    fn_avcodec_parameters_free parameters_free;
    fn_avcodec_parameters_to_context parameters_to_context;
    fn_avcodec_parameters_from_context parameters_from_context;
    fn_avcodec_send_packet send_packet;
    fn_avcodec_receive_frame receive_frame;
    fn_avcodec_send_frame send_frame;
    fn_avcodec_receive_packet receive_packet;
    fn_av_packet_alloc packet_alloc;
    fn_av_packet_free packet_free;
    fn_av_packet_unref packet_unref;
    fn_av_new_packet new_packet;
} XumAvVideoApi;

static XumAvVideoApi g_av;
static xum_once_t g_av_once = XUM_ONCE_INIT;
static xum_mutex_t g_av_open_lock = XUM_MUTEX_INIT;
static uint32_t g_hw_enc_failed_mask = 0u;

static int av_open2_locked(void *ctx, const void *codec, void **opts) {
    xum_mutex_lock(&g_av_open_lock);
    int r = g_av.open2(ctx, codec, opts);
    xum_mutex_unlock(&g_av_open_lock);
    return r;
}

static int av_hw_enc_already_failed(uint32_t slot_bit) {
    xum_mutex_lock(&g_av_open_lock);
    int failed = (g_hw_enc_failed_mask & slot_bit) != 0u;
    xum_mutex_unlock(&g_av_open_lock);
    return failed;
}

static int av_probe_hw_open2_locked(void *ctx, const void *codec, uint32_t slot_bit, int quiet) {
    xum_mutex_lock(&g_av_open_lock);
    if (quiet && g_av.av_log_set_level) {
        g_av.av_log_set_level(-8);
    }
    int r = g_av.open2(ctx, codec, NULL);
    if (quiet && g_av.av_log_set_level) {
        g_av.av_log_set_level(XUM_AV_LOG_ERROR);
    }
    if (r < 0) {
        g_hw_enc_failed_mask |= slot_bit;
    }
    xum_mutex_unlock(&g_av_open_lock);
    return r;
}

static void av_free_context_locked(void **ctx) {
    if (!ctx || !*ctx) return;
    xum_mutex_lock(&g_av_open_lock);
    g_av.free_context(ctx);
    xum_mutex_unlock(&g_av_open_lock);
}

static xum_dl_t open_lib_with_env(const char *env_name, const char *const *cands) {
    const char *override_path = getenv(env_name);
    if (override_path && override_path[0] != '\0') {
        xum_dl_t h = xum_dl_open(override_path);
        if (h) return h;
    }
    return xum_dl_open_candidates(cands);
}

static void load_av_video_once(void) {
    static const char *const kAvutilCands[] = {
    #if XUM_OS_WINDOWS
        "avutil-61.dll",
        "avutil-60.dll",
        "avutil-59.dll",
        "avutil-58.dll",
        "avutil.dll",
    #elif defined(__APPLE__)
        "/opt/homebrew/lib/libavutil.dylib",
        "/usr/local/lib/libavutil.dylib",
        "libavutil.dylib",
    #else
        "libavutil.so.61",
        "libavutil.so.60",
        "libavutil.so.59",
        "libavutil.so.58",
        "libavutil.so",
    #endif
        NULL
    };
    static const char *const kAvcodecCands[] = {
    #if XUM_OS_WINDOWS
        "avcodec-63.dll",
        "avcodec-62.dll",
        "avcodec-61.dll",
        "avcodec-60.dll",
        "avcodec-59.dll",
        "avcodec.dll",
    #elif defined(__APPLE__)
        "/opt/homebrew/lib/libavcodec.dylib",
        "/usr/local/lib/libavcodec.dylib",
        "libavcodec.dylib",
    #else
        "libavcodec.so.63",
        "libavcodec.so.62",
        "libavcodec.so.61",
        "libavcodec.so.60",
        "libavcodec.so.59",
        "libavcodec.so",
    #endif
        NULL
    };

    xum_dl_t avu = open_lib_with_env("XUM_AVUTIL_LIB", kAvutilCands);
    xum_dl_t avc = open_lib_with_env("XUM_AVCODEC_LIB", kAvcodecCands);
    if (!avu || !avc) {
        if (avc) xum_dl_close(avc);
        if (avu) xum_dl_close(avu);
        return;
    }

    XUM_LOAD_SYM(g_av.avutil_version, avu, "avutil_version");
    XUM_LOAD_SYM(g_av.av_log_set_level, avu, "av_log_set_level");
    XUM_LOAD_SYM(g_av.av_malloc, avu, "av_malloc");
    XUM_LOAD_SYM(g_av.av_free, avu, "av_free");
    XUM_LOAD_SYM(g_av.av_frame_alloc, avu, "av_frame_alloc");
    XUM_LOAD_SYM(g_av.av_frame_free, avu, "av_frame_free");
    XUM_LOAD_SYM(g_av.av_frame_unref, avu, "av_frame_unref");
    XUM_LOAD_SYM(g_av.av_frame_get_buffer, avu, "av_frame_get_buffer");
    XUM_LOAD_SYM(g_av.av_frame_make_writable, avu, "av_frame_make_writable");
    XUM_LOAD_SYM(g_av.av_opt_set, avu, "av_opt_set");
    XUM_LOAD_SYM(g_av.av_opt_set_int, avu, "av_opt_set_int");
    XUM_LOAD_SYM(g_av.av_get_pix_fmt, avu, "av_get_pix_fmt");

    XUM_LOAD_SYM(g_av.find_decoder_by_name, avc, "avcodec_find_decoder_by_name");
    XUM_LOAD_SYM(g_av.find_encoder_by_name, avc, "avcodec_find_encoder_by_name");
    XUM_LOAD_SYM(g_av.alloc_context3, avc, "avcodec_alloc_context3");
    XUM_LOAD_SYM(g_av.free_context, avc, "avcodec_free_context");
    XUM_LOAD_SYM(g_av.open2, avc, "avcodec_open2");
    XUM_LOAD_SYM(g_av.parameters_alloc, avc, "avcodec_parameters_alloc");
    XUM_LOAD_SYM(g_av.parameters_free, avc, "avcodec_parameters_free");
    XUM_LOAD_SYM(g_av.parameters_to_context, avc, "avcodec_parameters_to_context");
    XUM_LOAD_SYM(g_av.parameters_from_context, avc, "avcodec_parameters_from_context");
    XUM_LOAD_SYM(g_av.send_packet, avc, "avcodec_send_packet");
    XUM_LOAD_SYM(g_av.receive_frame, avc, "avcodec_receive_frame");
    XUM_LOAD_SYM(g_av.send_frame, avc, "avcodec_send_frame");
    XUM_LOAD_SYM(g_av.receive_packet, avc, "avcodec_receive_packet");
    XUM_LOAD_SYM(g_av.packet_alloc, avc, "av_packet_alloc");
    XUM_LOAD_SYM(g_av.packet_free, avc, "av_packet_free");
    XUM_LOAD_SYM(g_av.packet_unref, avc, "av_packet_unref");
    XUM_LOAD_SYM(g_av.new_packet, avc, "av_new_packet");

    if (g_av.avutil_version && g_av.av_log_set_level && g_av.av_malloc && g_av.av_free &&
        g_av.av_frame_alloc && g_av.av_frame_free && g_av.av_frame_unref &&
        g_av.av_frame_get_buffer && g_av.av_frame_make_writable &&
        g_av.av_opt_set && g_av.av_opt_set_int &&
        g_av.find_decoder_by_name && g_av.find_encoder_by_name &&
        g_av.alloc_context3 && g_av.free_context && g_av.open2 &&
        g_av.parameters_alloc && g_av.parameters_free &&
        g_av.parameters_to_context && g_av.parameters_from_context &&
        g_av.send_packet && g_av.receive_frame &&
        g_av.send_frame && g_av.receive_packet &&
        g_av.packet_alloc && g_av.packet_free && g_av.packet_unref && g_av.new_packet) {
        g_av.avutil_dl = avu;
        g_av.avcodec_dl = avc;
        g_av.av_log_set_level(XUM_AV_LOG_ERROR);
        g_av.fmt_yuv420p10le = g_av.av_get_pix_fmt ? (int32_t)g_av.av_get_pix_fmt("yuv420p10le") : 62;
        g_av.fmt_p010le = g_av.av_get_pix_fmt ? (int32_t)g_av.av_get_pix_fmt("p010le") : 158;
        g_av.loaded = 1;
    } else {
        xum_dl_close(avc);
        xum_dl_close(avu);
        memset(&g_av, 0, sizeof(g_av));
    }
}

static int has_any_encoder(const char *const *names) {
    for (int i = 0; names[i] != NULL; i++) {
        if (g_av.find_encoder_by_name(names[i]) != NULL) return 1;
    }
    return 0;
}

XUM_EXPORT int64_t xum_port_video_codec_caps(void) {
    xum_call_once(&g_av_once, load_av_video_once);
    if (!g_av.loaded) return 0;

    static const char *const kH264HwEncs[] = {
        "h264_videotoolbox", "h264_nvenc", "h264_vaapi", "h264_qsv", "h264_amf", "h264_mf", "h264_v4l2m2m", NULL
    };
    static const char *const kHevcHwEncs[] = {
        "hevc_videotoolbox", "hevc_nvenc", "hevc_vaapi", "hevc_qsv", "hevc_amf", "hevc_mf", "hevc_v4l2m2m", NULL
    };

    int64_t caps = 0;
    if (g_av.find_decoder_by_name("h264") != NULL) caps |= (1LL << 0);
    if (g_av.find_decoder_by_name("hevc") != NULL) caps |= (1LL << 1);
    if (g_av.find_decoder_by_name("libdav1d") != NULL ||
        g_av.find_decoder_by_name("av1") != NULL) {
        caps |= (1LL << 2);
    }
    if (g_av.find_encoder_by_name("libx264") != NULL) caps |= (1LL << 3);
    if (g_av.find_encoder_by_name("libx265") != NULL) caps |= (1LL << 4);
    if (g_av.find_encoder_by_name("libsvtav1") != NULL) caps |= (1LL << 5);
    if (has_any_encoder(kH264HwEncs)) caps |= (1LL << 6);
    if (has_any_encoder(kHevcHwEncs)) caps |= (1LL << 7);
    if (g_av.find_decoder_by_name("vp9") != NULL) caps |= (1LL << 8);
    if (g_av.find_encoder_by_name("libvpx-vp9") != NULL) caps |= (1LL << 9);
    if (g_av.find_decoder_by_name("vp8") != NULL) caps |= (1LL << 10);
    if (g_av.find_encoder_by_name("libvpx") != NULL) caps |= (1LL << 11);
    if (g_av.find_decoder_by_name("mpeg2video") != NULL) caps |= (1LL << 12);
    if (g_av.find_encoder_by_name("mpeg2video") != NULL) caps |= (1LL << 13);
    return caps;
}

// ===================== Portable Internal MJPEG Decoder =====================

static inline uint8_t mjpeg_clamp_u8(int32_t v) {
    if (v <= 0) return 0;
    if (v >= 255) return 255;
    return (uint8_t)v;
}

static void mjpeg_yuv_planar_to_rgb24(const uint8_t *p0, int32_t ls0,
                                      const uint8_t *p1, int32_t ls1,
                                      const uint8_t *p2, int32_t ls2,
                                      int32_t w, int32_t h,
                                      int x_shift, int full_range,
                                      uint8_t *dst_rgb) {
    const int32_t y_mul = full_range ? 16384 : 19077;
    const int32_t y_sub = full_range ? 0 : 16;
    const int32_t k_rv  = full_range ? 22970 : 26149;
    const int32_t k_gu  = full_range ? -5638 : -6419;
    const int32_t k_gv  = full_range ? -11700 : -13320;
    const int32_t k_bu  = full_range ? 29032 : 33050;

    for (int32_t y = 0; y < h; y++) {
        const uint8_t *yr = p0 + (ptrdiff_t)y * (ptrdiff_t)ls0;
        const uint8_t *ur = p1 + (ptrdiff_t)y * (ptrdiff_t)ls1;
        const uint8_t *vr = p2 + (ptrdiff_t)y * (ptrdiff_t)ls2;
        uint8_t *out = dst_rgb + (size_t)y * (size_t)w * 3u;
        for (int32_t x = 0; x < w; x++) {
            const int32_t cx = x >> x_shift;
            const int32_t cb = (int32_t)ur[cx] - 128;
            const int32_t cr = (int32_t)vr[cx] - 128;
            const int32_t yv = y_mul * ((int32_t)yr[x] - y_sub) + 8192;
            uint8_t *px = out + (size_t)x * 3u;
            px[0] = mjpeg_clamp_u8((yv + k_rv * cr) >> 14);
            px[1] = mjpeg_clamp_u8((yv + k_gu * cb + k_gv * cr) >> 14);
            px[2] = mjpeg_clamp_u8((yv + k_bu * cb) >> 14);
        }
    }
}

XUM_INTERNAL int xum_av_mjpeg_available(void) {
    xum_call_once(&g_av_once, load_av_video_once);
    return (g_av.loaded && g_av.find_decoder_by_name("mjpeg") != NULL) ? 1 : 0;
}

XUM_INTERNAL int64_t xum_av_decode_mjpeg_to_rgb24(const uint8_t *data, int64_t size,
                                                  uint8_t *dst_rgb, int64_t dst_cap,
                                                  int64_t *out_w, int64_t *out_h) {
    if (!data || size <= 0 || size > INT32_MAX || !dst_rgb || dst_cap <= 0) return -1;

    xum_call_once(&g_av_once, load_av_video_once);
    if (!g_av.loaded) return -2;

    const void *codec = g_av.find_decoder_by_name("mjpeg");
    if (!codec) return -3;

    void *ctx = g_av.alloc_context3(codec);
    if (!ctx) return -4;

    if (av_open2_locked(ctx, codec, NULL) < 0) {
        av_free_context_locked(&ctx);
        return -5;
    }

    void *pkt = g_av.packet_alloc();
    void *frame = g_av.av_frame_alloc();
    if (!pkt || !frame) {
        if (pkt) g_av.packet_free(&pkt);
        if (frame) g_av.av_frame_free(&frame);
        av_free_context_locked(&ctx);
        return -6;
    }

    int64_t rc = 0;
    if (g_av.new_packet(pkt, (int)size) < 0) {
        rc = -7;
        goto cleanup;
    }
    uint8_t *pdata = (uint8_t *)rd_ptr(pkt, OFF_PKT_DATA);
    if (!pdata) {
        g_av.packet_unref(pkt);
        rc = -7;
        goto cleanup;
    }
    memcpy(pdata, data, (size_t)size);

    int r = g_av.send_packet(ctx, pkt);
    g_av.packet_unref(pkt);
    if (r < 0 && r != XUM_AVERROR_EAGAIN) {
        rc = -8;
        goto cleanup;
    }

    (void)g_av.send_packet(ctx, NULL);
    if (g_av.receive_frame(ctx, frame) != 0) {
        rc = -9;
        goto cleanup;
    }

    int32_t w = rd_i32(frame, OFF_FRAME_WIDTH);
    int32_t h = rd_i32(frame, OFF_FRAME_HEIGHT);
    int32_t fmt = rd_i32(frame, OFF_FRAME_FORMAT);
    if (w <= 0 || h <= 0 || (int64_t)w > INT64_MAX / 3 / (int64_t)h) {
        rc = -10;
        goto cleanup;
    }
    int64_t need = (int64_t)w * (int64_t)h * 3LL;
    if (dst_cap < need) {
        rc = -10;
        goto cleanup;
    }

    if (out_w) *out_w = (int64_t)w;
    if (out_h) *out_h = (int64_t)h;

    const uint8_t *p0 = (const uint8_t *)rd_ptr(frame, OFF_FRAME_DATA + 0);
    const uint8_t *p1 = (const uint8_t *)rd_ptr(frame, OFF_FRAME_DATA + 8);
    const uint8_t *p2 = (const uint8_t *)rd_ptr(frame, OFF_FRAME_DATA + 16);
    int32_t ls0 = rd_i32(frame, OFF_FRAME_LINESIZE + 0);
    int32_t ls1 = rd_i32(frame, OFF_FRAME_LINESIZE + 4);
    int32_t ls2 = rd_i32(frame, OFF_FRAME_LINESIZE + 8);

    if (fmt == 0 || fmt == 12) {
        if (!p0 || !p1 || !p2) {
            rc = -11;
            goto cleanup;
        }
        xum_port_yuv420p_to_rgb24_mt(p0, ls0, p1, ls1, p2, ls2, w, h, (fmt == 12), dst_rgb);
    } else if (fmt == 4 || fmt == 13) {
        if (!p0 || !p1 || !p2) {
            rc = -11;
            goto cleanup;
        }
        mjpeg_yuv_planar_to_rgb24(p0, ls0, p1, ls1, p2, ls2, w, h, 1, (fmt == 13), dst_rgb);
    } else if (fmt == 5 || fmt == 14) {
        if (!p0 || !p1 || !p2) {
            rc = -11;
            goto cleanup;
        }
        mjpeg_yuv_planar_to_rgb24(p0, ls0, p1, ls1, p2, ls2, w, h, 0, (fmt == 14), dst_rgb);
    } else if (fmt == 8) {
        if (!p0) {
            rc = -11;
            goto cleanup;
        }
        for (int32_t y = 0; y < h; y++) {
            const uint8_t *yr = p0 + (ptrdiff_t)y * (ptrdiff_t)ls0;
            uint8_t *out = dst_rgb + (size_t)y * (size_t)w * 3u;
            for (int32_t x = 0; x < w; x++) {
                const uint8_t v = yr[x];
                out[(size_t)x * 3u + 0u] = v;
                out[(size_t)x * 3u + 1u] = v;
                out[(size_t)x * 3u + 2u] = v;
            }
        }
    } else {
        rc = -98;
    }

cleanup:
    g_av.av_frame_unref(frame);
    g_av.av_frame_free(&frame);
    g_av.packet_free(&pkt);
    av_free_context_locked(&ctx);
    return rc;
}

// ===================== Portable Video Decoder =====================

typedef struct {
    uint8_t *rgb;
    int32_t w;
    int32_t h;
    size_t alloc_size;
    int64_t pts;
} XumPvDecFrame;

typedef struct {
    void *ctx;
    void *pkt;
    void *frame;
    int32_t out_w;
    int32_t out_h;

    uint8_t *scratch_rgb;
    size_t scratch_cap;

    XumPvDecFrame *queue;
    int q_head;
    int q_tail;
    int q_cap;

    uint8_t *free_bufs[16];
    int free_cnt;
    size_t buf_cap;
    int flushed;
    int has_min_pts;
    int64_t min_pts;
    int y_only;
    int color_matrix;
    int fps_filter;
    int64_t skip_lead;
    int64_t dec_idx;
    double inv_src_fps;
    double dt_target;
    double next_keep_t;
} XumPvDecoder;

typedef struct {
    const uint8_t *p0;
    const uint8_t *p1;
    const uint8_t *p2;
    int32_t        ls0;
    int32_t        ls1;
    int32_t        ls2;
    int            is_nv12;
    int32_t        fh;
    int32_t        tw;
    int32_t        ch_max;
    double         sy_step;
    int32_t        y_mul;
    int32_t        y_sub;
    int32_t        k_rv;
    int32_t        k_gu;
    int32_t        k_gv;
    int32_t        k_bu;
    const int32_t *x0_tbl;
    const int32_t *x1_tbl;
    const int32_t *fx_tbl;
    const int32_t *cx_tbl;
    uint8_t       *dst_rgb;
} XumPvYuvScaleCtx;

static void pvdec_yuv_scale_rows(int64_t y_start, int64_t y_end, void *vctx) {
    const XumPvYuvScaleCtx *c = (const XumPvYuvScaleCtx *)vctx;
    const int32_t fh = c->fh;
    const int32_t tw = c->tw;
    const int32_t ch_max = c->ch_max;
    const double sy_step = c->sy_step;
    const int32_t y_mul = c->y_mul;
    const int32_t y_sub = c->y_sub;
    const int32_t k_rv = c->k_rv;
    const int32_t k_gu = c->k_gu;
    const int32_t k_gv = c->k_gv;
    const int32_t k_bu = c->k_bu;
    const int32_t *x0_tbl = c->x0_tbl;
    const int32_t *x1_tbl = c->x1_tbl;
    const int32_t *fx_tbl = c->fx_tbl;
    const int32_t *cx_tbl = c->cx_tbl;

    for (int64_t dy = y_start; dy < y_end; dy++) {
        double src_y = ((double)dy + 0.5) * sy_step - 0.5;
        if (src_y < 0.0) src_y = 0.0;
        if (src_y > (double)(fh - 1)) src_y = (double)(fh - 1);
        int32_t y0 = (int32_t)src_y;
        int32_t y1 = (y0 + 1 < fh) ? (y0 + 1) : y0;
        int32_t fy = (int32_t)((src_y - (double)y0) * 256.0 + 0.5);
        int32_t ify = 256 - fy;
        int32_t cy = y0 >> 1;
        if (cy > ch_max) cy = ch_max;

        const uint8_t *yr0 = c->p0 + (ptrdiff_t)y0 * (ptrdiff_t)c->ls0;
        const uint8_t *yr1 = c->p0 + (ptrdiff_t)y1 * (ptrdiff_t)c->ls0;
        const uint8_t *ur = c->p1 + (ptrdiff_t)cy * (ptrdiff_t)c->ls1;
        const uint8_t *vr = c->is_nv12 ? NULL : (c->p2 + (ptrdiff_t)cy * (ptrdiff_t)c->ls2);
        uint8_t *out = c->dst_rgb + (size_t)dy * (size_t)tw * 3u;

        for (int32_t dx = 0; dx < tw; dx++) {
            int32_t x0 = x0_tbl[dx];
            int32_t x1 = x1_tbl[dx];
            int32_t fx = fx_tbl[dx];
            int32_t ifx = 256 - fx;
            int32_t y_top = (int32_t)yr0[x0] * ifx + (int32_t)yr0[x1] * fx;
            int32_t y_bot = (int32_t)yr1[x0] * ifx + (int32_t)yr1[x1] * fx;
            int32_t y_val = (y_top * ify + y_bot * fy + 32768) >> 16;

            int32_t cx = cx_tbl[dx];
            int32_t cb, cr;
            if (c->is_nv12) {
                cb = (int32_t)ur[(size_t)cx * 2u] - 128;
                cr = (int32_t)ur[(size_t)cx * 2u + 1u] - 128;
            } else {
                cb = (int32_t)ur[cx] - 128;
                cr = (int32_t)vr[cx] - 128;
            }

            int32_t yv = y_mul * (y_val - y_sub) + 8192;
            uint8_t *px = out + (size_t)dx * 3u;
            px[0] = mjpeg_clamp_u8((yv + k_rv * cr) >> 14);
            px[1] = mjpeg_clamp_u8((yv + k_gu * cb + k_gv * cr) >> 14);
            px[2] = mjpeg_clamp_u8((yv + k_bu * cb) >> 14);
        }
    }
}

static void pvdec_yuv_scale_to_rgb24(const uint8_t *p0, int32_t ls0,
                                     const uint8_t *p1, int32_t ls1,
                                     const uint8_t *p2, int32_t ls2,
                                     int is_nv12, int full_range, int is_bt709,
                                     int32_t fw, int32_t fh,
                                     int32_t tw, int32_t th,
                                     uint8_t *dst_rgb) {
    int32_t stack_x0[4096];
    int32_t stack_x1[4096];
    int32_t stack_fx[4096];
    int32_t stack_cx[4096];
    int32_t *x0_tbl = stack_x0;
    int32_t *x1_tbl = stack_x1;
    int32_t *fx_tbl = stack_fx;
    int32_t *cx_tbl = stack_cx;
    int heap_tbl = 0;

    if (tw > 4096) {
        x0_tbl = (int32_t *)malloc((size_t)tw * sizeof(int32_t));
        x1_tbl = (int32_t *)malloc((size_t)tw * sizeof(int32_t));
        fx_tbl = (int32_t *)malloc((size_t)tw * sizeof(int32_t));
        cx_tbl = (int32_t *)malloc((size_t)tw * sizeof(int32_t));
        if (!x0_tbl || !x1_tbl || !fx_tbl || !cx_tbl) {
            free(x0_tbl); free(x1_tbl); free(fx_tbl); free(cx_tbl);
            return;
        }
        heap_tbl = 1;
    }

    const double sx_step = (double)fw / (double)tw;
    const int32_t cw_max = (fw > 1) ? ((fw - 1) >> 1) : 0;

    for (int32_t dx = 0; dx < tw; dx++) {
        double src_x = ((double)dx + 0.5) * sx_step - 0.5;
        if (src_x < 0.0) src_x = 0.0;
        if (src_x > (double)(fw - 1)) src_x = (double)(fw - 1);
        int32_t x0 = (int32_t)src_x;
        int32_t x1 = (x0 + 1 < fw) ? (x0 + 1) : x0;
        int32_t fx = (int32_t)((src_x - (double)x0) * 256.0 + 0.5);
        int32_t cx = x0 >> 1;
        if (cx > cw_max) cx = cw_max;
        x0_tbl[dx] = x0;
        x1_tbl[dx] = x1;
        fx_tbl[dx] = fx;
        cx_tbl[dx] = cx;
    }

    XumPvYuvScaleCtx sctx;
    sctx.p0 = p0; sctx.p1 = p1; sctx.p2 = p2;
    sctx.ls0 = ls0; sctx.ls1 = ls1; sctx.ls2 = ls2;
    sctx.is_nv12 = is_nv12;
    sctx.fh = fh;
    sctx.tw = tw;
    sctx.ch_max = (fh > 1) ? ((fh - 1) >> 1) : 0;
    sctx.sy_step = (double)fh / (double)th;
    sctx.y_mul = full_range ? 16384 : 19077;
    sctx.y_sub = full_range ? 0 : 16;
    sctx.k_rv  = full_range ? 22970 : (is_bt709 ? 29372 : 26149);
    sctx.k_gu  = full_range ? -5638 : (is_bt709 ? -3494 : -6419);
    sctx.k_gv  = full_range ? -11700 : (is_bt709 ? -8731 : -13320);
    sctx.k_bu  = full_range ? 29032 : (is_bt709 ? 34610 : 33050);
    sctx.x0_tbl = x0_tbl;
    sctx.x1_tbl = x1_tbl;
    sctx.fx_tbl = fx_tbl;
    sctx.cx_tbl = cx_tbl;
    sctx.dst_rgb = dst_rgb;

    if ((int64_t)tw * (int64_t)th >= 262144) {
        xum_port_parallel_for(th, 32, pvdec_yuv_scale_rows, &sctx);
    } else {
        pvdec_yuv_scale_rows(0, th, &sctx);
    }

    if (heap_tbl) {
        free(x0_tbl); free(x1_tbl); free(fx_tbl); free(cx_tbl);
    }
}

static uint8_t *pvdec_alloc_buf(XumPvDecoder *d, size_t need) {
    if (d->buf_cap != need) {
        for (int i = 0; i < d->free_cnt; i++) free(d->free_bufs[i]);
        d->free_cnt = 0;
        d->buf_cap = need;
    }
    if (d->free_cnt > 0) {
        return d->free_bufs[--d->free_cnt];
    }
    return (uint8_t *)malloc(need);
}

static inline int pv_is_10bit_fmt(int32_t fmt) {
    return (g_av.fmt_yuv420p10le >= 0 && fmt == g_av.fmt_yuv420p10le) ||
           (g_av.fmt_p010le >= 0 && fmt == g_av.fmt_p010le);
}

static int pv_downconvert_10bit_to_yuv420p8(int32_t fmt, int y_only,
                                            const uint8_t *p0, int32_t ls0,
                                            const uint8_t *p1, int32_t ls1,
                                            const uint8_t *p2, int32_t ls2,
                                            int32_t fw, int32_t fh,
                                            uint8_t **buf_slot, size_t *cap_slot,
                                            const uint8_t **out_y, int32_t *out_ls0,
                                            const uint8_t **out_u, int32_t *out_ls1,
                                            const uint8_t **out_v, int32_t *out_ls2) {
    int is_p010 = (g_av.fmt_p010le >= 0 && fmt == g_av.fmt_p010le);
    if (!p0) return 0;
    if (!y_only) {
        if (is_p010 && !p1) return 0;
        if (!is_p010 && (!p1 || !p2)) return 0;
    }
    int32_t cfw = (fw + 1) >> 1;
    int32_t cfh = (fh + 1) >> 1;
    size_t y_bytes = (size_t)fw * (size_t)fh;
    size_t c_bytes = (size_t)cfw * (size_t)cfh;
    size_t need = y_only ? y_bytes : (y_bytes + 2u * c_bytes);
    if (need > *cap_slot) {
        uint8_t *nb = (uint8_t *)realloc(*buf_slot, need);
        if (!nb) return 0;
        *buf_slot = nb;
        *cap_slot = need;
    }
    uint8_t *y8 = *buf_slot;
    if (is_p010) {
        for (int32_t y = 0; y < fh; y++) {
            const uint16_t *sr = (const uint16_t *)(p0 + (ptrdiff_t)y * (ptrdiff_t)ls0);
            uint8_t *dr = y8 + (size_t)y * (size_t)fw;
            for (int32_t x = 0; x < fw; x++) dr[x] = (uint8_t)(sr[x] >> 8);
        }
    } else {
        for (int32_t y = 0; y < fh; y++) {
            const uint16_t *sr = (const uint16_t *)(p0 + (ptrdiff_t)y * (ptrdiff_t)ls0);
            uint8_t *dr = y8 + (size_t)y * (size_t)fw;
            for (int32_t x = 0; x < fw; x++) {
                uint32_t v = ((uint32_t)sr[x] + 2u) >> 2;
                dr[x] = (uint8_t)(v > 255u ? 255u : v);
            }
        }
    }
    *out_y = y8;
    *out_ls0 = fw;
    if (!y_only) {
        uint8_t *u8 = y8 + y_bytes;
        uint8_t *v8 = u8 + c_bytes;
        if (is_p010) {
            for (int32_t y = 0; y < cfh; y++) {
                const uint16_t *sr = (const uint16_t *)(p1 + (ptrdiff_t)y * (ptrdiff_t)ls1);
                uint8_t *du = u8 + (size_t)y * (size_t)cfw;
                uint8_t *dv = v8 + (size_t)y * (size_t)cfw;
                for (int32_t x = 0; x < cfw; x++) {
                    du[x] = (uint8_t)(sr[(size_t)x * 2u] >> 8);
                    dv[x] = (uint8_t)(sr[(size_t)x * 2u + 1u] >> 8);
                }
            }
        } else {
            for (int32_t y = 0; y < cfh; y++) {
                const uint16_t *su = (const uint16_t *)(p1 + (ptrdiff_t)y * (ptrdiff_t)ls1);
                const uint16_t *sv = (const uint16_t *)(p2 + (ptrdiff_t)y * (ptrdiff_t)ls2);
                uint8_t *du = u8 + (size_t)y * (size_t)cfw;
                uint8_t *dv = v8 + (size_t)y * (size_t)cfw;
                for (int32_t x = 0; x < cfw; x++) {
                    uint32_t vu = ((uint32_t)su[x] + 2u) >> 2;
                    uint32_t vv = ((uint32_t)sv[x] + 2u) >> 2;
                    du[x] = (uint8_t)(vu > 255u ? 255u : vu);
                    dv[x] = (uint8_t)(vv > 255u ? 255u : vv);
                }
            }
        }
        *out_u = u8; *out_ls1 = cfw;
        *out_v = v8; *out_ls2 = cfw;
    }
    return 1;
}

static void pvdec_push_frame(XumPvDecoder *d, void *frame) {
    int32_t fw = rd_i32(frame, OFF_FRAME_WIDTH);
    int32_t fh = rd_i32(frame, OFF_FRAME_HEIGHT);
    int32_t fmt = rd_i32(frame, OFF_FRAME_FORMAT);
    int64_t fpts = rd_i64(frame, OFF_FRAME_PTS);
    if (fw <= 0 || fh <= 0) return;
    if (d->has_min_pts && fpts != INT64_MIN && fpts < d->min_pts) return;
    if (d->fps_filter) {
        int64_t idx = d->dec_idx++;
        if (idx < d->skip_lead) return;
        double t_rel = (double)(idx - d->skip_lead) * d->inv_src_fps;
        if (t_rel + 0.0005 < d->next_keep_t) return;
        d->next_keep_t += d->dt_target;
    }

    int32_t tw = (d->out_w > 0) ? d->out_w : fw;
    int32_t th = (d->out_h > 0) ? d->out_h : fh;

    const uint8_t *p0 = (const uint8_t *)rd_ptr(frame, OFF_FRAME_DATA + 0);
    const uint8_t *p1 = (const uint8_t *)rd_ptr(frame, OFF_FRAME_DATA + 8);
    const uint8_t *p2 = (const uint8_t *)rd_ptr(frame, OFF_FRAME_DATA + 16);
    int32_t ls0 = rd_i32(frame, OFF_FRAME_LINESIZE + 0);
    int32_t ls1 = rd_i32(frame, OFF_FRAME_LINESIZE + 4);
    int32_t ls2 = rd_i32(frame, OFF_FRAME_LINESIZE + 8);

    if (pv_is_10bit_fmt(fmt)) {
        if (!pv_downconvert_10bit_to_yuv420p8(fmt, d->y_only, p0, ls0, p1, ls1, p2, ls2, fw, fh,
                                              &d->scratch_rgb, &d->scratch_cap,
                                              &p0, &ls0, &p1, &ls1, &p2, &ls2)) {
            return;
        }
        fmt = XUM_AV_PIX_FMT_YUV420P;
    }

    uint8_t *dst_rgb = NULL;
    size_t alloc_bytes = 0;
    if (d->y_only) {
        if (!p0 || (fmt != XUM_AV_PIX_FMT_NV12 && fmt != XUM_AV_PIX_FMT_YUV420P && fmt != XUM_AV_PIX_FMT_YUVJ420P)) {
            return;
        }
        size_t dst_bytes = (size_t)tw * (size_t)th;
        dst_rgb = pvdec_alloc_buf(d, dst_bytes);
        if (!dst_rgb) return;
        alloc_bytes = dst_bytes;
        if (fw == tw && fh == th) {
            if (ls0 == fw) {
                memcpy(dst_rgb, p0, dst_bytes);
            } else {
                for (int32_t ry = 0; ry < fh; ry++) {
                    memcpy(dst_rgb + (size_t)ry * (size_t)tw, p0 + (ptrdiff_t)ry * (ptrdiff_t)ls0, (size_t)tw);
                }
            }
        } else if (tw <= 256 && th <= 256 && tw < fw && th < fh) {
            uint32_t sx_tbl[256];
            for (int32_t dx = 0; dx < tw; dx++) {
                sx_tbl[dx] = (uint32_t)(((size_t)dx * (size_t)fw) / (size_t)tw);
            }
            for (int32_t dy = 0; dy < th; dy++) {
                size_t sy = ((size_t)dy * (size_t)fh) / (size_t)th;
                const uint8_t *yrow = p0 + (ptrdiff_t)sy * (ptrdiff_t)ls0;
                uint8_t *out = dst_rgb + (size_t)dy * (size_t)tw;
                for (int32_t dx = 0; dx < tw; dx++) {
                    out[dx] = yrow[sx_tbl[dx]];
                }
            }
        } else {
            xum_port_plane_crop_scale_u8_mt(p0, fw, fh, ls0, 0, 0, fw, fh, dst_rgb, tw, th, tw);
        }
    } else {
        size_t dst_bytes = (size_t)tw * (size_t)th * 3u;

        dst_rgb = pvdec_alloc_buf(d, dst_bytes);
        if (!dst_rgb) return;
        alloc_bytes = dst_bytes;

        int need_resize = (fw != tw || fh != th);
        int ok = 0;
        int is_bt709 = (d->color_matrix == 1);
        int force_bt601 = (d->color_matrix == 5 || d->color_matrix == 6);
        if (need_resize || (force_bt601 && fmt != XUM_AV_PIX_FMT_YUVJ420P)) {
            if (fmt == XUM_AV_PIX_FMT_NV12) {
                if (p0 && p1) {
                    pvdec_yuv_scale_to_rgb24(p0, ls0, p1, ls1, NULL, 0, 1, 0, is_bt709, fw, fh, tw, th, dst_rgb);
                    ok = 1;
                }
            } else if (fmt == XUM_AV_PIX_FMT_YUV420P || fmt == XUM_AV_PIX_FMT_YUVJ420P) {
                if (p0 && p1 && p2) {
                    pvdec_yuv_scale_to_rgb24(p0, ls0, p1, ls1, p2, ls2, 0,
                                             (fmt == XUM_AV_PIX_FMT_YUVJ420P), is_bt709, fw, fh, tw, th, dst_rgb);
                    ok = 1;
                }
            }
        } else {
            if (fmt == XUM_AV_PIX_FMT_NV12) {
                if (p0 && p1 && xum_port_nv12_to_rgb24(p0, ls0, p1, ls1, fw, fh, dst_rgb) == 0) {
                    ok = 1;
                }
            } else if (fmt == XUM_AV_PIX_FMT_YUV420P || fmt == XUM_AV_PIX_FMT_YUVJ420P) {
                if (p0 && p1 && p2) {
                    xum_port_yuv420p_to_rgb24_mt(p0, ls0, p1, ls1, p2, ls2, fw, fh,
                                                 (fmt == XUM_AV_PIX_FMT_YUVJ420P), dst_rgb);
                    ok = 1;
                }
            }
        }
        if (!ok && p0 && (fmt == 2 || fmt == 3 || fmt == 25 || fmt == 26 || fmt == 27 || fmt == 28)) {
            int bpp = (fmt == 2 || fmt == 3) ? 3 : 4;
            for (int32_t y = 0; y < th; y++) {
                int32_t sy = need_resize ? (int32_t)(((int64_t)y * (int64_t)fh) / (int64_t)th) : y;
                const uint8_t *sr = p0 + (ptrdiff_t)sy * (ptrdiff_t)ls0;
                uint8_t *dr = dst_rgb + (size_t)y * (size_t)tw * 3u;
                for (int32_t x = 0; x < tw; x++) {
                    int32_t sx = need_resize ? (int32_t)(((int64_t)x * (int64_t)fw) / (int64_t)tw) : x;
                    const uint8_t *px = sr + (size_t)sx * (size_t)bpp;
                    if (fmt == 2) {
                        dr[x * 3 + 0] = px[0]; dr[x * 3 + 1] = px[1]; dr[x * 3 + 2] = px[2];
                    } else if (fmt == 3) {
                        dr[x * 3 + 0] = px[2]; dr[x * 3 + 1] = px[1]; dr[x * 3 + 2] = px[0];
                    } else if (fmt == 25) {
                        dr[x * 3 + 0] = px[1]; dr[x * 3 + 1] = px[2]; dr[x * 3 + 2] = px[3];
                    } else if (fmt == 26) {
                        dr[x * 3 + 0] = px[0]; dr[x * 3 + 1] = px[1]; dr[x * 3 + 2] = px[2];
                    } else if (fmt == 27) {
                        dr[x * 3 + 0] = px[3]; dr[x * 3 + 1] = px[2]; dr[x * 3 + 2] = px[1];
                    } else {
                        dr[x * 3 + 0] = px[2]; dr[x * 3 + 1] = px[1]; dr[x * 3 + 2] = px[0];
                    }
                }
            }
            ok = 1;
        }
        if (!ok && p0 && p1 && p2 && (fmt == 4 || fmt == 13)) {
            int full = (fmt == 13);
            for (int32_t y = 0; y < th; y++) {
                int32_t sy = need_resize ? (int32_t)(((int64_t)y * (int64_t)fh) / (int64_t)th) : y;
                const uint8_t *yr = p0 + (ptrdiff_t)sy * (ptrdiff_t)ls0;
                const uint8_t *ur = p1 + (ptrdiff_t)sy * (ptrdiff_t)ls1;
                const uint8_t *vr = p2 + (ptrdiff_t)sy * (ptrdiff_t)ls2;
                uint8_t *dr = dst_rgb + (size_t)y * (size_t)tw * 3u;
                for (int32_t x = 0; x < tw; x++) {
                    int32_t sx = need_resize ? (int32_t)(((int64_t)x * (int64_t)fw) / (int64_t)tw) : x;
                    int c_val_y = (int)yr[sx] - (full ? 0 : 16);
                    int c_val_u = (int)ur[sx >> 1] - 128;
                    int c_val_v = (int)vr[sx >> 1] - 128;
                    int y_s = full ? (c_val_y * 256) : (c_val_y * 298);
                    int r = (y_s + (full ? 359 : 409) * c_val_v + 128) >> 8;
                    int g = (y_s - (full ? 88 : 100) * c_val_u - (full ? 183 : 208) * c_val_v + 128) >> 8;
                    int b = (y_s + (full ? 454 : 516) * c_val_u + 128) >> 8;
                    dr[x * 3 + 0] = (uint8_t)(r < 0 ? 0 : (r > 255 ? 255 : r));
                    dr[x * 3 + 1] = (uint8_t)(g < 0 ? 0 : (g > 255 ? 255 : g));
                    dr[x * 3 + 2] = (uint8_t)(b < 0 ? 0 : (b > 255 ? 255 : b));
                }
            }
            ok = 1;
        }

        if (!ok) {
            free(dst_rgb);
            return;
        }
    }

    if (d->q_tail >= d->q_cap) {
        int q_len = d->q_tail - d->q_head;
        if (d->q_head > 0) {
            if (q_len > 0) {
                memmove(d->queue, d->queue + d->q_head, (size_t)q_len * sizeof(XumPvDecFrame));
            }
            d->q_head = 0;
            d->q_tail = q_len;
        }
        if (d->q_tail >= d->q_cap) {
            int ncap = (d->q_cap == 0) ? 16 : (d->q_cap * 2);
            XumPvDecFrame *nq = (XumPvDecFrame *)realloc(d->queue, (size_t)ncap * sizeof(XumPvDecFrame));
            if (!nq) {
                free(dst_rgb);
                return;
            }
            d->queue = nq;
            d->q_cap = ncap;
        }
    }
    d->queue[d->q_tail].rgb = dst_rgb;
    d->queue[d->q_tail].w = tw;
    d->queue[d->q_tail].h = th;
    d->queue[d->q_tail].alloc_size = alloc_bytes;
    d->queue[d->q_tail].pts = fpts;
    d->q_tail++;
}

static void pvdec_drain(XumPvDecoder *d) {
    while (1) {
        int r = g_av.receive_frame(d->ctx, d->frame);
        if (r == 0) {
            pvdec_push_frame(d, d->frame);
            g_av.av_frame_unref(d->frame);
        } else {
            break;
        }
    }
}

static const void *pv_find_decoder(int64_t codec_id) {
    if (codec_id == XUM_VCODEC_H264) {
        return g_av.find_decoder_by_name("h264");
    } else if (codec_id == XUM_VCODEC_HEVC) {
        return g_av.find_decoder_by_name("hevc");
    } else if (codec_id == XUM_VCODEC_AV1) {
        const void *c = g_av.find_decoder_by_name("libdav1d");
        return c ? c : g_av.find_decoder_by_name("av1");
    } else if (codec_id == XUM_VCODEC_VP9) {
        return g_av.find_decoder_by_name("vp9");
    } else if (codec_id == XUM_VCODEC_VP8) {
        return g_av.find_decoder_by_name("vp8");
    } else if (codec_id == XUM_VCODEC_MPEG2) {
        return g_av.find_decoder_by_name("mpeg2video");
    } else if (codec_id == XUM_VCODEC_MPEG4) {
        return g_av.find_decoder_by_name("mpeg4");
    } else if (codec_id == XUM_VCODEC_PRORES) {
        return g_av.find_decoder_by_name("prores");
    } else if (codec_id == XUM_VCODEC_PNG) {
        return g_av.find_decoder_by_name("png");
    } else if (codec_id == XUM_VCODEC_DNXHD) {
        return g_av.find_decoder_by_name("dnxhd");
    } else if (codec_id == XUM_VCODEC_QTRLE) {
        return g_av.find_decoder_by_name("qtrle");
    }
    return NULL;
}

static int pv_apply_dec_extradata(void *ctx, const void *codec, const uint8_t *extradata, int64_t extra_len) {
    if (!extradata || extra_len <= 0) return 0;
    void *par = g_av.parameters_alloc();
    if (!par) return -1;

    int32_t av_ctype = rd_i32(codec, OFF_AVCODEC_TYPE);
    int32_t av_cid = rd_i32(codec, OFF_AVCODEC_ID);
    wr_i32(par, OFF_PAR_CODEC_TYPE, av_ctype);
    wr_i32(par, OFF_PAR_CODEC_ID, av_cid);

    uint8_t *ed = (uint8_t *)g_av.av_malloc((size_t)extra_len + 64u);
    if (!ed) {
        g_av.parameters_free(&par);
        return -1;
    }
    memcpy(ed, extradata, (size_t)extra_len);
    memset(ed + extra_len, 0, 64);
    wr_ptr(par, OFF_PAR_EXTRADATA, ed);
    wr_i32(par, OFF_PAR_EXTRADATA_SZ, (int32_t)extra_len);

    int pr = g_av.parameters_to_context(ctx, par);
    g_av.parameters_free(&par);
    return (pr < 0) ? -1 : 0;
}

static void *pvdec_create_internal(int64_t codec_id, int64_t src_w, int64_t src_h,
                                   const uint8_t *extradata, int64_t extra_len,
                                   int64_t out_w, int64_t out_h, int y_only) {
    xum_call_once(&g_av_once, load_av_video_once);
    if (!g_av.loaded) return NULL;

    const void *codec = pv_find_decoder(codec_id);
    if (!codec) return NULL;

    void *ctx = g_av.alloc_context3(codec);
    if (!ctx) return NULL;

    if (pv_apply_dec_extradata(ctx, codec, extradata, extra_len) < 0) {
        av_free_context_locked(&ctx);
        return NULL;
    }

    int is_tiny_y = (y_only && out_w > 0 && out_h > 0 && out_w <= 128 && out_h <= 128);
    int dec_threads = 2;
    if (!is_tiny_y) {
        int cpus = xum_cpu_count();
        if (cpus >= 8) dec_threads = 6;
        else if (cpus >= 4) dec_threads = 4;
        else dec_threads = (cpus > 0) ? cpus : 2;
    }
    (void)g_av.av_opt_set_int(ctx, "threads", dec_threads, 0);

    if (av_open2_locked(ctx, codec, NULL) < 0) {
        av_free_context_locked(&ctx);
        return NULL;
    }

    void *pkt = g_av.packet_alloc();
    void *frame = g_av.av_frame_alloc();
    XumPvDecoder *d = (XumPvDecoder *)calloc(1, sizeof(XumPvDecoder));
    if (!pkt || !frame || !d) {
        if (pkt) g_av.packet_free(&pkt);
        if (frame) g_av.av_frame_free(&frame);
        free(d);
        av_free_context_locked(&ctx);
        return NULL;
    }

    d->ctx = ctx;
    d->pkt = pkt;
    d->frame = frame;
    d->out_w = (out_w > 0) ? (int32_t)out_w : (int32_t)src_w;
    d->out_h = (out_h > 0) ? (int32_t)out_h : (int32_t)src_h;
    d->y_only = y_only;
    return (void *)d;
}

XUM_EXPORT void *xum_pvdec_create(int64_t codec_id, int64_t src_w, int64_t src_h,
                                  const uint8_t *extradata, int64_t extra_len,
                                  int64_t out_w, int64_t out_h) {
    return pvdec_create_internal(codec_id, src_w, src_h, extradata, extra_len, out_w, out_h, 0);
}

XUM_EXPORT void *xum_pvdec_create_y(int64_t codec_id, int64_t src_w, int64_t src_h,
                                    const uint8_t *extradata, int64_t extra_len,
                                    int64_t out_w, int64_t out_h) {
    return pvdec_create_internal(codec_id, src_w, src_h, extradata, extra_len, out_w, out_h, 1);
}

XUM_EXPORT int64_t xum_pvdec_feed(void *handle, const uint8_t *data, int64_t size,
                                  int64_t pts, int64_t dts) {
    XumPvDecoder *d = (XumPvDecoder *)handle;
    if (!d || !data || size <= 0 || size > (int64_t)INT32_MAX) return -1;

    if (g_av.new_packet(d->pkt, (int)size) < 0) return -2;
    uint8_t *pdata = (uint8_t *)rd_ptr(d->pkt, OFF_PKT_DATA);
    if (!pdata) {
        g_av.packet_unref(d->pkt);
        return -2;
    }
    memcpy(pdata, data, (size_t)size);
    wr_i64(d->pkt, OFF_PKT_PTS, pts);
    wr_i64(d->pkt, OFF_PKT_DTS, dts);

    int r = g_av.send_packet(d->ctx, d->pkt);
    if (r == XUM_AVERROR_EAGAIN) {
        pvdec_drain(d);
        r = g_av.send_packet(d->ctx, d->pkt);
    }
    g_av.packet_unref(d->pkt);
    if (r < 0 && r != XUM_AVERROR_EAGAIN && r != XUM_AVERROR_EOF) {
        return (int64_t)r;
    }
    pvdec_drain(d);
    return 0;
}

XUM_EXPORT int64_t xum_pvdec_flush(void *handle) {
    XumPvDecoder *d = (XumPvDecoder *)handle;
    if (!d) return -1;
    if (!d->flushed) {
        (void)g_av.send_packet(d->ctx, NULL);
        d->flushed = 1;
    }
    pvdec_drain(d);
    return 0;
}

XUM_EXPORT int64_t xum_pvdec_ready(void *handle) {
    XumPvDecoder *d = (XumPvDecoder *)handle;
    if (!d) return 0;
    return (d->q_tail > d->q_head) ? 1 : 0;
}

XUM_EXPORT int64_t xum_pvdec_pop_rgb24(void *handle, uint8_t *dst_rgb, int64_t cap, int64_t *out_pts) {
    XumPvDecoder *d = (XumPvDecoder *)handle;
    if (!d || !dst_rgb || cap <= 0) return 0;
    if (d->q_tail <= d->q_head) return 0;

    XumPvDecFrame f = d->queue[d->q_head++];
    int64_t n = (int64_t)f.w * (int64_t)f.h * (d->y_only ? 1LL : 3LL);
    if (n > cap) n = cap;
    memcpy(dst_rgb, f.rgb, (size_t)n);
    if (out_pts) *out_pts = f.pts;

    if (d->free_cnt < 16 && f.alloc_size == d->buf_cap) {
        d->free_bufs[d->free_cnt++] = f.rgb;
    } else {
        free(f.rgb);
    }
    return n;
}

XUM_EXPORT int64_t xum_pvdec_pop_y(void *handle, uint8_t *dst_y, int64_t cap, int64_t *out_pts) {
    return xum_pvdec_pop_rgb24(handle, dst_y, cap, out_pts);
}

XUM_EXPORT int64_t xum_pvdec_keyframe_rgb24(int64_t codec_id, int64_t src_w, int64_t src_h,
                                            const uint8_t *extradata, int64_t extra_len,
                                            const uint8_t *pkt_data, int64_t pkt_len,
                                            int64_t dst_w, int64_t dst_h, uint8_t *out_rgb) {
    if (!pkt_data || pkt_len <= 0 || !out_rgb) return -1;
    int64_t tw = (dst_w > 0) ? dst_w : src_w;
    int64_t th = (dst_h > 0) ? dst_h : src_h;
    if (tw <= 0 || th <= 0) return -2;
    int64_t dst_cap = tw * th * 3LL;

    void *dec = xum_pvdec_create(codec_id, src_w, src_h, extradata, extra_len, tw, th);
    if (!dec) return -3;
    int64_t frc = xum_pvdec_feed(dec, pkt_data, pkt_len, 0, 0);
    if (frc < 0) {
        xum_pvdec_destroy(dec);
        return -4;
    }
    if (!xum_pvdec_ready(dec)) {
        (void)xum_pvdec_flush(dec);
    }
    int64_t pts = 0;
    int64_t n = xum_pvdec_pop_rgb24(dec, out_rgb, dst_cap, &pts);
    xum_pvdec_destroy(dec);
    return (n == dst_cap) ? 0 : -5;
}

XUM_EXPORT int64_t xum_pvdec_set_min_pts(void *handle, int64_t min_pts) {
    XumPvDecoder *d = (XumPvDecoder *)handle;
    if (!d) return 0;
    d->has_min_pts = 1;
    d->min_pts = min_pts;
    return 1;
}

XUM_EXPORT int64_t xum_pvdec_set_fps_filter(void *handle, int64_t skip_lead, double src_fps, double dst_fps) {
    XumPvDecoder *d = (XumPvDecoder *)handle;
    if (!d || src_fps <= 0.05 || dst_fps <= 0.05) return 0;
    d->fps_filter = 1;
    d->skip_lead = (skip_lead > 0) ? skip_lead : 0;
    d->dec_idx = 0;
    d->inv_src_fps = 1.0 / src_fps;
    d->dt_target = 1.0 / dst_fps;
    d->next_keep_t = 0.0;
    return 1;
}

XUM_EXPORT int64_t xum_pvdec_set_color_matrix(void *handle, int64_t matrix) {
    XumPvDecoder *d = (XumPvDecoder *)handle;
    if (!d) return 0;
    d->color_matrix = (int)matrix;
    return 1;
}

XUM_EXPORT void xum_pvdec_destroy(void *handle) {
    XumPvDecoder *d = (XumPvDecoder *)handle;
    if (!d) return;
    if (d->pkt) g_av.packet_free(&d->pkt);
    if (d->frame) g_av.av_frame_free(&d->frame);
    if (d->ctx) av_free_context_locked(&d->ctx);
    for (int i = d->q_head; i < d->q_tail; i++) free(d->queue[i].rgb);
    for (int i = 0; i < d->free_cnt; i++) free(d->free_bufs[i]);
    free(d->queue);
    free(d->scratch_rgb);
    free(d);
}

// ===================== Annex-B & Extradata Builders (avcC / hvcC / av1C) =====================

static int has_annexb_prefix(const uint8_t *buf, size_t len) {
    if (!buf || len < 3) return 0;
    if (buf[0] == 0 && buf[1] == 0 && buf[2] == 1) return 1;
    if (len >= 4 && buf[0] == 0 && buf[1] == 0 && buf[2] == 0 && buf[3] == 1) return 1;
    return 0;
}

static size_t find_annexb_start(const uint8_t *buf, size_t len, size_t from, size_t *sc_len) {
    for (size_t i = from; i + 2 < len; i++) {
        if (buf[i] == 0 && buf[i + 1] == 0) {
            if (buf[i + 2] == 1) {
                *sc_len = 3;
                return i;
            }
            if (i + 3 < len && buf[i + 2] == 0 && buf[i + 3] == 1) {
                *sc_len = 4;
                return i;
            }
        }
    }
    *sc_len = 0;
    return len;
}

typedef struct {
    const uint8_t *ptr;
    size_t len;
} NaluSpan;

static int collect_annexb_nalus(const uint8_t *buf, size_t len, NaluSpan *out, int max_out) {
    int count = 0;
    size_t sc_len = 0;
    size_t pos = find_annexb_start(buf, len, 0, &sc_len);
    while (pos < len && count < max_out) {
        size_t nalu_start = pos + sc_len;
        size_t next_sc_len = 0;
        size_t next_pos = find_annexb_start(buf, len, nalu_start, &next_sc_len);
        size_t nalu_len = next_pos - nalu_start;
        if (nalu_len > 0) {
            out[count].ptr = buf + nalu_start;
            out[count].len = nalu_len;
            count++;
        }
        pos = next_pos;
        sc_len = next_sc_len;
    }
    return count;
}

static uint8_t *build_avcc_from_annexb(const uint8_t *ed, size_t ed_len, int32_t *out_len) {
    NaluSpan nalus[64];
    int n_nalus = collect_annexb_nalus(ed, ed_len, nalus, 64);

    NaluSpan sps[16], pps[16];
    int n_sps = 0, n_pps = 0;
    for (int i = 0; i < n_nalus; i++) {
        uint8_t ntype = nalus[i].ptr[0] & 0x1F;
        if (ntype == 7 && nalus[i].len >= 4 && n_sps < 16) {
            sps[n_sps++] = nalus[i];
        } else if (ntype == 8 && nalus[i].len >= 1 && n_pps < 16) {
            pps[n_pps++] = nalus[i];
        }
    }
    if (n_sps == 0 || n_pps == 0) return NULL;

    size_t total = 7;
    for (int i = 0; i < n_sps; i++) total += 2 + sps[i].len;
    for (int i = 0; i < n_pps; i++) total += 2 + pps[i].len;

    uint8_t *avcc = (uint8_t *)malloc(total);
    if (!avcc) return NULL;

    size_t p = 0;
    avcc[p++] = 0x01;
    avcc[p++] = sps[0].ptr[1];
    avcc[p++] = sps[0].ptr[2];
    avcc[p++] = sps[0].ptr[3];
    avcc[p++] = 0xFF;
    avcc[p++] = (uint8_t)(0xE0u | (uint8_t)(n_sps & 0x1F));
    for (int i = 0; i < n_sps; i++) {
        uint16_t l = (uint16_t)sps[i].len;
        avcc[p++] = (uint8_t)((l >> 8) & 0xFF);
        avcc[p++] = (uint8_t)(l & 0xFF);
        memcpy(avcc + p, sps[i].ptr, l);
        p += l;
    }
    avcc[p++] = (uint8_t)n_pps;
    for (int i = 0; i < n_pps; i++) {
        uint16_t l = (uint16_t)pps[i].len;
        avcc[p++] = (uint8_t)((l >> 8) & 0xFF);
        avcc[p++] = (uint8_t)(l & 0xFF);
        memcpy(avcc + p, pps[i].ptr, l);
        p += l;
    }

    *out_len = (int32_t)p;
    return avcc;
}

static size_t rbsp_unescape_prefix(const uint8_t *src, size_t src_len, uint8_t *dst, size_t max_dst) {
    size_t di = 0;
    int zeros = 0;
    for (size_t si = 0; si < src_len && di < max_dst; si++) {
        uint8_t b = src[si];
        if (zeros >= 2 && b == 0x03 && si + 1 < src_len && src[si + 1] <= 0x03) {
            zeros = 0;
            continue;
        }
        dst[di++] = b;
        zeros = (b == 0) ? (zeros + 1) : 0;
    }
    return di;
}

static uint8_t *build_hvcc_from_annexb(const uint8_t *ed, size_t ed_len, int32_t *out_len) {
    NaluSpan nalus[64];
    int n_nalus = collect_annexb_nalus(ed, ed_len, nalus, 64);

    NaluSpan vps[8], sps[8], pps[16];
    int n_vps = 0, n_sps = 0, n_pps = 0;
    for (int i = 0; i < n_nalus; i++) {
        if (nalus[i].len < 2) continue;
        uint8_t ntype = (nalus[i].ptr[0] >> 1) & 0x3F;
        if (ntype == 32 && n_vps < 8) vps[n_vps++] = nalus[i];
        else if (ntype == 33 && n_sps < 8) sps[n_sps++] = nalus[i];
        else if (ntype == 34 && n_pps < 16) pps[n_pps++] = nalus[i];
    }
    if (n_sps == 0 || n_pps == 0) return NULL;

    uint8_t ptl[12];
    memset(ptl, 0, sizeof(ptl));
    ptl[0] = 0x01; // Main profile fallback
    ptl[11] = 93;  // Level 3.1 fallback
    uint8_t rbsp[32];
    size_t rlen = rbsp_unescape_prefix(sps[0].ptr, sps[0].len, rbsp, sizeof(rbsp));
    if (rlen >= 15) {
        memcpy(ptl, rbsp + 3, 12);
    }

    int num_arrays = (n_vps > 0 ? 1 : 0) + (n_sps > 0 ? 1 : 0) + (n_pps > 0 ? 1 : 0);
    size_t total = 23;
    if (n_vps > 0) {
        total += 3;
        for (int i = 0; i < n_vps; i++) total += 2 + vps[i].len;
    }
    if (n_sps > 0) {
        total += 3;
        for (int i = 0; i < n_sps; i++) total += 2 + sps[i].len;
    }
    if (n_pps > 0) {
        total += 3;
        for (int i = 0; i < n_pps; i++) total += 2 + pps[i].len;
    }

    uint8_t *hvcc = (uint8_t *)malloc(total);
    if (!hvcc) return NULL;

    size_t p = 0;
    hvcc[p++] = 0x01;
    memcpy(hvcc + p, ptl, 12);
    p += 12;
    hvcc[p++] = 0xF0;
    hvcc[p++] = 0x00;
    hvcc[p++] = 0xFC;
    hvcc[p++] = 0xFD; // chromaFormat = 1 (4:2:0)
    hvcc[p++] = 0xF8; // bitDepthLumaMinus8 = 0
    hvcc[p++] = 0xF8; // bitDepthChromaMinus8 = 0
    hvcc[p++] = 0x00;
    hvcc[p++] = 0x00;
    hvcc[p++] = 0x0F; // lengthSizeMinusOne = 3 (4 bytes)
    hvcc[p++] = (uint8_t)num_arrays;

    struct { uint8_t ntype; int count; NaluSpan *arr; } groups[3];
    groups[0].ntype = 32; groups[0].count = n_vps; groups[0].arr = vps;
    groups[1].ntype = 33; groups[1].count = n_sps; groups[1].arr = sps;
    groups[2].ntype = 34; groups[2].count = n_pps; groups[2].arr = pps;

    for (int g = 0; g < 3; g++) {
        if (groups[g].count == 0) continue;
        hvcc[p++] = (uint8_t)(0x80u | (groups[g].ntype & 0x3F));
        hvcc[p++] = (uint8_t)((groups[g].count >> 8) & 0xFF);
        hvcc[p++] = (uint8_t)(groups[g].count & 0xFF);
        for (int i = 0; i < groups[g].count; i++) {
            uint16_t l = (uint16_t)groups[g].arr[i].len;
            hvcc[p++] = (uint8_t)((l >> 8) & 0xFF);
            hvcc[p++] = (uint8_t)(l & 0xFF);
            memcpy(hvcc + p, groups[g].arr[i].ptr, l);
            p += l;
        }
    }

    *out_len = (int32_t)p;
    return hvcc;
}

static uint8_t *build_av1c_from_obus(const uint8_t *hdr, size_t hdr_len, int32_t *out_len) {
    const uint8_t *seq_obu = hdr;
    size_t seq_obu_len = hdr_len;
    size_t pos = 0;
    while (pos < hdr_len) {
        uint8_t h0 = hdr[pos];
        uint8_t obu_type = (h0 >> 3) & 0x0F;
        int has_ext = (h0 >> 2) & 1;
        int has_sz = (h0 >> 1) & 1;
        size_t off = pos + 1 + (size_t)has_ext;
        if (off > hdr_len) break;
        size_t obu_sz = hdr_len - off;
        if (has_sz) {
            uint64_t v = 0;
            int shift = 0;
            while (off < hdr_len) {
                uint8_t b = hdr[off++];
                v |= ((uint64_t)(b & 0x7F)) << shift;
                if ((b & 0x80) == 0) break;
                shift += 7;
                if (shift > 56) break;
            }
            obu_sz = (size_t)v;
        }
        size_t total = (off - pos) + obu_sz;
        if (pos + total > hdr_len) total = hdr_len - pos;
        if (obu_type == 1) {
            seq_obu = hdr + pos;
            seq_obu_len = total;
            break;
        }
        if (total == 0) break;
        pos += total;
    }

    uint8_t seq_profile = 0;
    uint8_t seq_level = 8;
    uint8_t seq_tier = 0;
    if (seq_obu_len >= 6) {
        uint8_t h0 = seq_obu[0];
        int has_ext = (h0 >> 2) & 1;
        int has_sz = (h0 >> 1) & 1;
        size_t off = 1 + (size_t)has_ext;
        if (has_sz) {
            while (off < seq_obu_len && (seq_obu[off] & 0x80)) off++;
            if (off < seq_obu_len) off++;
        }
        if (off + 4 <= seq_obu_len) {
            const uint8_t *p = seq_obu + off;
            size_t avail_bits = (seq_obu_len - off) * 8;
            size_t bp = 0;
            #define PV_READ_BITS(N, OUT) do { \
                uint32_t r_ = 0; \
                for (int k_ = 0; k_ < (N) && bp < avail_bits; k_++, bp++) { \
                    r_ = (r_ << 1) | ((p[bp >> 3] >> (7 - (bp & 7))) & 1u); \
                } \
                (OUT) = r_; \
            } while (0)
            uint32_t prof = 0, still = 0, reduced = 0;
            PV_READ_BITS(3, prof);
            PV_READ_BITS(1, still);
            PV_READ_BITS(1, reduced);
            seq_profile = (uint8_t)prof;
            (void)still;
            if (reduced) {
                uint32_t lvl = 0;
                PV_READ_BITS(5, lvl);
                seq_level = (uint8_t)lvl;
            } else {
                uint32_t timing = 0, init_disp = 0, op_cnt_m1 = 0;
                PV_READ_BITS(1, timing);
                if (!timing) {
                    PV_READ_BITS(1, init_disp);
                    PV_READ_BITS(5, op_cnt_m1);
                    uint32_t idc = 0, lvl = 0, tier = 0;
                    PV_READ_BITS(12, idc);
                    PV_READ_BITS(5, lvl);
                    seq_level = (uint8_t)lvl;
                    if (lvl > 7) {
                        PV_READ_BITS(1, tier);
                        seq_tier = (uint8_t)tier;
                    }
                    (void)init_disp; (void)op_cnt_m1; (void)idc;
                }
            }
            #undef PV_READ_BITS
        }
    }

    int32_t total_sz = 4 + (int32_t)seq_obu_len;
    uint8_t *av1c = (uint8_t *)malloc((size_t)total_sz);
    if (!av1c) return NULL;
    av1c[0] = 0x81;
    av1c[1] = (uint8_t)(((seq_profile & 0x7) << 5) | (seq_level & 0x1F));
    av1c[2] = (uint8_t)(((seq_tier & 1) << 7) | (1 << 3) | (1 << 2));
    av1c[3] = 0x00;
    memcpy(av1c + 4, seq_obu, seq_obu_len);
    *out_len = total_sz;
    return av1c;
}

// ===================== Portable Video Encoder =====================

typedef struct {
    int64_t offset;
    int64_t size;
    int64_t pts;
    int64_t dts;
    int64_t duration;
    int64_t is_key;
    int64_t in_idx;
} XumPvEncSample;

typedef struct {
    int64_t pts;
    int64_t dur;
} XumPvInTiming;

typedef struct {
    uint8_t *data;
    int64_t  size;
    int64_t  pts;
    int64_t  dts;
    int64_t  is_key;
    int64_t  dur;
} XumPvLivePkt;

typedef struct {
    int64_t codec_id;
    int32_t w;
    int32_t h;
    int32_t pix_fmt;
    void *ctx;
    void *frame;
    void *pkt;
    FILE *vdat_fp;

    uint8_t *extradata;
    int32_t extradata_len;

    XumPvEncSample *samples;
    int64_t sample_count;
    int64_t sample_cap;
    int64_t out_offset;

    XumPvInTiming *in_timings;
    int64_t in_count;
    int64_t in_cap;

    int32_t is_live;
    XumPvLivePkt *live_pkts;
    int64_t live_count;
    int64_t live_cap;

    int32_t last_err;
} XumPvEncoder;

static int pv_write_pkt_bytes(int64_t codec_id, FILE *vdat_fp, const uint8_t *data, int32_t size, int64_t *out_written) {
    if (!data || size <= 0) {
        *out_written = 0;
        return 0;
    }

    if ((codec_id == XUM_VCODEC_H264 || codec_id == XUM_VCODEC_HEVC) &&
        has_annexb_prefix(data, (size_t)size)) {
        size_t sc_len = 0;
        size_t pos = find_annexb_start(data, (size_t)size, 0, &sc_len);
        int64_t total_written = 0;
        while (pos < (size_t)size) {
            size_t nalu_start = pos + sc_len;
            size_t next_sc_len = 0;
            size_t next_pos = find_annexb_start(data, (size_t)size, nalu_start, &next_sc_len);
            size_t nalu_len = next_pos - nalu_start;
            if (nalu_len > 0) {
                uint8_t hdr[4];
                hdr[0] = (uint8_t)((nalu_len >> 24) & 0xFF);
                hdr[1] = (uint8_t)((nalu_len >> 16) & 0xFF);
                hdr[2] = (uint8_t)((nalu_len >> 8) & 0xFF);
                hdr[3] = (uint8_t)(nalu_len & 0xFF);
                if (vdat_fp) {
                    if (fwrite(hdr, 1, 4, vdat_fp) != 4 ||
                        fwrite(data + nalu_start, 1, nalu_len, vdat_fp) != nalu_len) {
                        return -1;
                    }
                }
                total_written += 4 + (int64_t)nalu_len;
            }
            pos = next_pos;
            sc_len = next_sc_len;
        }
        *out_written = total_written;
        return 0;
    }

    if (vdat_fp) {
        if (fwrite(data, 1, (size_t)size, vdat_fp) != (size_t)size) {
            return -1;
        }
    }
    *out_written = (int64_t)size;
    return 0;
}

static void pv_populate_extradata(int64_t codec_id, void *ctx, uint8_t **out_ed, int32_t *out_len) {
    *out_ed = NULL;
    *out_len = 0;
    void *par = g_av.parameters_alloc();
    if (!par) return;
    if (g_av.parameters_from_context(par, ctx) >= 0) {
        const uint8_t *ed = (const uint8_t *)rd_ptr(par, OFF_PAR_EXTRADATA);
        int32_t ed_len = rd_i32(par, OFF_PAR_EXTRADATA_SZ);
        if (ed && ed_len > 0) {
            uint8_t *buf = NULL;
            int32_t blen = 0;
            if (codec_id == XUM_VCODEC_H264) {
                if (ed[0] == 1 && ed_len >= 7) {
                    buf = (uint8_t *)malloc((size_t)ed_len);
                    if (buf) { memcpy(buf, ed, (size_t)ed_len); blen = ed_len; }
                } else if (has_annexb_prefix(ed, (size_t)ed_len)) {
                    buf = build_avcc_from_annexb(ed, (size_t)ed_len, &blen);
                }
            } else if (codec_id == XUM_VCODEC_HEVC) {
                if (ed[0] == 1 && ed_len >= 23) {
                    buf = (uint8_t *)malloc((size_t)ed_len);
                    if (buf) { memcpy(buf, ed, (size_t)ed_len); blen = ed_len; }
                } else if (has_annexb_prefix(ed, (size_t)ed_len)) {
                    buf = build_hvcc_from_annexb(ed, (size_t)ed_len, &blen);
                }
            } else if (codec_id == XUM_VCODEC_AV1) {
                if (ed[0] == 0x81 && ed_len >= 4) {
                    buf = (uint8_t *)malloc((size_t)ed_len);
                    if (buf) { memcpy(buf, ed, (size_t)ed_len); blen = ed_len; }
                } else {
                    buf = build_av1c_from_obus(ed, (size_t)ed_len, &blen);
                }
            }
            if (!buf && ed_len > 0) {
                buf = (uint8_t *)malloc((size_t)ed_len);
                if (buf) { memcpy(buf, ed, (size_t)ed_len); blen = ed_len; }
            }
            *out_ed = buf;
            *out_len = blen;
        }
    }
    g_av.parameters_free(&par);
}

static const void *pv_find_encoder(int64_t codec_id, const char **out_preset, const char **out_name) {
    const char *enc_name = NULL;
    const char *preset_val = NULL;
    int64_t base_cid = codec_id & 0xFF;
    if (base_cid == XUM_VCODEC_H264) {
        enc_name = "libx264";
        preset_val = "veryfast";
    } else if (base_cid == XUM_VCODEC_HEVC) {
        enc_name = "libx265";
        preset_val = "ultrafast";
    } else if (base_cid == XUM_VCODEC_AV1) {
        enc_name = "libsvtav1";
        preset_val = "8";
    } else if (base_cid == XUM_VCODEC_VP9) {
        enc_name = "libvpx-vp9";
        preset_val = NULL;
    } else if (base_cid == XUM_VCODEC_VP8) {
        enc_name = "libvpx";
        preset_val = NULL;
    } else if (base_cid == XUM_VCODEC_MPEG2) {
        enc_name = "mpeg2video";
        preset_val = NULL;
    } else if (base_cid == XUM_VCODEC_PRORES) {
        enc_name = "prores_ks";
        preset_val = NULL;
    } else if (base_cid == XUM_VCODEC_DNXHD) {
        enc_name = "dnxhd";
        preset_val = NULL;
    } else if (base_cid == XUM_VCODEC_QTRLE) {
        enc_name = "qtrle";
        preset_val = NULL;
    } else if (base_cid == XUM_VCODEC_PNG) {
        enc_name = "png";
        preset_val = NULL;
    } else {
        return NULL;
    }
    if (out_preset) *out_preset = preset_val;
    if (out_name) *out_name = enc_name;
    return g_av.find_encoder_by_name(enc_name);
}

static void pv_apply_encoder_opts(void *ctx, const char *enc_opts) {
    if (!ctx || !enc_opts || enc_opts[0] == '\0') return;
    const char *p = enc_opts;
    while (*p != '\0') {
        const char *semi = strchr(p, ';');
        size_t len = semi ? (size_t)(semi - p) : strlen(p);
        if (len > 0 && len < 1024) {
            char kv[1024];
            memcpy(kv, p, len);
            kv[len] = '\0';
            char *eq = strchr(kv, '=');
            if (eq && eq != kv) {
                *eq = '\0';
                const char *k = kv;
                const char *v = eq + 1;
                if (strncmp(k, "xum_", 4) != 0) {
                    if (strcmp(k, "refs") == 0 || strcmp(k, "crf") == 0 || strcmp(k, "cpu-used") == 0 ||
                        strcmp(k, "row-mt") == 0 || strcmp(k, "maxrate") == 0 || strcmp(k, "bufsize") == 0 ||
                        strcmp(k, "rc-lookahead") == 0 || strcmp(k, "scenecut") == 0) {
                        (void)g_av.av_opt_set_int(ctx, k, strtoll(v, NULL, 10), XUM_AV_OPT_SEARCH_CHILDREN);
                    } else {
                        (void)g_av.av_opt_set(ctx, k, v, XUM_AV_OPT_SEARCH_CHILDREN);
                    }
                }
            }
        }
        if (!semi) break;
        p = semi + 1;
    }
}

static int pv_auto_sw_threads(void) {
    int auto_t = xum_cpu_count();
    if (auto_t > 8) auto_t = 8;
    if (auto_t < 1) auto_t = 1;
    return auto_t;
}

static void *pv_open_encoder_ctx(int64_t codec_id, int64_t w, int64_t h,
                                 int64_t fps_num, int64_t fps_den, int64_t bitrate_bps,
                                 int64_t gop, int64_t threads, int64_t hw_enc_mode,
                                 const char *enc_opts,
                                 char *out_enc_name, size_t out_enc_cap) {
    if (out_enc_name && out_enc_cap > 0) out_enc_name[0] = '\0';

    int64_t fn = (fps_num > 0) ? fps_num : 30;
    int64_t fd = (fps_den > 0) ? fps_den : 1;
    int64_t sw_br = (bitrate_bps > 0) ? bitrate_bps : 2000000;
    int64_t hw_br = bitrate_bps;
    if (hw_br <= 0) {
        int64_t px = w * h;
        if (px >= 1920 * 1080) hw_br = 6000000;
        else if (px >= 1280 * 720) hw_br = 3000000;
        else hw_br = 2000000;
    }
    int64_t gp = (gop > 0) ? gop : fn;
    int auto_t = pv_auto_sw_threads();

    char sz_str[64];
    char tb_str[64];
    snprintf(sz_str, sizeof(sz_str), "%dx%d", (int)w, (int)h);
    snprintf(tb_str, sizeof(tb_str), "%d/%d", (int)fd, (int)fn);

    if (hw_enc_mode >= 1 && (codec_id == XUM_VCODEC_H264 || codec_id == XUM_VCODEC_HEVC)) {
        static const char *const kH264Hw[] = {
        #if defined(__APPLE__)
            "h264_videotoolbox", NULL
        #elif XUM_OS_WINDOWS
            "h264_nvenc", "h264_amf", "h264_qsv", "h264_mf", NULL
        #else
            "h264_nvenc", "h264_amf", "h264_qsv", "h264_v4l2m2m", NULL
        #endif
        };
        static const char *const kHevcHw[] = {
        #if defined(__APPLE__)
            "hevc_videotoolbox", NULL
        #elif XUM_OS_WINDOWS
            "hevc_nvenc", "hevc_amf", "hevc_qsv", "hevc_mf", NULL
        #else
            "hevc_nvenc", "hevc_amf", "hevc_qsv", "hevc_v4l2m2m", NULL
        #endif
        };
        const char *const *cands = (codec_id == XUM_VCODEC_H264) ? kH264Hw : kHevcHw;
        const uint32_t base_shift = (codec_id == XUM_VCODEC_H264) ? 0u : 8u;
        for (int i = 0; cands[i] != NULL; i++) {
            const uint32_t slot_bit = 1u << (base_shift + (uint32_t)i);
            if (hw_enc_mode == 1 && av_hw_enc_already_failed(slot_bit)) {
                continue;
            }
            const char *cand = cands[i];
            const void *hwc = g_av.find_encoder_by_name(cand);
            if (!hwc) continue;
            void *ctx = g_av.alloc_context3(hwc);
            if (!ctx) continue;

            if (g_av.av_opt_set(ctx, "video_size", sz_str, 0) < 0 ||
                g_av.av_opt_set(ctx, "pixel_format", "yuv420p", 0) < 0 ||
                g_av.av_opt_set(ctx, "time_base", tb_str, 0) < 0 ||
                g_av.av_opt_set_int(ctx, "b", hw_br, 0) < 0 ||
                g_av.av_opt_set_int(ctx, "g", gp, 0) < 0 ||
                g_av.av_opt_set_int(ctx, "bf", 0, 0) < 0 ||
                g_av.av_opt_set_int(ctx, "flags", XUM_AV_CODEC_FLAG_GLOBAL_HEADER, 0) < 0) {
                av_free_context_locked(&ctx);
                continue;
            }
            (void)g_av.av_opt_set(ctx, "color_range", "tv", 0);
            if (strstr(cand, "nvenc")) {
                (void)g_av.av_opt_set(ctx, "preset", "p4", XUM_AV_OPT_SEARCH_CHILDREN);
            }
            pv_apply_encoder_opts(ctx, enc_opts);
            if (av_probe_hw_open2_locked(ctx, hwc, slot_bit, (hw_enc_mode == 1)) == 0) {
                if (out_enc_name && out_enc_cap > 0) {
                    snprintf(out_enc_name, out_enc_cap, "%s", cand);
                }
                return ctx;
            }
            av_free_context_locked(&ctx);
        }
        if (hw_enc_mode == 2) return NULL;
    }

    const char *preset_val = NULL;
    const char *sw_name = NULL;
    const void *codec = pv_find_encoder(codec_id, &preset_val, &sw_name);
    if (!codec) return NULL;

    void *ctx = g_av.alloc_context3(codec);
    if (!ctx) return NULL;

    int64_t base_cid = codec_id & 0xFF;
    int64_t prof_idx = (codec_id >> 8) & 0xFF;
    int64_t want_alpha = (codec_id >> 16) & 1;
    const char *pix_fmt_str = "yuv420p";
    if (base_cid == XUM_VCODEC_PRORES) {
        if (prof_idx == 4 || want_alpha) {
            pix_fmt_str = "yuva444p10le";
        } else {
            pix_fmt_str = "yuv422p10le";
        }
    } else if (base_cid == XUM_VCODEC_DNXHD) {
        pix_fmt_str = "yuv422p";
    } else if (base_cid == XUM_VCODEC_QTRLE) {
        pix_fmt_str = "argb";
    } else if (base_cid == XUM_VCODEC_PNG) {
        pix_fmt_str = "rgba";
    }

    if (g_av.av_opt_set(ctx, "video_size", sz_str, 0) < 0 ||
        g_av.av_opt_set(ctx, "pixel_format", pix_fmt_str, 0) < 0 ||
        g_av.av_opt_set(ctx, "time_base", tb_str, 0) < 0) {
        av_free_context_locked(&ctx);
        return NULL;
    }
    (void)g_av.av_opt_set_int(ctx, "flags", XUM_AV_CODEC_FLAG_GLOBAL_HEADER, 0);
    if (base_cid != XUM_VCODEC_PRORES && base_cid != XUM_VCODEC_PNG && base_cid != XUM_VCODEC_QTRLE) {
        int64_t adj_gp = gp;
        if (base_cid == XUM_VCODEC_AV1 && adj_gp < 2) adj_gp = 30;
        (void)g_av.av_opt_set_int(ctx, "b", sw_br, 0);
        (void)g_av.av_opt_set_int(ctx, "g", adj_gp, 0);
        (void)g_av.av_opt_set_int(ctx, "bf", 0, 0);
    }
    (void)g_av.av_opt_set_int(ctx, "threads", (threads > 0) ? threads : (int64_t)auto_t, 0);
    if (preset_val) {
        (void)g_av.av_opt_set(ctx, "preset", preset_val, XUM_AV_OPT_SEARCH_CHILDREN);
    }
    if (base_cid == XUM_VCODEC_PRORES) {
        int64_t p_val = 2; // standard
        if (prof_idx == 1) p_val = 0; // proxy
        else if (prof_idx == 2) p_val = 1; // lt
        else if (prof_idx == 3) p_val = 3; // hq
        else if (prof_idx == 4 || want_alpha) p_val = 4; // 4444
        (void)g_av.av_opt_set_int(ctx, "profile", p_val, XUM_AV_OPT_SEARCH_CHILDREN);
        if (p_val == 4) {
            (void)g_av.av_opt_set_int(ctx, "alpha_bits", 16, XUM_AV_OPT_SEARCH_CHILDREN);
        }
    } else if (base_cid == XUM_VCODEC_DNXHD) {
        (void)g_av.av_opt_set(ctx, "profile", "dnxhr_hq", XUM_AV_OPT_SEARCH_CHILDREN);
    }
    if (base_cid == XUM_VCODEC_HEVC) {
        (void)g_av.av_opt_set(ctx, "x265-params",
                             "log-level=error:bframes=0:rc-lookahead=0:scenecut=0",
                             XUM_AV_OPT_SEARCH_CHILDREN);
    }
    if (base_cid == XUM_VCODEC_VP9 || base_cid == XUM_VCODEC_VP8) {
        (void)g_av.av_opt_set(ctx, "deadline", "realtime", XUM_AV_OPT_SEARCH_CHILDREN);
        (void)g_av.av_opt_set_int(ctx, "cpu-used", 4, XUM_AV_OPT_SEARCH_CHILDREN);
        if (base_cid == XUM_VCODEC_VP9) {
            (void)g_av.av_opt_set_int(ctx, "row-mt", 1, XUM_AV_OPT_SEARCH_CHILDREN);
            (void)g_av.av_opt_set_int(ctx, "auto-alt-ref", 0, XUM_AV_OPT_SEARCH_CHILDREN);
        }
    }
    pv_apply_encoder_opts(ctx, enc_opts);

    if (av_open2_locked(ctx, codec, NULL) < 0) {
        av_free_context_locked(&ctx);
        return NULL;
    }
    if (out_enc_name && out_enc_cap > 0 && sw_name) {
        snprintf(out_enc_name, out_enc_cap, "%s", sw_name);
    }
    return ctx;
}

static int pv_pack_pkt_bytes(int64_t codec_id, const uint8_t *data, int32_t size,
                             uint8_t **out_buf, int64_t *out_sz) {
    *out_buf = NULL;
    *out_sz = 0;
    if (!data || size <= 0) return 0;
    if ((codec_id == XUM_VCODEC_H264 || codec_id == XUM_VCODEC_HEVC) &&
        has_annexb_prefix(data, (size_t)size)) {
        size_t cap = (size_t)size + 64u;
        uint8_t *buf = (uint8_t *)malloc(cap);
        if (!buf) return -1;
        size_t used = 0;
        size_t sc_len = 0;
        size_t pos = find_annexb_start(data, (size_t)size, 0, &sc_len);
        while (pos < (size_t)size) {
            size_t nalu_start = pos + sc_len;
            size_t next_sc_len = 0;
            size_t next_pos = find_annexb_start(data, (size_t)size, nalu_start, &next_sc_len);
            size_t nalu_len = next_pos - nalu_start;
            if (nalu_len > 0) {
                if (used + 4 + nalu_len > cap) {
                    size_t ncap = (used + 4 + nalu_len) * 2u;
                    uint8_t *nb = (uint8_t *)realloc(buf, ncap);
                    if (!nb) { free(buf); return -1; }
                    buf = nb;
                    cap = ncap;
                }
                buf[used + 0] = (uint8_t)((nalu_len >> 24) & 0xFF);
                buf[used + 1] = (uint8_t)((nalu_len >> 16) & 0xFF);
                buf[used + 2] = (uint8_t)((nalu_len >> 8) & 0xFF);
                buf[used + 3] = (uint8_t)(nalu_len & 0xFF);
                memcpy(buf + used + 4, data + nalu_start, nalu_len);
                used += 4 + nalu_len;
            }
            pos = next_pos;
            sc_len = next_sc_len;
        }
        *out_buf = buf;
        *out_sz = (int64_t)used;
        return 0;
    }
    uint8_t *buf = (uint8_t *)malloc((size_t)size);
    if (!buf) return -1;
    memcpy(buf, data, (size_t)size);
    *out_buf = buf;
    *out_sz = (int64_t)size;
    return 0;
}

static void pv_resolve_sample_timing(int64_t pkt_pts, int64_t pkt_dts, int64_t pkt_dur,
                                     int64_t sample_idx,
                                     const XumPvInTiming *in_timings, int64_t in_count,
                                     int64_t *out_pts, int64_t *out_dts, int64_t *out_dur,
                                     int64_t *out_in_idx) {
    int64_t in_idx = -1;
    if (pkt_pts >= 0 && pkt_pts < in_count) {
        in_idx = pkt_pts;
    } else if (sample_idx >= 0 && sample_idx < in_count) {
        in_idx = sample_idx;
    }
    int64_t s_pts = (in_idx >= 0) ? in_timings[in_idx].pts : pkt_pts;
    int64_t s_dur = (in_idx >= 0) ? in_timings[in_idx].dur : pkt_dur;
    int64_t s_dts = s_pts;
    if (pkt_dts != pkt_pts && pkt_dts != INT64_MIN) {
        if (pkt_dts >= 0 && pkt_dts < in_count) {
            s_dts = in_timings[pkt_dts].pts;
        } else if (pkt_dts < 0 && in_count > 0) {
            int64_t d0 = (in_timings[0].dur > 0) ? in_timings[0].dur : 1;
            s_dts = in_timings[0].pts + pkt_dts * d0;
        }
    }
    *out_pts = s_pts;
    *out_dts = s_dts;
    *out_dur = s_dur;
    if (out_in_idx) *out_in_idx = in_idx;
}

static int32_t pv_encoder_pix_fmt(int64_t codec_id) {
    int64_t base_cid = codec_id & 0xFF;
    int64_t prof_idx = (codec_id >> 8) & 0xFF;
    int64_t want_alpha = (codec_id >> 16) & 1;
    if (base_cid == XUM_VCODEC_PRORES) {
        return (prof_idx == 4 || want_alpha) ? XUM_AV_PIX_FMT_YUVA444P10LE : XUM_AV_PIX_FMT_YUV422P10LE;
    } else if (base_cid == XUM_VCODEC_DNXHD) {
        return XUM_AV_PIX_FMT_YUV422P;
    } else if (base_cid == XUM_VCODEC_QTRLE) {
        return XUM_AV_PIX_FMT_ARGB;
    } else if (base_cid == XUM_VCODEC_PNG) {
        return XUM_AV_PIX_FMT_RGBA;
    }
    return XUM_AV_PIX_FMT_YUV420P;
}

static void pvenc_drain(XumPvEncoder *e) {
    while (1) {
        int r = g_av.receive_packet(e->ctx, e->pkt);
        if (r == XUM_AVERROR_EAGAIN || r == XUM_AVERROR_EOF) {
            break;
        }
        if (r < 0) {
            e->last_err = r;
            break;
        }

        const uint8_t *pdata = (const uint8_t *)rd_ptr(e->pkt, OFF_PKT_DATA);
        int32_t psize = rd_i32(e->pkt, OFF_PKT_SIZE);
        int32_t pflags = rd_i32(e->pkt, OFF_PKT_FLAGS);
        int64_t pkt_pts = rd_i64(e->pkt, OFF_PKT_PTS);
        int64_t pkt_dts = rd_i64(e->pkt, OFF_PKT_DTS);
        int64_t pkt_dur = rd_i64(e->pkt, OFF_PKT_DURATION);

        if (e->is_live) {
            uint8_t *lbuf = NULL;
            int64_t lsz = 0;
            if (pv_pack_pkt_bytes(e->codec_id, pdata, psize, &lbuf, &lsz) != 0) {
                e->last_err = -3;
                g_av.packet_unref(e->pkt);
                break;
            }
            if (lsz > 0 && lbuf) {
                int64_t s_pts = 0, s_dts = 0, s_dur = 0;
                pv_resolve_sample_timing(pkt_pts, pkt_dts, pkt_dur, e->sample_count,
                                         e->in_timings, e->in_count,
                                         &s_pts, &s_dts, &s_dur, NULL);
                if (e->live_count >= e->live_cap) {
                    int64_t ncap = (e->live_cap == 0) ? 32 : (e->live_cap * 2);
                    XumPvLivePkt *nl = (XumPvLivePkt *)realloc(
                        e->live_pkts, (size_t)ncap * sizeof(XumPvLivePkt));
                    if (!nl) {
                        free(lbuf);
                        e->last_err = -4;
                        g_av.packet_unref(e->pkt);
                        break;
                    }
                    e->live_pkts = nl;
                    e->live_cap = ncap;
                }
                e->live_pkts[e->live_count].data = lbuf;
                e->live_pkts[e->live_count].size = lsz;
                e->live_pkts[e->live_count].pts = s_pts;
                e->live_pkts[e->live_count].dts = s_dts;
                e->live_pkts[e->live_count].is_key = (pflags & 1) ? 1 : 0;
                e->live_pkts[e->live_count].dur = s_dur;
                e->live_count++;
                e->sample_count++;
            } else {
                free(lbuf);
            }
            g_av.packet_unref(e->pkt);
            continue;
        }

        int64_t written = 0;
        if (pv_write_pkt_bytes(e->codec_id, e->vdat_fp, pdata, psize, &written) != 0) {
            e->last_err = -3;
            g_av.packet_unref(e->pkt);
            break;
        }

        if (written > 0) {
            int64_t s_pts = 0, s_dts = 0, s_dur = 0, in_idx = -1;
            pv_resolve_sample_timing(pkt_pts, pkt_dts, pkt_dur, e->sample_count,
                                     e->in_timings, e->in_count,
                                     &s_pts, &s_dts, &s_dur, &in_idx);

            if (e->sample_count >= e->sample_cap) {
                int64_t ncap = (e->sample_cap == 0) ? 128 : (e->sample_cap * 2);
                XumPvEncSample *ns = (XumPvEncSample *)realloc(
                    e->samples, (size_t)ncap * sizeof(XumPvEncSample));
                if (!ns) {
                    e->last_err = -4;
                    g_av.packet_unref(e->pkt);
                    break;
                }
                e->samples = ns;
                e->sample_cap = ncap;
            }

            e->samples[e->sample_count].offset = e->out_offset;
            e->samples[e->sample_count].size = written;
            e->samples[e->sample_count].pts = s_pts;
            e->samples[e->sample_count].dts = s_dts;
            e->samples[e->sample_count].duration = s_dur;
            e->samples[e->sample_count].is_key = (pflags & 1) ? 1 : 0;
            e->samples[e->sample_count].in_idx = -1;
            e->sample_count++;
            e->out_offset += written;
        }

        g_av.packet_unref(e->pkt);
    }
}

XUM_EXPORT void *xum_pvenc_create(int64_t codec_id, int64_t w, int64_t h,
                                  int64_t fps_num, int64_t fps_den, int64_t bitrate_bps,
                                  int64_t gop, const char *vdat_path) {
    xum_call_once(&g_av_once, load_av_video_once);
    if (!g_av.loaded) return NULL;
    if (w <= 0 || h <= 0) return NULL;

    FILE *fp = NULL;
    if (vdat_path && vdat_path[0] != '\0') {
        fp = xum_fopen(vdat_path, "wb");
        if (!fp) return NULL;
        (void)setvbuf(fp, NULL, _IOFBF, 1024u * 1024u);
    }

    void *ctx = pv_open_encoder_ctx(codec_id, w, h, fps_num, fps_den, bitrate_bps, gop, 0, 1, NULL, NULL, 0);
    if (!ctx) {
        if (fp) fclose(fp);
        return NULL;
    }

    void *frame = g_av.av_frame_alloc();
    void *pkt = g_av.packet_alloc();
    if (!frame || !pkt) {
        if (frame) g_av.av_frame_free(&frame);
        if (pkt) g_av.packet_free(&pkt);
        av_free_context_locked(&ctx);
        if (fp) fclose(fp);
        return NULL;
    }

    int64_t base_cid = codec_id & 0xFF;
    int32_t frame_pix_fmt = pv_encoder_pix_fmt(codec_id);

    wr_i32(frame, OFF_FRAME_WIDTH, (int32_t)w);
    wr_i32(frame, OFF_FRAME_HEIGHT, (int32_t)h);
    wr_i32(frame, OFF_FRAME_FORMAT, frame_pix_fmt);
    if (g_av.av_frame_get_buffer(frame, 0) < 0) {
        g_av.av_frame_free(&frame);
        g_av.packet_free(&pkt);
        av_free_context_locked(&ctx);
        if (fp) fclose(fp);
        return NULL;
    }

    XumPvEncoder *e = (XumPvEncoder *)calloc(1, sizeof(XumPvEncoder));
    if (!e) {
        g_av.av_frame_free(&frame);
        g_av.packet_free(&pkt);
        av_free_context_locked(&ctx);
        if (fp) fclose(fp);
        return NULL;
    }

    e->codec_id = base_cid;
    e->w = (int32_t)w;
    e->h = (int32_t)h;
    e->pix_fmt = frame_pix_fmt;
    e->ctx = ctx;
    e->frame = frame;
    e->pkt = pkt;
    e->vdat_fp = fp;

    pv_populate_extradata(base_cid, ctx, &e->extradata, &e->extradata_len);
    return (void *)e;
}

static int32_t pv_clamp_i32(int32_t v, int32_t lo, int32_t hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static void pv_rgba_to_frame(const uint8_t *rgba, void *frame, int32_t w, int32_t h, int32_t pix_fmt) {
    if (pix_fmt == XUM_AV_PIX_FMT_RGBA) {
        uint8_t *dst = (uint8_t *)rd_ptr(frame, OFF_FRAME_DATA + 0);
        int32_t ls = rd_i32(frame, OFF_FRAME_LINESIZE + 0);
        for (int32_t y = 0; y < h; y++) {
            memcpy(dst + (size_t)y * (size_t)ls, rgba + (size_t)y * (size_t)w * 4u, (size_t)w * 4u);
        }
        return;
    }
    if (pix_fmt == XUM_AV_PIX_FMT_ARGB) {
        uint8_t *dst = (uint8_t *)rd_ptr(frame, OFF_FRAME_DATA + 0);
        int32_t ls = rd_i32(frame, OFF_FRAME_LINESIZE + 0);
        for (int32_t y = 0; y < h; y++) {
            const uint8_t *srow = rgba + (size_t)y * (size_t)w * 4u;
            uint8_t *drow = dst + (size_t)y * (size_t)ls;
            for (int32_t x = 0; x < w; x++) {
                drow[x * 4 + 0] = srow[x * 4 + 3];
                drow[x * 4 + 1] = srow[x * 4 + 0];
                drow[x * 4 + 2] = srow[x * 4 + 1];
                drow[x * 4 + 3] = srow[x * 4 + 2];
            }
        }
        return;
    }
    uint8_t *p0 = (uint8_t *)rd_ptr(frame, OFF_FRAME_DATA + 0);
    uint8_t *p1 = (uint8_t *)rd_ptr(frame, OFF_FRAME_DATA + 8);
    uint8_t *p2 = (uint8_t *)rd_ptr(frame, OFF_FRAME_DATA + 16);
    int32_t ls0 = rd_i32(frame, OFF_FRAME_LINESIZE + 0);
    int32_t ls1 = rd_i32(frame, OFF_FRAME_LINESIZE + 4);
    int32_t ls2 = rd_i32(frame, OFF_FRAME_LINESIZE + 8);
    if (pix_fmt == XUM_AV_PIX_FMT_YUVA444P10LE || pix_fmt == XUM_AV_PIX_FMT_YUV422P10LE) {
        uint8_t *p3 = (pix_fmt == XUM_AV_PIX_FMT_YUVA444P10LE) ? (uint8_t *)rd_ptr(frame, OFF_FRAME_DATA + 24) : NULL;
        int32_t ls3 = (pix_fmt == XUM_AV_PIX_FMT_YUVA444P10LE) ? rd_i32(frame, OFF_FRAME_LINESIZE + 12) : 0;
        int is_422 = (pix_fmt == XUM_AV_PIX_FMT_YUV422P10LE);
        for (int32_t y = 0; y < h; y++) {
            const uint8_t *srow = rgba + (size_t)y * (size_t)w * 4u;
            uint16_t *dy = (uint16_t *)(p0 + (size_t)y * (size_t)ls0);
            uint16_t *du = (uint16_t *)(p1 + (size_t)y * (size_t)ls1);
            uint16_t *dv = (uint16_t *)(p2 + (size_t)y * (size_t)ls2);
            uint16_t *da = p3 ? (uint16_t *)(p3 + (size_t)y * (size_t)ls3) : NULL;
            for (int32_t x = 0; x < w; x++) {
                int32_t r = srow[x * 4 + 0];
                int32_t g = srow[x * 4 + 1];
                int32_t b = srow[x * 4 + 2];
                int32_t a = srow[x * 4 + 3];
                int32_t yy = 64 + ((183 * r + 614 * g + 62 * b) >> 8);
                dy[x] = (uint16_t)pv_clamp_i32(yy, 64, 940);
                if (da) da[x] = (uint16_t)((a << 2) | (a >> 6));
                if (!is_422 || (x & 1) == 0) {
                    int32_t cx = is_422 ? (x >> 1) : x;
                    int32_t uu = 512 + ((-101 * r - 339 * g + 440 * b) >> 8);
                    int32_t vv = 512 + ((440 * r - 399 * g - 41 * b) >> 8);
                    du[cx] = (uint16_t)pv_clamp_i32(uu, 64, 960);
                    dv[cx] = (uint16_t)pv_clamp_i32(vv, 64, 960);
                }
            }
        }
        return;
    }
    if (pix_fmt == XUM_AV_PIX_FMT_YUV422P) {
        for (int32_t y = 0; y < h; y++) {
            const uint8_t *srow = rgba + (size_t)y * (size_t)w * 4u;
            uint8_t *dy = p0 + (size_t)y * (size_t)ls0;
            uint8_t *du = p1 + (size_t)y * (size_t)ls1;
            uint8_t *dv = p2 + (size_t)y * (size_t)ls2;
            for (int32_t x = 0; x < w; x++) {
                int32_t r = srow[x * 4 + 0];
                int32_t g = srow[x * 4 + 1];
                int32_t b = srow[x * 4 + 2];
                dy[x] = (uint8_t)pv_clamp_i32(16 + ((47 * r + 157 * g + 16 * b) >> 8), 16, 235);
                if ((x & 1) == 0) {
                    du[x >> 1] = (uint8_t)pv_clamp_i32(128 + ((-26 * r - 87 * g + 112 * b) >> 8), 16, 240);
                    dv[x >> 1] = (uint8_t)pv_clamp_i32(128 + ((112 * r - 102 * g - 10 * b) >> 8), 16, 240);
                }
            }
        }
        return;
    }
}

XUM_EXPORT int64_t xum_pvenc_feed_rgba(void *handle, const uint8_t *rgba, int64_t pts, int64_t dur) {
    XumPvEncoder *e = (XumPvEncoder *)handle;
    if (!e || !rgba) return -1;

    if (e->in_count >= e->in_cap) {
        int64_t ncap = (e->in_cap == 0) ? 128 : (e->in_cap * 2);
        XumPvInTiming *nt = (XumPvInTiming *)realloc(
            e->in_timings, (size_t)ncap * sizeof(XumPvInTiming));
        if (!nt) return -2;
        e->in_timings = nt;
        e->in_cap = ncap;
    }
    e->in_timings[e->in_count].pts = pts;
    e->in_timings[e->in_count].dur = dur;
    int64_t frame_idx = e->in_count;
    e->in_count++;

    if (g_av.av_frame_make_writable(e->frame) < 0) return -3;
    if (e->pix_fmt == XUM_AV_PIX_FMT_YUV420P) {
        uint8_t *y_p = (uint8_t *)rd_ptr(e->frame, OFF_FRAME_DATA + 0);
        uint8_t *u_p = (uint8_t *)rd_ptr(e->frame, OFF_FRAME_DATA + 8);
        uint8_t *v_p = (uint8_t *)rd_ptr(e->frame, OFF_FRAME_DATA + 16);
        int32_t y_ls = rd_i32(e->frame, OFF_FRAME_LINESIZE + 0);
        int32_t u_ls = rd_i32(e->frame, OFF_FRAME_LINESIZE + 4);
        int32_t v_ls = rd_i32(e->frame, OFF_FRAME_LINESIZE + 8);
        if (!y_p || !u_p || !v_p) return -3;
        xum_port_rgba32_to_yuv420p_mt(rgba, e->w, e->h, y_p, y_ls, u_p, u_ls, v_p, v_ls);
    } else {
        pv_rgba_to_frame(rgba, e->frame, e->w, e->h, e->pix_fmt);
    }
    wr_i64(e->frame, OFF_FRAME_PTS, frame_idx);

    int r = g_av.send_frame(e->ctx, e->frame);
    if (r == XUM_AVERROR_EAGAIN) {
        pvenc_drain(e);
        r = g_av.send_frame(e->ctx, e->frame);
    }
    if (r < 0 && r != XUM_AVERROR_EAGAIN) {
        e->last_err = r;
        return (int64_t)r;
    }
    pvenc_drain(e);
    return (int64_t)e->last_err;
}

XUM_EXPORT int64_t xum_pvenc_feed_rgb24(void *handle, const uint8_t *rgb24, int64_t pts, int64_t dur) {
    XumPvEncoder *e = (XumPvEncoder *)handle;
    if (!e || !rgb24) return -1;
    if (e->pix_fmt != XUM_AV_PIX_FMT_YUV420P) {
        size_t npix = (size_t)e->w * (size_t)e->h;
        uint8_t *rgba = (uint8_t *)malloc(npix * 4u);
        if (!rgba) return -2;
        for (size_t i = 0; i < npix; i++) {
            rgba[i * 4 + 0] = rgb24[i * 3 + 0];
            rgba[i * 4 + 1] = rgb24[i * 3 + 1];
            rgba[i * 4 + 2] = rgb24[i * 3 + 2];
            rgba[i * 4 + 3] = 255;
        }
        int64_t rc = xum_pvenc_feed_rgba(handle, rgba, pts, dur);
        free(rgba);
        return rc;
    }

    if (e->in_count >= e->in_cap) {
        int64_t ncap = (e->in_cap == 0) ? 128 : (e->in_cap * 2);
        XumPvInTiming *nt = (XumPvInTiming *)realloc(
            e->in_timings, (size_t)ncap * sizeof(XumPvInTiming));
        if (!nt) return -2;
        e->in_timings = nt;
        e->in_cap = ncap;
    }
    e->in_timings[e->in_count].pts = pts;
    e->in_timings[e->in_count].dur = dur;
    int64_t frame_idx = e->in_count;
    e->in_count++;

    if (g_av.av_frame_make_writable(e->frame) < 0) return -3;

    uint8_t *y_p = (uint8_t *)rd_ptr(e->frame, OFF_FRAME_DATA + 0);
    uint8_t *u_p = (uint8_t *)rd_ptr(e->frame, OFF_FRAME_DATA + 8);
    uint8_t *v_p = (uint8_t *)rd_ptr(e->frame, OFF_FRAME_DATA + 16);
    int32_t y_ls = rd_i32(e->frame, OFF_FRAME_LINESIZE + 0);
    int32_t u_ls = rd_i32(e->frame, OFF_FRAME_LINESIZE + 4);
    int32_t v_ls = rd_i32(e->frame, OFF_FRAME_LINESIZE + 8);
    if (!y_p || !u_p || !v_p) return -3;

    xum_port_rgb24_to_yuv420p_mt(rgb24, e->w, e->h, y_p, y_ls, u_p, u_ls, v_p, v_ls);
    wr_i64(e->frame, OFF_FRAME_PTS, frame_idx);

    int r = g_av.send_frame(e->ctx, e->frame);
    if (r == XUM_AVERROR_EAGAIN) {
        pvenc_drain(e);
        r = g_av.send_frame(e->ctx, e->frame);
    }
    if (r < 0 && r != XUM_AVERROR_EAGAIN) {
        e->last_err = r;
        return (int64_t)r;
    }
    pvenc_drain(e);
    return (int64_t)e->last_err;
}

XUM_EXPORT int64_t xum_pvenc_flush(void *handle) {
    XumPvEncoder *e = (XumPvEncoder *)handle;
    if (!e) return -1;
    (void)g_av.send_frame(e->ctx, NULL);
    pvenc_drain(e);
    if (e->vdat_fp) {
        fflush(e->vdat_fp);
        fclose(e->vdat_fp);
        e->vdat_fp = NULL;
    }
    return (int64_t)e->last_err;
}

XUM_EXPORT int64_t xum_pvenc_extradata_len(void *handle) {
    XumPvEncoder *e = (XumPvEncoder *)handle;
    return e ? (int64_t)e->extradata_len : 0;
}

XUM_EXPORT int64_t xum_pvenc_extradata_copy(void *handle, uint8_t *dst, int64_t cap) {
    XumPvEncoder *e = (XumPvEncoder *)handle;
    if (!e || !e->extradata || e->extradata_len <= 0 || !dst || cap < e->extradata_len) {
        return -1;
    }
    memcpy(dst, e->extradata, (size_t)e->extradata_len);
    return (int64_t)e->extradata_len;
}

XUM_EXPORT int64_t xum_pvenc_sample_count(void *handle) {
    XumPvEncoder *e = (XumPvEncoder *)handle;
    return e ? e->sample_count : 0;
}

XUM_EXPORT int64_t xum_pvenc_sample_field(void *handle, int64_t idx, int64_t field) {
    XumPvEncoder *e = (XumPvEncoder *)handle;
    if (!e || !e->samples || idx < 0 || idx >= e->sample_count) return 0;
    XumPvEncSample s = e->samples[idx];
    if (field == 0) return s.offset;
    if (field == 1) return s.size;
    if (field == 2) return s.pts;
    if (field == 3) return s.dts;
    if (field == 4) return s.duration;
    return s.is_key;
}

XUM_EXPORT void xum_pvenc_destroy(void *handle) {
    XumPvEncoder *e = (XumPvEncoder *)handle;
    if (!e) return;
    if (e->vdat_fp) fclose(e->vdat_fp);
    if (e->pkt) g_av.packet_free(&e->pkt);
    if (e->frame) g_av.av_frame_free(&e->frame);
    if (e->ctx) av_free_context_locked(&e->ctx);
    if (e->live_pkts) {
        for (int64_t i = 0; i < e->live_count; i++) {
            free(e->live_pkts[i].data);
        }
        free(e->live_pkts);
    }
    free(e->extradata);
    free(e->samples);
    free(e->in_timings);
    free(e);
}

XUM_EXPORT void *xum_pvenc_create_live(int64_t codec_id, int64_t w, int64_t h,
                                       int64_t fps_num, int64_t fps_den,
                                       int64_t bitrate_kbps, int64_t maxrate_kbps,
                                       int64_t bufsize_kbps, int64_t gop, int64_t zerolatency) {
    xum_call_once(&g_av_once, load_av_video_once);
    if (!g_av.loaded) return NULL;
    if (w <= 0 || h <= 0) return NULL;

    int64_t base_cid = codec_id & 0xFF;
    int64_t br_bps = (bitrate_kbps > 0) ? (bitrate_kbps * 1000) : 2000000;
    int64_t gp = (gop > 0) ? gop : ((fps_num > 0) ? fps_num : 30);

    char opts_buf[512];
    opts_buf[0] = '\0';
    size_t pos = 0;
    if (zerolatency && (base_cid == XUM_VCODEC_H264 || base_cid == XUM_VCODEC_HEVC)) {
        pos += (size_t)snprintf(opts_buf + pos, sizeof(opts_buf) - pos, "tune=zerolatency;");
        if (base_cid == XUM_VCODEC_H264) {
            pos += (size_t)snprintf(opts_buf + pos, sizeof(opts_buf) - pos, "rc-lookahead=0;scenecut=0;");
        }
    }
    if (maxrate_kbps > 0) {
        pos += (size_t)snprintf(opts_buf + pos, sizeof(opts_buf) - pos, "maxrate=%lld;", (long long)(maxrate_kbps * 1000));
    }
    if (bufsize_kbps > 0) {
        (void)snprintf(opts_buf + pos, sizeof(opts_buf) - pos, "bufsize=%lld;", (long long)(bufsize_kbps * 1000));
    }

    void *ctx = pv_open_encoder_ctx(codec_id, w, h, fps_num, fps_den, br_bps, gp, 0, 0, opts_buf, NULL, 0);
    if (!ctx) return NULL;

    void *frame = g_av.av_frame_alloc();
    void *pkt = g_av.packet_alloc();
    if (!frame || !pkt) {
        if (frame) g_av.av_frame_free(&frame);
        if (pkt) g_av.packet_free(&pkt);
        av_free_context_locked(&ctx);
        return NULL;
    }

    int32_t frame_pix_fmt = pv_encoder_pix_fmt(codec_id);
    wr_i32(frame, OFF_FRAME_WIDTH, (int32_t)w);
    wr_i32(frame, OFF_FRAME_HEIGHT, (int32_t)h);
    wr_i32(frame, OFF_FRAME_FORMAT, frame_pix_fmt);
    if (g_av.av_frame_get_buffer(frame, 0) < 0) {
        g_av.av_frame_free(&frame);
        g_av.packet_free(&pkt);
        av_free_context_locked(&ctx);
        return NULL;
    }

    XumPvEncoder *e = (XumPvEncoder *)calloc(1, sizeof(XumPvEncoder));
    if (!e) {
        g_av.av_frame_free(&frame);
        g_av.packet_free(&pkt);
        av_free_context_locked(&ctx);
        return NULL;
    }

    e->codec_id = base_cid;
    e->w = (int32_t)w;
    e->h = (int32_t)h;
    e->pix_fmt = frame_pix_fmt;
    e->ctx = ctx;
    e->frame = frame;
    e->pkt = pkt;
    e->vdat_fp = NULL;
    e->is_live = 1;

    pv_populate_extradata(base_cid, ctx, &e->extradata, &e->extradata_len);
    return (void *)e;
}

XUM_EXPORT int64_t xum_pvenc_pop_packet(void *handle, uint8_t *dst, int64_t dst_cap, int64_t *out_meta) {
    XumPvEncoder *e = (XumPvEncoder *)handle;
    if (!e || !e->is_live || e->live_count <= 0) return 0;
    XumPvLivePkt pkt = e->live_pkts[0];
    if (!dst || dst_cap < pkt.size) {
        if (out_meta) out_meta[0] = pkt.size;
        return -2;
    }
    memcpy(dst, pkt.data, (size_t)pkt.size);
    if (out_meta) {
        out_meta[0] = pkt.pts;
        out_meta[1] = pkt.dts;
        out_meta[2] = pkt.is_key;
        out_meta[3] = pkt.dur;
    }
    free(pkt.data);
    for (int64_t i = 1; i < e->live_count; i++) {
        e->live_pkts[i - 1] = e->live_pkts[i];
    }
    e->live_count--;
    return pkt.size;
}

XUM_EXPORT int64_t xum_pvenc_set_bitrate(void *handle, int64_t bitrate_kbps,
                                         int64_t maxrate_kbps, int64_t bufsize_kbps) {
    XumPvEncoder *e = (XumPvEncoder *)handle;
    if (!e || !e->ctx) return -1;
    if (bitrate_kbps > 0) {
        (void)g_av.av_opt_set_int(e->ctx, "b", bitrate_kbps * 1000, 0);
    }
    if (maxrate_kbps > 0) {
        (void)g_av.av_opt_set_int(e->ctx, "maxrate", maxrate_kbps * 1000, 0);
    }
    if (bufsize_kbps > 0) {
        (void)g_av.av_opt_set_int(e->ctx, "bufsize", bufsize_kbps * 1000, 0);
    }
    return 0;
}

// ===================== Fused Portable Video Transcode Pipeline (xum_pvpipe_*) =====================

#define XUM_PVPIPE_RING_CAP 8

typedef struct {
    void   *frame;
    int64_t pts;
    int64_t dts;
} XumPvPipeSlot;

_Static_assert(offsetof(XumPvPipeConfig, hw_enc_mode) == 184, "XumPvPipeConfig hw_enc_mode offset must be 184");
_Static_assert(sizeof(XumPvPipeConfig) == 192, "XumPvPipeConfig size must be 192");

typedef struct {
    XumPvPipeConfig cfg;
    int32_t dst_w;
    int32_t dst_h;
    char    enc_name[64];

    // Decoder state (feeder thread only)
    void    *dec_ctx;
    void    *dec_pkt;
    void    *dec_frame;
    uint8_t *rgb_src;
    size_t   rgb_src_cap;
    uint8_t *rgb_work;
    size_t   rgb_work_cap;
    uint8_t *rgb_spatial;
    size_t   rgb_spatial_cap;
    uint8_t *uv_u;
    size_t   uv_u_cap;
    uint8_t *uv_v;
    size_t   uv_v_cap;
    uint8_t *yuv10_buf;
    size_t   yuv10_cap;
    int64_t  decoded_frames;
    int64_t  direct_yuv_frames;
    int64_t  graded_frames;
    int      dec_flushed;
    int      flip_h;
    int      flip_v;
    int      rotate_deg;
    int      reframe_mode;
    int      ff_eq_mode;
    float    hue_deg;
    int      has_trim_start;
    int64_t  trim_start_pts;
    int      has_trim_end;
    int64_t  trim_end_pts;

    // Encoder state (encoder thread only until flush/join)
    void           *enc_ctx;
    void           *enc_pkt;
    FILE           *vdat_fp;
    uint8_t        *extradata;
    int32_t         extradata_len;
    XumPvEncSample *samples;
    int64_t         sample_count;
    int64_t         sample_cap;
    int64_t         out_offset;
    XumPvInTiming  *in_timings;
    int64_t         in_count;
    int64_t         in_cap;
    int32_t         last_err;

    // 4-slot YUV420P ring queue
    XumPvPipeSlot slots[XUM_PVPIPE_RING_CAP];
    int           q_head;
    int           q_tail;
    int           q_count;
    int           eof;
    int           stop;
    int32_t       enc_err;
    xum_mutex_t   q_lock;
    xum_cond_t    not_empty;
    xum_cond_t    not_full;
    xum_thread_t  enc_thread;
    int           enc_thread_started;
    int           enc_thread_joined;
} XumPvPipe;

static void pvpipe_enc_drain(XumPvPipe *p) {
    while (1) {
        int r = g_av.receive_packet(p->enc_ctx, p->enc_pkt);
        if (r == XUM_AVERROR_EAGAIN || r == XUM_AVERROR_EOF) {
            break;
        }
        if (r < 0) {
            p->last_err = r;
            break;
        }

        const uint8_t *pdata = (const uint8_t *)rd_ptr(p->enc_pkt, OFF_PKT_DATA);
        int32_t psize = rd_i32(p->enc_pkt, OFF_PKT_SIZE);
        int32_t pflags = rd_i32(p->enc_pkt, OFF_PKT_FLAGS);
        int64_t pkt_pts = rd_i64(p->enc_pkt, OFF_PKT_PTS);
        int64_t pkt_dts = rd_i64(p->enc_pkt, OFF_PKT_DTS);
        int64_t pkt_dur = rd_i64(p->enc_pkt, OFF_PKT_DURATION);

        int64_t written = 0;
        if (pv_write_pkt_bytes(p->cfg.dst_codec & 0xFF, p->vdat_fp, pdata, psize, &written) != 0) {
            p->last_err = -3;
            g_av.packet_unref(p->enc_pkt);
            break;
        }

        if (written > 0) {
            int64_t s_pts = 0, s_dts = 0, s_dur = 0, in_idx = -1;
            pv_resolve_sample_timing(pkt_pts, pkt_dts, pkt_dur, p->sample_count,
                                     p->in_timings, p->in_count,
                                     &s_pts, &s_dts, &s_dur, &in_idx);

            if (p->sample_count >= p->sample_cap) {
                int64_t ncap = (p->sample_cap == 0) ? 128 : (p->sample_cap * 2);
                XumPvEncSample *ns = (XumPvEncSample *)realloc(
                    p->samples, (size_t)ncap * sizeof(XumPvEncSample));
                if (!ns) {
                    p->last_err = -4;
                    g_av.packet_unref(p->enc_pkt);
                    break;
                }
                p->samples = ns;
                p->sample_cap = ncap;
            }

            p->samples[p->sample_count].offset = p->out_offset;
            p->samples[p->sample_count].size = written;
            p->samples[p->sample_count].pts = s_pts;
            p->samples[p->sample_count].dts = s_dts;
            p->samples[p->sample_count].duration = s_dur;
            p->samples[p->sample_count].is_key = (pflags & 1) ? 1 : 0;
            p->samples[p->sample_count].in_idx = in_idx;
            p->sample_count++;
            p->out_offset += written;
        }

        g_av.packet_unref(p->enc_pkt);
    }
}

static void *pvpipe_encoder_main(void *arg) {
    XumPvPipe *p = (XumPvPipe *)arg;
    int64_t last_dur = (p->cfg.fps_den > 0) ? p->cfg.fps_den : 1;
    while (1) {
        xum_mutex_lock(&p->q_lock);
        while (p->q_count == 0 && !p->eof && !p->stop) {
            xum_cond_wait(&p->not_empty, &p->q_lock);
        }
        if (p->stop) {
            xum_mutex_unlock(&p->q_lock);
            break;
        }
        if (p->q_count == 0 && p->eof) {
            xum_mutex_unlock(&p->q_lock);
            if (p->last_err == 0) {
                (void)g_av.send_frame(p->enc_ctx, NULL);
                pvpipe_enc_drain(p);
                for (int64_t k = 0; k < p->sample_count; k++) {
                    int64_t ii = p->samples[k].in_idx;
                    if (ii >= 0 && ii < p->in_count && p->in_timings[ii].dur > 0) {
                        p->samples[k].duration = p->in_timings[ii].dur;
                    }
                }
                if (p->last_err != 0) {
                    xum_mutex_lock(&p->q_lock);
                    p->enc_err = p->last_err;
                    xum_mutex_unlock(&p->q_lock);
                }
            }
            break;
        }
        int idx = p->q_head;
        xum_mutex_unlock(&p->q_lock);

        XumPvPipeSlot *s = &p->slots[idx];
        if (p->last_err == 0) {
            if (p->in_count >= p->in_cap) {
                int64_t ncap = (p->in_cap == 0) ? 128 : (p->in_cap * 2);
                XumPvInTiming *nt = (XumPvInTiming *)realloc(
                    p->in_timings, (size_t)ncap * sizeof(XumPvInTiming));
                if (!nt) {
                    p->last_err = -2;
                } else {
                    p->in_timings = nt;
                    p->in_cap = ncap;
                }
            }
            if (p->last_err == 0) {
                if (p->in_count > 0) {
                    int64_t prev_pts = p->in_timings[p->in_count - 1].pts;
                    if (s->pts > prev_pts) {
                        int64_t delta = s->pts - prev_pts;
                        p->in_timings[p->in_count - 1].dur = delta;
                        last_dur = delta;
                    }
                }
                p->in_timings[p->in_count].pts = s->pts;
                p->in_timings[p->in_count].dur = last_dur;
                int64_t frame_idx = p->in_count;
                p->in_count++;

                wr_i64(s->frame, OFF_FRAME_PTS, frame_idx);
                int r = g_av.send_frame(p->enc_ctx, s->frame);
                if (r == XUM_AVERROR_EAGAIN) {
                    pvpipe_enc_drain(p);
                    r = g_av.send_frame(p->enc_ctx, s->frame);
                }
                if (r < 0 && r != XUM_AVERROR_EAGAIN) {
                    p->last_err = r;
                } else {
                    pvpipe_enc_drain(p);
                }
            }
        }

        xum_mutex_lock(&p->q_lock);
        p->q_head = (p->q_head + 1) % XUM_PVPIPE_RING_CAP;
        p->q_count--;
        if (p->last_err != 0) p->enc_err = p->last_err;
        xum_cond_signal(&p->not_full);
        xum_mutex_unlock(&p->q_lock);
    }
    return NULL;
}

static int ensure_buf(uint8_t **buf, size_t *cap, size_t need) {
    if (need <= *cap) return 0;
    uint8_t *nb = (uint8_t *)realloc(*buf, need);
    if (!nb) return -1;
    *buf = nb;
    *cap = need;
    return 0;
}

static int pvpipe_scale_planar_yuv(XumPvPipe *p, int32_t fmt,
                                   const uint8_t *p0, int32_t ls0,
                                   const uint8_t *p1, int32_t ls1,
                                   const uint8_t *p2, int32_t ls2,
                                   int32_t fw, int32_t fh,
                                   int32_t cx, int32_t cy, int32_t cw, int32_t ch,
                                   uint8_t *dy, int32_t dys,
                                   uint8_t *du, int32_t dus,
                                   uint8_t *dv, int32_t dvs,
                                   int32_t tw, int32_t th) {
    int32_t cfw = (fw + 1) >> 1;
    int32_t cfh = (fh + 1) >> 1;
    int32_t ccw = (cw + 1) >> 1;
    int32_t cch = (ch + 1) >> 1;
    int32_t ctw = (tw + 1) >> 1;
    int32_t cth = (th + 1) >> 1;
    if (fmt == XUM_AV_PIX_FMT_YUV420P || fmt == XUM_AV_PIX_FMT_YUVJ420P) {
        if (!p0 || !p1 || !p2) return 0;
        xum_port_plane_crop_scale_u8_mt(p0, fw, fh, ls0, cx, cy, cw, ch, dy, tw, th, dys);
        xum_port_plane_crop_scale_u8_mt(p1, cfw, cfh, ls1, cx >> 1, cy >> 1, ccw, cch, du, ctw, cth, dus);
        xum_port_plane_crop_scale_u8_mt(p2, cfw, cfh, ls2, cx >> 1, cy >> 1, ccw, cch, dv, ctw, cth, dvs);
        return 1;
    }
    if (!p0 || !p1) return 0;
    size_t cbytes = (size_t)cfw * (size_t)cfh;
    if (ensure_buf(&p->uv_u, &p->uv_u_cap, cbytes) != 0 ||
        ensure_buf(&p->uv_v, &p->uv_v_cap, cbytes) != 0) {
        return 0;
    }
    for (int32_t y = 0; y < cfh; y++) {
        const uint8_t *uv_row = p1 + (ptrdiff_t)y * (ptrdiff_t)ls1;
        uint8_t *u_dst = p->uv_u + (size_t)y * (size_t)cfw;
        uint8_t *v_dst = p->uv_v + (size_t)y * (size_t)cfw;
        for (int32_t x = 0; x < cfw; x++) {
            u_dst[x] = uv_row[x * 2];
            v_dst[x] = uv_row[x * 2 + 1];
        }
    }
    xum_port_plane_crop_scale_u8_mt(p0, fw, fh, ls0, cx, cy, cw, ch, dy, tw, th, dys);
    xum_port_plane_crop_scale_u8_mt(p->uv_u, cfw, cfh, cfw, cx >> 1, cy >> 1, ccw, cch, du, ctw, cth, dus);
    xum_port_plane_crop_scale_u8_mt(p->uv_v, cfw, cfh, cfw, cx >> 1, cy >> 1, ccw, cch, dv, ctw, cth, dvs);
    return 1;
}

static void pvpipe_apply_hue_uv(uint8_t *du, int32_t dus, uint8_t *dv, int32_t dvs,
                                int32_t tw, int32_t th, float hue_deg, float sat_scale) {
    const int32_t ctw = (tw + 1) >> 1;
    const int32_t cth = (th + 1) >> 1;
    const float rad = hue_deg * 0.017453292519943295f;
    const float ch = cosf(rad) * sat_scale;
    const float sh = sinf(rad) * sat_scale;
    for (int32_t y_i = 0; y_i < cth; y_i++) {
        uint8_t *ur = du + (ptrdiff_t)y_i * (ptrdiff_t)dus;
        uint8_t *vr = dv + (ptrdiff_t)y_i * (ptrdiff_t)dvs;
        for (int32_t x_i = 0; x_i < ctw; x_i++) {
            float u = (float)ur[x_i] - 128.0f;
            float v = (float)vr[x_i] - 128.0f;
            int32_t nu = (int32_t)lrintf(u * ch - v * sh + 128.0f);
            int32_t nv = (int32_t)lrintf(u * sh + v * ch + 128.0f);
            ur[x_i] = (uint8_t)(nu < 0 ? 0 : (nu > 255 ? 255 : nu));
            vr[x_i] = (uint8_t)(nv < 0 ? 0 : (nv > 255 ? 255 : nv));
        }
    }
}

static void pvpipe_push_decoded_frame(XumPvPipe *p) {
    int32_t fw = rd_i32(p->dec_frame, OFF_FRAME_WIDTH);
    int32_t fh = rd_i32(p->dec_frame, OFF_FRAME_HEIGHT);
    int32_t fmt = rd_i32(p->dec_frame, OFF_FRAME_FORMAT);
    int64_t fpts = rd_i64(p->dec_frame, OFF_FRAME_PTS);
    if (fw <= 0 || fh <= 0) return;
    if (fpts != INT64_MIN) {
        if (p->has_trim_start && fpts < p->trim_start_pts) return;
        if (p->has_trim_end && fpts >= p->trim_end_pts) return;
    }

    const uint8_t *p0 = (const uint8_t *)rd_ptr(p->dec_frame, OFF_FRAME_DATA + 0);
    const uint8_t *p1 = (const uint8_t *)rd_ptr(p->dec_frame, OFF_FRAME_DATA + 8);
    const uint8_t *p2 = (const uint8_t *)rd_ptr(p->dec_frame, OFF_FRAME_DATA + 16);
    int32_t ls0 = rd_i32(p->dec_frame, OFF_FRAME_LINESIZE + 0);
    int32_t ls1 = rd_i32(p->dec_frame, OFF_FRAME_LINESIZE + 4);
    int32_t ls2 = rd_i32(p->dec_frame, OFF_FRAME_LINESIZE + 8);

    if (pv_is_10bit_fmt(fmt)) {
        if (!pv_downconvert_10bit_to_yuv420p8(fmt, 0, p0, ls0, p1, ls1, p2, ls2, fw, fh,
                                              &p->yuv10_buf, &p->yuv10_cap,
                                              &p0, &ls0, &p1, &ls1, &p2, &ls2)) {
            return;
        }
        fmt = XUM_AV_PIX_FMT_YUV420P;
    }

    if (fmt != XUM_AV_PIX_FMT_NV12 &&
        fmt != XUM_AV_PIX_FMT_YUV420P &&
        fmt != XUM_AV_PIX_FMT_YUVJ420P) {
        return;
    }

    int32_t cx = 0, cy = 0, cw = fw, ch = fh;
    if (p->cfg.has_crop && p->cfg.crop_w > 0 && p->cfg.crop_h > 0) {
        cx = (int32_t)p->cfg.crop_x;
        cy = (int32_t)p->cfg.crop_y;
        cw = (int32_t)p->cfg.crop_w;
        ch = (int32_t)p->cfg.crop_h;
        if (cx < 0) { cw += cx; cx = 0; }
        if (cy < 0) { ch += cy; cy = 0; }
        if (cx >= fw) cx = fw - 1;
        if (cy >= fh) cy = fh - 1;
        if (cx + cw > fw) cw = fw - cx;
        if (cy + ch > fh) ch = fh - cy;
        if (cw <= 0 || ch <= 0) {
            cx = 0; cy = 0; cw = fw; ch = fh;
        }
    }

    xum_mutex_lock(&p->q_lock);
    while (p->q_count == XUM_PVPIPE_RING_CAP && !p->enc_err && !p->stop) {
        xum_cond_wait(&p->not_full, &p->q_lock);
    }
    if (p->enc_err || p->stop) {
        xum_mutex_unlock(&p->q_lock);
        return;
    }
    int slot_idx = p->q_tail;
    xum_mutex_unlock(&p->q_lock);

    XumPvPipeSlot *slot = &p->slots[slot_idx];
    if (g_av.av_frame_make_writable(slot->frame) < 0) {
        return;
    }

    uint8_t *dy = (uint8_t *)rd_ptr(slot->frame, OFF_FRAME_DATA + 0);
    uint8_t *du = (uint8_t *)rd_ptr(slot->frame, OFF_FRAME_DATA + 8);
    uint8_t *dv = (uint8_t *)rd_ptr(slot->frame, OFF_FRAME_DATA + 16);
    int32_t dys = rd_i32(slot->frame, OFF_FRAME_LINESIZE + 0);
    int32_t dus = rd_i32(slot->frame, OFF_FRAME_LINESIZE + 4);
    int32_t dvs = rd_i32(slot->frame, OFF_FRAME_LINESIZE + 8);
    if (!dy || !du || !dv) return;

    const int32_t tw = p->dst_w;
    const int32_t th = p->dst_h;

    const int has_spatial = (p->flip_h || p->flip_v || p->rotate_deg != 0 || p->reframe_mode != 0);
    const int has_hue = (fabsf(p->hue_deg) > 0.001f);
    const int grade_or_hue = (p->cfg.grade_active || has_hue);
    const int is_direct_yuv_gray = (!has_spatial &&
                                    p->cfg.grade_active &&
                                    fabsf(p->cfg.saturation) < 1e-6f &&
                                    fabsf(p->cfg.sepia) <= 0.0001f &&
                                    p->cfg.blur_radius < 0.5f);
    const int is_direct_yuv_luma = (!has_spatial &&
                                    grade_or_hue &&
                                    !is_direct_yuv_gray &&
                                    (!p->cfg.grade_active || fabsf(p->cfg.saturation - 1.0f) < 1e-5f || p->ff_eq_mode) &&
                                    fabsf(p->cfg.sepia) <= 0.0001f &&
                                    p->cfg.blur_radius < 0.5f);
    const int yuv_range_flags = ((fmt == XUM_AV_PIX_FMT_YUVJ420P) ? 1 : 0) | (p->ff_eq_mode ? 3 : 0);

    const int mt_suppressed = (p->cfg.threads > 0);
    if (mt_suppressed) {
        xum_port_set_mt_disabled(1);
    }
    int px_ok = 0;

    if (!grade_or_hue && !has_spatial) {
        if (!pvpipe_scale_planar_yuv(p, fmt, p0, ls0, p1, ls1, p2, ls2, fw, fh,
                                     cx, cy, cw, ch, dy, dys, du, dus, dv, dvs, tw, th)) {
            goto done_cleanup;
        }
        p->direct_yuv_frames++;
        px_ok = 1;
    } else if (is_direct_yuv_gray) {
        if (!p0) goto done_cleanup;
        xum_port_plane_crop_scale_u8_mt(p0, fw, fh, ls0, cx, cy, cw, ch, dy, tw, th, dys);
        (void)xum_port_y8_grade_fx_mt(dy, dys, tw, th,
                                      yuv_range_flags,
                                      p->cfg.exposure, p->cfg.contrast, p->cfg.gamma,
                                      p->cfg.sharpen, p->cfg.vignette,
                                      p->cfg.posterize_levels, p->cfg.invert);
        const int32_t ctw = (tw + 1) >> 1;
        const int32_t cth = (th + 1) >> 1;
        for (int32_t cy_i = 0; cy_i < cth; cy_i++) {
            memset(du + (ptrdiff_t)cy_i * (ptrdiff_t)dus, 128, (size_t)ctw);
            memset(dv + (ptrdiff_t)cy_i * (ptrdiff_t)dvs, 128, (size_t)ctw);
        }
        p->direct_yuv_frames++;
        p->graded_frames++;
        px_ok = 1;
    } else if (is_direct_yuv_luma) {
        if (!pvpipe_scale_planar_yuv(p, fmt, p0, ls0, p1, ls1, p2, ls2, fw, fh,
                                     cx, cy, cw, ch, dy, dys, du, dus, dv, dvs, tw, th)) {
            goto done_cleanup;
        }
        if (p->cfg.grade_active) {
            const float grade_sat = has_hue ? 1.0f : p->cfg.saturation;
            (void)xum_port_yuv420p_grade_fx_mt(dy, dys, du, dus, dv, dvs, tw, th,
                                                yuv_range_flags,
                                                p->cfg.exposure, p->cfg.contrast,
                                                grade_sat, p->cfg.gamma,
                                                p->cfg.sharpen, p->cfg.vignette,
                                                p->cfg.posterize_levels, p->cfg.invert);
        }
        if (has_hue) {
            pvpipe_apply_hue_uv(du, dus, dv, dvs, tw, th, p->hue_deg,
                                p->cfg.grade_active ? p->cfg.saturation : 1.0f);
        }
        p->direct_yuv_frames++;
        p->graded_frames++;
        px_ok = 1;
    } else {
        size_t src_bytes = (size_t)fw * (size_t)fh * 3u;
        size_t dst_bytes = (size_t)tw * (size_t)th * 3u;
        if (ensure_buf(&p->rgb_src, &p->rgb_src_cap, src_bytes) != 0) goto done_cleanup;

        if (fmt == XUM_AV_PIX_FMT_NV12) {
            if (!p0 || !p1 || xum_port_nv12_to_rgb24(p0, ls0, p1, ls1, fw, fh, p->rgb_src) != 0) {
                goto done_cleanup;
            }
        } else {
            if (!p0 || !p1 || !p2) goto done_cleanup;
            xum_port_yuv420p_to_rgb24_mt(p0, ls0, p1, ls1, p2, ls2, fw, fh,
                                         (fmt == XUM_AV_PIX_FMT_YUVJ420P), p->rgb_src);
        }

        uint8_t *work_rgb = p->rgb_src;
        if (!has_spatial) {
            if (cx != 0 || cy != 0 || cw != fw || ch != fh || fw != tw || fh != th) {
                if (ensure_buf(&p->rgb_work, &p->rgb_work_cap, dst_bytes) != 0) goto done_cleanup;
                if (xum_port_rgb24_crop_scale(p->rgb_src, fw, fh, cx, cy, cw, ch, p->rgb_work, tw, th) != 0) {
                    goto done_cleanup;
                }
                work_rgb = p->rgb_work;
            }
        } else {
            int32_t cur_w = fw;
            int32_t cur_h = fh;
            uint8_t *cur_buf = p->rgb_src;
            if (cx != 0 || cy != 0 || cw != fw || ch != fh) {
                size_t crop_bytes = (size_t)cw * (size_t)ch * 3u;
                if (ensure_buf(&p->rgb_work, &p->rgb_work_cap, crop_bytes) != 0) goto done_cleanup;
                if (xum_port_rgb24_crop_scale(cur_buf, fw, fh, cx, cy, cw, ch, p->rgb_work, cw, ch) != 0) {
                    goto done_cleanup;
                }
                cur_buf = p->rgb_work;
                cur_w = cw;
                cur_h = ch;
            }
            if (p->rotate_deg == 90 || p->rotate_deg == 180 || p->rotate_deg == 270) {
                int32_t rw = (p->rotate_deg == 180) ? cur_w : cur_h;
                int32_t rh = (p->rotate_deg == 180) ? cur_h : cur_w;
                size_t rbytes = (size_t)rw * (size_t)rh * 3u;
                if (ensure_buf(&p->rgb_spatial, &p->rgb_spatial_cap, rbytes) != 0) goto done_cleanup;
                for (int32_t sy = 0; sy < cur_h; sy++) {
                    const uint8_t *sr = cur_buf + (size_t)sy * (size_t)cur_w * 3u;
                    for (int32_t sx = 0; sx < cur_w; sx++) {
                        int32_t dx = sx, dy_r = sy;
                        if (p->rotate_deg == 90) { dx = cur_h - 1 - sy; dy_r = sx; }
                        else if (p->rotate_deg == 180) { dx = cur_w - 1 - sx; dy_r = cur_h - 1 - sy; }
                        else { dx = sy; dy_r = cur_w - 1 - sx; }
                        uint8_t *dp = p->rgb_spatial + ((size_t)dy_r * (size_t)rw + (size_t)dx) * 3u;
                        dp[0] = sr[sx * 3];
                        dp[1] = sr[sx * 3 + 1];
                        dp[2] = sr[sx * 3 + 2];
                    }
                }
                cur_buf = p->rgb_spatial;
                cur_w = rw;
                cur_h = rh;
            }
            if (p->flip_h) {
                for (int32_t sy = 0; sy < cur_h; sy++) {
                    uint8_t *row = cur_buf + (size_t)sy * (size_t)cur_w * 3u;
                    for (int32_t sx = 0; sx < cur_w / 2; sx++) {
                        int32_t ox = cur_w - 1 - sx;
                        for (int c = 0; c < 3; c++) {
                            uint8_t t = row[sx * 3 + c];
                            row[sx * 3 + c] = row[ox * 3 + c];
                            row[ox * 3 + c] = t;
                        }
                    }
                }
            }
            if (p->flip_v) {
                size_t row_bytes = (size_t)cur_w * 3u;
                for (int32_t sy = 0; sy < cur_h / 2; sy++) {
                    uint8_t *r0 = cur_buf + (size_t)sy * row_bytes;
                    uint8_t *r1 = cur_buf + (size_t)(cur_h - 1 - sy) * row_bytes;
                    for (size_t bi = 0; bi < row_bytes; bi++) {
                        uint8_t t = r0[bi]; r0[bi] = r1[bi]; r1[bi] = t;
                    }
                }
            }
            uint8_t **out_slot = (cur_buf == p->rgb_work) ? &p->rgb_src : &p->rgb_work;
            size_t *out_cap = (cur_buf == p->rgb_work) ? &p->rgb_src_cap : &p->rgb_work_cap;
            if (p->reframe_mode == 1 || p->reframe_mode == 2) {
                if (ensure_buf(out_slot, out_cap, dst_bytes) != 0) goto done_cleanup;
                uint8_t *canvas = *out_slot;
                double scale_fit = fmin((double)tw / (double)cur_w, (double)th / (double)cur_h);
                int32_t fit_w = (int32_t)(cur_w * scale_fit + 0.5);
                int32_t fit_h = (int32_t)(cur_h * scale_fit + 0.5);
                if (fit_w < 2) fit_w = 2;
                if (fit_h < 2) fit_h = 2;
                if (fit_w > tw) fit_w = tw;
                if (fit_h > th) fit_h = th;
                int32_t ox = (tw - fit_w) / 2;
                int32_t oy = (th - fit_h) / 2;
                if (p->reframe_mode == 2 && (fit_w < tw || fit_h < th)) {
                    double scale_cov = fmax((double)tw / (double)cur_w, (double)th / (double)cur_h);
                    int32_t cov_w = (int32_t)((double)tw / scale_cov + 0.5);
                    int32_t cov_h = (int32_t)((double)th / scale_cov + 0.5);
                    if (cov_w < 1) cov_w = 1;
                    if (cov_h < 1) cov_h = 1;
                    if (cov_w > cur_w) cov_w = cur_w;
                    if (cov_h > cur_h) cov_h = cur_h;
                    int32_t cov_x = (cur_w - cov_w) / 2;
                    int32_t cov_y = (cur_h - cov_h) / 2;
                    (void)xum_port_rgb24_crop_scale(cur_buf, cur_w, cur_h, cov_x, cov_y, cov_w, cov_h, canvas, tw, th);
                    (void)xum_port_rgb24_grade_fx(canvas, tw, th, -0.30f, 0.95f, 0.85f, 1.0f, 0.0f, 16.0f, 0.0f, 0.0f, 0, 0);
                } else {
                    memset(canvas, 0, dst_bytes);
                }
                size_t fit_bytes = (size_t)fit_w * (size_t)fit_h * 3u;
                if (fit_w == tw && fit_h == th) {
                    if (xum_port_rgb24_resize(cur_buf, cur_w, cur_h, canvas, tw, th) != 0) goto done_cleanup;
                } else {
                    uint8_t *fg_tmp = (uint8_t *)malloc(fit_bytes);
                    if (!fg_tmp) goto done_cleanup;
                    if (xum_port_rgb24_resize(cur_buf, cur_w, cur_h, fg_tmp, fit_w, fit_h) == 0) {
                        for (int32_t fy = 0; fy < fit_h; fy++) {
                            memcpy(canvas + ((size_t)(oy + fy) * (size_t)tw + (size_t)ox) * 3u,
                                   fg_tmp + (size_t)fy * (size_t)fit_w * 3u,
                                   (size_t)fit_w * 3u);
                        }
                    }
                    free(fg_tmp);
                }
                work_rgb = canvas;
            } else if (cur_w != tw || cur_h != th) {
                if (ensure_buf(out_slot, out_cap, dst_bytes) != 0) goto done_cleanup;
                if (xum_port_rgb24_resize(cur_buf, cur_w, cur_h, *out_slot, tw, th) != 0) goto done_cleanup;
                work_rgb = *out_slot;
            } else {
                work_rgb = cur_buf;
            }
        }

        if (p->cfg.grade_active) {
            (void)xum_port_rgb24_grade_fx(work_rgb, tw, th,
                                          p->cfg.exposure, p->cfg.contrast, p->cfg.saturation, p->cfg.gamma,
                                          p->cfg.sharpen, p->cfg.blur_radius, p->cfg.vignette, p->cfg.sepia,
                                          p->cfg.posterize_levels, p->cfg.invert);
        }
        xum_port_rgb24_to_yuv420p_mt(work_rgb, tw, th, dy, dys, du, dus, dv, dvs);
        if (has_hue) {
            pvpipe_apply_hue_uv(du, dus, dv, dvs, tw, th, p->hue_deg, 1.0f);
        }
        p->graded_frames++;
        px_ok = 1;
    }

done_cleanup:
    if (mt_suppressed) {
        xum_port_set_mt_disabled(0);
    }
    if (!px_ok) return;

    if (fpts == INT64_MIN) {
        fpts = p->decoded_frames;
    }
    slot->pts = fpts;
    slot->dts = fpts;
    p->decoded_frames++;

    xum_mutex_lock(&p->q_lock);
    p->q_tail = (p->q_tail + 1) % XUM_PVPIPE_RING_CAP;
    p->q_count++;
    xum_cond_signal(&p->not_empty);
    xum_mutex_unlock(&p->q_lock);
}

static void pvpipe_dec_drain(XumPvPipe *p) {
    while (1) {
        int r = g_av.receive_frame(p->dec_ctx, p->dec_frame);
        if (r == 0) {
            pvpipe_push_decoded_frame(p);
            g_av.av_frame_unref(p->dec_frame);
        } else {
            break;
        }
    }
}

XUM_EXPORT void *xum_pvpipe_create_ex(const XumPvPipeConfig *cfg,
                                      const uint8_t *src_extradata, int64_t src_extra_len,
                                      const char *vdat_path, const char *enc_opts) {
    if (!cfg) return NULL;
    int64_t base_dst_cid = cfg->dst_codec & 0xFF;
    if (base_dst_cid == XUM_VCODEC_PRORES || base_dst_cid == XUM_VCODEC_DNXHD ||
        base_dst_cid == XUM_VCODEC_QTRLE || base_dst_cid == XUM_VCODEC_PNG) {
        return NULL;
    }
    int32_t tw = (cfg->dst_w > 0) ? (int32_t)cfg->dst_w : (int32_t)cfg->src_w;
    int32_t th = (cfg->dst_h > 0) ? (int32_t)cfg->dst_h : (int32_t)cfg->src_h;
    if (tw <= 0 || th <= 0) return NULL;

    xum_call_once(&g_av_once, load_av_video_once);
    if (!g_av.loaded) return NULL;

    const void *dec_codec = pv_find_decoder(cfg->src_codec);
    if (!dec_codec) return NULL;

    FILE *fp = NULL;
    if (vdat_path && vdat_path[0] != '\0') {
        fp = xum_fopen(vdat_path, "wb");
        if (!fp) return NULL;
        (void)setvbuf(fp, NULL, _IOFBF, 1024u * 1024u);
    }

    void *dec_ctx = g_av.alloc_context3(dec_codec);
    if (!dec_ctx) {
        if (fp) fclose(fp);
        return NULL;
    }
    if (pv_apply_dec_extradata(dec_ctx, dec_codec, src_extradata, src_extra_len) < 0) {
        av_free_context_locked(&dec_ctx);
        if (fp) fclose(fp);
        return NULL;
    }
    int auto_t = pv_auto_sw_threads();
    (void)g_av.av_opt_set_int(dec_ctx, "threads", (cfg->threads > 0) ? cfg->threads : (int64_t)auto_t, 0);
    if (av_open2_locked(dec_ctx, dec_codec, NULL) < 0) {
        av_free_context_locked(&dec_ctx);
        if (fp) fclose(fp);
        return NULL;
    }

    char pipe_enc_name[64];
    void *enc_ctx = pv_open_encoder_ctx(cfg->dst_codec, tw, th,
                                        cfg->fps_num, cfg->fps_den,
                                        cfg->bitrate_bps, cfg->gop, cfg->threads,
                                        cfg->hw_enc_mode, enc_opts,
                                        pipe_enc_name, sizeof(pipe_enc_name));
    if (!enc_ctx) {
        av_free_context_locked(&dec_ctx);
        if (fp) fclose(fp);
        return NULL;
    }

    XumPvPipe *p = (XumPvPipe *)calloc(1, sizeof(XumPvPipe));
    if (!p) {
        av_free_context_locked(&enc_ctx);
        av_free_context_locked(&dec_ctx);
        if (fp) fclose(fp);
        return NULL;
    }

    p->cfg = *cfg;
    p->dst_w = tw;
    p->dst_h = th;
    snprintf(p->enc_name, sizeof(p->enc_name), "%s", pipe_enc_name);
    if (enc_opts && enc_opts[0] != '\0') {
        const char *op = enc_opts;
        while (*op != '\0') {
            const char *semi = strchr(op, ';');
            size_t olen = semi ? (size_t)(semi - op) : strlen(op);
            if (olen > 4 && olen < 128) {
                char okv[128];
                memcpy(okv, op, olen);
                okv[olen] = '\0';
                char *oeq = strchr(okv, '=');
                if (oeq) {
                    *oeq = '\0';
                    const char *ok = okv;
                    const char *ov = oeq + 1;
                    if (strcmp(ok, "xum_flip_h") == 0) p->flip_h = (atoi(ov) != 0);
                    else if (strcmp(ok, "xum_flip_v") == 0) p->flip_v = (atoi(ov) != 0);
                    else if (strcmp(ok, "xum_rot") == 0) p->rotate_deg = atoi(ov);
                    else if (strcmp(ok, "xum_reframe") == 0) p->reframe_mode = atoi(ov);
                    else if (strcmp(ok, "xum_ff_eq") == 0) p->ff_eq_mode = (atoi(ov) != 0);
                    else if (strcmp(ok, "xum_hue_deg") == 0) p->hue_deg = (float)atof(ov);
                    else if (strcmp(ok, "xum_trim_start") == 0) {
                        p->has_trim_start = 1;
                        p->trim_start_pts = strtoll(ov, NULL, 10);
                    } else if (strcmp(ok, "xum_trim_end") == 0) {
                        p->has_trim_end = 1;
                        p->trim_end_pts = strtoll(ov, NULL, 10);
                    }
                }
            }
            if (!semi) break;
            op = semi + 1;
        }
    }
    p->dec_ctx = dec_ctx;
    p->enc_ctx = enc_ctx;
    p->vdat_fp = fp;
    p->dec_pkt = g_av.packet_alloc();
    p->dec_frame = g_av.av_frame_alloc();
    p->enc_pkt = g_av.packet_alloc();

    xum_mutex_init(&p->q_lock);
    xum_cond_init(&p->not_empty);
    xum_cond_init(&p->not_full);

    int slot_ok = (p->dec_pkt && p->dec_frame && p->enc_pkt);
    for (int i = 0; i < XUM_PVPIPE_RING_CAP && slot_ok; i++) {
        p->slots[i].frame = g_av.av_frame_alloc();
        if (!p->slots[i].frame) {
            slot_ok = 0;
            break;
        }
        wr_i32(p->slots[i].frame, OFF_FRAME_WIDTH, tw);
        wr_i32(p->slots[i].frame, OFF_FRAME_HEIGHT, th);
        wr_i32(p->slots[i].frame, OFF_FRAME_FORMAT, XUM_AV_PIX_FMT_YUV420P);
        if (g_av.av_frame_get_buffer(p->slots[i].frame, 0) < 0) {
            slot_ok = 0;
            break;
        }
    }

    if (!slot_ok) {
        xum_pvpipe_destroy(p);
        return NULL;
    }

    pv_populate_extradata(base_dst_cid, enc_ctx, &p->extradata, &p->extradata_len);

    if (xum_thread_create(&p->enc_thread, pvpipe_encoder_main, p) != 0) {
        xum_pvpipe_destroy(p);
        return NULL;
    }
    p->enc_thread_started = 1;
    return (void *)p;
}

XUM_EXPORT void *xum_pvpipe_create(const XumPvPipeConfig *cfg,
                                   const uint8_t *src_extradata, int64_t src_extra_len,
                                   const char *vdat_path) {
    return xum_pvpipe_create_ex(cfg, src_extradata, src_extra_len, vdat_path, NULL);
}

XUM_EXPORT int64_t xum_pvpipe_feed(void *handle, const uint8_t *data, int64_t size,
                                   int64_t pts, int64_t dts) {
    XumPvPipe *p = (XumPvPipe *)handle;
    if (!p || !data || size <= 0 || size > (int64_t)INT32_MAX) return -1;

    xum_mutex_lock(&p->q_lock);
    int32_t ee = p->enc_err;
    xum_mutex_unlock(&p->q_lock);
    if (ee != 0) return (int64_t)ee;

    if (g_av.new_packet(p->dec_pkt, (int)size) < 0) return -2;
    uint8_t *pdata = (uint8_t *)rd_ptr(p->dec_pkt, OFF_PKT_DATA);
    if (!pdata) {
        g_av.packet_unref(p->dec_pkt);
        return -2;
    }
    memcpy(pdata, data, (size_t)size);
    wr_i64(p->dec_pkt, OFF_PKT_PTS, pts);
    wr_i64(p->dec_pkt, OFF_PKT_DTS, dts);

    int r = g_av.send_packet(p->dec_ctx, p->dec_pkt);
    if (r == XUM_AVERROR_EAGAIN) {
        pvpipe_dec_drain(p);
        r = g_av.send_packet(p->dec_ctx, p->dec_pkt);
    }
    g_av.packet_unref(p->dec_pkt);
    if (r < 0 && r != XUM_AVERROR_EAGAIN && r != XUM_AVERROR_EOF) {
        return (int64_t)r;
    }
    pvpipe_dec_drain(p);

    xum_mutex_lock(&p->q_lock);
    ee = p->enc_err;
    xum_mutex_unlock(&p->q_lock);
    return (int64_t)ee;
}

XUM_EXPORT int64_t xum_pvpipe_flush(void *handle) {
    XumPvPipe *p = (XumPvPipe *)handle;
    if (!p) return -1;

    if (!p->dec_flushed) {
        (void)g_av.send_packet(p->dec_ctx, NULL);
        pvpipe_dec_drain(p);
        p->dec_flushed = 1;
    }

    if (p->enc_thread_started && !p->enc_thread_joined) {
        xum_mutex_lock(&p->q_lock);
        p->eof = 1;
        xum_cond_signal(&p->not_empty);
        xum_mutex_unlock(&p->q_lock);
        xum_thread_join(p->enc_thread);
        p->enc_thread_joined = 1;
    }

    if (p->vdat_fp) {
        fflush(p->vdat_fp);
        fclose(p->vdat_fp);
        p->vdat_fp = NULL;
    }
    return (int64_t)p->last_err;
}

XUM_EXPORT int64_t xum_pvpipe_extradata_len(void *handle) {
    XumPvPipe *p = (XumPvPipe *)handle;
    return p ? (int64_t)p->extradata_len : 0;
}

XUM_EXPORT int64_t xum_pvpipe_extradata_copy(void *handle, uint8_t *dst, int64_t cap) {
    XumPvPipe *p = (XumPvPipe *)handle;
    if (!p || !p->extradata || p->extradata_len <= 0 || !dst || cap < p->extradata_len) {
        return -1;
    }
    memcpy(dst, p->extradata, (size_t)p->extradata_len);
    return (int64_t)p->extradata_len;
}

XUM_EXPORT int64_t xum_pvpipe_sample_count(void *handle) {
    XumPvPipe *p = (XumPvPipe *)handle;
    return p ? p->sample_count : 0;
}

XUM_EXPORT int64_t xum_pvpipe_sample_field(void *handle, int64_t idx, int64_t field) {
    XumPvPipe *p = (XumPvPipe *)handle;
    if (!p || !p->samples || idx < 0 || idx >= p->sample_count) return 0;
    XumPvEncSample s = p->samples[idx];
    if (field == 0) return s.offset;
    if (field == 1) return s.size;
    if (field == 2) return s.pts;
    if (field == 3) return s.dts;
    if (field == 4) return s.duration;
    return s.is_key;
}

XUM_EXPORT int64_t xum_pvpipe_stat(void *handle, int64_t key) {
    XumPvPipe *p = (XumPvPipe *)handle;
    if (!p) return 0;
    if (key == 0) return p->decoded_frames;
    if (key == 1) return p->decoded_frames;
    if (key == 2) return p->sample_count;
    if (key == 3) return p->direct_yuv_frames;
    if (key == 4) return p->graded_frames;
    if (key == 5) return p->out_offset;
    if (key == 6) return (int64_t)p->last_err;
    return 0;
}

XUM_EXPORT int64_t xum_pvpipe_encoder_name(void *handle, char *out_buf, int64_t cap) {
    XumPvPipe *p = (XumPvPipe *)handle;
    if (!p || !out_buf || cap <= 0) return -1;
    const char *name = p->enc_name[0] ? p->enc_name : "unknown";
    int n = snprintf(out_buf, (size_t)cap, "%s", name);
    if (n < 0) {
        out_buf[0] = '\0';
        return -1;
    }
    if ((int64_t)n >= cap) return cap - 1;
    return (int64_t)n;
}

XUM_EXPORT void xum_pvpipe_destroy(void *handle) {
    XumPvPipe *p = (XumPvPipe *)handle;
    if (!p) return;

    if (p->enc_thread_started && !p->enc_thread_joined) {
        xum_mutex_lock(&p->q_lock);
        p->stop = 1;
        xum_cond_broadcast(&p->not_empty);
        xum_cond_broadcast(&p->not_full);
        xum_mutex_unlock(&p->q_lock);
        xum_thread_join(p->enc_thread);
        p->enc_thread_joined = 1;
    }

    if (p->vdat_fp) fclose(p->vdat_fp);
    for (int i = 0; i < XUM_PVPIPE_RING_CAP; i++) {
        if (p->slots[i].frame) g_av.av_frame_free(&p->slots[i].frame);
    }
    if (p->dec_pkt) g_av.packet_free(&p->dec_pkt);
    if (p->dec_frame) g_av.av_frame_free(&p->dec_frame);
    if (p->enc_pkt) g_av.packet_free(&p->enc_pkt);
    if (p->dec_ctx) av_free_context_locked(&p->dec_ctx);
    if (p->enc_ctx) av_free_context_locked(&p->enc_ctx);

    xum_cond_destroy(&p->not_full);
    xum_cond_destroy(&p->not_empty);
    xum_mutex_destroy(&p->q_lock);

    free(p->rgb_src);
    free(p->rgb_work);
    free(p->rgb_spatial);
    free(p->uv_u);
    free(p->uv_v);
    free(p->yuv10_buf);
    free(p->extradata);
    free(p->samples);
    free(p->in_timings);
    free(p);
}
