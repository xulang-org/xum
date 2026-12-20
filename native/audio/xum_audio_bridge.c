// Native Audio Bridge for xum (macOS + Linux + Windows):
//   - macOS AudioToolbox native AAC-LC/HE-AAC -> 48kHz Float32 PCM decoder & AAC-LC encoder
//   - Dynamic dlopen/LoadLibrary libopus (BSD-3-Clause) decoder & encoder (zero hard link dep & zero headers!)

#include "../portable/xum_platform.h"

#ifdef __APPLE__
  #include <AudioToolbox/AudioToolbox.h>
#endif

#include <errno.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define XUM_LOAD_SYM(dst_fn, dl_h, sym_name) do { \
    void *xum_sym_p_ = xum_dl_sym((dl_h), (sym_name)); \
    memcpy(&(dst_fn), &xum_sym_p_, sizeof(dst_fn)); \
} while (0)

// Minimal ABI-identical libopus typedefs & constants (zero third-party headers required)
typedef struct OpusEncoder OpusEncoder;
typedef struct OpusDecoder OpusDecoder;
typedef int32_t opus_int32;

#define OPUS_OK                    0
#define OPUS_APPLICATION_AUDIO     2049
#define OPUS_SET_BITRATE_REQUEST   4002
#define OPUS_GET_LOOKAHEAD_REQUEST 4027

// Codec IDs matching xum core/media
#define XUM_ACODEC_AAC    20
#define XUM_ACODEC_OPUS   21
#define XUM_ACODEC_MP3    22
#define XUM_ACODEC_FLAC   23
#define XUM_ACODEC_VORBIS 24
#define XUM_ACODEC_ALAC   25
#define XUM_ACODEC_AC3    27
#define XUM_ACODEC_EAC3   28

// ===================== Dynamic dlopen libopus =====================

typedef OpusEncoder *(*fn_opus_enc_create)(opus_int32, int, int, int *);
typedef opus_int32 (*fn_opus_encode_float)(OpusEncoder *, const float *, int, unsigned char *, opus_int32);
typedef int (*fn_opus_enc_ctl)(OpusEncoder *, int, ...);
typedef void (*fn_opus_enc_destroy)(OpusEncoder *);
typedef OpusDecoder *(*fn_opus_dec_create)(opus_int32, int, int *);
typedef int (*fn_opus_decode_float)(OpusDecoder *, const unsigned char *, opus_int32, float *, int, int);
typedef void (*fn_opus_dec_destroy)(OpusDecoder *);

typedef struct {
    int loaded;
    fn_opus_enc_create enc_create;
    fn_opus_encode_float encode_float;
    fn_opus_enc_ctl enc_ctl;
    fn_opus_enc_destroy enc_destroy;
    fn_opus_dec_create dec_create;
    fn_opus_decode_float decode_float;
    fn_opus_dec_destroy dec_destroy;
} OpusApi;

static OpusApi g_opus;
static xum_once_t g_opus_once = XUM_ONCE_INIT;

static void load_opus_once(void) {
    static const char *const kCands[] = {
    #if XUM_OS_WINDOWS
        "opus.dll",
        "libopus-0.dll",
        "libopus.dll",
    #elif defined(__APPLE__)
        "/opt/homebrew/lib/libopus.dylib",
        "/usr/local/lib/libopus.dylib",
        "libopus.dylib",
    #else
        "libopus.so.0",
        "libopus.so",
    #endif
        NULL
    };
    xum_dl_t h = xum_dl_open_candidates(kCands);
    if (!h) return;
    XUM_LOAD_SYM(g_opus.enc_create, h, "opus_encoder_create");
    XUM_LOAD_SYM(g_opus.encode_float, h, "opus_encode_float");
    XUM_LOAD_SYM(g_opus.enc_ctl, h, "opus_encoder_ctl");
    XUM_LOAD_SYM(g_opus.enc_destroy, h, "opus_encoder_destroy");
    XUM_LOAD_SYM(g_opus.dec_create, h, "opus_decoder_create");
    XUM_LOAD_SYM(g_opus.decode_float, h, "opus_decode_float");
    XUM_LOAD_SYM(g_opus.dec_destroy, h, "opus_decoder_destroy");
    if (g_opus.enc_create && g_opus.encode_float && g_opus.enc_ctl && g_opus.enc_destroy &&
        g_opus.dec_create && g_opus.decode_float && g_opus.dec_destroy) {
        g_opus.loaded = 1;
    } else {
        xum_dl_close(h);
        memset(&g_opus, 0, sizeof(g_opus));
    }
}

XUM_EXPORT int64_t xum_audio_opus_available(void) {
    xum_call_once(&g_opus_once, load_opus_once);
    return g_opus.loaded ? 1 : 0;
}

// ===================== Dynamic dlopen libavcodec + libavutil (3-OS Audio Codecs) =====================

#define XUM_AV_LOG_ERROR 16
#define XUM_AV_CODEC_FLAG_GLOBAL_HEADER (1LL << 22)

#define XUM_AV_SAMPLE_FMT_S16  1
#define XUM_AV_SAMPLE_FMT_S32  2
#define XUM_AV_SAMPLE_FMT_FLT  3
#define XUM_AV_SAMPLE_FMT_S16P 6
#define XUM_AV_SAMPLE_FMT_S32P 7
#define XUM_AV_SAMPLE_FMT_FLTP 8

#define XUM_AVERROR_EAGAIN (-(EAGAIN))
#define XUM_AVERROR_EOF (-((int)'E' | ((int)'O' << 8) | ((int)'F' << 16) | ((int)' ' << 24)))

#define OFF_AV_CODEC_TYPE     16
#define OFF_AV_CODEC_ID       20
#define OFF_AV_PAR_TYPE       0
#define OFF_AV_PAR_ID         4
#define OFF_AV_PAR_EXTRA      16
#define OFF_AV_PAR_EXTRA_SZ   24
#define OFF_AV_PKT_DATA       24
#define OFF_AV_PKT_SIZE       32
#define OFF_AV_FRM_DATA       0
#define OFF_AV_FRM_NB_SAMPLES 112
#define OFF_AV_FRM_FORMAT     116
#define OFF_AV_FRM_PTS        136
#define OFF_AV_OPT_OFFSET     16

static inline int32_t av_rd_i32(const void *base, size_t off) {
    int32_t v = 0;
    memcpy(&v, (const uint8_t *)base + off, sizeof(v));
    return v;
}

static inline void *av_rd_ptr(const void *base, size_t off) {
    void *p = NULL;
    memcpy(&p, (const uint8_t *)base + off, sizeof(p));
    return p;
}

static inline void av_wr_i32(void *base, size_t off, int32_t v) {
    memcpy((uint8_t *)base + off, &v, sizeof(v));
}

static inline void av_wr_i64(void *base, size_t off, int64_t v) {
    memcpy((uint8_t *)base + off, &v, sizeof(v));
}

static inline void av_wr_ptr(void *base, size_t off, const void *p) {
    memcpy((uint8_t *)base + off, &p, sizeof(p));
}

typedef unsigned (*fn_aud_avutil_version)(void);
typedef void (*fn_aud_av_log_set_level)(int level);
typedef void *(*fn_aud_av_malloc)(size_t size);
typedef void *(*fn_aud_av_frame_alloc)(void);
typedef void (*fn_aud_av_frame_free)(void **frame);
typedef void (*fn_aud_av_frame_unref)(void *frame);
typedef int (*fn_aud_av_frame_get_buffer)(void *frame, int align);
typedef int (*fn_aud_av_frame_make_writable)(void *frame);
typedef int (*fn_aud_av_opt_set)(void *obj, const char *name, const char *val, int search_flags);
typedef int (*fn_aud_av_opt_set_int)(void *obj, const char *name, int64_t val, int search_flags);
typedef int (*fn_aud_av_opt_get_int)(void *obj, const char *name, int search_flags, int64_t *out_val);
typedef const void *(*fn_aud_av_opt_find)(void *obj, const char *name, const char *unit, int opt_flags, int search_flags);
typedef void (*fn_aud_av_channel_layout_default)(void *ch_layout, int nb_channels);

typedef const void *(*fn_aud_avcodec_find_by_name)(const char *name);
typedef void *(*fn_aud_avcodec_alloc_context3)(const void *codec);
typedef void (*fn_aud_avcodec_free_context)(void **avctx);
typedef int (*fn_aud_avcodec_open2)(void *avctx, const void *codec, void **options);
typedef void *(*fn_aud_avcodec_parameters_alloc)(void);
typedef void (*fn_aud_avcodec_parameters_free)(void **par);
typedef int (*fn_aud_avcodec_parameters_to_context)(void *codec, const void *par);
typedef int (*fn_aud_avcodec_parameters_from_context)(void *par, const void *codec);
typedef int (*fn_aud_avcodec_send_packet)(void *avctx, const void *avpkt);
typedef int (*fn_aud_avcodec_receive_frame)(void *avctx, void *frame);
typedef int (*fn_aud_avcodec_send_frame)(void *avctx, const void *frame);
typedef int (*fn_aud_avcodec_receive_packet)(void *avctx, void *avpkt);
typedef void *(*fn_aud_av_packet_alloc)(void);
typedef void (*fn_aud_av_packet_free)(void **pkt);
typedef void (*fn_aud_av_packet_unref)(void *pkt);
typedef int (*fn_aud_av_new_packet)(void *pkt, int size);

typedef struct {
    int loaded;
    int32_t ch_off;
    fn_aud_avutil_version avutil_version;
    fn_aud_av_log_set_level av_log_set_level;
    fn_aud_av_malloc av_malloc;
    fn_aud_av_frame_alloc av_frame_alloc;
    fn_aud_av_frame_free av_frame_free;
    fn_aud_av_frame_unref av_frame_unref;
    fn_aud_av_frame_get_buffer av_frame_get_buffer;
    fn_aud_av_frame_make_writable av_frame_make_writable;
    fn_aud_av_opt_set av_opt_set;
    fn_aud_av_opt_set_int av_opt_set_int;
    fn_aud_av_opt_get_int av_opt_get_int;
    fn_aud_av_opt_find av_opt_find;
    fn_aud_av_channel_layout_default av_channel_layout_default;

    fn_aud_avcodec_find_by_name find_decoder_by_name;
    fn_aud_avcodec_find_by_name find_encoder_by_name;
    fn_aud_avcodec_alloc_context3 alloc_context3;
    fn_aud_avcodec_free_context free_context;
    fn_aud_avcodec_open2 open2;
    fn_aud_avcodec_parameters_alloc parameters_alloc;
    fn_aud_avcodec_parameters_free parameters_free;
    fn_aud_avcodec_parameters_to_context parameters_to_context;
    fn_aud_avcodec_parameters_from_context parameters_from_context;
    fn_aud_avcodec_send_packet send_packet;
    fn_aud_avcodec_receive_frame receive_frame;
    fn_aud_avcodec_send_frame send_frame;
    fn_aud_avcodec_receive_packet receive_packet;
    fn_aud_av_packet_alloc packet_alloc;
    fn_aud_av_packet_free packet_free;
    fn_aud_av_packet_unref packet_unref;
    fn_aud_av_new_packet new_packet;
} XumAvAudioApi;

