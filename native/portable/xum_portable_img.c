// Cross-Platform Portable Fast Native Image Codec Bridge (PNG / JPEG) for xum (macOS + Linux + Windows).
// Zero external headers; zero hard-linked external libraries; loads zlib and libturbojpeg lazily
// at runtime via xum_dl_open / xum_dl_sym, with libavcodec MJPEG decode fallback. Strictly ISO C11 compliant.

#include "xum_platform.h"
#include "xum_portable_abi.h"

#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define XUM_IMG_MAX_DIM 32768
#define XUM_IMG_FMT_PNG  1
#define XUM_IMG_FMT_JPEG 2

// Verified libturbojpeg enum/flag constants (turbojpeg.h)
#define XUM_TJPF_RGB       0
#define XUM_TJPF_RGBA      7
#define XUM_TJSAMP_422     1
#define XUM_TJSAMP_420     2
#define XUM_TJFLAG_FASTDCT 2048

#define XUM_LOAD_SYM(dst_fn, dl_h, sym_name) do { \
    void *xum_sym_p_ = xum_dl_sym((dl_h), (sym_name)); \
    memcpy(&(dst_fn), &xum_sym_p_, sizeof(dst_fn)); \
} while (0)

static const uint8_t kPngSig[8] = { 0x89u, 0x50u, 0x4Eu, 0x47u, 0x0Du, 0x0Au, 0x1Au, 0x0Au };

static inline uint16_t rd_be16(const uint8_t *p) {
    return (uint16_t)(((uint16_t)p[0] << 8) | (uint16_t)p[1]);
}

static inline uint32_t rd_be32(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) |
           ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8) |
           (uint32_t)p[3];
}

static inline void wr_be32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)((v >> 24) & 0xFFu);
    p[1] = (uint8_t)((v >> 16) & 0xFFu);
    p[2] = (uint8_t)((v >> 8) & 0xFFu);
    p[3] = (uint8_t)(v & 0xFFu);
}

static xum_dl_t open_lib_with_env(const char *env_name, const char *const *cands) {
    const char *override_path = getenv(env_name);
    if (override_path && override_path[0] != '\0') {
        xum_dl_t h = xum_dl_open(override_path);
        if (h) return h;
    }
    return xum_dl_open_candidates(cands);
}

// ===================== Dynamic zlib Loader =====================

typedef unsigned long (*fn_z_compressBound)(unsigned long sourceLen);
typedef int (*fn_z_compress2)(uint8_t *dest, unsigned long *destLen,
                             const uint8_t *source, unsigned long sourceLen, int level);
typedef int (*fn_z_uncompress)(uint8_t *dest, unsigned long *destLen,
                               const uint8_t *source, unsigned long sourceLen);
typedef unsigned long (*fn_z_crc32)(unsigned long crc, const uint8_t *buf, unsigned int len);

typedef struct {
    xum_dl_t dl;
    int loaded;
    fn_z_compressBound compressBound;
    fn_z_compress2 compress2;
    fn_z_uncompress uncompress;
    fn_z_crc32 crc32;
} XumZlibApi;

static XumZlibApi g_z;
static xum_once_t g_z_once = XUM_ONCE_INIT;

static void load_z_once(void) {
    static const char *const kZlibCands[] = {
    #if XUM_OS_WINDOWS
        "zlib1.dll",
        "libz-1.dll",
        "libz.dll",
        "zlib.dll",
        "zlibwapi.dll",
    #elif defined(__APPLE__)
        "/usr/lib/libz.1.dylib",
        "libz.1.dylib",
        "/opt/homebrew/opt/zlib/lib/libz.1.dylib",
    #else
        "libz.so.1",
        "libz.so",
        "/usr/lib/aarch64-linux-gnu/libz.so.1",
        "/usr/lib/x86_64-linux-gnu/libz.so.1",
    #endif
        NULL
    };

    xum_dl_t h = open_lib_with_env("XUM_ZLIB_LIB", kZlibCands);
    if (!h) return;

    XUM_LOAD_SYM(g_z.compressBound, h, "compressBound");
    XUM_LOAD_SYM(g_z.compress2, h, "compress2");
    XUM_LOAD_SYM(g_z.uncompress, h, "uncompress");
    XUM_LOAD_SYM(g_z.crc32, h, "crc32");

    if (g_z.compressBound && g_z.compress2 && g_z.uncompress && g_z.crc32) {
        g_z.dl = h;
        g_z.loaded = 1;
    } else {
        memset(&g_z, 0, sizeof(g_z));
        xum_dl_close(h);
    }
}

static inline void ensure_z_loaded(void) {
    xum_call_once(&g_z_once, load_z_once);
}

// ===================== Dynamic libturbojpeg Loader =====================

typedef void *(*fn_tjInitDecompress)(void);
typedef int (*fn_tjDecompressHeader3)(void *handle, const unsigned char *jpegBuf,
                                      unsigned long jpegSize, int *width, int *height,
                                      int *jpegSubsamp, int *jpegColorspace);
typedef int (*fn_tjDecompress2)(void *handle, const unsigned char *jpegBuf,
                                unsigned long jpegSize, unsigned char *dstBuf,
                                int width, int pitch, int height, int pixelFormat, int flags);
typedef void *(*fn_tjInitCompress)(void);
typedef int (*fn_tjCompress2)(void *handle, const unsigned char *srcBuf,
                              int width, int pitch, int height, int pixelFormat,
                              unsigned char **jpegBuf, unsigned long *jpegSize,
                              int jpegSubsamp, int jpegQual, int flags);
