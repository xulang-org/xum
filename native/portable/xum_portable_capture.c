#include "xum_portable_abi.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void port_append_str(char *buf, int64_t cap, int64_t *pos, const char *s) {
    if (!buf || !pos || cap <= 1 || !s) return;
    int64_t rem = cap - 1 - *pos;
    if (rem <= 0) return;
    size_t n = strlen(s);
    if ((int64_t)n > rem) n = (size_t)rem;
    memcpy(buf + *pos, s, n);
    *pos += (int64_t)n;
    buf[*pos] = '\0';
}

#if defined(__linux__)
#include <dlfcn.h>
#include <fcntl.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include <linux/videodev2.h>

typedef void *XumXDisplay;
typedef unsigned long XumXDrawable;

typedef struct {
    int width;
    int height;
    int xoffset;
    int format;
    char *data;
    int byte_order;
    int bitmap_unit;
    int bitmap_bit_order;
    int bitmap_pad;
    int depth;
    int bytes_per_line;
    int bits_per_pixel;
    unsigned long red_mask;
    unsigned long green_mask;
    unsigned long blue_mask;
} XumXImageHeader;

static int linux_capture_x11_rgba(const char *display_spec,
                                  int64_t crop_x, int64_t crop_y,
                                  int64_t crop_w, int64_t crop_h,
                                  uint8_t *out_rgba, int64_t dst_w, int64_t dst_h) {
    void *x11 = dlopen("libX11.so.6", RTLD_LAZY);
    if (!x11) return -3;
    typedef void *(*fn_open_disp)(const char *);
    typedef int (*fn_close_disp)(void *);
    typedef int (*fn_def_screen)(void *);
    typedef unsigned long (*fn_root_win)(void *, int);
    typedef int (*fn_disp_w)(void *, int);
    typedef int (*fn_disp_h)(void *, int);
    typedef XumXImageHeader *(*fn_get_img)(void *, unsigned long, int, int, unsigned int, unsigned int, unsigned long, int);
    typedef int (*fn_destroy_img)(XumXImageHeader *);

    fn_open_disp p_open = (fn_open_disp)dlsym(x11, "XOpenDisplay");
    fn_close_disp p_close = (fn_close_disp)dlsym(x11, "XCloseDisplay");
    fn_def_screen p_scr = (fn_def_screen)dlsym(x11, "XDefaultScreen");
    fn_root_win p_root = (fn_root_win)dlsym(x11, "XRootWindow");
    fn_disp_w p_w = (fn_disp_w)dlsym(x11, "XDisplayWidth");
    fn_disp_h p_h = (fn_disp_h)dlsym(x11, "XDisplayHeight");
    fn_get_img p_get = (fn_get_img)dlsym(x11, "XGetImage");
    fn_destroy_img p_free_img = (fn_destroy_img)dlsym(x11, "XDestroyImage");
    if (!p_open || !p_close || !p_scr || !p_root || !p_w || !p_h || !p_get || !p_free_img) {
        dlclose(x11);
        return -3;
    }

    const char *dname = (display_spec && display_spec[0] == ':') ? display_spec : getenv("DISPLAY");
    void *dpy = p_open(dname);
    if (!dpy) {
        dlclose(x11);
        return -2;
    }
    int scr = p_scr(dpy);
    unsigned long root = p_root(dpy, scr);
    int sw = p_w(dpy, scr);
    int sh = p_h(dpy, scr);
    if (sw <= 0 || sh <= 0) {
        p_close(dpy);
        dlclose(x11);
        return -1;
    }
    int64_t sx64 = (crop_x > 0) ? crop_x : 0;
    int64_t sy64 = (crop_y > 0) ? crop_y : 0;
    if (sx64 >= (int64_t)sw || sy64 >= (int64_t)sh) {
        p_close(dpy);
        dlclose(x11);
        return -1;
    }
    int64_t max_w = (int64_t)sw - sx64;
    int64_t max_h = (int64_t)sh - sy64;
    int64_t cw64 = (crop_w > 0 && crop_w <= max_w) ? crop_w : max_w;
    int64_t ch64 = (crop_h > 0 && crop_h <= max_h) ? crop_h : max_h;
    int sx = (int)sx64;
    int sy = (int)sy64;
    int cw = (int)cw64;
    int ch = (int)ch64;
    if (cw <= 0 || ch <= 0) {
        p_close(dpy);
        dlclose(x11);
        return -1;
    }

    XumXImageHeader *img = p_get(dpy, root, sx, sy, (unsigned int)cw, (unsigned int)ch, ~0UL, 2);
    if (!img || !img->data || img->width <= 0 || img->height <= 0 ||
        img->bytes_per_line <= 0 || img->bits_per_pixel < 24 || (img->bits_per_pixel % 8) != 0 ||
        (int64_t)img->width * (int64_t)(img->bits_per_pixel / 8) > (int64_t)img->bytes_per_line) {
        if (img) p_free_img(img);
        p_close(dpy);
        dlclose(x11);
        return -2;
    }

    for (int64_t y = 0; y < dst_h; y++) {
        int src_y = (int)((y * ch) / dst_h);
        if (src_y >= img->height) src_y = img->height - 1;
        const uint8_t *row = (const uint8_t *)(img->data + src_y * img->bytes_per_line);
        for (int64_t x = 0; x < dst_w; x++) {
            int src_x = (int)((x * cw) / dst_w);
            if (src_x >= img->width) src_x = img->width - 1;
            const uint8_t *px = row + src_x * (img->bits_per_pixel / 8);
            uint8_t *dst = out_rgba + (y * dst_w + x) * 4;
            dst[0] = px[2];
            dst[1] = px[1];
            dst[2] = px[0];
            dst[3] = 255;
        }
    }

    p_free_img(img);
    p_close(dpy);
    dlclose(x11);
    return 0;
}