static XumAvAudioApi g_av_aud;
static xum_once_t g_av_aud_once = XUM_ONCE_INIT;

static xum_dl_t aud_open_with_env(const char *env_name, const char *const *cands) {
    const char *ov = getenv(env_name);
    if (ov && ov[0] != '\0') {
        xum_dl_t h = xum_dl_open(ov);
        if (h) return h;
    }
    return xum_dl_open_candidates(cands);
}

static void load_av_aud_once(void) {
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

    xum_dl_t avu = aud_open_with_env("XUM_AVUTIL_LIB", kAvutilCands);
    xum_dl_t avc = aud_open_with_env("XUM_AVCODEC_LIB", kAvcodecCands);
    if (!avu || !avc) {
        if (avc) xum_dl_close(avc);
        if (avu) xum_dl_close(avu);
        return;
    }

    XUM_LOAD_SYM(g_av_aud.avutil_version, avu, "avutil_version");
    XUM_LOAD_SYM(g_av_aud.av_log_set_level, avu, "av_log_set_level");
    XUM_LOAD_SYM(g_av_aud.av_malloc, avu, "av_malloc");
    XUM_LOAD_SYM(g_av_aud.av_frame_alloc, avu, "av_frame_alloc");
    XUM_LOAD_SYM(g_av_aud.av_frame_free, avu, "av_frame_free");
    XUM_LOAD_SYM(g_av_aud.av_frame_unref, avu, "av_frame_unref");
    XUM_LOAD_SYM(g_av_aud.av_frame_get_buffer, avu, "av_frame_get_buffer");
    XUM_LOAD_SYM(g_av_aud.av_frame_make_writable, avu, "av_frame_make_writable");
    XUM_LOAD_SYM(g_av_aud.av_opt_set, avu, "av_opt_set");
    XUM_LOAD_SYM(g_av_aud.av_opt_set_int, avu, "av_opt_set_int");
    XUM_LOAD_SYM(g_av_aud.av_opt_get_int, avu, "av_opt_get_int");
    XUM_LOAD_SYM(g_av_aud.av_opt_find, avu, "av_opt_find");
    XUM_LOAD_SYM(g_av_aud.av_channel_layout_default, avu, "av_channel_layout_default");

    XUM_LOAD_SYM(g_av_aud.find_decoder_by_name, avc, "avcodec_find_decoder_by_name");
    XUM_LOAD_SYM(g_av_aud.find_encoder_by_name, avc, "avcodec_find_encoder_by_name");
    XUM_LOAD_SYM(g_av_aud.alloc_context3, avc, "avcodec_alloc_context3");
    XUM_LOAD_SYM(g_av_aud.free_context, avc, "avcodec_free_context");
    XUM_LOAD_SYM(g_av_aud.open2, avc, "avcodec_open2");
    XUM_LOAD_SYM(g_av_aud.parameters_alloc, avc, "avcodec_parameters_alloc");
    XUM_LOAD_SYM(g_av_aud.parameters_free, avc, "avcodec_parameters_free");
    XUM_LOAD_SYM(g_av_aud.parameters_to_context, avc, "avcodec_parameters_to_context");
    XUM_LOAD_SYM(g_av_aud.parameters_from_context, avc, "avcodec_parameters_from_context");
    XUM_LOAD_SYM(g_av_aud.send_packet, avc, "avcodec_send_packet");
    XUM_LOAD_SYM(g_av_aud.receive_frame, avc, "avcodec_receive_frame");
    XUM_LOAD_SYM(g_av_aud.send_frame, avc, "avcodec_send_frame");
    XUM_LOAD_SYM(g_av_aud.receive_packet, avc, "avcodec_receive_packet");
    XUM_LOAD_SYM(g_av_aud.packet_alloc, avc, "av_packet_alloc");
    XUM_LOAD_SYM(g_av_aud.packet_free, avc, "av_packet_free");
    XUM_LOAD_SYM(g_av_aud.packet_unref, avc, "av_packet_unref");
    XUM_LOAD_SYM(g_av_aud.new_packet, avc, "av_new_packet");

    if (g_av_aud.avutil_version && g_av_aud.av_log_set_level && g_av_aud.av_malloc &&
        g_av_aud.av_frame_alloc && g_av_aud.av_frame_free && g_av_aud.av_frame_unref &&
        g_av_aud.av_frame_get_buffer && g_av_aud.av_frame_make_writable &&
        g_av_aud.av_opt_set && g_av_aud.av_opt_set_int && g_av_aud.av_opt_get_int &&
        g_av_aud.av_opt_find && g_av_aud.av_channel_layout_default &&
        g_av_aud.find_decoder_by_name && g_av_aud.find_encoder_by_name &&
        g_av_aud.alloc_context3 && g_av_aud.free_context && g_av_aud.open2 &&
        g_av_aud.parameters_alloc && g_av_aud.parameters_free &&
        g_av_aud.parameters_to_context && g_av_aud.parameters_from_context &&
        g_av_aud.send_packet && g_av_aud.receive_frame &&
        g_av_aud.send_frame && g_av_aud.receive_packet &&
        g_av_aud.packet_alloc && g_av_aud.packet_free &&
        g_av_aud.packet_unref && g_av_aud.new_packet) {
        unsigned ver_maj = g_av_aud.avutil_version() >> 16;
        g_av_aud.ch_off = (ver_maj == 58u) ? 376 : (ver_maj == 59u ? 400 : 384);
        g_av_aud.av_log_set_level(XUM_AV_LOG_ERROR);
        g_av_aud.loaded = 1;
    } else {
        xum_dl_close(avc);
        xum_dl_close(avu);
        memset(&g_av_aud, 0, sizeof(g_av_aud));
    }
}

#ifdef __APPLE__
static xum_once_t g_at_fp_once = XUM_ONCE_INIT;
static int g_at_force_portable = 0;
static void init_at_force_portable(void) {
    const char *fp = getenv("XUM_FORCE_PORTABLE");
    g_at_force_portable = (fp && fp[0] == '1') ? 1 : 0;
}
static int at_is_forced_portable(void) {
    xum_call_once(&g_at_fp_once, init_at_force_portable);
    return g_at_force_portable;
}
#endif

static void fmt_ch_layout_str(int ch, char *buf, size_t cap) {
    if (ch == 1) snprintf(buf, cap, "mono");
    else if (ch == 2) snprintf(buf, cap, "stereo");
    else snprintf(buf, cap, "%dc", ch);
}

// ===================== Audio Decoder (AudioToolbox / libavcodec + dlopen Opus) =====================

typedef struct {
    int32_t codec;
    int32_t out_sr;
    int32_t channels;

#ifdef __APPLE__
    // AudioToolbox AAC decoder
    AudioConverterRef conv;
    const uint8_t *cur_pkt;
    UInt32 cur_pkt_len;
    AudioStreamPacketDescription cur_desc;
    int pkt_consumed;
#endif
    // Dynamic libavcodec audio decoder (all OSes)
    void *av_ctx;
    void *av_pkt;
    void *av_frame;
    int32_t src_sr;
    int32_t actual_sr;
    int av_flushing;
    float *resample_tmp;
    int32_t resample_cap;
    float *dec_scratch;
    int64_t dec_scratch_cap;
    float *pcm_pend;
    int64_t pcm_pend_len;
    int64_t pcm_pend_off;
    int64_t pcm_pend_cap;

    // libopus decoder
    OpusDecoder *opus_dec;
} XumAudioDecoder;

#ifdef __APPLE__
static OSStatus aac_input_proc(AudioConverterRef inConv, UInt32 *ioNumPackets,
                               AudioBufferList *ioData,
                               AudioStreamPacketDescription **outDataPacketDesc,
                               void *inUserData) {
    (void)inConv;
    XumAudioDecoder *d = (XumAudioDecoder *)inUserData;
    if (!d || d->pkt_consumed || !d->cur_pkt || d->cur_pkt_len == 0) {
        *ioNumPackets = 0;
        return 1; // end of current packet
    }
    d->pkt_consumed = 1;
    *ioNumPackets = 1;
    ioData->mBuffers[0].mNumberChannels = (UInt32)d->channels;
    ioData->mBuffers[0].mDataByteSize = d->cur_pkt_len;
    ioData->mBuffers[0].mData = (void *)d->cur_pkt;
    if (outDataPacketDesc) {
        d->cur_desc.mStartOffset = 0;
        d->cur_desc.mVariableFramesInPacket = 0;
        d->cur_desc.mDataByteSize = d->cur_pkt_len;
        *outDataPacketDesc = &d->cur_desc;
    }
    return noErr;
}
#endif