typedef int (*fn_tjDestroy)(void *handle);
typedef void (*fn_tjFree)(unsigned char *buffer);

typedef struct {
    xum_dl_t dl;
    int loaded;
    fn_tjInitDecompress tjInitDecompress;
    fn_tjDecompressHeader3 tjDecompressHeader3;
    fn_tjDecompress2 tjDecompress2;
    fn_tjInitCompress tjInitCompress;
    fn_tjCompress2 tjCompress2;
    fn_tjDestroy tjDestroy;
    fn_tjFree tjFree;
} XumTjApi;

static XumTjApi g_tj;
static xum_once_t g_tj_once = XUM_ONCE_INIT;

static void load_tj_once(void) {
    static const char *const kTjCands[] = {
    #if XUM_OS_WINDOWS
        "turbojpeg.dll",
        "libturbojpeg-0.dll",
        "turbojpeg-0.dll",
        "libturbojpeg.dll",
    #elif defined(__APPLE__)
        "/opt/homebrew/lib/libturbojpeg.0.dylib",
        "/usr/local/lib/libturbojpeg.0.dylib",
        "libturbojpeg.0.dylib",
        "libturbojpeg.dylib",
    #else
        "libturbojpeg.so.0",
        "libturbojpeg.so",
        "/usr/lib/x86_64-linux-gnu/libturbojpeg.so.0",
        "/usr/lib/aarch64-linux-gnu/libturbojpeg.so.0",
    #endif
        NULL
    };

    xum_dl_t h = open_lib_with_env("XUM_TURBOJPEG_LIB", kTjCands);
    if (!h) return;

    XUM_LOAD_SYM(g_tj.tjInitDecompress, h, "tjInitDecompress");
    XUM_LOAD_SYM(g_tj.tjDecompressHeader3, h, "tjDecompressHeader3");
    XUM_LOAD_SYM(g_tj.tjDecompress2, h, "tjDecompress2");
    XUM_LOAD_SYM(g_tj.tjInitCompress, h, "tjInitCompress");
    XUM_LOAD_SYM(g_tj.tjCompress2, h, "tjCompress2");
    XUM_LOAD_SYM(g_tj.tjDestroy, h, "tjDestroy");
    XUM_LOAD_SYM(g_tj.tjFree, h, "tjFree");

    if (g_tj.tjInitDecompress && g_tj.tjDecompressHeader3 && g_tj.tjDecompress2 &&
        g_tj.tjInitCompress && g_tj.tjCompress2 && g_tj.tjDestroy && g_tj.tjFree) {
        g_tj.dl = h;
        g_tj.loaded = 1;
    } else {
        memset(&g_tj, 0, sizeof(g_tj));
        xum_dl_close(h);
    }
}

static inline void ensure_tj_loaded(void) {
    xum_call_once(&g_tj_once, load_tj_once);
}

// ===================== Capabilities & Header Probe =====================

XUM_EXPORT int64_t xum_port_img_caps(void) {
    ensure_z_loaded();
    ensure_tj_loaded();
    int64_t caps = 0;
    if (g_z.loaded) caps |= 1;
    if (g_tj.loaded) caps |= 2;
    if (xum_av_mjpeg_available()) caps |= 4;
    return caps;
}

static int png_color_channels(uint8_t color_type) {
    switch (color_type) {
        case 0: return 1;
        case 2: return 3;
        case 3: return 3;
        case 4: return 2;
        case 6: return 4;
        default: return -1;
    }
}

static int64_t probe_png(const uint8_t *data, size_t sz,
                         int64_t *out_w, int64_t *out_h,
                         int64_t *out_channels, int64_t *out_fmt) {
    if (sz < 33) return -1;
    if (memcmp(data, kPngSig, 8) != 0) return -1;

    uint32_t ihdr_len = rd_be32(data + 8);
    if (ihdr_len < 13 || (size_t)ihdr_len > sz - 20) return -1;
    if (memcmp(data + 12, "IHDR", 4) != 0) return -1;

    uint32_t uw = rd_be32(data + 16);
    uint32_t uh = rd_be32(data + 20);
    if (uw == 0 || uh == 0 || uw > XUM_IMG_MAX_DIM || uh > XUM_IMG_MAX_DIM) return -2;

    uint8_t color_type = data[25];
    int ch = png_color_channels(color_type);
    if (ch < 0) return -3;

    if (color_type == 3) {
        size_t pos = 20u + (size_t)ihdr_len;
        while (pos <= sz && sz - pos >= 12u) {
            uint32_t clen = rd_be32(data + pos);
            if ((size_t)clen > sz - pos - 12u) break;
            const uint8_t *ctype = data + pos + 4;
            if (memcmp(ctype, "tRNS", 4) == 0) {
                ch = 4;
                break;
            }
            if (memcmp(ctype, "IDAT", 4) == 0 || memcmp(ctype, "IEND", 4) == 0) {
                break;
            }
            pos += 12u + (size_t)clen;
        }
    }

    if (out_w) *out_w = (int64_t)uw;
    if (out_h) *out_h = (int64_t)uh;
    if (out_channels) *out_channels = (int64_t)ch;
    if (out_fmt) *out_fmt = XUM_IMG_FMT_PNG;
    return 0;
}

static int is_jpeg_sof_marker(uint8_t m) {
    if (m < 0xC0u || m > 0xCFu) return 0;
    return (m != 0xC4u && m != 0xC8u && m != 0xCCu);
}