XUM_EXPORT int64_t xum_portable_list_capture_devices(const char *backend, char *buf, int64_t buf_cap) {
    if (!buf || buf_cap <= 1) return -1;
    buf[0] = '\0';
    int64_t pos = 0;
    const char *be = backend ? backend : "";
    char hdr[128];
    snprintf(hdr, sizeof(hdr), "Capture devices (%s):\n", be[0] ? be : "linux");
    port_append_str(buf, buf_cap, &pos, hdr);

    int found = 0;
    for (int i = 0; i < 16; i++) {
        char dev[32];
        snprintf(dev, sizeof(dev), "/dev/video%d", i);
        int fd = open(dev, O_RDONLY | O_NONBLOCK);
        if (fd >= 0) {
            struct v4l2_capability cap;
            memset(&cap, 0, sizeof(cap));
            if (ioctl(fd, VIDIOC_QUERYCAP, &cap) == 0) {
                char line[256];
                snprintf(line, sizeof(line), "[v4l2] %s : %s\n", dev, (const char *)cap.card);
                port_append_str(buf, buf_cap, &pos, line);
                found++;
            } else {
                char line[128];
                snprintf(line, sizeof(line), "[v4l2] %s\n", dev);
                port_append_str(buf, buf_cap, &pos, line);
                found++;
            }
            close(fd);
        }
    }
    const char *dpy = getenv("DISPLAY");
    if (dpy && dpy[0]) {
        char line[128];
        snprintf(line, sizeof(line), "[x11grab] %s (X11 root display)\n", dpy);
        port_append_str(buf, buf_cap, &pos, line);
        found++;
    }
    FILE *af = fopen("/proc/asound/cards", "r");
    if (af) {
        char ln[256];
        while (fgets(ln, sizeof(ln), af)) {
            port_append_str(buf, buf_cap, &pos, "[alsa] ");
            port_append_str(buf, buf_cap, &pos, ln);
            found++;
        }
        fclose(af);
    }
    if (found == 0) {
        port_append_str(buf, buf_cap, &pos, "(no active V4L2/X11/ALSA devices detected)\n");
    }
    return pos;
}

XUM_EXPORT int64_t xum_portable_capture_frame_rgba(const char *backend, const char *device,
                                                   int64_t crop_x, int64_t crop_y,
                                                   int64_t crop_w, int64_t crop_h,
                                                   uint8_t *out_rgba, int64_t dst_w, int64_t dst_h) {
    if (!out_rgba || dst_w <= 0 || dst_h <= 0) return -1;
    if (backend && strcmp(backend, "x11grab") == 0) {
        return linux_capture_x11_rgba(device, crop_x, crop_y, crop_w, crop_h, out_rgba, dst_w, dst_h);
    }
    return -3;
}

#elif defined(_WIN32)
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

typedef struct {
    uint32_t biSize;
    int32_t  biWidth;
    int32_t  biHeight;
    uint16_t biPlanes;
    uint16_t biBitCount;
    uint32_t biCompression;
    uint32_t biSizeImage;
    int32_t  biXPelsPerMeter;
    int32_t  biYPelsPerMeter;
    uint32_t biClrUsed;
    uint32_t biClrImportant;
} XumBmpInfoHeader;