XUM_EXPORT void *xum_adec_create(int64_t codec, int64_t src_sr, int64_t channels,
                                 const uint8_t *extradata, int64_t extra_len) {
    int ch = (channels > 0 && channels <= 8) ? (int)channels : 2;
    int out_sr = 48000;

    if (codec == XUM_ACODEC_OPUS) {
        xum_call_once(&g_opus_once, load_opus_once);
        if (!g_opus.loaded) return NULL;
        int err = 0;
        OpusDecoder *od = g_opus.dec_create(out_sr, ch, &err);
        if (!od || err != OPUS_OK) return NULL;
        XumAudioDecoder *d = (XumAudioDecoder *)calloc(1, sizeof(XumAudioDecoder));
        if (!d) { g_opus.dec_destroy(od); return NULL; }
        d->codec = XUM_ACODEC_OPUS;
        d->out_sr = out_sr;
        d->channels = ch;
        d->opus_dec = od;
        return (void *)d;
    }

    if (codec == XUM_ACODEC_AAC) {
#ifdef __APPLE__
        if (!at_is_forced_portable()) {
        XumAudioDecoder *d = (XumAudioDecoder *)calloc(1, sizeof(XumAudioDecoder));
        if (!d) return NULL;
        d->codec = XUM_ACODEC_AAC;
        d->out_sr = out_sr;
        d->channels = ch;

        AudioStreamBasicDescription inDesc;
        memset(&inDesc, 0, sizeof(inDesc));
        inDesc.mFormatID = kAudioFormatMPEG4AAC;
        inDesc.mSampleRate = (src_sr > 0) ? (Float64)src_sr : 48000.0;
        inDesc.mChannelsPerFrame = (UInt32)ch;
        inDesc.mFramesPerPacket = 1024;

        AudioStreamBasicDescription outDesc;
        memset(&outDesc, 0, sizeof(outDesc));
        outDesc.mFormatID = kAudioFormatLinearPCM;
        outDesc.mFormatFlags = kAudioFormatFlagIsFloat | kAudioFormatFlagIsPacked;
        outDesc.mSampleRate = (Float64)out_sr;
        outDesc.mChannelsPerFrame = (UInt32)ch;
        outDesc.mBitsPerChannel = 32;
        outDesc.mBytesPerFrame = (UInt32)(ch * 4);
        outDesc.mFramesPerPacket = 1;
        outDesc.mBytesPerPacket = outDesc.mBytesPerFrame;

        OSStatus st = AudioConverterNew(&inDesc, &outDesc, &d->conv);
        if (st == noErr && d->conv) {
            if (extradata && extra_len > 0) {
                if (extra_len <= 16 && extradata[0] != 0x03) {
                    // Wrap raw AudioSpecificConfig into an ISO 14496-1 ES_Descriptor magic cookie for AudioToolbox
                    uint8_t esds[64];
                    int n = (int)extra_len;
                    int d5_len = 2 + n;
                    int d4_len = 2 + 13 + d5_len;
                    int d3_body = 3 + d4_len + 3;
                    int pos = 0;
                    esds[pos++] = 0x03; esds[pos++] = (uint8_t)d3_body;
                    esds[pos++] = 0x00; esds[pos++] = 0x01; esds[pos++] = 0x00;
                    esds[pos++] = 0x04; esds[pos++] = (uint8_t)(13 + d5_len);
                    esds[pos++] = 0x40; esds[pos++] = 0x15;
                    esds[pos++] = 0x00; esds[pos++] = 0x00; esds[pos++] = 0x00;
                    esds[pos++] = 0x00; esds[pos++] = 0x02; esds[pos++] = 0xEE; esds[pos++] = 0x00;
                    esds[pos++] = 0x00; esds[pos++] = 0x01; esds[pos++] = 0xF4; esds[pos++] = 0x00;
                    esds[pos++] = 0x05; esds[pos++] = (uint8_t)n;
                    memcpy(esds + pos, extradata, (size_t)n); pos += n;
                    esds[pos++] = 0x06; esds[pos++] = 0x01; esds[pos++] = 0x02;
                    AudioConverterSetProperty(d->conv, kAudioConverterDecompressionMagicCookie,
                                              (UInt32)pos, esds);
                } else {
                    AudioConverterSetProperty(d->conv, kAudioConverterDecompressionMagicCookie,
                                              (UInt32)extra_len, extradata);
                }
            }
            return (void *)d;
        }
        free(d);
        /* AudioToolbox unavailable for this stream: fall through to libavcodec without poisoning global state */
        }
#endif
    }

    {
        xum_call_once(&g_av_aud_once, load_av_aud_once);
        if (!g_av_aud.loaded) return NULL;
        const void *avc = NULL;
        if (codec == XUM_ACODEC_AAC) {
            avc = g_av_aud.find_decoder_by_name("aac");
        } else if (codec == XUM_ACODEC_MP3) {
            avc = g_av_aud.find_decoder_by_name("mp3float");
            if (!avc) avc = g_av_aud.find_decoder_by_name("mp3");
        } else if (codec == XUM_ACODEC_FLAC) {
            avc = g_av_aud.find_decoder_by_name("flac");
        } else if (codec == XUM_ACODEC_VORBIS) {
            avc = g_av_aud.find_decoder_by_name("vorbis");
        } else if (codec == XUM_ACODEC_ALAC) {
            avc = g_av_aud.find_decoder_by_name("alac");
        } else if (codec == XUM_ACODEC_AC3) {
            avc = g_av_aud.find_decoder_by_name("ac3");
        } else if (codec == XUM_ACODEC_EAC3) {
            avc = g_av_aud.find_decoder_by_name("eac3");
        }
        if (!avc) return NULL;
        void *ctx = g_av_aud.alloc_context3(avc);
        if (!ctx) return NULL;

        // Normalize FLAC (34B STREAMINFO) & ALAC (36B alac atom) extradata from MP4/MKV containers
        uint8_t norm_ed[64];
        const uint8_t *use_ed = extradata;
        int64_t use_len = extra_len;
        if (codec == XUM_ACODEC_FLAC && extradata && extra_len > 34) {
            if (extra_len == 42 || extra_len == 38) {
                use_ed = extradata + (extra_len - 34);
                use_len = 34;
            }
        } else if (codec == XUM_ACODEC_ALAC && extradata) {
            if (extra_len == 24) {
                memset(norm_ed, 0, 12);
                norm_ed[3] = 36;
                norm_ed[4] = 'a'; norm_ed[5] = 'l'; norm_ed[6] = 'a'; norm_ed[7] = 'c';
                memcpy(norm_ed + 12, extradata, 24);
                use_ed = norm_ed;
                use_len = 36;
            } else if (extra_len == 28) {
                norm_ed[0] = 0; norm_ed[1] = 0; norm_ed[2] = 0; norm_ed[3] = 36;
                norm_ed[4] = 'a'; norm_ed[5] = 'l'; norm_ed[6] = 'a'; norm_ed[7] = 'c';
                memcpy(norm_ed + 8, extradata, 28);
                use_ed = norm_ed;
                use_len = 36;
            }
        }

        if (use_ed && use_len > 0) {
            void *par = g_av_aud.parameters_alloc();
            if (!par) {
                g_av_aud.free_context(&ctx);
                return NULL;
            }
            int32_t av_ctype = av_rd_i32(avc, OFF_AV_CODEC_TYPE);
            int32_t av_cid = av_rd_i32(avc, OFF_AV_CODEC_ID);
            av_wr_i32(par, OFF_AV_PAR_TYPE, av_ctype);
            av_wr_i32(par, OFF_AV_PAR_ID, av_cid);
            uint8_t *ed = (uint8_t *)g_av_aud.av_malloc((size_t)use_len + 64u);
            if (!ed) {
                g_av_aud.parameters_free(&par);
                g_av_aud.free_context(&ctx);
                return NULL;
            }
            memcpy(ed, use_ed, (size_t)use_len);
            memset(ed + use_len, 0, 64);
            av_wr_ptr(par, OFF_AV_PAR_EXTRA, ed);
            av_wr_i32(par, OFF_AV_PAR_EXTRA_SZ, (int32_t)use_len);
            int pr = g_av_aud.parameters_to_context(ctx, par);
            g_av_aud.parameters_free(&par);
            if (pr < 0) {
                g_av_aud.free_context(&ctx);
                return NULL;
            }
        }
        if (src_sr > 0) {
            (void)g_av_aud.av_opt_set_int(ctx, "ar", src_sr, 0);
        }
        {
            char ch_str[16];
            fmt_ch_layout_str(ch, ch_str, sizeof(ch_str));
            (void)g_av_aud.av_opt_set(ctx, "ch_layout", ch_str, 0);
        }
        if (g_av_aud.open2(ctx, avc, NULL) < 0) {
            g_av_aud.free_context(&ctx);
            return NULL;
        }
        void *pkt = g_av_aud.packet_alloc();
        void *frm = g_av_aud.av_frame_alloc();
        XumAudioDecoder *d = (XumAudioDecoder *)calloc(1, sizeof(XumAudioDecoder));
        if (!pkt || !frm || !d) {
            if (pkt) g_av_aud.packet_free(&pkt);
            if (frm) g_av_aud.av_frame_free(&frm);
            free(d);
            g_av_aud.free_context(&ctx);
            return NULL;
        }
        d->codec = (int32_t)codec;
        d->out_sr = out_sr;
        d->channels = ch;
        d->av_ctx = ctx;
        d->av_pkt = pkt;
        d->av_frame = frm;
        d->src_sr = (src_sr > 0) ? (int32_t)src_sr : out_sr;
        return (void *)d;
    }
}

static int64_t adec_pend_pop(XumAudioDecoder *d, float *dst_inter, int64_t max_frames) {
    if (!d || !dst_inter || max_frames <= 0 || d->pcm_pend_off >= d->pcm_pend_len) return 0;
    int64_t avail = d->pcm_pend_len - d->pcm_pend_off;
    int64_t take = (avail < max_frames) ? avail : max_frames;
    memcpy(dst_inter,
           d->pcm_pend + (size_t)(d->pcm_pend_off * d->channels),
           (size_t)(take * d->channels) * sizeof(float));
    d->pcm_pend_off += take;
    if (d->pcm_pend_off >= d->pcm_pend_len) {
        d->pcm_pend_off = 0;
        d->pcm_pend_len = 0;
    }
    return take;
}

static void adec_pend_push(XumAudioDecoder *d, const float *src_inter, int64_t n_frames) {
    if (!d || !src_inter || n_frames <= 0) return;
    if (d->pcm_pend_off > 0) {
        int64_t rem = d->pcm_pend_len - d->pcm_pend_off;
        if (rem > 0) {
            memmove(d->pcm_pend,
                    d->pcm_pend + (size_t)(d->pcm_pend_off * d->channels),
                    (size_t)(rem * d->channels) * sizeof(float));
        }
        d->pcm_pend_len = rem;
        d->pcm_pend_off = 0;
    }
    int64_t need_floats = (d->pcm_pend_len + n_frames) * d->channels;
    if (need_floats > d->pcm_pend_cap) {
        int64_t ncap = (d->pcm_pend_cap == 0) ? 8192 : d->pcm_pend_cap;
        while (ncap < need_floats) ncap *= 2;
        float *np = (float *)realloc(d->pcm_pend, (size_t)ncap * sizeof(float));
        if (!np) return;
        d->pcm_pend = np;
        d->pcm_pend_cap = ncap;
    }
    memcpy(d->pcm_pend + (size_t)(d->pcm_pend_len * d->channels),
           src_inter,
           (size_t)(n_frames * d->channels) * sizeof(float));
    d->pcm_pend_len += n_frames;
}