static int64_t probe_jpeg(const uint8_t *data, size_t sz,
                          int64_t *out_w, int64_t *out_h,
                          int64_t *out_channels, int64_t *out_fmt) {
    if (sz < 4 || data[0] != 0xFFu || data[1] != 0xD8u) return -1;

    size_t pos = 2;
    while (pos < sz) {
        if (data[pos] != 0xFFu) {
            pos++;
            continue;
        }
        while (pos < sz && data[pos] == 0xFFu) {
            pos++;
        }
        if (pos >= sz) break;

        uint8_t marker = data[pos++];
        if (marker == 0x00u || marker == 0x01u || (marker >= 0xD0u && marker <= 0xD7u) || marker == 0xD8u) {
            continue;
        }
        if (marker == 0xD9u || marker == 0xDAu) {
            break;
        }
        if (sz - pos < 2u) break;
        uint16_t seg_len = rd_be16(data + pos);
        if (seg_len < 2u || (size_t)seg_len > sz - pos) break;

        if (is_jpeg_sof_marker(marker)) {
            if (seg_len < 8u) return -2;
            uint16_t uh = rd_be16(data + pos + 3);
            uint16_t uw = rd_be16(data + pos + 5);
            uint8_t nf = data[pos + 7];
            if (uw == 0 || uh == 0 || uw > XUM_IMG_MAX_DIM || uh > XUM_IMG_MAX_DIM) return -2;
            if (nf == 0) return -2;
            if (out_w) *out_w = (int64_t)uw;
            if (out_h) *out_h = (int64_t)uh;
            if (out_channels) *out_channels = (int64_t)nf;
            if (out_fmt) *out_fmt = XUM_IMG_FMT_JPEG;
            return 0;
        }

        pos += (size_t)seg_len;
    }

    return -1;
}

XUM_EXPORT int64_t xum_port_img_probe(const uint8_t *data, int64_t size,
                                      int64_t *out_w, int64_t *out_h,
                                      int64_t *out_channels, int64_t *out_fmt) {
    if (!data || size < 4) return -1;
    size_t sz = (size_t)size;
    if (sz >= 8 && memcmp(data, kPngSig, 8) == 0) {
        return probe_png(data, sz, out_w, out_h, out_channels, out_fmt);
    }
    if (data[0] == 0xFFu && data[1] == 0xD8u) {
        return probe_jpeg(data, sz, out_w, out_h, out_channels, out_fmt);
    }
    return -1;
}

// ===================== PNG Decoder =====================

static inline int paeth_predictor(int a, int b, int c) {
    int p = a + b - c;
    int pa = p >= a ? p - a : a - p;
    int pb = p >= b ? p - b : b - p;
    int pc = p >= c ? p - c : c - p;
    if (pa <= pb && pa <= pc) return a;
    if (pb <= pc) return b;
    return c;
}

static int png_unfilter_all(uint8_t *raw, int32_t w, int32_t h, int bpp) {
    size_t row_bytes = (size_t)w * (size_t)bpp;
    size_t scan_stride = row_bytes + 1u;

    for (int32_t y = 0; y < h; y++) {
        uint8_t *row = raw + (size_t)y * scan_stride;
        uint8_t ftype = row[0];
        uint8_t *cur = row + 1;
        const uint8_t *prev = (y > 0) ? (cur - scan_stride) : NULL;

        switch (ftype) {
            case 0:
                break;
            case 1:
                for (size_t i = (size_t)bpp; i < row_bytes; i++) {
                    cur[i] = (uint8_t)(cur[i] + cur[i - (size_t)bpp]);
                }
                break;
            case 2:
                if (prev) {
                    for (size_t i = 0; i < row_bytes; i++) {
                        cur[i] = (uint8_t)(cur[i] + prev[i]);
                    }
                }
                break;
            case 3:
                for (size_t i = 0; i < (size_t)bpp; i++) {
                    int up = prev ? (int)prev[i] : 0;
                    cur[i] = (uint8_t)(cur[i] + (up >> 1));
                }
                for (size_t i = (size_t)bpp; i < row_bytes; i++) {
                    int left = (int)cur[i - (size_t)bpp];
                    int up = prev ? (int)prev[i] : 0;
                    cur[i] = (uint8_t)(cur[i] + ((left + up) >> 1));
                }
                break;
            case 4:
                for (size_t i = 0; i < (size_t)bpp; i++) {
                    int up = prev ? (int)prev[i] : 0;
                    cur[i] = (uint8_t)(cur[i] + up);
                }
                for (size_t i = (size_t)bpp; i < row_bytes; i++) {
                    int a = (int)cur[i - (size_t)bpp];
                    int b = prev ? (int)prev[i] : 0;
                    int c = prev ? (int)prev[i - (size_t)bpp] : 0;
                    cur[i] = (uint8_t)(cur[i] + paeth_predictor(a, b, c));
                }
                break;
            default:
                return -5;
        }
    }
    return 0;
}

typedef struct {
    const uint8_t *raw;
    uint8_t *dst;
    int32_t w;
    size_t scan_stride;
    int color_type;
    int bit_depth;
    int dst_ch;
    const uint8_t *plte;
    int plte_len;
    const uint8_t *trns;
} PngUnpackCtx;

