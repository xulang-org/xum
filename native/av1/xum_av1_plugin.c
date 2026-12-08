// Dynamic dlopen/LoadLibrary AV1 Codec Plugin Bridge for xum (SVT-AV1 encoder + dav1d decoder).
// Compiled with ZERO hard link dependency on libSvtAv1Enc or libdav1d; both libraries
// are discovered and loaded lazily at runtime via xum_dl_open (thread-safe xum_call_once).
// Keeps xum core strictly Apache-2.0 clean and portable across macOS, Linux, and Windows.

#include "../portable/xum_platform.h"

#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <svt-av1/EbSvtAv1Enc.h>
#include <dav1d/dav1d.h>

// ===================== Dynamic Symbol Tables =====================

typedef EbErrorType (*fn_svt_init_handle)(EbComponentType **, EbSvtAv1EncConfiguration *);
typedef EbErrorType (*fn_svt_parse_param)(EbSvtAv1EncConfiguration *, const char *, const char *);
typedef EbErrorType (*fn_svt_set_param)(EbComponentType *, EbSvtAv1EncConfiguration *);
typedef EbErrorType (*fn_svt_init)(EbComponentType *);
typedef EbErrorType (*fn_svt_stream_hdr)(EbComponentType *, EbBufferHeaderType **);
typedef EbErrorType (*fn_svt_stream_hdr_rel)(EbBufferHeaderType *);
typedef EbErrorType (*fn_svt_send_pic)(EbComponentType *, EbBufferHeaderType *);
typedef EbErrorType (*fn_svt_get_pkt)(EbComponentType *, EbBufferHeaderType **, uint8_t);
typedef void (*fn_svt_rel_out)(EbBufferHeaderType **);
typedef EbErrorType (*fn_svt_deinit)(EbComponentType *);
typedef EbErrorType (*fn_svt_deinit_handle)(EbComponentType *);
typedef void (*fn_svt_set_log_cb)(SvtAv1LogCallback, void *);
typedef const char *(*fn_svt_get_ver)(void);

typedef struct {
    int loaded;
    xum_dl_t lib;
    fn_svt_init_handle init_handle;
    fn_svt_parse_param parse_param;
    fn_svt_set_param set_param;
    fn_svt_init init;
    fn_svt_stream_hdr stream_hdr;
    fn_svt_stream_hdr_rel stream_hdr_rel;
    fn_svt_send_pic send_pic;
    fn_svt_get_pkt get_pkt;
    fn_svt_rel_out rel_out;
    fn_svt_deinit deinit;
    fn_svt_deinit_handle deinit_handle;
    fn_svt_set_log_cb set_log_cb;
    fn_svt_get_ver get_ver;
} SvtApi;

static SvtApi g_svt;
static xum_once_t g_svt_once = XUM_ONCE_INIT;

static void svt_silent_log(void *ctx, SvtAv1LogLevel level, const char *tag, const char *fmt, va_list args) {
    (void)ctx; (void)level; (void)tag; (void)fmt; (void)args;
}

static void load_svt_once(void) {
    static const char *const kCands[] = {
    #if XUM_OS_WINDOWS
        "SvtAv1Enc.dll",
        "libSvtAv1Enc.dll",
    #elif defined(__APPLE__)
        "/opt/homebrew/lib/libSvtAv1Enc.dylib",
        "/usr/local/lib/libSvtAv1Enc.dylib",
        "libSvtAv1Enc.dylib",
    #else
        "libSvtAv1Enc.so.4",
        "libSvtAv1Enc.so.3",
        "libSvtAv1Enc.so",
    #endif
        NULL
    };
    xum_dl_t h = xum_dl_open_candidates(kCands);
    if (!h) return;
    g_svt.lib = h;
    g_svt.init_handle    = (fn_svt_init_handle)xum_dl_sym(h, "svt_av1_enc_init_handle");
    g_svt.parse_param    = (fn_svt_parse_param)xum_dl_sym(h, "svt_av1_enc_parse_parameter");
    g_svt.set_param      = (fn_svt_set_param)xum_dl_sym(h, "svt_av1_enc_set_parameter");
    g_svt.init           = (fn_svt_init)xum_dl_sym(h, "svt_av1_enc_init");
    g_svt.stream_hdr     = (fn_svt_stream_hdr)xum_dl_sym(h, "svt_av1_enc_stream_header");
    g_svt.stream_hdr_rel = (fn_svt_stream_hdr_rel)xum_dl_sym(h, "svt_av1_enc_stream_header_release");
    g_svt.send_pic       = (fn_svt_send_pic)xum_dl_sym(h, "svt_av1_enc_send_picture");
    g_svt.get_pkt        = (fn_svt_get_pkt)xum_dl_sym(h, "svt_av1_enc_get_packet");
    g_svt.rel_out        = (fn_svt_rel_out)xum_dl_sym(h, "svt_av1_enc_release_out_buffer");
    g_svt.deinit         = (fn_svt_deinit)xum_dl_sym(h, "svt_av1_enc_deinit");
    g_svt.deinit_handle  = (fn_svt_deinit_handle)xum_dl_sym(h, "svt_av1_enc_deinit_handle");
    g_svt.set_log_cb     = (fn_svt_set_log_cb)xum_dl_sym(h, "svt_av1_set_log_callback");
    g_svt.get_ver        = (fn_svt_get_ver)xum_dl_sym(h, "svt_av1_get_version");
    if (!g_svt.init_handle || !g_svt.set_param || !g_svt.init ||
        !g_svt.send_pic || !g_svt.get_pkt || !g_svt.rel_out ||
        !g_svt.deinit || !g_svt.deinit_handle) {
        xum_dl_close(h);
        memset(&g_svt, 0, sizeof(g_svt));
        return;
    }
    if (g_svt.set_log_cb) {
        g_svt.set_log_cb(svt_silent_log, NULL);
    }
    g_svt.loaded = 1;
}