static int64_t adec_copy_frame_f32(XumAudioDecoder *d, void *frame, float *dst_inter, int64_t cap_frames) {
    int32_t nb = av_rd_i32(frame, OFF_AV_FRM_NB_SAMPLES);
    int32_t fmt = av_rd_i32(frame, OFF_AV_FRM_FORMAT);
    if (nb <= 0) return 0;

    int64_t actual_sr = d->actual_sr;
    if (actual_sr <= 0) {
        if (g_av_aud.av_opt_get_int(d->av_ctx, "ar", 0, &actual_sr) != 0 || actual_sr <= 0) {
            actual_sr = d->src_sr;
        }
        if (actual_sr <= 0) actual_sr = 48000;
        d->actual_sr = (int32_t)actual_sr;
    }

    int32_t actual_ch = av_rd_i32(frame, (size_t)g_av_aud.ch_off + 4u);
    if (actual_ch <= 0 || actual_ch > 64) actual_ch = d->channels;

    int need_resample = (actual_sr != d->out_sr);
    int32_t ch = d->channels;
    int use_direct = (!need_resample && dst_inter != NULL && cap_frames >= nb);

    float *inter = dst_inter;
    if (!use_direct) {
        int32_t need_floats = nb * ch;
        if (need_floats > d->resample_cap) {
            float *nt = (float *)realloc(d->resample_tmp, (size_t)need_floats * sizeof(float));
            if (!nt) return 0;
            d->resample_tmp = nt;
            d->resample_cap = need_floats;
        }
        inter = d->resample_tmp;
    }

    if (fmt == XUM_AV_SAMPLE_FMT_FLTP) {
        for (int32_t c = 0; c < ch; c++) {
            int32_t pc = (c < actual_ch && c < 8) ? c : 0;
            const float *pl = (const float *)av_rd_ptr(frame, OFF_AV_FRM_DATA + (size_t)pc * sizeof(void *));
            if (!pl) pl = (const float *)av_rd_ptr(frame, OFF_AV_FRM_DATA);
            if (!pl) return 0;
            for (int64_t i = 0; i < nb; i++) {
                inter[i * ch + c] = pl[i];
            }
        }
    } else if (fmt == XUM_AV_SAMPLE_FMT_FLT) {
        const float *src = (const float *)av_rd_ptr(frame, OFF_AV_FRM_DATA);
        if (!src) return 0;
        if (actual_ch == ch) {
            memcpy(inter, src, (size_t)(nb * ch) * sizeof(float));
        } else {
            for (int64_t i = 0; i < nb; i++) {
                for (int32_t c = 0; c < ch; c++) {
                    int32_t sc = (c < actual_ch) ? c : (actual_ch - 1);
                    inter[i * ch + c] = src[i * actual_ch + sc];
                }
            }
        }
    } else if (fmt == XUM_AV_SAMPLE_FMT_S16P) {
        const float scale = 1.0f / 32768.0f;
        for (int32_t c = 0; c < ch; c++) {
            int32_t pc = (c < actual_ch && c < 8) ? c : 0;
            const int16_t *pl = (const int16_t *)av_rd_ptr(frame, OFF_AV_FRM_DATA + (size_t)pc * sizeof(void *));
            if (!pl) pl = (const int16_t *)av_rd_ptr(frame, OFF_AV_FRM_DATA);
            if (!pl) return 0;
            for (int64_t i = 0; i < nb; i++) {
                inter[i * ch + c] = (float)pl[i] * scale;
            }
        }
    } else if (fmt == XUM_AV_SAMPLE_FMT_S16) {
        const int16_t *src = (const int16_t *)av_rd_ptr(frame, OFF_AV_FRM_DATA);
        if (!src) return 0;
        const float scale = 1.0f / 32768.0f;
        if (actual_ch == ch) {
            for (int64_t i = 0; i < (int64_t)nb * ch; i++) {
                inter[i] = (float)src[i] * scale;
            }
        } else {
            for (int64_t i = 0; i < nb; i++) {
                for (int32_t c = 0; c < ch; c++) {
                    int32_t sc = (c < actual_ch) ? c : (actual_ch - 1);
                    inter[i * ch + c] = (float)src[i * actual_ch + sc] * scale;
                }
            }
        }
    } else if (fmt == XUM_AV_SAMPLE_FMT_S32P) {
        const float scale = 1.0f / 2147483648.0f;
        for (int32_t c = 0; c < ch; c++) {
            int32_t pc = (c < actual_ch && c < 8) ? c : 0;
            const int32_t *pl = (const int32_t *)av_rd_ptr(frame, OFF_AV_FRM_DATA + (size_t)pc * sizeof(void *));
            if (!pl) pl = (const int32_t *)av_rd_ptr(frame, OFF_AV_FRM_DATA);
            if (!pl) return 0;
            for (int64_t i = 0; i < nb; i++) {
                inter[i * ch + c] = (float)pl[i] * scale;
            }
        }
    } else if (fmt == XUM_AV_SAMPLE_FMT_S32) {
        const int32_t *src = (const int32_t *)av_rd_ptr(frame, OFF_AV_FRM_DATA);
        if (!src) return 0;
        const float scale = 1.0f / 2147483648.0f;
        if (actual_ch == ch) {
            for (int64_t i = 0; i < (int64_t)nb * ch; i++) {
                inter[i] = (float)src[i] * scale;
            }
        } else {
            for (int64_t i = 0; i < nb; i++) {
                for (int32_t c = 0; c < ch; c++) {
                    int32_t sc = (c < actual_ch) ? c : (actual_ch - 1);
                    inter[i * ch + c] = (float)src[i * actual_ch + sc] * scale;
                }
            }
        }
    } else {
        return 0;
    }

    if (!need_resample) {
        if (use_direct) return nb;
        int64_t take = (dst_inter && cap_frames > 0) ? ((nb < cap_frames) ? nb : cap_frames) : 0;
        if (take > 0) {
            memcpy(dst_inter, inter, (size_t)(take * ch) * sizeof(float));
        }
        if (nb > take) {
            adec_pend_push(d, inter + (size_t)(take * ch), nb - take);
        }
        return take;
    }

    int64_t out_n = (int64_t)((double)nb * (double)d->out_sr / (double)actual_sr + 0.5);
    if (out_n <= 0) return 0;
    float *rs_dst = (dst_inter && cap_frames >= out_n) ? dst_inter : NULL;
    if (!rs_dst) {
        int64_t need_rs = out_n * ch;
        if (need_rs > d->dec_scratch_cap) {
            float *ns = (float *)realloc(d->dec_scratch, (size_t)need_rs * sizeof(float));
            if (!ns) return 0;
            d->dec_scratch = ns;
            d->dec_scratch_cap = need_rs;
        }
        rs_dst = d->dec_scratch;
    }
    double step = (double)actual_sr / (double)d->out_sr;
    for (int64_t i = 0; i < out_n; i++) {
        double pos = (double)i * step;
        int64_t i0 = (int64_t)pos;
        if (i0 >= nb - 1) i0 = nb - 1;
        int64_t i1 = (i0 + 1 < nb) ? (i0 + 1) : i0;
        float frac = (float)(pos - (double)i0);
        for (int32_t c = 0; c < ch; c++) {
            float v0 = inter[i0 * ch + c];
            float v1 = inter[i1 * ch + c];
            rs_dst[i * ch + c] = v0 + (v1 - v0) * frac;
        }
    }
    if (rs_dst == dst_inter) return out_n;
    int64_t take = (dst_inter && cap_frames > 0) ? ((out_n < cap_frames) ? out_n : cap_frames) : 0;
    if (take > 0) {
        memcpy(dst_inter, rs_dst, (size_t)(take * ch) * sizeof(float));
    }
    if (out_n > take) {
        adec_pend_push(d, rs_dst + (size_t)(take * ch), out_n - take);
    }
    return take;
}

XUM_EXPORT int64_t xum_adec_decode(void *handle, const uint8_t *pkt, int64_t pkt_len,
                                   float *out_f32, int64_t max_frames) {
    XumAudioDecoder *d = (XumAudioDecoder *)handle;
    if (!d || !out_f32 || max_frames <= 0) return 0;

    if (d->codec == XUM_ACODEC_OPUS) {
        if (!pkt || pkt_len <= 0 || pkt_len > (int64_t)INT32_MAX) return 0;
        int n = g_opus.decode_float(d->opus_dec, pkt, (opus_int32)pkt_len, out_f32, (int)max_frames, 0);
        return (n > 0) ? (int64_t)n : 0;
    }

#ifdef __APPLE__
    if (d->codec == XUM_ACODEC_AAC && d->conv) {
        if (!pkt || pkt_len <= 0 || pkt_len > (int64_t)UINT32_MAX) return 0;
        d->cur_pkt = pkt;
        d->cur_pkt_len = (UInt32)pkt_len;
        d->pkt_consumed = 0;

        int64_t total_frames = 0;
        while (total_frames < max_frames) {
            UInt32 req = (UInt32)(max_frames - total_frames);
            AudioBufferList abl;
            abl.mNumberBuffers = 1;
            abl.mBuffers[0].mNumberChannels = (UInt32)d->channels;
            abl.mBuffers[0].mDataByteSize = req * (UInt32)(d->channels * 4);
            abl.mBuffers[0].mData = out_f32 + total_frames * d->channels;
            OSStatus st = AudioConverterFillComplexBuffer(d->conv, aac_input_proc, d, &req, &abl, NULL);
            if (req > 0) total_frames += (int64_t)req;
            if (st != noErr || req == 0) break;
        }
        return total_frames;
    }
#endif
    if (d->av_ctx) {
        int64_t total_frames = adec_pend_pop(d, out_f32, max_frames);
        if (pkt && pkt_len > 0) {
            if (pkt_len > (int64_t)INT32_MAX) return total_frames;
            if (g_av_aud.new_packet(d->av_pkt, (int)pkt_len) < 0) return total_frames;
            uint8_t *pdata = (uint8_t *)av_rd_ptr(d->av_pkt, OFF_AV_PKT_DATA);
            if (!pdata) {
                g_av_aud.packet_unref(d->av_pkt);
                return total_frames;
            }
            memcpy(pdata, pkt, (size_t)pkt_len);

            int r = g_av_aud.send_packet(d->av_ctx, d->av_pkt);
            if (r == XUM_AVERROR_EAGAIN) {
                while (g_av_aud.receive_frame(d->av_ctx, d->av_frame) == 0) {
                    int64_t rem = (total_frames < max_frames) ? (max_frames - total_frames) : 0;
                    total_frames += adec_copy_frame_f32(
                        d, d->av_frame, (rem > 0) ? (out_f32 + total_frames * d->channels) : NULL, rem);
                    g_av_aud.av_frame_unref(d->av_frame);
                }
                (void)g_av_aud.send_packet(d->av_ctx, d->av_pkt);
            }
            g_av_aud.packet_unref(d->av_pkt);
        } else {
            if (!d->av_flushing) {
                (void)g_av_aud.send_packet(d->av_ctx, NULL);
                d->av_flushing = 1;
            }
        }

        while (g_av_aud.receive_frame(d->av_ctx, d->av_frame) == 0) {
            int64_t rem = (total_frames < max_frames) ? (max_frames - total_frames) : 0;
            total_frames += adec_copy_frame_f32(
                d, d->av_frame, (rem > 0) ? (out_f32 + total_frames * d->channels) : NULL, rem);
            g_av_aud.av_frame_unref(d->av_frame);
        }
        return total_frames;
    }

    return 0;
}