static void png_unpack_rows(int64_t start, int64_t end, void *arg) {
    const PngUnpackCtx *ctx = (const PngUnpackCtx *)arg;
    const int32_t w = ctx->w;
    const int ctype = ctx->color_type;
    const int step = (ctx->bit_depth == 16) ? 2 : 1;
    const int dst_ch = ctx->dst_ch;

    for (int64_t y = start; y < end; y++) {
        const uint8_t *src = ctx->raw + (size_t)y * ctx->scan_stride + 1u;
        uint8_t *dst = ctx->dst + (size_t)y * (size_t)w * (size_t)dst_ch;

        if (ctype == 2 && step == 1 && dst_ch == 3) {
            memcpy(dst, src, (size_t)w * 3u);
            continue;
        }
        if (ctype == 6 && step == 1 && dst_ch == 4) {
            memcpy(dst, src, (size_t)w * 4u);
            continue;
        }

        if (ctype == 0) {
            for (int32_t x = 0; x < w; x++) {
                uint8_t v = src[(size_t)x * (size_t)step];
                dst[0] = v;
                dst[1] = v;
                dst[2] = v;
                if (dst_ch == 4) dst[3] = 255u;
                dst += dst_ch;
            }
        } else if (ctype == 2) {
            const size_t px_bytes = (size_t)step * 3u;
            for (int32_t x = 0; x < w; x++) {
                const uint8_t *p = src + (size_t)x * px_bytes;
                dst[0] = p[0];
                dst[1] = p[step];
                dst[2] = p[2 * step];
                if (dst_ch == 4) dst[3] = 255u;
                dst += dst_ch;
            }
        } else if (ctype == 3) {
            for (int32_t x = 0; x < w; x++) {
                uint8_t idx = src[x];
                if ((int)idx < ctx->plte_len) {
                    const uint8_t *pal = ctx->plte + (size_t)idx * 3u;
                    dst[0] = pal[0];
                    dst[1] = pal[1];
                    dst[2] = pal[2];
                    if (dst_ch == 4) dst[3] = ctx->trns[idx];
                } else {
                    dst[0] = 0u;
                    dst[1] = 0u;
                    dst[2] = 0u;
                    if (dst_ch == 4) dst[3] = 255u;
                }
                dst += dst_ch;
            }
        } else if (ctype == 4) {
            const size_t px_bytes = (size_t)step * 2u;
            for (int32_t x = 0; x < w; x++) {
                const uint8_t *p = src + (size_t)x * px_bytes;
                uint8_t v = p[0];
                dst[0] = v;
                dst[1] = v;
                dst[2] = v;
                if (dst_ch == 4) dst[3] = p[step];
                dst += dst_ch;
            }
        } else if (ctype == 6) {
            const size_t px_bytes = (size_t)step * 4u;
            for (int32_t x = 0; x < w; x++) {
                const uint8_t *p = src + (size_t)x * px_bytes;
                dst[0] = p[0];
                dst[1] = p[step];
                dst[2] = p[2 * step];
                if (dst_ch == 4) dst[3] = p[3 * step];
                dst += dst_ch;
            }
        }
    }
}