typedef void (*fn_d1_default_settings)(Dav1dSettings *);
typedef int (*fn_d1_open)(Dav1dContext **, const Dav1dSettings *);
typedef uint8_t *(*fn_d1_data_create)(Dav1dData *, size_t);
typedef void (*fn_d1_data_unref)(Dav1dData *);
typedef int (*fn_d1_send_data)(Dav1dContext *, Dav1dData *);
typedef int (*fn_d1_get_pic)(Dav1dContext *, Dav1dPicture *);
typedef void (*fn_d1_pic_unref)(Dav1dPicture *);
typedef void (*fn_d1_close)(Dav1dContext **);
typedef const char *(*fn_d1_ver)(void);

typedef struct {
    int loaded;
    xum_dl_t lib;
    fn_d1_default_settings default_settings;
    fn_d1_open open;
    fn_d1_data_create data_create;
    fn_d1_data_unref data_unref;
    fn_d1_send_data send_data;
    fn_d1_get_pic get_pic;
    fn_d1_pic_unref pic_unref;
    fn_d1_close close;
    fn_d1_ver ver;
} Dav1dApi;

static Dav1dApi g_d1;
static xum_once_t g_d1_once = XUM_ONCE_INIT;

static void load_dav1d_once(void) {
    static const char *const kCands[] = {
    #if XUM_OS_WINDOWS
        "dav1d.dll",
        "libdav1d.dll",
    #elif defined(__APPLE__)
        "/opt/homebrew/lib/libdav1d.dylib",
        "/usr/local/lib/libdav1d.dylib",
        "libdav1d.dylib",
    #else
        "libdav1d.so.7",
        "libdav1d.so",
    #endif
        NULL
    };
    xum_dl_t h = xum_dl_open_candidates(kCands);
    if (!h) return;
    g_d1.lib = h;
    g_d1.default_settings = (fn_d1_default_settings)xum_dl_sym(h, "dav1d_default_settings");
    g_d1.open             = (fn_d1_open)xum_dl_sym(h, "dav1d_open");
    g_d1.data_create      = (fn_d1_data_create)xum_dl_sym(h, "dav1d_data_create");
    g_d1.data_unref       = (fn_d1_data_unref)xum_dl_sym(h, "dav1d_data_unref");
    g_d1.send_data        = (fn_d1_send_data)xum_dl_sym(h, "dav1d_send_data");
    g_d1.get_pic          = (fn_d1_get_pic)xum_dl_sym(h, "dav1d_get_picture");
    g_d1.pic_unref        = (fn_d1_pic_unref)xum_dl_sym(h, "dav1d_picture_unref");
    g_d1.close            = (fn_d1_close)xum_dl_sym(h, "dav1d_close");
    g_d1.ver              = (fn_d1_ver)xum_dl_sym(h, "dav1d_version");
    if (!g_d1.default_settings || !g_d1.open || !g_d1.data_create ||
        !g_d1.data_unref || !g_d1.send_data || !g_d1.get_pic ||
        !g_d1.pic_unref || !g_d1.close) {
        xum_dl_close(h);
        memset(&g_d1, 0, sizeof(g_d1));
        return;
    }
    g_d1.loaded = 1;
}

XUM_EXPORT int64_t xum_av1_enc_available(void) {
    xum_call_once(&g_svt_once, load_svt_once);
    return g_svt.loaded ? 1 : 0;
}

XUM_EXPORT int64_t xum_av1_dec_available(void) {
    xum_call_once(&g_d1_once, load_dav1d_once);
    return g_d1.loaded ? 1 : 0;
}

// ===================== ISO-BMFF av1C Builder =====================