XUM_EXPORT void xum_adec_destroy(void *handle) {
    XumAudioDecoder *d = (XumAudioDecoder *)handle;
    if (!d) return;
#ifdef __APPLE__
    if (d->conv) AudioConverterDispose(d->conv);
#endif
    if (d->av_pkt) g_av_aud.packet_free(&d->av_pkt);
    if (d->av_frame) g_av_aud.av_frame_free(&d->av_frame);
    if (d->av_ctx) g_av_aud.free_context(&d->av_ctx);
    free(d->resample_tmp);
    free(d->dec_scratch);
    free(d->pcm_pend);
    if (d->opus_dec) g_opus.dec_destroy(d->opus_dec);
    free(d);
}

// ===================== Dynamic dlopen libopus Encoder =====================

typedef struct {
    OpusEncoder *enc;
    int32_t sample_rate;
    int32_t channels;
    int32_t preskip;
} XumOpusEncoder;

XUM_EXPORT void *xum_opus_enc_create(int64_t sample_rate, int64_t channels, int64_t bitrate_bps) {
    xum_call_once(&g_opus_once, load_opus_once);
    if (!g_opus.loaded) return NULL;
    int sr = (sample_rate > 0) ? (int)sample_rate : 48000;
    int ch = (channels == 1) ? 1 : 2;
    int err = 0;
    OpusEncoder *enc = g_opus.enc_create(sr, ch, OPUS_APPLICATION_AUDIO, &err);
    if (!enc || err != OPUS_OK) return NULL;
    if (bitrate_bps > 0) {
        g_opus.enc_ctl(enc, OPUS_SET_BITRATE_REQUEST, (opus_int32)bitrate_bps);
    }
    opus_int32 lookahead = 312;
    g_opus.enc_ctl(enc, OPUS_GET_LOOKAHEAD_REQUEST, &lookahead);

    XumOpusEncoder *e = (XumOpusEncoder *)calloc(1, sizeof(XumOpusEncoder));
    if (!e) { g_opus.enc_destroy(enc); return NULL; }
    e->enc = enc;
    e->sample_rate = sr;
    e->channels = ch;
    e->preskip = (int32_t)lookahead;
    return (void *)e;
}

XUM_EXPORT int64_t xum_opus_enc_preskip(void *handle) {
    XumOpusEncoder *e = (XumOpusEncoder *)handle;
    return e ? (int64_t)e->preskip : 312;
}

XUM_EXPORT int64_t xum_opus_enc_encode_f32(void *handle, const float *pcm_f32, int64_t frame_size,
                                           uint8_t *out_pkt, int64_t max_bytes) {
    XumOpusEncoder *e = (XumOpusEncoder *)handle;
    if (!e || !pcm_f32 || !out_pkt || frame_size <= 0 || max_bytes <= 0) return -1;
    opus_int32 n = g_opus.encode_float(e->enc, pcm_f32, (int)frame_size, out_pkt, (opus_int32)max_bytes);
    return (int64_t)n;
}

XUM_EXPORT void xum_opus_enc_destroy(void *handle) {
    XumOpusEncoder *e = (XumOpusEncoder *)handle;
    if (!e) return;
    if (e->enc) g_opus.enc_destroy(e->enc);
    free(e);
}

// ===================== AAC-LC Encoder (macOS AudioToolbox / Non-Apple libavcodec) =====================

static int sr_to_aac_freq_idx(int sr) {
    static const int kRates[13] = {
        96000, 88200, 64000, 48000, 44100, 32000, 24000,
        22050, 16000, 12000, 11025, 8000, 7350
    };
    for (int i = 0; i < 13; i++) {
        if (kRates[i] == sr) return i;
    }
    return 3; // 48000 Hz
}

#ifdef __APPLE__

XUM_EXPORT void *xum_aenc_create(int64_t codec_id, int64_t sample_rate, int64_t channels, int64_t bitrate_bps);
XUM_EXPORT int64_t xum_aenc_extradata_copy(void *handle, uint8_t *dst, int64_t cap);
XUM_EXPORT int64_t xum_aenc_encode_f32(void *handle, const float *pcm_f32, int64_t n_frames, uint8_t *out_pkt, int64_t max_bytes);
XUM_EXPORT void xum_aenc_destroy(void *handle);

typedef struct {
    AudioConverterRef conv;
    void *av_fb;
    int32_t sample_rate;
    int32_t channels;
    const float *cur_pcm;
    UInt32 cur_frames;
    int consumed;
    float *in_buf;
    int64_t in_len;
    int64_t in_off;
    int64_t in_cap;
    int64_t total_fed_frames;
    int flushed_tail;
    uint8_t asc[16];
    int32_t asc_len;
} XumAacEncoder;

static OSStatus aac_enc_input_proc(AudioConverterRef inConv, UInt32 *ioNumPackets,
                                   AudioBufferList *ioData,
                                   AudioStreamPacketDescription **outDataPacketDesc,
                                   void *inUserData) {
    (void)inConv;
    (void)outDataPacketDesc;
    XumAacEncoder *e = (XumAacEncoder *)inUserData;
    if (!e || e->consumed || !e->cur_pcm || e->cur_frames == 0) {
        *ioNumPackets = 0;
        ioData->mBuffers[0].mDataByteSize = 0;
        ioData->mBuffers[0].mData = NULL;
        return 1;
    }
    UInt32 give = e->cur_frames;
    if (*ioNumPackets < give) give = *ioNumPackets;
    *ioNumPackets = give;
    ioData->mBuffers[0].mNumberChannels = (UInt32)e->channels;
    ioData->mBuffers[0].mDataByteSize = give * (UInt32)(e->channels * 4);
    ioData->mBuffers[0].mData = (void *)e->cur_pcm;
    e->cur_pcm += (size_t)give * (size_t)e->channels;
    e->cur_frames -= give;
    if (e->cur_frames == 0) e->consumed = 1;
    return noErr;
}

static int parse_esds_asc(const uint8_t *cookie, size_t len, uint8_t *out_asc, int max_out) {
    // Walk ISO 14496-1 ESDS descriptors looking for tag 0x05 (DecoderSpecificInfo)
    size_t i = 0;
    while (i + 2 < len) {
        uint8_t tag = cookie[i++];
        // Expandable size encoding (up to 4 bytes with MSB continuation)
        size_t sz = 0;
        for (int k = 0; k < 4 && i < len; k++) {
            uint8_t b = cookie[i++];
            sz = (sz << 7) | (b & 0x7F);
            if ((b & 0x80) == 0) break;
        }
        if (tag == 0x03) {
            if (i + 3 > len) break;
            uint8_t fl = cookie[i + 2];
            i += 3;
            if (fl & 0x80) i += 2;
            if (fl & 0x40) { if (i < len) i += 1 + cookie[i]; }
            if (fl & 0x20) i += 2;
        } else if (tag == 0x04) {
            if (i + 13 > len) break;
            i += 13;
        } else if (tag == 0x05) {
            if (sz > 0 && i + sz <= len && (int)sz <= max_out) {
                memcpy(out_asc, cookie + i, sz);
                return (int)sz;
            }
            break;
        } else {
            i += sz;
        }
    }
    return 0;
}

XUM_EXPORT void *xum_aac_enc_create(int64_t sample_rate, int64_t channels, int64_t bitrate_bps) {
    int sr = (sample_rate > 0) ? (int)sample_rate : 48000;
    int ch = (channels == 1) ? 1 : 2;

    AudioStreamBasicDescription inDesc;
    memset(&inDesc, 0, sizeof(inDesc));
    inDesc.mFormatID = kAudioFormatLinearPCM;
    inDesc.mFormatFlags = kAudioFormatFlagIsFloat | kAudioFormatFlagIsPacked;
    inDesc.mSampleRate = (Float64)sr;
    inDesc.mChannelsPerFrame = (UInt32)ch;
    inDesc.mBitsPerChannel = 32;
    inDesc.mBytesPerFrame = (UInt32)(ch * 4);
    inDesc.mFramesPerPacket = 1;
    inDesc.mBytesPerPacket = inDesc.mBytesPerFrame;

    AudioStreamBasicDescription outDesc;
    memset(&outDesc, 0, sizeof(outDesc));
    outDesc.mFormatID = kAudioFormatMPEG4AAC;
    outDesc.mFormatFlags = kMPEG4Object_AAC_LC;
    outDesc.mSampleRate = (Float64)sr;
    outDesc.mChannelsPerFrame = (UInt32)ch;
    outDesc.mFramesPerPacket = 1024;

    AudioConverterRef conv = NULL;
    OSStatus st = at_is_forced_portable() ? -1 : AudioConverterNew(&inDesc, &outDesc, &conv);
    if (st != noErr || !conv) {
        /* AudioToolbox unavailable (headless/CI/sandboxed XPC or unsupported config): fallback to dynamic libavcodec AAC */
        int64_t fb_br = (bitrate_bps > 0) ? bitrate_bps : (ch == 1 ? 96000 : 128000);
        if (ch == 1) {
            if (fb_br < 32000) fb_br = 32000;
            if (fb_br > 192000) fb_br = 192000;
        } else {
            if (fb_br < 64000) fb_br = 64000;
            if (fb_br > 320000) fb_br = 320000;
        }
        void *fb = xum_aenc_create(XUM_ACODEC_AAC, sr, ch, fb_br);
        if (!fb) return NULL;
        XumAacEncoder *e = (XumAacEncoder *)calloc(1, sizeof(XumAacEncoder));
        if (!e) { xum_aenc_destroy(fb); return NULL; }
        e->av_fb = fb;
        e->sample_rate = sr;
        e->channels = ch;
        int64_t n_asc = xum_aenc_extradata_copy(fb, e->asc, 16);
        if (n_asc > 0) {
            e->asc_len = (int32_t)n_asc;
        } else {
            int fi = sr_to_aac_freq_idx(sr);
            uint16_t asc16 = (uint16_t)((2u << 11) | ((uint16_t)(fi & 0xF) << 7) | ((uint16_t)(ch & 0xF) << 3));
            e->asc[0] = (uint8_t)((asc16 >> 8) & 0xFF);
            e->asc[1] = (uint8_t)(asc16 & 0xFF);
            e->asc_len = 2;
        }
        return (void *)e;
    }

    UInt32 br = (bitrate_bps > 0) ? (UInt32)bitrate_bps : (ch == 1 ? 96000u : 128000u);
    if (ch == 1) {
        if (br < 16000u) br = 16000u;
        if (br > 192000u) br = 192000u;
    } else {
        if (br < 32000u) br = 32000u;
        if (br > 320000u) br = 320000u;
    }
    UInt32 br_info_sz = 0;
    if (AudioConverterGetPropertyInfo(conv, kAudioConverterApplicableEncodeBitRates, &br_info_sz, NULL) == noErr &&
        br_info_sz >= sizeof(AudioValueRange)) {
        AudioValueRange *ranges = (AudioValueRange *)malloc(br_info_sz);
        if (ranges) {
            if (AudioConverterGetProperty(conv, kAudioConverterApplicableEncodeBitRates, &br_info_sz, ranges) == noErr) {
                size_t n_ranges = br_info_sz / sizeof(AudioValueRange);
                double target = (double)br;
                double best_dist = -1.0;
                UInt32 best_br = 0;
                for (size_t i = 0; i < n_ranges; i++) {
                    double lo = ranges[i].mMinimum;
                    double hi = ranges[i].mMaximum < lo ? lo : ranges[i].mMaximum;
                    if (hi <= 0.0) continue;
                    double cand = target;
                    if (cand < lo) cand = lo;
                    if (cand > hi) cand = hi;
                    double dist = (cand > target) ? (cand - target) : (target - cand);
                    if (best_dist < 0.0 || dist < best_dist) {
                        best_dist = dist;
                        best_br = (UInt32)(cand + 0.5);
                    }
                }
                if (best_dist >= 0.0 && best_br > 0) br = best_br;
            }
            free(ranges);
        }
    }
    AudioConverterSetProperty(conv, kAudioConverterEncodeBitRate, sizeof(br), &br);

    XumAacEncoder *e = (XumAacEncoder *)calloc(1, sizeof(XumAacEncoder));
    if (!e) { AudioConverterDispose(conv); return NULL; }
    e->conv = conv;
    e->sample_rate = sr;
    e->channels = ch;

    // Extract raw AudioSpecificConfig from AudioToolbox magic cookie (fallback to canonical 2-byte ASC)
    UInt32 cookie_sz = 0;
    if (AudioConverterGetPropertyInfo(conv, kAudioConverterCompressionMagicCookie, &cookie_sz, NULL) == noErr &&
        cookie_sz > 0 && cookie_sz <= 512) {
        uint8_t cookie[512];
        if (AudioConverterGetProperty(conv, kAudioConverterCompressionMagicCookie, &cookie_sz, cookie) == noErr) {
            int n = parse_esds_asc(cookie, (size_t)cookie_sz, e->asc, 16);
            if (n > 0) e->asc_len = n;
        }
    }
    if (e->asc_len <= 0) {
        int fi = sr_to_aac_freq_idx(sr);
        uint16_t asc16 = (uint16_t)((2u << 11) | ((uint16_t)(fi & 0xF) << 7) | ((uint16_t)(ch & 0xF) << 3));
        e->asc[0] = (uint8_t)((asc16 >> 8) & 0xFF);
        e->asc[1] = (uint8_t)(asc16 & 0xFF);
        e->asc_len = 2;
    }
    return (void *)e;
}