static int64_t png_decode_impl(const uint8_t *data, size_t sz,
                               uint8_t *dst, int64_t dst_cap, int dst_ch,
                               int64_t *out_w, int64_t *out_h) {
    ensure_z_loaded();
    if (!g_z.loaded) return -99;
    if (sz < 33 || memcmp(data, kPngSig, 8) != 0) return -1;

    int saw_ihdr = 0;
    int saw_iend = 0;
    int32_t w = 0, h = 0;
    uint8_t bit_depth = 0, color_type = 0, comp = 0, filt = 0, interlace = 0;

    uint8_t plte[768];
    int plte_len = 0;
    uint8_t trns[256];
    memset(plte, 0, sizeof(plte));
    memset(trns, 255, sizeof(trns));

    uint8_t *idat_buf = NULL;
    size_t idat_len = 0;
    size_t idat_cap = 0;

    size_t pos = 8;
    while (pos < sz) {
        if (sz - pos < 12u) {
            free(idat_buf);
            return -2;
        }
        uint32_t clen = rd_be32(data + pos);
        if ((size_t)clen > sz - pos - 12u) {
            free(idat_buf);
            return -2;
        }
        const uint8_t *ctype = data + pos + 4;
        const uint8_t *cdata = data + pos + 8;
        pos += 12u + (size_t)clen;

        if (memcmp(ctype, "IHDR", 4) == 0) {
            if (saw_ihdr || clen < 13u) {
                free(idat_buf);
                return -2;
            }
            uint32_t uw = rd_be32(cdata);
            uint32_t uh = rd_be32(cdata + 4);
            if (uw == 0 || uh == 0 || uw > XUM_IMG_MAX_DIM || uh > XUM_IMG_MAX_DIM) {
                free(idat_buf);
                return -2;
            }
            w = (int32_t)uw;
            h = (int32_t)uh;
            bit_depth = cdata[8];
            color_type = cdata[9];
            comp = cdata[10];
            filt = cdata[11];
            interlace = cdata[12];
            saw_ihdr = 1;
        } else if (!saw_ihdr) {
            free(idat_buf);
            return -2;
        } else if (memcmp(ctype, "PLTE", 4) == 0) {
            if (clen == 0 || (clen % 3u) != 0 || clen > 768u) {
                free(idat_buf);
                return -3;
            }
            memcpy(plte, cdata, (size_t)clen);
            plte_len = (int)(clen / 3u);
        } else if (memcmp(ctype, "tRNS", 4) == 0) {
            if (color_type == 3) {
                size_t n = (size_t)clen > 256u ? 256u : (size_t)clen;
                if (n > 0) memcpy(trns, cdata, n);
            }
        } else if (memcmp(ctype, "IDAT", 4) == 0) {
            if (clen > 0) {
                if ((size_t)clen > SIZE_MAX - idat_len) {
                    free(idat_buf);
                    return -4;
                }
                size_t needed = idat_len + (size_t)clen;
                if (needed > idat_cap) {
                    size_t new_cap = idat_cap ? idat_cap : 65536u;
                    while (new_cap < needed) {
                        if (new_cap > SIZE_MAX / 2u) {
                            new_cap = needed;
                            break;
                        }
                        new_cap *= 2u;
                    }
                    uint8_t *nb = (uint8_t *)realloc(idat_buf, new_cap);
                    if (!nb) {
                        free(idat_buf);
                        return -4;
                    }
                    idat_buf = nb;
                    idat_cap = new_cap;
                }
                memcpy(idat_buf + idat_len, cdata, (size_t)clen);
                idat_len += (size_t)clen;
            }
        } else if (memcmp(ctype, "IEND", 4) == 0) {
            saw_iend = 1;
            break;
        }
    }

    (void)saw_iend;
    if (!saw_ihdr || idat_len == 0) {
        free(idat_buf);
        return -4;
    }

    if (comp != 0 || filt != 0) {
        free(idat_buf);
        return -4;
    }

    if (interlace != 0 || (bit_depth != 8 && bit_depth != 16)) {
        free(idat_buf);
        return -98;
    }

    int src_ch = 0;
    switch (color_type) {
        case 0: src_ch = 1; break;
        case 2: src_ch = 3; break;
        case 3:
            if (bit_depth != 8) {
                free(idat_buf);
                return -98;
            }
            if (plte_len <= 0) {
                free(idat_buf);
                return -4;
            }
            src_ch = 1;
            break;
        case 4: src_ch = 2; break;
        case 6: src_ch = 4; break;
        default:
            free(idat_buf);
            return -98;
    }

    int64_t req_cap = (int64_t)w * (int64_t)h * (int64_t)dst_ch;
    if (dst_cap < req_cap) {
        free(idat_buf);
        return -5;
    }

    int bpp = (src_ch * (int)bit_depth) / 8;
    size_t row_bytes = (size_t)w * (size_t)bpp;
    size_t scan_stride = row_bytes + 1u;
    size_t raw_sz = scan_stride * (size_t)h;
    if (raw_sz / (size_t)h != scan_stride ||
        raw_sz > (size_t)ULONG_MAX ||
        idat_len > (size_t)ULONG_MAX) {
        free(idat_buf);
        return -6;
    }

    uint8_t *raw_buf = (uint8_t *)malloc(raw_sz);
    if (!raw_buf) {
        free(idat_buf);
        return -6;
    }

    unsigned long dest_len = (unsigned long)raw_sz;
    int zrc = g_z.uncompress(raw_buf, &dest_len, idat_buf, (unsigned long)idat_len);
    free(idat_buf);
    idat_buf = NULL;

    if (zrc != 0 || dest_len != (unsigned long)raw_sz) {
        free(raw_buf);
        return -7;
    }

    if (png_unfilter_all(raw_buf, w, h, bpp) != 0) {
        free(raw_buf);
        return -8;
    }

    PngUnpackCtx uctx;
    uctx.raw = raw_buf;
    uctx.dst = dst;
    uctx.w = w;
    uctx.scan_stride = scan_stride;
    uctx.color_type = (int)color_type;
    uctx.bit_depth = (int)bit_depth;
    uctx.dst_ch = dst_ch;
    uctx.plte = plte;
    uctx.plte_len = plte_len;
    uctx.trns = trns;

    if ((int64_t)w * (int64_t)h >= 65536) {
        xum_port_parallel_for((int64_t)h, 16, png_unpack_rows, &uctx);
    } else {
        png_unpack_rows(0, (int64_t)h, &uctx);
    }

    free(raw_buf);
    if (out_w) *out_w = (int64_t)w;
    if (out_h) *out_h = (int64_t)h;
    return 0;
}

// ===================== JPEG Decoder =====================

static int64_t jpeg_decode_impl(const uint8_t *data, int64_t size,
                                uint8_t *dst, int64_t dst_cap, int dst_ch,
                                int64_t *out_w, int64_t *out_h) {
    ensure_tj_loaded();
    if (g_tj.loaded) {
        if ((uint64_t)size > (uint64_t)ULONG_MAX) return -10;
        void *hd = g_tj.tjInitDecompress();
        if (!hd) return -10;

        int jw = 0, jh = 0, jsamp = 0, jcs = 0;
        if (g_tj.tjDecompressHeader3(hd, (const unsigned char *)data, (unsigned long)size,
                                     &jw, &jh, &jsamp, &jcs) != 0) {
            g_tj.tjDestroy(hd);
            return -10;
        }
        if (jw <= 0 || jh <= 0 || jw > XUM_IMG_MAX_DIM || jh > XUM_IMG_MAX_DIM) {
            g_tj.tjDestroy(hd);
            return -10;
        }
        int64_t req_cap = (int64_t)jw * (int64_t)jh * (int64_t)dst_ch;
        if (dst_cap < req_cap) {
            g_tj.tjDestroy(hd);
            return -5;
        }

        int pf = (dst_ch == 4) ? XUM_TJPF_RGBA : XUM_TJPF_RGB;
        int rc = g_tj.tjDecompress2(hd, (const unsigned char *)data, (unsigned long)size,
                                    (unsigned char *)dst, jw, jw * dst_ch, jh, pf, 0);
        g_tj.tjDestroy(hd);
        if (rc != 0) return -11;

        if (out_w) *out_w = (int64_t)jw;
        if (out_h) *out_h = (int64_t)jh;
        return 0;
    }

    if (xum_av_mjpeg_available()) {
        if (dst_ch == 3) {
            return xum_av_decode_mjpeg_to_rgb24(data, size, dst, dst_cap, out_w, out_h);
        }

        int64_t pw = 0, ph = 0, pch = 0, pfmt = 0;
        if (probe_jpeg(data, (size_t)size, &pw, &ph, &pch, &pfmt) != 0) return -10;
        if (dst_cap < pw * ph * 4) return -5;

        int64_t rgb_cap = pw * ph * 3;
        uint8_t *tmp_rgb = (uint8_t *)malloc((size_t)rgb_cap);
        if (!tmp_rgb) return -6;

        int64_t dw = 0, dh = 0;
        int64_t rc = xum_av_decode_mjpeg_to_rgb24(data, size, tmp_rgb, rgb_cap, &dw, &dh);
        if (rc == 0) {
            if (dw <= 0 || dh <= 0 || dst_cap < dw * dh * 4) {
                rc = -5;
            } else {
                xum_port_rgb24_to_rgba32(tmp_rgb, dst, dw * dh);
                if (out_w) *out_w = dw;
                if (out_h) *out_h = dh;
            }
        }
        free(tmp_rgb);
        return rc;
    }

    return -99;
}