// Parse OBU_SEQUENCE_HEADER from raw stream header bytes (skipping optional TD OBU)
// and build an ISO-BMFF AV1CodecConfigurationRecord (`av1C` payload).
static uint8_t *build_av1c(const uint8_t *hdr, size_t hdr_len, int bit_depth, int32_t *out_len) {
    // Locate OBU_SEQUENCE_HEADER (obu_type == 1) inside hdr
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

    // Parse seq_profile (3b) and seq_level_idx_0 (5b) from Sequence Header payload
    uint8_t seq_profile = 0;
    uint8_t seq_level = 8; // default 4.0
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
            // Simple bit reader on seq_obu[off..]
            const uint8_t *p = seq_obu + off;
            size_t avail_bits = (seq_obu_len - off) * 8;
            size_t bp = 0;
            #define READ_BITS(N, OUT) do { \
                uint32_t _r = 0; \
                for (int _k = 0; _k < (N) && bp < avail_bits; _k++, bp++) { \
                    _r = (_r << 1) | ((p[bp >> 3] >> (7 - (bp & 7))) & 1); \
                } \
                (OUT) = _r; \
            } while (0)
            uint32_t prof = 0, still = 0, reduced = 0;
            READ_BITS(3, prof);
            READ_BITS(1, still);
            READ_BITS(1, reduced);
            seq_profile = (uint8_t)prof;
            if (reduced) {
                uint32_t lvl = 0;
                READ_BITS(5, lvl);
                seq_level = (uint8_t)lvl;
            } else {
                uint32_t timing = 0, dec_model = 0, init_disp = 0, op_cnt_m1 = 0;
                READ_BITS(1, timing);
                if (timing) {
                    // skip num_units(32) + time_scale(32) + equal_pic_interval(1)
                    uint32_t dummy = 0;
                    READ_BITS(32, dummy);
                    READ_BITS(32, dummy);
                    READ_BITS(1, dummy);
                    // if equal_pic_interval, uvlc would follow; fallback to safe level
                } else {
                    READ_BITS(1, init_disp);
                    READ_BITS(5, op_cnt_m1);
                    uint32_t idc = 0, lvl = 0, tier = 0;
                    READ_BITS(12, idc);
                    READ_BITS(5, lvl);
                    seq_level = (uint8_t)lvl;
                    if (lvl > 7) {
                        READ_BITS(1, tier);
                        seq_tier = (uint8_t)tier;
                    }
                    (void)dec_model; (void)init_disp; (void)op_cnt_m1; (void)idc;
                }
            }
            #undef READ_BITS
        }
    }

    int32_t total_sz = 4 + (int32_t)seq_obu_len;
    uint8_t *av1c = (uint8_t *)malloc((size_t)total_sz);
    if (!av1c) return NULL;
    av1c[0] = 0x81; // marker=1, version=1
    av1c[1] = (uint8_t)(((seq_profile & 0x7) << 5) | (seq_level & 0x1F));
    uint8_t high_bd = (bit_depth >= 10) ? 1 : 0;
    // seq_tier_0(1) | high_bitdepth(1) | twelve_bit(1)=0 | monochrome(1)=0 | sub_x(1)=1 | sub_y(1)=1 | csp(2)=0
    av1c[2] = (uint8_t)(((seq_tier & 1) << 7) | (high_bd << 6) | (1 << 3) | (1 << 2));
    av1c[3] = 0x00;
    memcpy(av1c + 4, seq_obu, seq_obu_len);
    *out_len = total_sz;
    return av1c;
}

// ===================== SVT-AV1 Encoder Wrapper =====================

typedef struct {
    int64_t offset;
    int64_t size;
    int64_t pts;
    int64_t dts;
    int64_t duration;
    int64_t is_key;
} Av1EncodedSample;

typedef struct {
    EbComponentType *handle;
    EbSvtAv1EncConfiguration cfg;
    int32_t width;
    int32_t height;
    int32_t bit_depth;
    int32_t timescale;
    int64_t default_dur;

    // Pooled planar I420 / I420P10 conversion buffer (zero per-frame malloc!)
    uint8_t *y_buf;
    uint8_t *u_buf;
    uint8_t *v_buf;
    size_t y_bytes;
    size_t uv_bytes;

    // Input PTS table (indexed by frame number so output PTS matches exact source timescale!)
    int64_t *in_pts;
    int64_t *in_dur;
    int64_t in_count;
    int64_t in_cap;

    FILE *out_fp;
    int64_t out_offset;
    Av1EncodedSample *samples;
    int64_t sample_count;
    int64_t sample_cap;

    uint8_t *extradata;
    int32_t extradata_len;
    int32_t last_err;
    char err_msg[256];
} XumAv1Encoder;

static void av1_record_pkt(XumAv1Encoder *e, const uint8_t *data, size_t size, int64_t frame_idx, int is_key) {
    // Strip leading OBU_TEMPORAL_DELIMITER (0x12 0x00) for strict ISO-BMFF AV1 compliance
    if (size >= 2 && data[0] == 0x12 && data[1] == 0x00) {
        data += 2;
        size -= 2;
    }
    if (size == 0) return;
    if (!e->out_fp || fwrite(data, 1, size, e->out_fp) != size) {
        if (e->last_err == 0) e->last_err = -5;
        return;
    }

    int64_t off = e->out_offset;
    e->out_offset += (int64_t)size;

    int64_t pts = frame_idx * e->default_dur;
    int64_t dur = e->default_dur;
    if (frame_idx >= 0 && frame_idx < e->in_count) {
        pts = e->in_pts[frame_idx];
        if (e->in_dur[frame_idx] > 0) dur = e->in_dur[frame_idx];
    }

    if (e->sample_count >= e->sample_cap) {
        int64_t ncap = (e->sample_cap == 0) ? 512 : (e->sample_cap * 2);
        Av1EncodedSample *ns = (Av1EncodedSample *)realloc(e->samples, (size_t)ncap * sizeof(Av1EncodedSample));
        if (!ns) return;
        e->samples = ns;
        e->sample_cap = ncap;
    }
    e->samples[e->sample_count++] = (Av1EncodedSample){
        .offset = off,
        .size = (int64_t)size,
        .pts = pts,
        .dts = pts, // AV1 temporal units arrive in monotonic presentation order!
        .duration = dur,
        .is_key = is_key ? 1 : 0
    };
}