XUM_EXPORT int64_t xum_aac_enc_asc_copy(void *handle, uint8_t *dst, int64_t cap) {
    XumAacEncoder *e = (XumAacEncoder *)handle;
    if (!e || e->asc_len <= 0) return 0;
    if (!dst) return (int64_t)e->asc_len;
    if (cap < e->asc_len) return -1;
    memcpy(dst, e->asc, (size_t)e->asc_len);
    return (int64_t)e->asc_len;
}

static int aac_enc_append_pcm(XumAacEncoder *e, const float *pcm, int64_t n_frames, int zero_pad) {
    if (e->in_off > 0) {
        int64_t rem = e->in_len - e->in_off;
        if (rem > 0) {
            memmove(e->in_buf, e->in_buf + (size_t)(e->in_off * e->channels), (size_t)(rem * e->channels) * sizeof(float));
        }
        e->in_len = rem;
        e->in_off = 0;
    }
    if (n_frames <= 0) return 0;
    int64_t need_floats = (e->in_len + n_frames) * (int64_t)e->channels;
    if (need_floats > e->in_cap) {
        int64_t ncap = (e->in_cap == 0) ? (4096 * e->channels) : e->in_cap;
        while (ncap < need_floats) ncap *= 2;
        float *nb = (float *)realloc(e->in_buf, (size_t)ncap * sizeof(float));
        if (!nb) return -1;
        e->in_buf = nb;
        e->in_cap = ncap;
    }
    if (zero_pad || !pcm) {
        memset(e->in_buf + (size_t)(e->in_len * e->channels), 0, (size_t)(n_frames * e->channels) * sizeof(float));
    } else {
        memcpy(e->in_buf + (size_t)(e->in_len * e->channels), pcm, (size_t)(n_frames * e->channels) * sizeof(float));
    }
    e->in_len += n_frames;
    return 0;
}

XUM_EXPORT int64_t xum_aac_enc_encode_f32(void *handle, const float *pcm_f32, int64_t n_frames,
                                          uint8_t *out_pkt, int64_t max_bytes) {
    XumAacEncoder *e = (XumAacEncoder *)handle;
    if (!e || !out_pkt || max_bytes <= 0) return -1;
    if (e->av_fb) {
        return xum_aenc_encode_f32(e->av_fb, pcm_f32, n_frames, out_pkt, max_bytes);
    }
    if (pcm_f32 && n_frames > 0) {
        if (aac_enc_append_pcm(e, pcm_f32, n_frames, 0) != 0) return -2;
        e->total_fed_frames += n_frames;
        e->flushed_tail = 0;
    } else {
        int64_t rem = e->in_len - e->in_off;
        if (rem <= 0) {
            if (e->flushed_tail || e->total_fed_frames <= 0) return 0;
            int64_t pad = 1024 - (e->total_fed_frames % 1024);
            if (pad <= 0) pad = 1024;
            if (aac_enc_append_pcm(e, NULL, pad + 1024, 1) != 0) return -2;
        } else if (rem < 1024) {
            if (aac_enc_append_pcm(e, NULL, 1024 - rem, 1) != 0) return -2;
        }
        e->flushed_tail = 1;
    }
    int64_t avail = e->in_len - e->in_off;
    if (avail <= 0) return 0;

    e->cur_pcm = e->in_buf + (size_t)(e->in_off * e->channels);
    e->cur_frames = (UInt32)avail;
    e->consumed = 0;

    UInt32 num_pkts = 1;
    AudioStreamPacketDescription pkt_desc;
    memset(&pkt_desc, 0, sizeof(pkt_desc));
    AudioBufferList abl;
    abl.mNumberBuffers = 1;
    abl.mBuffers[0].mNumberChannels = (UInt32)e->channels;
    abl.mBuffers[0].mDataByteSize = (UInt32)max_bytes;
    abl.mBuffers[0].mData = out_pkt;

    OSStatus st = AudioConverterFillComplexBuffer(e->conv, aac_enc_input_proc, e, &num_pkts, &abl, &pkt_desc);
    int64_t fed = avail - (int64_t)e->cur_frames;
    if (fed > 0) e->in_off += fed;
    if (e->in_off >= e->in_len) {
        e->in_off = 0;
        e->in_len = 0;
    }
    if (num_pkts == 0 || abl.mBuffers[0].mDataByteSize == 0) {
        if (st == noErr || st == 1) return 0; // encoder priming/buffering
        return -2;
    }
    return (int64_t)abl.mBuffers[0].mDataByteSize;
}

XUM_EXPORT void xum_aac_enc_destroy(void *handle) {
    XumAacEncoder *e = (XumAacEncoder *)handle;
    if (!e) return;
    if (e->av_fb) xum_aenc_destroy(e->av_fb);
    if (e->conv) AudioConverterDispose(e->conv);
    free(e->in_buf);
    free(e);
}

#else

typedef struct {
    void *ctx;
    void *frame;
    void *pkt;
    int32_t sample_rate;
    int32_t channels;
    int32_t frame_size;
    int32_t frame_nb;
    int has_buf;
    int flushing;
    int64_t next_pts;
    uint8_t asc[16];
    int32_t asc_len;
} XumAacEncoder;

XUM_EXPORT void *xum_aac_enc_create(int64_t sample_rate, int64_t channels, int64_t bitrate_bps) {
    xum_call_once(&g_av_aud_once, load_av_aud_once);
    if (!g_av_aud.loaded) return NULL;

    int sr = (sample_rate > 0) ? (int)sample_rate : 48000;
    int ch = (channels == 1) ? 1 : 2;
    int64_t br = (bitrate_bps > 0) ? bitrate_bps : (ch == 1 ? 96000 : 128000);
    if (ch == 1) {
        if (br < 32000) br = 32000;
        if (br > 192000) br = 192000;
    } else {
        if (br < 64000) br = 64000;
        if (br > 320000) br = 320000;
    }

    const void *codec = g_av_aud.find_encoder_by_name("aac");
    if (!codec) return NULL;
    void *ctx = g_av_aud.alloc_context3(codec);
    if (!ctx) return NULL;

    char ch_str[16];
    fmt_ch_layout_str(ch, ch_str, sizeof(ch_str));
    if (g_av_aud.av_opt_set_int(ctx, "ar", sr, 0) < 0 ||
        g_av_aud.av_opt_set(ctx, "ch_layout", ch_str, 0) < 0 ||
        g_av_aud.av_opt_set_int(ctx, "b", br, 0) < 0 ||
        g_av_aud.av_opt_set_int(ctx, "flags", XUM_AV_CODEC_FLAG_GLOBAL_HEADER, 0) < 0) {
        g_av_aud.free_context(&ctx);
        return NULL;
    }
    (void)g_av_aud.av_opt_set(ctx, "aac_coder", "fast", 1); /* AV_OPT_SEARCH_CHILDREN */

    // Locate sample_fmt int32 field between "ar" and "frame_size" offsets (initialized to -1 = NONE)
    const void *o_ar = g_av_aud.av_opt_find(ctx, "ar", NULL, 0, 0);
    const void *o_fs = g_av_aud.av_opt_find(ctx, "frame_size", NULL, 0, 0);
    if (o_ar && o_fs) {
        int32_t off_ar = av_rd_i32(o_ar, OFF_AV_OPT_OFFSET);
        int32_t off_fs = av_rd_i32(o_fs, OFF_AV_OPT_OFFSET);
        if (off_ar >= 0 && off_fs > off_ar && off_fs < 4096) {
            for (int32_t off = off_ar; off < off_fs; off += 4) {
                if (av_rd_i32(ctx, (size_t)off) == -1) {
                    av_wr_i32(ctx, (size_t)off, XUM_AV_SAMPLE_FMT_FLTP);
                    break;
                }
            }
        }
    }

    if (g_av_aud.open2(ctx, codec, NULL) < 0) {
        g_av_aud.free_context(&ctx);
        return NULL;
    }

    int64_t fs_val = 1024;
    if (g_av_aud.av_opt_get_int(ctx, "frame_size", 0, &fs_val) != 0 || fs_val <= 0) {
        fs_val = 1024;
    }

    void *frame = g_av_aud.av_frame_alloc();
    void *pkt = g_av_aud.packet_alloc();
    XumAacEncoder *e = (XumAacEncoder *)calloc(1, sizeof(XumAacEncoder));
    if (!frame || !pkt || !e) {
        if (frame) g_av_aud.av_frame_free(&frame);
        if (pkt) g_av_aud.packet_free(&pkt);
        free(e);
        g_av_aud.free_context(&ctx);
        return NULL;
    }

    e->ctx = ctx;
    e->frame = frame;
    e->pkt = pkt;
    e->sample_rate = sr;
    e->channels = ch;
    e->frame_size = (int32_t)fs_val;

    void *par = g_av_aud.parameters_alloc();
    if (par) {
        if (g_av_aud.parameters_from_context(par, ctx) >= 0) {
            const uint8_t *ed = (const uint8_t *)av_rd_ptr(par, OFF_AV_PAR_EXTRA);
            int32_t ed_sz = av_rd_i32(par, OFF_AV_PAR_EXTRA_SZ);
            if (ed && ed_sz > 0 && ed_sz <= (int32_t)sizeof(e->asc)) {
                memcpy(e->asc, ed, (size_t)ed_sz);
                e->asc_len = ed_sz;
            }
        }
        g_av_aud.parameters_free(&par);
    }
    if (e->asc_len <= 0) {
        int fi = sr_to_aac_freq_idx(sr);
        uint16_t asc16 = (uint16_t)((2u << 11) | ((uint16_t)(fi & 0xF) << 7) | ((uint16_t)(ch & 0xF) << 3));
        e->asc[0] = (uint8_t)((asc16 >> 8) & 0xFF);
        e->asc[1] = (uint8_t)(asc16 & 0xFF);
        e->asc_len = 2;
    }
    return (void *)e;
}

