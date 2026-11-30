// Cross-Platform Dynamic whisper.cpp Native Bridge for xum (macOS + Linux + Windows).
// Zero external headers; zero hard-linked external libraries; loads libwhisper lazily
// at runtime via xum_dl_open / xum_dl_sym. Strictly ISO C11 compliant.

#include "xum_platform.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define XUM_LOAD_SYM(dst_fn, dl_h, sym_name) do { \
    void *xum_sym_p_ = xum_dl_sym((dl_h), (sym_name)); \
    memcpy(&(dst_fn), &xum_sym_p_, sizeof(dst_fn)); \
} while (0)

typedef const char *(*fn_whisper_print_system_info)(void);
typedef void *(*fn_whisper_init_from_file)(const char *path_model);
typedef void (*fn_whisper_free)(void *ctx);
typedef int (*fn_whisper_full_n_segments)(void *ctx);

typedef struct {
    xum_dl_t dl;
    int loaded;
    fn_whisper_print_system_info print_system_info;
    fn_whisper_init_from_file init_from_file;
    fn_whisper_free free_ctx;
    fn_whisper_full_n_segments full_n_segments;
} XumWhisperApi;

static XumWhisperApi g_w;
static xum_once_t g_w_once = XUM_ONCE_INIT;

static void load_whisper_once(void) {
    static const char *const kCands[] = {
    #if XUM_OS_WINDOWS
        "whisper.dll",
        "libwhisper.dll",
    #elif defined(__APPLE__)
        "/opt/homebrew/lib/libwhisper.dylib",
        "/usr/local/lib/libwhisper.dylib",
        "libwhisper.dylib",
        "/opt/homebrew/lib/libwhisper.1.dylib",
    #else
        "libwhisper.so.1",
        "libwhisper.so",
        "/usr/lib/libwhisper.so",
    #endif
        NULL
    };

    xum_dl_t h = NULL;
    const char *env_path = getenv("XUM_WHISPER_LIB");
    if (env_path && env_path[0] != '\0') {
        h = xum_dl_open(env_path);
    }
    if (!h) {
        h = xum_dl_open_candidates(kCands);
    }
    if (!h) return;

    XUM_LOAD_SYM(g_w.print_system_info, h, "whisper_print_system_info");
    XUM_LOAD_SYM(g_w.init_from_file, h, "whisper_init_from_file");
    XUM_LOAD_SYM(g_w.free_ctx, h, "whisper_free");
    XUM_LOAD_SYM(g_w.full_n_segments, h, "whisper_full_n_segments");

    if (g_w.print_system_info && g_w.init_from_file &&
        g_w.free_ctx && g_w.full_n_segments) {
        g_w.dl = h;
        g_w.loaded = 1;
    } else {
        xum_dl_close(h);
        memset(&g_w, 0, sizeof(g_w));
    }
}

XUM_EXPORT int64_t xum_whisper_native_available(void) {
    xum_call_once(&g_w_once, load_whisper_once);
    return g_w.loaded ? 1 : 0;
}

XUM_EXPORT int64_t xum_whisper_system_info(char *out_buf, int64_t cap) {
    if (!out_buf || cap <= 0) return -1;
    xum_call_once(&g_w_once, load_whisper_once);

    const char *info = (g_w.loaded && g_w.print_system_info) ? g_w.print_system_info() : NULL;
    if (!info || !info[0]) info = "unavailable";

    int n = snprintf(out_buf, (size_t)cap, "%s", info);
    if (n < 0) {
        out_buf[0] = '\0';
        return -1;
    }
    if ((int64_t)n >= cap) return cap - 1;
    return (int64_t)n;
}