XUM_EXPORT int64_t xum_port_img_decode_rgb24(const uint8_t *data, int64_t size,
                                             uint8_t *dst_rgb, int64_t dst_cap,
                                             int64_t *out_w, int64_t *out_h) {
    if (!data || size < 4 || !dst_rgb || dst_cap <= 0) return -1;
    size_t sz = (size_t)size;
    if (sz >= 8 && memcmp(data, kPngSig, 8) == 0) {
        return png_decode_impl(data, sz, dst_rgb, dst_cap, 3, out_w, out_h);
    }
    if (data[0] == 0xFFu && data[1] == 0xD8u) {
        return jpeg_decode_impl(data, size, dst_rgb, dst_cap, 3, out_w, out_h);
    }
    return -1;
}

XUM_EXPORT int64_t xum_port_img_decode_rgba32(const uint8_t *data, int64_t size,
                                              uint8_t *dst_rgba, int64_t dst_cap,
                                              int64_t *out_w, int64_t *out_h) {
    if (!data || size < 4 || !dst_rgba || dst_cap <= 0) return -1;
    size_t sz = (size_t)size;
    if (sz >= 8 && memcmp(data, kPngSig, 8) == 0) {
        return png_decode_impl(data, sz, dst_rgba, dst_cap, 4, out_w, out_h);
    }
    if (data[0] == 0xFFu && data[1] == 0xD8u) {
        return jpeg_decode_impl(data, size, dst_rgba, dst_cap, 4, out_w, out_h);
    }
    return -1;
}

// ===================== PNG Encoder =====================

XUM_EXPORT int64_t xum_port_img_encode_png_bound(int64_t w, int64_t h, int64_t channels) {
    if (w <= 0 || h <= 0 || w > XUM_IMG_MAX_DIM || h > XUM_IMG_MAX_DIM) return -1;
    if (channels != 3 && channels != 4) return -1;

    ensure_z_loaded();
    size_t raw_sz = (size_t)h * ((size_t)w * (size_t)channels + 1u);
    if (raw_sz > (size_t)ULONG_MAX) return -1;

    size_t zbound = 0;
    if (g_z.loaded) {
        zbound = (size_t)g_z.compressBound((unsigned long)raw_sz);
    } else {
        zbound = raw_sz + (raw_sz >> 10) + 1024u;
    }
    return 8 + 25 + 12 + (int64_t)zbound + 12;
}

typedef struct {
    const uint8_t *pixels;
    uint8_t *filtered;
    int64_t w;
    int64_t channels;
} PngSubFilterCtx;

static void png_sub_filter_rows(int64_t start, int64_t end, void *arg) {
    const PngSubFilterCtx *ctx = (const PngSubFilterCtx *)arg;
    const size_t bpp = (size_t)ctx->channels;
    const size_t row_bytes = (size_t)ctx->w * bpp;
    const size_t scan_stride = row_bytes + 1u;

    for (int64_t y = start; y < end; y++) {
        const uint8_t *src = ctx->pixels + (size_t)y * row_bytes;
        uint8_t *dst = ctx->filtered + (size_t)y * scan_stride;
        dst[0] = 1u; // PNG Sub filter
        for (size_t i = 0; i < bpp; i++) {
            dst[1u + i] = src[i];
        }
        for (size_t i = bpp; i < row_bytes; i++) {
            dst[1u + i] = (uint8_t)(src[i] - src[i - bpp]);
        }
    }
}

static uint32_t png_crc32_bytes(const uint8_t *buf, size_t len) {
    unsigned long crc = g_z.crc32(0UL, NULL, 0U);
    while (len > 0) {
        unsigned int chunk = (len > (size_t)UINT_MAX) ? UINT_MAX : (unsigned int)len;
        crc = g_z.crc32(crc, buf, chunk);
        buf += chunk;
        len -= chunk;
    }
    return (uint32_t)crc;
}