XUM_EXPORT int64_t xum_aac_enc_asc_copy(void *handle, uint8_t *dst, int64_t cap) {
    XumAacEncoder *e = (XumAacEncoder *)handle;
    if (!e || e->asc_len <= 0) return 0;
    if (!dst) return (int64_t)e->asc_len;
    if (cap < e->asc_len) return -1;
    memcpy(dst, e->asc, (size_t)e->asc_len);
    return (int64_t)e->asc_len;
}

XUM_EXPORT int64_t xum_aac_enc_encode_f32(void *handle, const float *pcm_f32, int64_t n_frames,
                                          uint8_t *out_pkt, int64_t max_bytes) {
    XumAacEncoder *e = (XumAacEncoder *)handle;
    if (!e || !out_pkt || max_bytes <= 0) return -1;

    if (!pcm_f32 || n_frames <= 0) {
        if (!e->flushing) {
            (void)g_av_aud.send_frame(e->ctx, NULL);
            e->flushing = 1;
        }
    } else {
        if (e->has_buf && e->frame_nb != (int32_t)n_frames) {
            g_av_aud.av_frame_unref(e->frame);
            e->has_buf = 0;
        }
        if (!e->has_buf) {
            av_wr_i32(e->frame, OFF_AV_FRM_NB_SAMPLES, (int32_t)n_frames);
            av_wr_i32(e->frame, OFF_AV_FRM_FORMAT, XUM_AV_SAMPLE_FMT_FLTP);
            g_av_aud.av_channel_layout_default((uint8_t *)e->frame + g_av_aud.ch_off, e->channels);
            if (g_av_aud.av_frame_get_buffer(e->frame, 0) < 0) return -2;
            e->has_buf = 1;
            e->frame_nb = (int32_t)n_frames;
        } else {
            if (g_av_aud.av_frame_make_writable(e->frame) < 0) return -2;
        }

        if (e->channels == 2) {
            float *dst0 = (float *)av_rd_ptr(e->frame, OFF_AV_FRM_DATA);
            float *dst1 = (float *)av_rd_ptr(e->frame, OFF_AV_FRM_DATA + sizeof(void *));
            if (!dst0 || !dst1) return -2;
            for (int64_t i = 0; i < n_frames; i++) {
                dst0[i] = pcm_f32[i * 2];
                dst1[i] = pcm_f32[i * 2 + 1];
            }
        } else {
            for (int32_t c = 0; c < e->channels; c++) {
                float *dst_c = (float *)av_rd_ptr(e->frame, OFF_AV_FRM_DATA + (size_t)c * sizeof(void *));
                if (!dst_c) return -2;
                for (int64_t i = 0; i < n_frames; i++) {
                    dst_c[i] = pcm_f32[i * e->channels + c];
                }
            }
        }
        av_wr_i64(e->frame, OFF_AV_FRM_PTS, e->next_pts);
        e->next_pts += n_frames;

        int sr = g_av_aud.send_frame(e->ctx, e->frame);
        if (sr == XUM_AVERROR_EAGAIN) {
            int64_t pre_got = -999;
            int rr0 = g_av_aud.receive_packet(e->ctx, e->pkt);
            if (rr0 == 0) {
                const uint8_t *pdata0 = (const uint8_t *)av_rd_ptr(e->pkt, OFF_AV_PKT_DATA);
                int32_t psz0 = av_rd_i32(e->pkt, OFF_AV_PKT_SIZE);
                if (psz0 > max_bytes) {
                    g_av_aud.packet_unref(e->pkt);
                    return -1;
                }
                if (psz0 > 0 && pdata0) memcpy(out_pkt, pdata0, (size_t)psz0);
                g_av_aud.packet_unref(e->pkt);
                pre_got = (int64_t)psz0;
            }
            int sr2 = g_av_aud.send_frame(e->ctx, e->frame);
            if (sr2 < 0 && sr2 != XUM_AVERROR_EAGAIN) return -2;
            if (pre_got >= 0) return pre_got;
        } else if (sr < 0) {
            return -2;
        }
    }

    int rr = g_av_aud.receive_packet(e->ctx, e->pkt);
    if (rr == 0) {
        const uint8_t *pdata = (const uint8_t *)av_rd_ptr(e->pkt, OFF_AV_PKT_DATA);
        int32_t psz = av_rd_i32(e->pkt, OFF_AV_PKT_SIZE);
        if (psz > max_bytes) {
            g_av_aud.packet_unref(e->pkt);
            return -1;
        }
        if (psz > 0 && pdata) {
            memcpy(out_pkt, pdata, (size_t)psz);
        }
        g_av_aud.packet_unref(e->pkt);
        return (int64_t)psz;
    }
    if (rr == XUM_AVERROR_EAGAIN || rr == XUM_AVERROR_EOF) {
        return 0; // encoder priming/buffering or EOS drained
    }
    return -2;
}

XUM_EXPORT void xum_aac_enc_destroy(void *handle) {
    XumAacEncoder *e = (XumAacEncoder *)handle;
    if (!e) return;
    if (e->pkt) g_av_aud.packet_free(&e->pkt);
    if (e->frame) g_av_aud.av_frame_free(&e->frame);
    if (e->ctx) g_av_aud.free_context(&e->ctx);
    free(e);
}

#endif

// ===================== Cross-Platform Generic Audio Encoder (MP3, FLAC, ALAC, AC3, Vorbis, AAC) =====================

typedef struct {
    void *ctx;
    void *frame;
    void *pkt;
    int32_t codec;
    int32_t sample_rate;
    int32_t channels;
    int32_t sample_fmt;
    int32_t frame_size;
    int32_t frame_nb;
    int has_buf;
    int flushing;
    int64_t next_pts;
    uint8_t extradata[4096];
    int32_t extradata_len;
} XumGenericAudioEncoder;

static int16_t clamp_f32_to_s16(float x) {
    float v = x * 32767.0f;
    if (v > 32767.0f) return 32767;
    if (v < -32768.0f) return -32768;
    return (int16_t)v;
}