static void av1_drain_packets(XumAv1Encoder *e, uint8_t done) {
    while (1) {
        EbBufferHeaderType *pkt = NULL;
        EbErrorType st = g_svt.get_pkt(e->handle, &pkt, done);
        if (st == EB_NoErrorEmptyQueue) break;
        if (st != EB_ErrorNone) {
            if (pkt) g_svt.rel_out(&pkt);
            break;
        }
        if (!pkt) break;
        uint32_t flags = pkt->flags;
        if (pkt->n_filled_len > 0 && pkt->p_buffer) {
            int is_key = (pkt->pic_type == EB_AV1_KEY_PICTURE) ? 1 : 0;
            av1_record_pkt(e, pkt->p_buffer, (size_t)pkt->n_filled_len, pkt->pts, is_key);
        }
        g_svt.rel_out(&pkt);
        if (flags & EB_BUFFERFLAG_EOS) break;
    }
}

XUM_EXPORT void *xum_av1_enc_create(int64_t width, int64_t height, int64_t bit_depth,
                                    int64_t fps_num, int64_t fps_den, int64_t timescale,
                                    int64_t preset, int64_t crf, int64_t bitrate_bps,
                                    int64_t lp, int64_t gop,
                                    int64_t primaries, int64_t transfer, int64_t matrix, int64_t full_range,
                                    const char *vdat_path, char *err_buf, int64_t err_cap) {
    if (!vdat_path || !vdat_path[0] || width <= 0 || height <= 0) {
        if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "invalid AV1 encoder args");
        return NULL;
    }
    xum_call_once(&g_svt_once, load_svt_once);
    if (!g_svt.loaded) {
        if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "libSvtAv1Enc not available via dlopen");
        return NULL;
    }

    XumAv1Encoder *e = (XumAv1Encoder *)calloc(1, sizeof(XumAv1Encoder));
    if (!e) return NULL;
    e->width = (int32_t)width;
    e->height = (int32_t)height;
    e->bit_depth = (bit_depth >= 10) ? 10 : 8;
    e->timescale = (timescale > 0) ? (int32_t)timescale : 60000;
    int64_t fn = (fps_num > 0) ? fps_num : 60;
    int64_t fd = (fps_den > 0) ? fps_den : 1;
    e->default_dur = (e->timescale * fd) / fn;
    if (e->default_dur <= 0) e->default_dur = 1;

    e->out_fp = fopen(vdat_path, "wb");
    if (!e->out_fp) {
        if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "failed to open AV1 vdat: %s", vdat_path);
        free(e);
        return NULL;
    }
    setvbuf(e->out_fp, NULL, _IOFBF, 1 << 20);

    EbErrorType st = g_svt.init_handle(&e->handle, &e->cfg);
    if (st != EB_ErrorNone || !e->handle) {
        if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "svt_av1_enc_init_handle failed (%d)", (int)st);
        fclose(e->out_fp);
        free(e);
        return NULL;
    }

    e->cfg.source_width = (uint32_t)e->width;
    e->cfg.source_height = (uint32_t)e->height;
    e->cfg.encoder_bit_depth = (uint32_t)e->bit_depth;
    e->cfg.encoder_color_format = EB_YUV420;
    e->cfg.frame_rate_numerator = (uint32_t)fn;
    e->cfg.frame_rate_denominator = (uint32_t)fd;
    if (preset < 0) preset = 8;
    if (preset > 13) preset = 13;
    e->cfg.enc_mode = (int8_t)preset;
    e->cfg.intra_refresh_type = SVT_AV1_KF_REFRESH; // closed GOP IDR
    if (gop > 0) e->cfg.intra_period_length = (int32_t)gop - 1;

    if (bitrate_bps > 0) {
        e->cfg.rate_control_mode = SVT_AV1_RC_MODE_VBR;
        e->cfg.target_bit_rate = (uint32_t)bitrate_bps;
    } else {
        e->cfg.rate_control_mode = SVT_AV1_RC_MODE_CQP_OR_CRF;
        if (crf <= 0) crf = 32;
        if (crf > 63) crf = 63;
        e->cfg.qp = (uint32_t)crf;
    }

    // Colorimetry tagging (H.273 CICP)
    if (primaries > 0) e->cfg.color_primaries = (EbColorPrimaries)primaries;
    if (transfer > 0)  e->cfg.transfer_characteristics = (EbTransferCharacteristics)transfer;
    if (matrix > 0)    e->cfg.matrix_coefficients = (EbMatrixCoefficients)matrix;
    e->cfg.color_range = full_range ? EB_CR_FULL_RANGE : EB_CR_STUDIO_RANGE;

    // SVT-AV1 4.x level_of_parallelism (1..6, 0=auto). For M:N GOP-parallel workers,
    // low lp (1..2) avoids cross-worker thread oversubscription and cuts per-worker init overhead!
    if (lp > 0) {
        if (lp > 6) lp = 6;
        e->cfg.level_of_parallelism = (uint32_t)lp;
    }

    st = g_svt.set_param(e->handle, &e->cfg);
    if (st != EB_ErrorNone) {
        if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "svt_av1_enc_set_parameter failed (%d)", (int)st);
        g_svt.deinit_handle(e->handle);
        fclose(e->out_fp);
        free(e);
        return NULL;
    }

    st = g_svt.init(e->handle);
    if (st != EB_ErrorNone) {
        if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "svt_av1_enc_init failed (%d)", (int)st);
        g_svt.deinit_handle(e->handle);
        fclose(e->out_fp);
        free(e);
        return NULL;
    }

    // Build ISO-BMFF av1C extradata from SVT-AV1 stream header
    if (g_svt.stream_hdr) {
        EbBufferHeaderType *sh = NULL;
        if (g_svt.stream_hdr(e->handle, &sh) == EB_ErrorNone && sh && sh->p_buffer && sh->n_filled_len > 0) {
            e->extradata = build_av1c(sh->p_buffer, (size_t)sh->n_filled_len, e->bit_depth, &e->extradata_len);
            if (g_svt.stream_hdr_rel) g_svt.stream_hdr_rel(sh);
        }
    }

    size_t bpp = (e->bit_depth > 8) ? 2 : 1;
    e->y_bytes = (size_t)e->width * (size_t)e->height * bpp;
    e->uv_bytes = (size_t)(e->width / 2) * (size_t)(e->height / 2) * bpp;
    e->y_buf = (uint8_t *)malloc(e->y_bytes);
    e->u_buf = (uint8_t *)malloc(e->uv_bytes);
    e->v_buf = (uint8_t *)malloc(e->uv_bytes);
    if (!e->y_buf || !e->u_buf || !e->v_buf) {
        if (err_buf && err_cap > 0) snprintf(err_buf, (size_t)err_cap, "OOM allocating AV1 I420 slab");
        g_svt.deinit(e->handle);
        g_svt.deinit_handle(e->handle);
        fclose(e->out_fp);
        free(e->y_buf); free(e->u_buf); free(e->v_buf); free(e->extradata);
        free(e);
        return NULL;
    }

    return (void *)e;
}