XUM_EXPORT int64_t xum_port_img_encode_png(const uint8_t *pixels, int64_t w, int64_t h,
                                           int64_t channels, uint8_t *dst_png, int64_t dst_cap) {
    ensure_z_loaded();
    if (!g_z.loaded) return -99;
    if (!pixels || !dst_png) return -1;
    if (w <= 0 || h <= 0 || w > XUM_IMG_MAX_DIM || h > XUM_IMG_MAX_DIM) return -1;
    if (channels != 3 && channels != 4) return -1;

    // Minimum PNG overhead: 8 sig + 25 IHDR + 12 IDAT header/crc + 12 IEND = 57 bytes
    if (dst_cap < 57) return -2;

    size_t row_bytes = (size_t)w * (size_t)channels;
    size_t scan_stride = row_bytes + 1u;
    size_t filtered_sz = scan_stride * (size_t)h;
    if (filtered_sz / (size_t)h != scan_stride || filtered_sz > (size_t)ULONG_MAX) return -1;

    uint8_t *filtered = (uint8_t *)malloc(filtered_sz);
    if (!filtered) return -3;

    PngSubFilterCtx fctx;
    fctx.pixels = pixels;
    fctx.filtered = filtered;
    fctx.w = w;
    fctx.channels = channels;

    if (w * h >= 262144) {
        xum_port_parallel_for(h, 16, png_sub_filter_rows, &fctx);
    } else {
        png_sub_filter_rows(0, h, &fctx);
    }

    size_t avail = (size_t)dst_cap - 57u;
    if (avail > (size_t)0xFFFFFFFFUL) avail = (size_t)0xFFFFFFFFUL;
    unsigned long zlen = (unsigned long)avail;
    /* Z_BEST_SPEED (1) for fast PNG IDAT compression */
    int zrc = g_z.compress2(dst_png + 41, &zlen, filtered, (unsigned long)filtered_sz, 1);
    free(filtered);

    if (zrc != 0) return -6;

    // 8-byte PNG signature
    memcpy(dst_png, kPngSig, 8);

    // 25-byte IHDR chunk at offset 8
    wr_be32(dst_png + 8, 13u);
    memcpy(dst_png + 12, "IHDR", 4);
    wr_be32(dst_png + 16, (uint32_t)w);
    wr_be32(dst_png + 20, (uint32_t)h);
    dst_png[24] = 8u;
    dst_png[25] = (channels == 4) ? 6u : 2u;
    dst_png[26] = 0u;
    dst_png[27] = 0u;
    dst_png[28] = 0u;
    wr_be32(dst_png + 29, png_crc32_bytes(dst_png + 12, 17u));

    // IDAT chunk at offset 33 (payload already compressed in place at offset 41)
    wr_be32(dst_png + 33, (uint32_t)zlen);
    memcpy(dst_png + 37, "IDAT", 4);
    wr_be32(dst_png + 41u + (size_t)zlen, png_crc32_bytes(dst_png + 37, 4u + (size_t)zlen));

    // 12-byte IEND chunk
    size_t iend_off = 45u + (size_t)zlen;
    wr_be32(dst_png + iend_off, 0u);
    memcpy(dst_png + iend_off + 4u, "IEND", 4);
    wr_be32(dst_png + iend_off + 8u, png_crc32_bytes(dst_png + iend_off + 4u, 4u));

    return (int64_t)(iend_off + 12u);
}

static int64_t write_file_all(const char *path, const uint8_t *buf, size_t len) {
    FILE *fp = xum_fopen(path, "wb");
    if (!fp) return -8;
    size_t written = fwrite(buf, 1u, len, fp);
    int close_rc = fclose(fp);
    if (written != len || close_rc != 0) return -8;
    return (int64_t)len;
}

XUM_EXPORT int64_t xum_port_img_save_png_file(const char *path, const uint8_t *pixels,
                                              int64_t w, int64_t h, int64_t channels) {
    ensure_z_loaded();
    if (!g_z.loaded) return -99;
    if (!path || !path[0] || !pixels) return -1;

    int64_t bound = xum_port_img_encode_png_bound(w, h, channels);
    if (bound <= 0) return -1;

    uint8_t *buf = (uint8_t *)malloc((size_t)bound);
    if (!buf) return -3;

    int64_t n = xum_port_img_encode_png(pixels, w, h, channels, buf, bound);
    int64_t ret = (n > 0) ? write_file_all(path, buf, (size_t)n) : (n < 0 ? n : -7);
    free(buf);
    return ret;
}

typedef struct {
    const int64_t *pix_i64;
    uint8_t *rgba;
    int64_t w;
} I64RgbaPackCtx;

static void i64rgba_pack_rows(int64_t start, int64_t end, void *arg) {
    const I64RgbaPackCtx *ctx = (const I64RgbaPackCtx *)arg;
    const size_t row_elems = (size_t)ctx->w * 4u;

    for (int64_t y = start; y < end; y++) {
        const int64_t *src = ctx->pix_i64 + (size_t)y * row_elems;
        uint8_t *dst = ctx->rgba + (size_t)y * row_elems;
        for (int64_t x = 0; x < ctx->w; x++) {
            dst[0] = (uint8_t)(src[0] & 255);
            dst[1] = (uint8_t)(src[1] & 255);
            dst[2] = (uint8_t)(src[2] & 255);
            dst[3] = (uint8_t)(src[3] & 255);
            src += 4;
            dst += 4;
        }
    }
}

