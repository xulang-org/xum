#ifndef XUM_APPLE_INTERNAL_H
#define XUM_APPLE_INTERNAL_H

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <VideoToolbox/VideoToolbox.h>
#import <CoreMedia/CoreMedia.h>
#import <CoreVideo/CoreVideo.h>
#import <CoreGraphics/CoreGraphics.h>
#import <CoreText/CoreText.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>

#define XUM_CODEC_H264   1
#define XUM_CODEC_HEVC   2
#define XUM_CODEC_AV1    3
#define XUM_CODEC_PRORES 6

#define XUM_PIX_NV12 1
#define XUM_PIX_P010 2

typedef struct {
    int64_t offset;
    int64_t size;
    int64_t pts;
    int64_t dts;
    int64_t duration;
    int64_t is_key;
} XumEncodedSample;

typedef struct {
    int32_t src_codec;
    int32_t dst_codec;
    int32_t src_width;
    int32_t src_height;
    int32_t dst_width;
    int32_t dst_height;
    int32_t src_pix_fmt;     // 1=NV12, 2=P010
    int32_t dst_pix_fmt;     // 1=NV12, 2=P010
    int32_t timescale;
    int32_t bitrate_bps;
    int32_t allow_bframes;
    int32_t src_has_bframes;
    int32_t keyframe_interval;
    int32_t dst_primaries;   // CICP: 1=BT709, 9=BT2020
    int32_t dst_transfer;    // CICP: 1=BT709, 16=PQ, 18=HLG
    int32_t dst_matrix;      // CICP: 1=BT709, 9=BT2020_NCL
    int32_t dst_full_range;  // 0=limited, 1=full
    float   quality;         // 0.0 = use bitrate; 0.01..1.0 = VBR quality
    int32_t av1_preset;      // SVT-AV1 preset (0..13, default 8)
    int32_t av1_crf;         // SVT-AV1 CRF (1..63, default 32)
    int32_t av1_lp;          // SVT-AV1 logical processors per worker (0=auto)
    int32_t fps_num;         // Output frame rate numerator (e.g. 60)
    int32_t fps_den;         // Output frame rate denominator (e.g. 1)
    int32_t pad_cfg;
} XumPipeConfig;

typedef struct {
    uint32_t src_w;
    uint32_t src_h;
    uint32_t dst_w;
    uint32_t dst_h;
    float crop_x;
    float crop_y;
    float crop_w;
    float crop_h;
    float exposure;
    float contrast;
    float saturation;
    float gamma;
    float sharpen;
    float vignette;
    float peak_nits;
    float ov_x;
    float ov_y;
    float ov_w;
    float ov_h;
    float ov_opacity;
    uint32_t has_overlay;
    uint32_t src_full_range;
    uint32_t dst_full_range;
    uint32_t has_lut3d;
    float sub_x;
    float sub_y;
    float sub_w;
    float sub_h;
    uint32_t has_sub;
    float blur_radius;
    uint32_t tc_frame_num;
    uint32_t tc_fps;
    float audio_energy;
    float audio_bass;
    uint32_t has_audio_reactive;
    uint32_t pad_u0;
} XumFilterUniforms;

typedef struct {
    CVPixelBufferRef pb;
    int64_t pts;
    int64_t duration;
} ReorderFrame;

typedef int64_t (*fn_av1_avail)(void);
typedef void *(*fn_av1_enc_create)(int64_t, int64_t, int64_t, int64_t, int64_t, int64_t,
                                   int64_t, int64_t, int64_t, int64_t, int64_t,
                                   int64_t, int64_t, int64_t, int64_t,
                                   const char *, char *, int64_t);
typedef int64_t (*fn_av1_enc_feed_nv12)(void *, const uint8_t *, int64_t, const uint8_t *, int64_t, int64_t, int64_t);
typedef int64_t (*fn_av1_enc_feed_p010)(void *, const uint16_t *, int64_t, const uint16_t *, int64_t, int64_t, int64_t);
typedef int64_t (*fn_av1_enc_flush)(void *);
typedef int64_t (*fn_av1_enc_extra_len)(void *);
typedef int64_t (*fn_av1_enc_extra_copy)(void *, uint8_t *, int64_t);
typedef int64_t (*fn_av1_enc_sample_count)(void *);
typedef int64_t (*fn_av1_enc_sample_field)(void *, int64_t, int64_t);
typedef void (*fn_av1_enc_destroy)(void *);
typedef void *(*fn_av1_dec_create)(int64_t);
typedef int64_t (*fn_av1_dec_feed)(void *, const uint8_t *, int64_t);
typedef int64_t (*fn_av1_dec_flush)(void *);
typedef int64_t (*fn_av1_dec_ready)(void *);
typedef int64_t (*fn_av1_dec_pop_y)(void *, uint8_t *, int64_t);
typedef void (*fn_av1_dec_destroy)(void *);

typedef struct {
    int loaded;
    fn_av1_avail enc_avail;
    fn_av1_avail dec_avail;
    fn_av1_enc_create enc_create;
    fn_av1_enc_feed_nv12 enc_feed_nv12;
    fn_av1_enc_feed_p010 enc_feed_p010;
    fn_av1_enc_flush enc_flush;
    fn_av1_enc_extra_len enc_extra_len;
    fn_av1_enc_extra_copy enc_extra_copy;
    fn_av1_enc_sample_count enc_sample_count;
    fn_av1_enc_sample_field enc_sample_field;
    fn_av1_enc_destroy enc_destroy;
    fn_av1_dec_create dec_create;
    fn_av1_dec_feed dec_feed;
    fn_av1_dec_flush dec_flush;
    fn_av1_dec_ready dec_ready;
    fn_av1_dec_pop_y dec_pop_y;
    fn_av1_dec_destroy dec_destroy;
} XumAv1PluginApi;

const XumAv1PluginApi *xum_get_av1_api(void);

uint64_t now_monotonic_ns(void);
CMVideoFormatDescriptionRef make_format_desc(int32_t codec, int32_t w, int32_t h,
                                             const uint8_t *extradata, int32_t extradata_len);
id<MTLComputePipelineState> xum_compile_cached_pso(id<MTLDevice> dev, const char *msl_src,
                                                   int64_t msl_len, const char *fn_name,
                                                   char *err_buf, int64_t err_cap);
id<MTLDevice> xum_shared_mtl_device(void);
int xum_is_pure_sdr_scale_or_passthrough(const XumPipeConfig *cfg,
                                         const XumFilterUniforms *u,
                                         const char *msl,
                                         int64_t msl_len);
CTFontRef xum_cached_ctfont(int bold, CGFloat sz);
id<MTLTexture> render_sub_cue_texture(id<MTLDevice> dev, const char *utf8,
                                      int dst_w, int font_sz, int *out_w, int *out_h,
                                      int *out_anchor);

#endif