static void record_in_timing(XumAv1Encoder *e, int64_t pts, int64_t dur) {
    if (e->in_count >= e->in_cap) {
        int64_t ncap = (e->in_cap == 0) ? 512 : (e->in_cap * 2);
        int64_t *np = (int64_t *)realloc(e->in_pts, (size_t)ncap * sizeof(int64_t));
        if (!np) {
            if (e->last_err == 0) e->last_err = -2;
            return;
        }
        e->in_pts = np;
        int64_t *nd = (int64_t *)realloc(e->in_dur, (size_t)ncap * sizeof(int64_t));
        if (!nd) {
            if (e->last_err == 0) e->last_err = -2;
            return;
        }
        e->in_dur = nd;
        e->in_cap = ncap;
    }
    e->in_pts[e->in_count] = pts;
    e->in_dur[e->in_count] = dur;
    e->in_count++;
}

XUM_EXPORT int64_t xum_av1_enc_feed_nv12(void *handle, const uint8_t *y_src, int64_t y_stride,
                                         const uint8_t *uv_src, int64_t uv_stride,
                                         int64_t pts, int64_t dur) {
    XumAv1Encoder *e = (XumAv1Encoder *)handle;
    if (!e || !y_src || !uv_src) return -1;
    int w = e->width, h = e->height;
    int cw = w / 2, ch = h / 2;

    if (e->bit_depth == 8) {
        if (y_stride == w) {
            memcpy(e->y_buf, y_src, (size_t)w * (size_t)h);
        } else {
            for (int r = 0; r < h; r++) {
                memcpy(e->y_buf + (size_t)r * (size_t)w, y_src + (size_t)r * (size_t)y_stride, (size_t)w);
            }
        }
        // Tight UV deinterleave (auto-vectorized to NEON ld2 by clang -O3!)
        for (int r = 0; r < ch; r++) {
            const uint8_t *sr = uv_src + (size_t)r * (size_t)uv_stride;
            uint8_t *du = e->u_buf + (size_t)r * (size_t)cw;
            uint8_t *dv = e->v_buf + (size_t)r * (size_t)cw;
            for (int c = 0; c < cw; c++) {
                du[c] = sr[c * 2];
                dv[c] = sr[c * 2 + 1];
            }
        }
    } else {
        // Upconvert 8-bit NV12 to 10-bit LSB if 10-bit AV1 was requested on 8-bit source
        uint16_t *dy = (uint16_t *)e->y_buf;
        for (int r = 0; r < h; r++) {
            const uint8_t *sr = y_src + (size_t)r * (size_t)y_stride;
            uint16_t *dr = dy + (size_t)r * (size_t)w;
            for (int c = 0; c < w; c++) dr[c] = (uint16_t)((uint16_t)sr[c] << 2);
        }
        uint16_t *du0 = (uint16_t *)e->u_buf;
        uint16_t *dv0 = (uint16_t *)e->v_buf;
        for (int r = 0; r < ch; r++) {
            const uint8_t *sr = uv_src + (size_t)r * (size_t)uv_stride;
            uint16_t *du = du0 + (size_t)r * (size_t)cw;
            uint16_t *dv = dv0 + (size_t)r * (size_t)cw;
            for (int c = 0; c < cw; c++) {
                du[c] = (uint16_t)((uint16_t)sr[c * 2] << 2);
                dv[c] = (uint16_t)((uint16_t)sr[c * 2 + 1] << 2);
            }
        }
    }

    int64_t frame_idx = e->in_count;
    record_in_timing(e, pts, dur);

    EbSvtIOFormat io;
    memset(&io, 0, sizeof(io));
    io.luma = e->y_buf;
    io.cb = e->u_buf;
    io.cr = e->v_buf;
    io.y_stride = (uint32_t)w;
    io.cb_stride = (uint32_t)cw;
    io.cr_stride = (uint32_t)cw;

    EbBufferHeaderType hdr;
    memset(&hdr, 0, sizeof(hdr));
    hdr.size = sizeof(EbBufferHeaderType);
    hdr.p_buffer = (uint8_t *)&io;
    hdr.n_filled_len = (uint32_t)(e->y_bytes + e->uv_bytes * 2);
    hdr.n_alloc_len = hdr.n_filled_len;
    hdr.pts = frame_idx;
    hdr.pic_type = EB_AV1_INVALID_PICTURE;

    EbErrorType st = g_svt.send_pic(e->handle, &hdr);
    if (st != EB_ErrorNone) {
        e->last_err = (int32_t)st;
        return (int64_t)st;
    }
    av1_drain_packets(e, 0);
    return 0;
}