XUM_EXPORT int64_t xum_port_img_save_png_i64rgba_file(const char *path, const int64_t *pix_i64,
                                                      int64_t w, int64_t h) {
    if (!path || !path[0] || !pix_i64) return -1;
    if (w <= 0 || h <= 0 || w > XUM_IMG_MAX_DIM || h > XUM_IMG_MAX_DIM) return -1;

    xum_call_once(&g_z_once, load_z_once);
    if (!g_z.loaded) return -99;

    size_t npx = (size_t)w * (size_t)h;
    if (npx > SIZE_MAX / 4u) return -1;
    uint8_t *rgba = (uint8_t *)malloc(npx * 4u);
    if (!rgba) return -3;

    I64RgbaPackCtx ctx;
    ctx.pix_i64 = pix_i64;
    ctx.rgba = rgba;
    ctx.w = w;

    if (npx >= 65536u) {
        xum_port_parallel_for(h, 16, i64rgba_pack_rows, &ctx);
    } else {
        i64rgba_pack_rows(0, h, &ctx);
    }

    int64_t written = xum_port_img_save_png_file(path, rgba, w, h, 4);
    free(rgba);
    return written;
}

// ===================== JPEG Encoder =====================

XUM_EXPORT int64_t xum_port_img_save_jpeg_file(const char *path, const uint8_t *rgb,
                                               int64_t w, int64_t h, int64_t quality) {
    ensure_tj_loaded();
    if (!g_tj.loaded) return -99;
    if (!path || !path[0] || !rgb) return -1;
    if (w <= 0 || h <= 0 || w > XUM_IMG_MAX_DIM || h > XUM_IMG_MAX_DIM) return -1;

    int q = (quality <= 0) ? 90 : (quality > 100 ? 100 : (int)quality);

    void *hc = g_tj.tjInitCompress();
    if (!hc) return -10;

    unsigned char *jbuf = NULL;
    unsigned long jsz = 0;
    int rc = g_tj.tjCompress2(hc, (const unsigned char *)rgb, (int)w, 0, (int)h,
                              XUM_TJPF_RGB, &jbuf, &jsz, XUM_TJSAMP_420, q, XUM_TJFLAG_FASTDCT);

    int64_t ret = -11;
    if (rc == 0 && jbuf && jsz > 0) {
        ret = write_file_all(path, (const uint8_t *)jbuf, (size_t)jsz);
    }

    if (jbuf) g_tj.tjFree(jbuf);
    g_tj.tjDestroy(hc);
    return ret;
}

typedef struct {
    void *tj;
} XumTjEncCtx;

XUM_EXPORT void *xum_port_jpeg_enc_create(void) {
    ensure_tj_loaded();
    if (!g_tj.loaded) return NULL;
    void *hc = g_tj.tjInitCompress();
    if (!hc) return NULL;
    XumTjEncCtx *ctx = (XumTjEncCtx *)calloc(1, sizeof(XumTjEncCtx));
    if (!ctx) {
        g_tj.tjDestroy(hc);
        return NULL;
    }
    ctx->tj = hc;
    return ctx;
}

static int64_t tj_encode_mem_common(void *handle, const uint8_t *pix, int pixel_fmt, int subsamp,
                                    int64_t w, int64_t h, int64_t quality,
                                    uint8_t *dst, int64_t dst_cap) {
    if (!handle || !pix || !dst || dst_cap <= 0) return -1;
    if (w <= 0 || h <= 0 || w > XUM_IMG_MAX_DIM || h > XUM_IMG_MAX_DIM) return -1;
    ensure_tj_loaded();
    if (!g_tj.loaded) return -99;
    XumTjEncCtx *ctx = (XumTjEncCtx *)handle;
    if (!ctx->tj) return -10;

    int q = (quality <= 0) ? 75 : (quality > 100 ? 100 : (int)quality);
    unsigned char *jbuf = NULL;
    unsigned long jsz = 0;
    int rc = g_tj.tjCompress2(ctx->tj, (const unsigned char *)pix, (int)w, 0, (int)h,
                              pixel_fmt, &jbuf, &jsz, subsamp, q, XUM_TJFLAG_FASTDCT);

    int64_t ret = -11;
    if (rc == 0 && jbuf && jsz > 0) {
        if ((int64_t)jsz <= dst_cap) {
            memcpy(dst, jbuf, (size_t)jsz);
            ret = (int64_t)jsz;
        } else {
            ret = -12;
        }
    }
    if (jbuf) g_tj.tjFree(jbuf);
    return ret;
}

XUM_EXPORT int64_t xum_port_jpeg_enc_rgba(void *handle, const uint8_t *rgba,
                                            int64_t w, int64_t h, int64_t quality,
                                            uint8_t *dst, int64_t dst_cap) {
    return tj_encode_mem_common(handle, rgba, XUM_TJPF_RGBA, XUM_TJSAMP_420, w, h, quality, dst, dst_cap);
}

XUM_EXPORT int64_t xum_port_jpeg_enc_rgba_422(void *handle, const uint8_t *rgba,
                                                int64_t w, int64_t h, int64_t quality,
                                                uint8_t *dst, int64_t dst_cap) {
    return tj_encode_mem_common(handle, rgba, XUM_TJPF_RGBA, XUM_TJSAMP_422, w, h, quality, dst, dst_cap);
}

XUM_EXPORT int64_t xum_port_jpeg_enc_rgb24(void *handle, const uint8_t *rgb,
                                             int64_t w, int64_t h, int64_t quality,
                                             uint8_t *dst, int64_t dst_cap) {
    return tj_encode_mem_common(handle, rgb, XUM_TJPF_RGB, XUM_TJSAMP_420, w, h, quality, dst, dst_cap);
}

XUM_EXPORT void xum_port_jpeg_enc_destroy(void *handle) {
    if (!handle) return;
    XumTjEncCtx *ctx = (XumTjEncCtx *)handle;
    if (ctx->tj && g_tj.loaded) {
        g_tj.tjDestroy(ctx->tj);
    }
    ctx->tj = NULL;
    free(ctx);
}