XUM_EXPORT void *xum_aenc_create(int64_t codec_id, int64_t sample_rate, int64_t channels, int64_t bitrate_bps) {
    xum_call_once(&g_av_aud_once, load_av_aud_once);
    if (!g_av_aud.loaded) return NULL;

    int sr = (sample_rate > 0) ? (int)sample_rate : 48000;
    int ch = (channels > 0 && channels <= 8) ? (int)channels : 2;
    const char *enc_name = NULL;
    int32_t sfmt = XUM_AV_SAMPLE_FMT_FLTP;
    int64_t flags = XUM_AV_CODEC_FLAG_GLOBAL_HEADER;
    int use_bitrate = 1;
    int def_fs = 1024;
    int64_t br = (bitrate_bps > 0) ? bitrate_bps : 192000;

    if (codec_id == XUM_ACODEC_MP3) {
        enc_name = "libmp3lame";
        sfmt = XUM_AV_SAMPLE_FMT_FLTP;
        flags = 0;
        def_fs = 1152;
    } else if (codec_id == XUM_ACODEC_FLAC) {
        enc_name = "flac";
        sfmt = XUM_AV_SAMPLE_FMT_S16;
        flags = XUM_AV_CODEC_FLAG_GLOBAL_HEADER;
        use_bitrate = 0;
        def_fs = 4096;
    } else if (codec_id == XUM_ACODEC_ALAC) {
        enc_name = "alac";
        sfmt = XUM_AV_SAMPLE_FMT_S16P;
        flags = XUM_AV_CODEC_FLAG_GLOBAL_HEADER;
        use_bitrate = 0;
        def_fs = 4096;
    } else if (codec_id == XUM_ACODEC_AC3) {
        enc_name = "ac3";
        sfmt = XUM_AV_SAMPLE_FMT_FLTP;
        flags = 0;
        def_fs = 1536;
    } else if (codec_id == XUM_ACODEC_EAC3) {
        enc_name = "eac3";
        sfmt = XUM_AV_SAMPLE_FMT_FLTP;
        flags = 0;
        def_fs = 1536;
    } else if (codec_id == XUM_ACODEC_VORBIS) {
        enc_name = "libvorbis";
        sfmt = XUM_AV_SAMPLE_FMT_FLTP;
        flags = XUM_AV_CODEC_FLAG_GLOBAL_HEADER;
        def_fs = 1024;
    } else if (codec_id == XUM_ACODEC_AAC) {
        enc_name = "aac";
        sfmt = XUM_AV_SAMPLE_FMT_FLTP;
        flags = XUM_AV_CODEC_FLAG_GLOBAL_HEADER;
        def_fs = 1024;
    } else {
        return NULL;
    }

    const void *codec = g_av_aud.find_encoder_by_name(enc_name);
    if (!codec && codec_id == XUM_ACODEC_MP3) codec = g_av_aud.find_encoder_by_name("mp3");
    if (!codec && codec_id == XUM_ACODEC_VORBIS) codec = g_av_aud.find_encoder_by_name("vorbis");
    if (!codec) return NULL;

    void *ctx = g_av_aud.alloc_context3(codec);
    if (!ctx) return NULL;

    char ch_str[16];
    fmt_ch_layout_str(ch, ch_str, sizeof(ch_str));
    if (g_av_aud.av_opt_set_int(ctx, "ar", sr, 0) < 0 ||
        g_av_aud.av_opt_set(ctx, "ch_layout", ch_str, 0) < 0) {
        g_av_aud.free_context(&ctx);
        return NULL;
    }
    if (use_bitrate) {
        (void)g_av_aud.av_opt_set_int(ctx, "b", br, 0);
    }
    if (flags != 0) {
        (void)g_av_aud.av_opt_set_int(ctx, "flags", flags, 0);
    }
    if (codec_id == XUM_ACODEC_AAC) {
        (void)g_av_aud.av_opt_set(ctx, "aac_coder", "fast", 1); /* AV_OPT_SEARCH_CHILDREN */
    }
    (void)g_av_aud.av_opt_set_int(ctx, "strict", -2, 0);

    const void *o_ar = g_av_aud.av_opt_find(ctx, "ar", NULL, 0, 0);
    const void *o_fs = g_av_aud.av_opt_find(ctx, "frame_size", NULL, 0, 0);
    if (o_ar && o_fs) {
        int32_t off_ar = av_rd_i32(o_ar, OFF_AV_OPT_OFFSET);
        int32_t off_fs = av_rd_i32(o_fs, OFF_AV_OPT_OFFSET);
        if (off_ar >= 0 && off_fs > off_ar && off_fs < 4096) {
            for (int32_t off = off_ar; off < off_fs; off += 4) {
                if (av_rd_i32(ctx, (size_t)off) == -1) {
                    av_wr_i32(ctx, (size_t)off, sfmt);
                    break;
                }
            }
        }
    }

    if (g_av_aud.open2(ctx, codec, NULL) < 0) {
        g_av_aud.free_context(&ctx);
        return NULL;
    }

    int64_t fs_val = def_fs;
    if (g_av_aud.av_opt_get_int(ctx, "frame_size", 0, &fs_val) != 0 || fs_val <= 0) {
        fs_val = def_fs;
    }

    void *frame = g_av_aud.av_frame_alloc();
    void *pkt = g_av_aud.packet_alloc();
    XumGenericAudioEncoder *e = (XumGenericAudioEncoder *)calloc(1, sizeof(XumGenericAudioEncoder));
    if (!frame || !pkt || !e) {
        if (frame) g_av_aud.av_frame_free(&frame);
        if (pkt) g_av_aud.packet_free(&pkt);
        free(e);
        g_av_aud.free_context(&ctx);
        return NULL;
    }

    e->ctx = ctx;
    e->frame = frame;
    e->pkt = pkt;
    e->codec = (int32_t)codec_id;
    e->sample_rate = sr;
    e->channels = ch;
    e->sample_fmt = sfmt;
    e->frame_size = (int32_t)fs_val;

    void *par = g_av_aud.parameters_alloc();
    if (par) {
        if (g_av_aud.parameters_from_context(par, ctx) >= 0) {
            const uint8_t *ed = (const uint8_t *)av_rd_ptr(par, OFF_AV_PAR_EXTRA);
            int32_t ed_sz = av_rd_i32(par, OFF_AV_PAR_EXTRA_SZ);
            if (ed && ed_sz > 0 && ed_sz <= (int32_t)sizeof(e->extradata)) {
                memcpy(e->extradata, ed, (size_t)ed_sz);
                e->extradata_len = ed_sz;
            }
        }
        g_av_aud.parameters_free(&par);
    }
    return (void *)e;
}

XUM_EXPORT int64_t xum_aenc_frame_size(void *handle) {
    XumGenericAudioEncoder *e = (XumGenericAudioEncoder *)handle;
    return e ? (int64_t)e->frame_size : 0;
}

XUM_EXPORT int64_t xum_aenc_extradata_copy(void *handle, uint8_t *dst, int64_t cap) {
    XumGenericAudioEncoder *e = (XumGenericAudioEncoder *)handle;
    if (!e || e->extradata_len <= 0) return 0;
    if (!dst) return (int64_t)e->extradata_len;
    if (cap < e->extradata_len) return -1;
    memcpy(dst, e->extradata, (size_t)e->extradata_len);
    return (int64_t)e->extradata_len;
}

XUM_EXPORT int64_t xum_aenc_encode_f32(void *handle, const float *pcm_f32, int64_t n_frames,
                                       uint8_t *out_pkt, int64_t max_bytes) {
    XumGenericAudioEncoder *e = (XumGenericAudioEncoder *)handle;
    if (!e || !out_pkt || max_bytes <= 0) return -1;

    if (!pcm_f32 || n_frames <= 0) {
        if (!e->flushing) {
            (void)g_av_aud.send_frame(e->ctx, NULL);
            e->flushing = 1;
        }
    } else {
        if (e->has_buf && e->frame_nb != (int32_t)n_frames) {
            g_av_aud.av_frame_unref(e->frame);
            e->has_buf = 0;
        }
        if (!e->has_buf) {
            av_wr_i32(e->frame, OFF_AV_FRM_NB_SAMPLES, (int32_t)n_frames);
            av_wr_i32(e->frame, OFF_AV_FRM_FORMAT, e->sample_fmt);
            g_av_aud.av_channel_layout_default((uint8_t *)e->frame + g_av_aud.ch_off, e->channels);
            if (g_av_aud.av_frame_get_buffer(e->frame, 0) < 0) return -2;
            e->has_buf = 1;
            e->frame_nb = (int32_t)n_frames;
        } else {
            if (g_av_aud.av_frame_make_writable(e->frame) < 0) return -2;
        }

        if (e->sample_fmt == XUM_AV_SAMPLE_FMT_FLTP) {
            if (e->channels == 2) {
                float *dst0 = (float *)av_rd_ptr(e->frame, OFF_AV_FRM_DATA);
                float *dst1 = (float *)av_rd_ptr(e->frame, OFF_AV_FRM_DATA + sizeof(void *));
                if (!dst0 || !dst1) return -2;
                for (int64_t i = 0; i < n_frames; i++) {
                    dst0[i] = pcm_f32[i * 2];
                    dst1[i] = pcm_f32[i * 2 + 1];
                }
            } else {
                for (int32_t c = 0; c < e->channels; c++) {
                    float *dst_c = (float *)av_rd_ptr(e->frame, OFF_AV_FRM_DATA + (size_t)c * sizeof(void *));
                    if (!dst_c) return -2;
                    for (int64_t i = 0; i < n_frames; i++) {
                        dst_c[i] = pcm_f32[i * e->channels + c];
                    }
                }
            }
        } else if (e->sample_fmt == XUM_AV_SAMPLE_FMT_S16P) {
            for (int32_t c = 0; c < e->channels; c++) {
                int16_t *dst_c = (int16_t *)av_rd_ptr(e->frame, OFF_AV_FRM_DATA + (size_t)c * sizeof(void *));
                if (!dst_c) return -2;
                for (int64_t i = 0; i < n_frames; i++) {
                    dst_c[i] = clamp_f32_to_s16(pcm_f32[i * e->channels + c]);
                }
            }
        } else if (e->sample_fmt == XUM_AV_SAMPLE_FMT_S16) {
            int16_t *dst = (int16_t *)av_rd_ptr(e->frame, OFF_AV_FRM_DATA);
            if (!dst) return -2;
            int64_t total = n_frames * (int64_t)e->channels;
            for (int64_t i = 0; i < total; i++) {
                dst[i] = clamp_f32_to_s16(pcm_f32[i]);
            }
        } else {
            return -2;
        }

        av_wr_i64(e->frame, OFF_AV_FRM_PTS, e->next_pts);
        e->next_pts += n_frames;

        int sr = g_av_aud.send_frame(e->ctx, e->frame);
        if (sr == XUM_AVERROR_EAGAIN) {
            int64_t pre_got = -999;
            int rr0 = g_av_aud.receive_packet(e->ctx, e->pkt);
            if (rr0 == 0) {
                const uint8_t *pdata0 = (const uint8_t *)av_rd_ptr(e->pkt, OFF_AV_PKT_DATA);
                int32_t psz0 = av_rd_i32(e->pkt, OFF_AV_PKT_SIZE);
                if (psz0 > max_bytes) {
                    g_av_aud.packet_unref(e->pkt);
                    return -1;
                }
                if (psz0 > 0 && pdata0) memcpy(out_pkt, pdata0, (size_t)psz0);
                g_av_aud.packet_unref(e->pkt);
                pre_got = (int64_t)psz0;
            }
            int sr2 = g_av_aud.send_frame(e->ctx, e->frame);
            if (sr2 < 0 && sr2 != XUM_AVERROR_EAGAIN) return -2;
            if (pre_got >= 0) return pre_got;
        } else if (sr < 0) {
            return -2;
        }
    }

    int rr = g_av_aud.receive_packet(e->ctx, e->pkt);
    if (rr == 0) {
        const uint8_t *pdata = (const uint8_t *)av_rd_ptr(e->pkt, OFF_AV_PKT_DATA);
        int32_t psz = av_rd_i32(e->pkt, OFF_AV_PKT_SIZE);
        if (psz > max_bytes) {
            g_av_aud.packet_unref(e->pkt);
            return -1;
        }
        if (psz > 0 && pdata) {
            memcpy(out_pkt, pdata, (size_t)psz);
        }
        g_av_aud.packet_unref(e->pkt);
        return (int64_t)psz;
    }
    if (rr == XUM_AVERROR_EAGAIN || rr == XUM_AVERROR_EOF) {
        return 0;
    }
    return -2;
}

XUM_EXPORT void xum_aenc_destroy(void *handle) {
    XumGenericAudioEncoder *e = (XumGenericAudioEncoder *)handle;
    if (!e) return;
    if (e->pkt) g_av_aud.packet_free(&e->pkt);
    if (e->frame) g_av_aud.av_frame_free(&e->frame);
    if (e->ctx) g_av_aud.free_context(&e->ctx);
    free(e);
}