XUM_EXPORT int64_t xum_av1_enc_feed_p010(void *handle, const uint16_t *y_src, int64_t y_stride_bytes,
                                         const uint16_t *uv_src, int64_t uv_stride_bytes,
                                         int64_t pts, int64_t dur) {
    XumAv1Encoder *e = (XumAv1Encoder *)handle;
    if (!e || !y_src || !uv_src) return -1;
    int w = e->width, h = e->height;
    int cw = w / 2, ch = h / 2;

    if (e->bit_depth >= 10) {
        // P010 stores 10-bit in high bits [15:6]; SVT-AV1 10-bit expects low bits [9:0]
        uint16_t *dy = (uint16_t *)e->y_buf;
        for (int r = 0; r < h; r++) {
            const uint16_t *sr = (const uint16_t *)((const uint8_t *)y_src + (size_t)r * (size_t)y_stride_bytes);
            uint16_t *dr = dy + (size_t)r * (size_t)w;
            for (int c = 0; c < w; c++) dr[c] = (uint16_t)(sr[c] >> 6);
        }
        uint16_t *du0 = (uint16_t *)e->u_buf;
        uint16_t *dv0 = (uint16_t *)e->v_buf;
        for (int r = 0; r < ch; r++) {
            const uint16_t *sr = (const uint16_t *)((const uint8_t *)uv_src + (size_t)r * (size_t)uv_stride_bytes);
            uint16_t *du = du0 + (size_t)r * (size_t)cw;
            uint16_t *dv = dv0 + (size_t)r * (size_t)cw;
            for (int c = 0; c < cw; c++) {
                du[c] = (uint16_t)(sr[c * 2] >> 6);
                dv[c] = (uint16_t)(sr[c * 2 + 1] >> 6);
            }
        }
    } else {
        for (int r = 0; r < h; r++) {
            const uint16_t *sr = (const uint16_t *)((const uint8_t *)y_src + (size_t)r * (size_t)y_stride_bytes);
            uint8_t *dr = e->y_buf + (size_t)r * (size_t)w;
            for (int c = 0; c < w; c++) dr[c] = (uint8_t)(sr[c] >> 8);
        }
        for (int r = 0; r < ch; r++) {
            const uint16_t *sr = (const uint16_t *)((const uint8_t *)uv_src + (size_t)r * (size_t)uv_stride_bytes);
            uint8_t *du = e->u_buf + (size_t)r * (size_t)cw;
            uint8_t *dv = e->v_buf + (size_t)r * (size_t)cw;
            for (int c = 0; c < cw; c++) {
                du[c] = (uint8_t)(sr[c * 2] >> 8);
                dv[c] = (uint8_t)(sr[c * 2 + 1] >> 8);
            }
        }
    }

    int64_t frame_idx = e->in_count;
    record_in_timing(e, pts, dur);

    EbSvtIOFormat io;
    memset(&io, 0, sizeof(io));
    io.luma = e->y_buf;
    io.cb = e->u_buf;
    io.cr = e->v_buf;
    io.y_stride = (uint32_t)w;
    io.cb_stride = (uint32_t)cw;
    io.cr_stride = (uint32_t)cw;

    EbBufferHeaderType hdr;
    memset(&hdr, 0, sizeof(hdr));
    hdr.size = sizeof(EbBufferHeaderType);
    hdr.p_buffer = (uint8_t *)&io;
    hdr.n_filled_len = (uint32_t)(e->y_bytes + e->uv_bytes * 2);
    hdr.n_alloc_len = hdr.n_filled_len;
    hdr.pts = frame_idx;
    hdr.pic_type = EB_AV1_INVALID_PICTURE;

    EbErrorType st = g_svt.send_pic(e->handle, &hdr);
    if (st != EB_ErrorNone) {
        e->last_err = (int32_t)st;
        return (int64_t)st;
    }
    av1_drain_packets(e, 0);
    return 0;
}