static int win_capture_gdi_rgba(int64_t crop_x, int64_t crop_y,
                                int64_t crop_w, int64_t crop_h,
                                uint8_t *out_rgba, int64_t dst_w, int64_t dst_h) {
    int sw = GetSystemMetrics(SM_CXSCREEN);
    int sh = GetSystemMetrics(SM_CYSCREEN);
    if (sw <= 0 || sh <= 0) return -1;
    int64_t sx64 = (crop_x > 0) ? crop_x : 0;
    int64_t sy64 = (crop_y > 0) ? crop_y : 0;
    if (sx64 >= (int64_t)sw || sy64 >= (int64_t)sh) return -1;
    int64_t max_w = (int64_t)sw - sx64;
    int64_t max_h = (int64_t)sh - sy64;
    int64_t cw64 = (crop_w > 0 && crop_w <= max_w) ? crop_w : max_w;
    int64_t ch64 = (crop_h > 0 && crop_h <= max_h) ? crop_h : max_h;
    int sx = (int)sx64;
    int sy = (int)sy64;
    int cw = (int)cw64;
    int ch = (int)ch64;
    if (cw <= 0 || ch <= 0) return -1;

    HDC hdcScreen = GetDC(NULL);
    if (!hdcScreen) return -2;
    HDC hdcMem = CreateCompatibleDC(hdcScreen);
    if (!hdcMem) {
        ReleaseDC(NULL, hdcScreen);
        return -2;
    }
    HBITMAP hBmp = CreateCompatibleBitmap(hdcScreen, cw, ch);
    if (!hBmp) {
        DeleteDC(hdcMem);
        ReleaseDC(NULL, hdcScreen);
        return -2;
    }
    HGDIOBJ old = SelectObject(hdcMem, hBmp);
    StretchBlt(hdcMem, 0, 0, cw, ch, hdcScreen, sx, sy, cw, ch, SRCCOPY);

    uint8_t *bgra = (uint8_t *)malloc((size_t)cw * (size_t)ch * 4);
    int rc = -1;
    if (bgra) {
        XumBmpInfoHeader bi;
        memset(&bi, 0, sizeof(bi));
        bi.biSize = sizeof(bi);
        bi.biWidth = cw;
        bi.biHeight = -ch;
        bi.biPlanes = 1;
        bi.biBitCount = 32;
        bi.biCompression = 0;
        if (GetDIBits(hdcMem, hBmp, 0, (UINT)ch, bgra, (BITMAPINFO *)&bi, DIB_RGB_COLORS)) {
            for (int64_t y = 0; y < dst_h; y++) {
                int src_y = (int)((y * ch) / dst_h);
                for (int64_t x = 0; x < dst_w; x++) {
                    int src_x = (int)((x * cw) / dst_w);
                    const uint8_t *px = bgra + ((size_t)src_y * (size_t)cw + (size_t)src_x) * 4;
                    uint8_t *dst = out_rgba + ((size_t)y * (size_t)dst_w + (size_t)x) * 4;
                    dst[0] = px[2];
                    dst[1] = px[1];
                    dst[2] = px[0];
                    dst[3] = 255;
                }
            }
            rc = 0;
        }
        free(bgra);
    }

    SelectObject(hdcMem, old);
    DeleteObject(hBmp);
    DeleteDC(hdcMem);
    ReleaseDC(NULL, hdcScreen);
    return rc;
}

XUM_EXPORT int64_t xum_portable_list_capture_devices(const char *backend, char *buf, int64_t buf_cap) {
    if (!buf || buf_cap <= 1) return -1;
    buf[0] = '\0';
    int64_t pos = 0;
    const char *be = backend ? backend : "windows";
    char line[256];
    snprintf(line, sizeof(line), "Windows capture (%s):\n[0] desktop (%dx%d GDI)\n",
             be, GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN));
    port_append_str(buf, buf_cap, &pos, line);
    return pos;
}

XUM_EXPORT int64_t xum_portable_capture_frame_rgba(const char *backend, const char *device,
                                                   int64_t crop_x, int64_t crop_y,
                                                   int64_t crop_w, int64_t crop_h,
                                                   uint8_t *out_rgba, int64_t dst_w, int64_t dst_h) {
    if (!out_rgba || dst_w <= 0 || dst_h <= 0) return -1;
    if (!backend || strcmp(backend, "gdigrab") == 0 || strcmp(backend, "dshow") == 0) {
        return win_capture_gdi_rgba(crop_x, crop_y, crop_w, crop_h, out_rgba, dst_w, dst_h);
    }
    return -3;
}

#else

XUM_EXPORT int64_t xum_portable_list_capture_devices(const char *backend, char *buf, int64_t buf_cap) {
    if (!buf || buf_cap <= 1) return -1;
    buf[0] = '\0';
    int64_t pos = 0;
    const char *be = backend ? backend : "";
    char msg[256];
    snprintf(msg, sizeof(msg), "Portable capture devices (%s): host native backend active (avfoundation on macOS)\n",
             be[0] ? be : "default");
    port_append_str(buf, buf_cap, &pos, msg);
    return pos;
}

XUM_EXPORT int64_t xum_portable_capture_frame_rgba(const char *backend, const char *device,
                                                   int64_t crop_x, int64_t crop_y,
                                                   int64_t crop_w, int64_t crop_h,
                                                   uint8_t *out_rgba, int64_t dst_w, int64_t dst_h) {
    return -3;
}

#endif