XUM_EXPORT int64_t xum_av1_enc_flush(void *handle) {
    XumAv1Encoder *e = (XumAv1Encoder *)handle;
    if (!e) return -1;
    EbBufferHeaderType eos;
    memset(&eos, 0, sizeof(eos));
    eos.size = sizeof(EbBufferHeaderType);
    eos.flags = EB_BUFFERFLAG_EOS;
    g_svt.send_pic(e->handle, &eos);
    av1_drain_packets(e, 1);
    if (e->out_fp) {
        if (fflush(e->out_fp) != 0 && e->last_err == 0) e->last_err = -5;
        if (fclose(e->out_fp) != 0 && e->last_err == 0) e->last_err = -5;
        e->out_fp = NULL;
    }
    return (int64_t)e->last_err;
}

XUM_EXPORT int64_t xum_av1_enc_extradata_len(void *handle) {
    XumAv1Encoder *e = (XumAv1Encoder *)handle;
    return e ? (int64_t)e->extradata_len : 0;
}

XUM_EXPORT int64_t xum_av1_enc_extradata_copy(void *handle, uint8_t *dst, int64_t cap) {
    XumAv1Encoder *e = (XumAv1Encoder *)handle;
    if (!e || !e->extradata || e->extradata_len <= 0 || !dst || cap < e->extradata_len) return -1;
    memcpy(dst, e->extradata, (size_t)e->extradata_len);
    return (int64_t)e->extradata_len;
}

XUM_EXPORT int64_t xum_av1_enc_sample_count(void *handle) {
    XumAv1Encoder *e = (XumAv1Encoder *)handle;
    return e ? e->sample_count : 0;
}

XUM_EXPORT int64_t xum_av1_enc_sample_field(void *handle, int64_t idx, int64_t field) {
    XumAv1Encoder *e = (XumAv1Encoder *)handle;
    if (!e || !e->samples || idx < 0 || idx >= e->sample_count) return 0;
    Av1EncodedSample s = e->samples[idx];
    if (field == 0) return s.offset;
    if (field == 1) return s.size;
    if (field == 2) return s.pts;
    if (field == 3) return s.dts;
    if (field == 4) return s.duration;
    return s.is_key;
}

XUM_EXPORT void xum_av1_enc_destroy(void *handle) {
    XumAv1Encoder *e = (XumAv1Encoder *)handle;
    if (!e) return;
    if (e->handle) {
        g_svt.deinit(e->handle);
        g_svt.deinit_handle(e->handle);
    }
    if (e->out_fp) fclose(e->out_fp);
    free(e->y_buf);
    free(e->u_buf);
    free(e->v_buf);
    free(e->in_pts);
    free(e->in_dur);
    free(e->samples);
    free(e->extradata);
    free(e);
}

// ===================== dav1d AV1 Decoder Wrapper =====================

typedef struct {
    uint8_t *y_buf;
    int32_t w;
    int32_t h;
    size_t alloc_cap;
} Dav1dYFrame;

typedef struct {
    Dav1dContext *ctx;
    Dav1dYFrame *queue;
    int q_head;
    int q_tail;
    int q_cap;
    uint8_t *free_bufs[32];
    int free_cnt;
    size_t buf_cap;
    int flushed;
} XumAv1Decoder;

static void d1_push_pic(XumAv1Decoder *d, Dav1dPicture *pic) {
    int w = pic->p.w;
    int h = pic->p.h;
    int bpc = pic->p.bpc;
    ptrdiff_t stride = pic->stride[0];
    const uint8_t *src = (const uint8_t *)pic->data[0];
    if (w <= 0 || h <= 0 || !src) return;
    size_t need = (size_t)w * (size_t)h;
    if (need > d->buf_cap) {
        for (int i = 0; i < d->free_cnt; i++) free(d->free_bufs[i]);
        d->free_cnt = 0;
        d->buf_cap = need;
    }

    uint8_t *copy = NULL;
    size_t alloc_sz = 0;
    if (d->free_cnt > 0) {
        copy = d->free_bufs[--d->free_cnt];
        alloc_sz = d->buf_cap;
    } else {
        copy = (uint8_t *)malloc(need);
        alloc_sz = need;
    }
    if (copy && src) {
        if (bpc <= 8) {
            if (stride == (ptrdiff_t)w) {
                memcpy(copy, src, need);
            } else {
                for (int r = 0; r < h; r++) {
                    memcpy(copy + (size_t)r * (size_t)w, src + (size_t)r * (size_t)stride, (size_t)w);
                }
            }
        } else {
            int shift = bpc - 8;
            for (int r = 0; r < h; r++) {
                const uint16_t *s16 = (const uint16_t *)(src + (size_t)r * (size_t)stride);
                uint8_t *dst = copy + (size_t)r * (size_t)w;
                for (int c = 0; c < w; c++) dst[c] = (uint8_t)(s16[c] >> shift);
            }
        }
    }
    if (!copy) return;

    int q_len = d->q_tail - d->q_head;
    if (d->q_tail >= d->q_cap) {
        if (d->q_head > 0) {
            memmove(d->queue, d->queue + d->q_head, (size_t)q_len * sizeof(Dav1dYFrame));
            d->q_head = 0;
            d->q_tail = q_len;
        }
        if (d->q_tail >= d->q_cap) {
            int ncap = (d->q_cap == 0) ? 32 : (d->q_cap * 2);
            Dav1dYFrame *nq = (Dav1dYFrame *)realloc(d->queue, (size_t)ncap * sizeof(Dav1dYFrame));
            if (!nq) { free(copy); return; }
            d->queue = nq;
            d->q_cap = ncap;
        }
    }
    d->queue[d->q_tail++] = (Dav1dYFrame){ .y_buf = copy, .w = w, .h = h, .alloc_cap = alloc_sz };
}

static void d1_drain(XumAv1Decoder *d) {
    while (1) {
        Dav1dPicture pic;
        memset(&pic, 0, sizeof(pic));
        int r = g_d1.get_pic(d->ctx, &pic);
        if (r == 0) {
            d1_push_pic(d, &pic);
            g_d1.pic_unref(&pic);
        } else {
            break;
        }
    }
}

XUM_EXPORT void *xum_av1_dec_create(int64_t n_threads) {
    xum_call_once(&g_d1_once, load_dav1d_once);
    if (!g_d1.loaded) return NULL;
    XumAv1Decoder *d = (XumAv1Decoder *)calloc(1, sizeof(XumAv1Decoder));
    if (!d) return NULL;
    Dav1dSettings s;
    g_d1.default_settings(&s);
    s.n_threads = (n_threads > 0) ? (int)n_threads : 0; // 0 = auto all cores
    s.max_frame_delay = 4;
    if (g_d1.open(&d->ctx, &s) != 0 || !d->ctx) {
        free(d);
        return NULL;
    }
    return (void *)d;
}

XUM_EXPORT int64_t xum_av1_dec_feed(void *handle, const uint8_t *data, int64_t size) {
    XumAv1Decoder *d = (XumAv1Decoder *)handle;
    if (!d || !data || size <= 0) return -1;
    Dav1dData pkt;
    memset(&pkt, 0, sizeof(pkt));
    uint8_t *buf = g_d1.data_create(&pkt, (size_t)size);
    if (!buf) return -2;
    memcpy(buf, data, (size_t)size);

    while (pkt.sz > 0) {
        int r = g_d1.send_data(d->ctx, &pkt);
        if (r == 0) {
            d1_drain(d);
            break;
        } else if (r == DAV1D_ERR(EAGAIN)) {
            d1_drain(d);
        } else {
            g_d1.data_unref(&pkt);
            return (int64_t)r;
        }
    }
    return 0;
}

XUM_EXPORT int64_t xum_av1_dec_flush(void *handle) {
    XumAv1Decoder *d = (XumAv1Decoder *)handle;
    if (!d) return -1;
    d1_drain(d);
    d->flushed = 1;
    return 0;
}

XUM_EXPORT int64_t xum_av1_dec_ready(void *handle) {
    XumAv1Decoder *d = (XumAv1Decoder *)handle;
    if (!d) return 0;
    return (d->q_tail > d->q_head) ? 1 : 0;
}

XUM_EXPORT int64_t xum_av1_dec_pop_y(void *handle, uint8_t *dst, int64_t cap) {
    XumAv1Decoder *d = (XumAv1Decoder *)handle;
    if (!d || !dst || cap <= 0) return 0;
    if (d->q_tail <= d->q_head) {
        d1_drain(d);
    }
    if (d->q_tail <= d->q_head) return 0;
    Dav1dYFrame f = d->queue[d->q_head++];
    int64_t n = (int64_t)f.w * (int64_t)f.h;
    if (n > cap) n = cap;
    memcpy(dst, f.y_buf, (size_t)n);
    if (d->free_cnt < 32 && f.alloc_cap == d->buf_cap) {
        d->free_bufs[d->free_cnt++] = f.y_buf;
    } else {
        free(f.y_buf);
    }
    return n;
}

XUM_EXPORT void xum_av1_dec_destroy(void *handle) {
    XumAv1Decoder *d = (XumAv1Decoder *)handle;
    if (!d) return;
    if (d->ctx) g_d1.close(&d->ctx);
    for (int i = d->q_head; i < d->q_tail; i++) free(d->queue[i].y_buf);
    for (int i = 0; i < d->free_cnt; i++) free(d->free_bufs[i]);
    free(d->queue);
    free(d);
}
